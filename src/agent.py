# src/agent.py
"""
AgriSathi AI - Main Agent Orchestrator
--------------------------------------
Handles LiveKit lifecycle, STT/TTS pipeline, and session coordination.
"""
from src.utils.dns_patch import apply_dns_patch
apply_dns_patch()

import os
import logging
import asyncio
import json
from livekit.agents import Agent, AgentSession, AutoSubscribe, JobContext
from livekit.agents.types import NOT_GIVEN
from livekit.plugins import google
from livekit.plugins import silero
from livekit.plugins import openai as lk_openai
from livekit.plugins.deepgram import STT as DeepgramSTT
from livekit.plugins.cartesia import TTS as CartesiaTTS
from livekit.plugins.turn_detector.multilingual import MultilingualModel

from src.config import Config
from src.database import db
from src.tools import ALL_TOOLS
from src.prompt import SYSTEM_PROMPT

# Modular Handlers
from src.handlers.summary import save_session_summary
from src.handlers.conversation import attach_conversation_tracker
from src.utils.telephony import hangup_call
from src.utils.resilient_llm import resilient_engine
from src.utils.resilient_tts import ResilientTTS
from src.voice.expressive_tts import ExpressiveTTS
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

logger = logging.getLogger("agrisathi.agent")


class MultilingualDeepgramSTT(DeepgramSTT):
    """
    Enhanced Deepgram Nova-3 STT with explicit multilingual hints:
    Malayalam (ml), Kannada (kn), Hindi (hi), Tamil (ta), Telugu (te), Marathi (mr), English (en).
    Allows true multilingual code-switching across South Asian languages without defaulting to English.
    """
    def __init__(self, *args, language_hints=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.language_hints = language_hints or ["en", "hi", "kn", "ml", "ta", "te", "mr"]

    def stream(self, *args, **kwargs):
        s = super().stream(*args, **kwargs)
        orig_connect = s._connect_ws
        async def _patched_connect():
            orig_ws_connect = s._session.ws_connect
            async def _ws_connect_with_hints(url, *ws_args, **ws_kwargs):
                parsed = urlparse(url)
                qs = parse_qs(parsed.query)
                qs["language_hint"] = self.language_hints
                new_query = urlencode(qs, doseq=True)
                new_url = urlunparse(parsed._replace(query=new_query))
                return await orig_ws_connect(new_url, *ws_args, **ws_kwargs)
            s._session.ws_connect = _ws_connect_with_hints
            return await orig_connect()
        s._connect_ws = _patched_connect
        return s
logger.setLevel(logging.INFO)

class AgriSathiAssistant(Agent):
    """AgriSathi Identity and Tool definitions."""
    def __init__(self, instructions: str) -> None:
        super().__init__(
            instructions=instructions,
            tools=ALL_TOOLS,
        )

    @property
    def instructions(self) -> str:
        return self._instructions

    @instructions.setter
    def instructions(self, value: str) -> None:
        self._instructions = value

async def entrypoint(ctx: JobContext):
    """Main call handler."""
    logger.info(f"Incoming call in room: {ctx.room.name}")
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)

    # Use prewarmed VAD instance to prevent event loop stalls
    vad_instance = getattr(ctx.proc, "userdata", {}).get("vad") if hasattr(ctx, "proc") else None
    if vad_instance is None:
        vad_instance = silero.VAD.load()

    # Prewarm multilingual turn detector unless running in 512MB low-memory mode (e.g. Render Free)
    low_mem = os.getenv("LOW_MEMORY_MODE", "").lower() == "true" or bool(os.getenv("RENDER"))
    turn_detector = NOT_GIVEN if low_mem else MultilingualModel()

    # 1. Session Setup with Enhanced Cartesia Sonic TTS, Auto-Switch LLM & Snappy Human-like VAD
    tts_engine = ExpressiveTTS(
        cartesia_api_key=Config.CARTESIA_API_KEY,
        cartesia_voice=Config.CARTESIA_VOICE_ID,
    )
    # Background probe without adding 1-2s latency to call startup
    asyncio.create_task(tts_engine.probe_health())

    session = AgentSession(
        turn_detection=turn_detector,
        stt=MultilingualDeepgramSTT(model="nova-3", language='multi'),
        llm=resilient_engine,
        tts=tts_engine,
        vad=vad_instance,
        allow_interruptions=True,
        min_interruption_duration=0.15,
        min_endpointing_delay=0.25,
        max_endpointing_delay=0.80,
        preemptive_generation=True,
    )

    # Temporary default userdata while participant connects
    session.userdata = {
        "phone": "caller",
        "language": "english",
        "emotion": "neutral",
        "voice_style": "clear_professional",
    }

    # 2. Attach Modular Handlers with emotion intelligence & assistant binding
    conversation_log = []
    assistant = AgriSathiAssistant(instructions=SYSTEM_PROMPT)
    assistant._base_instructions = SYSTEM_PROMPT
    attach_conversation_tracker(session, conversation_log, assistant=assistant, tts_engine=tts_engine)

    # 3. Start Agent IMMEDIATELY so RoomIO is established within the 10s deadline
    await session.start(
        room=ctx.room,
        agent=assistant,
    )
    logger.info(f"Agent session started in room: {ctx.room.name}")

    # 4. Identity & Profile (Now safe to await participant; RoomIO is already alive)
    # Parse caller phone from room name (format: call-{phone}-{timestamp})
    phone = "caller"
    try:
        parts = ctx.room.name.split("-")
        if len(parts) >= 3 and parts[0] == "call":
            extracted = parts[1]
            phone = f"+{extracted}" if not extracted.startswith("+") else extracted
    except Exception:
        pass

    try:
        participant = await asyncio.wait_for(ctx.wait_for_participant(), timeout=25.0)
        if participant.identity:
            phone = participant.identity
    except Exception as e:
        logger.info(f"Participant wait notice in {ctx.room.name}: {e}")

    farmer_profile = db.get_farmer(phone)
    session_language = "english"
    farmer_name = (farmer_profile.get('name') or "").strip() if farmer_profile else ""
    farmer_place = (farmer_profile.get('place') or "").strip() if farmer_profile else ""
    farmer_state = (farmer_profile.get('state') or "").strip() if farmer_profile else ""
    loc_str = f"{farmer_place}, {farmer_state}".strip(", ")

    if farmer_profile and farmer_name and farmer_name.lower() != "farmer":
        history = "\n- ".join(farmer_profile.get('history', [])) if farmer_profile.get('history') else "No prior history."
        lang = farmer_profile.get('preferred_language', 'English')
        loc_display = loc_str or "Location not set"
        
        # Formulate rich multi-tier persistent memory
        crops_list = farmer_profile.get('active_crops', [])
        formatted_crops = "\n".join([f"  - {c.get('crop_name')}: {c.get('acreage') or '?'} acres (Current stage: {c.get('current_stage') or 'growing'})" for c in crops_list]) if crops_list else "  - None explicitly recorded yet."
        
        advisories = farmer_profile.get('recent_advisories', [])
        formatted_advisories = "\n".join([f"  - On {a.get('crop')} ({a.get('topic')}): {a.get('recommendation')}" for a in advisories]) if advisories else "  - No prior treatments recorded."
        
        followups = farmer_profile.get('pending_followups', [])
        formatted_followups = "\n".join([f"  - [{f.get('id')}] {f.get('question_or_topic')}" for f in followups]) if followups else "  - No pending follow-up commitments."
        
        acreage_val = farmer_profile.get('acreage')
        soil_val = farmer_profile.get('soil_type')
        irrig_val = farmer_profile.get('irrigation_type')
        
        assistant.instructions = (
            SYSTEM_PROMPT
            + f"\n\n## RETURNING FARMER PERSISTENT MEMORY BANK:"
            + f"\n- Name: {farmer_name} ji"
            + f"\n- Registered Location: {loc_display}"
            + f"\n- Farm Acreage: {acreage_val if acreage_val else 'Not specified'} acres"
            + f"\n- Soil & Irrigation: Soil: {soil_val or 'Standard'} | Water source: {irrig_val or 'Rainfed/Well'}"
            + f"\n- Active Crops Cultivated:\n{formatted_crops}"
            + f"\n- Recent Advisories Provided Previously:\n{formatted_advisories}"
            + f"\n- Open Follow-ups Promised to Farmer:\n{formatted_followups}"
            + f"\n- Recent Call Summaries:\n- {history}"
            + f"\n- Saved Language Preference: {lang} (CRITICAL: Always mirror the user's latest spoken language faithfully)."
            + f"\n\nCONVERSATION CONTINUITY DIRECTIVE: You already know this farmer! Do NOT ask them for basic details they already shared. Greet them by name ONLY in your initial welcome message. In all subsequent turns, DO NOT repeat 'Hello [Name] ji' or greetings; answer their questions directly and naturally like a human."
        )
        assistant._base_instructions = assistant.instructions

        # Proactive personalized greeting based on persistent memory
        if followups:
            top_q = followups[0].get('question_or_topic', '')
            greeting_text = f"Hello {farmer_name} ji! Welcome back to AgriSathi. Last time we discussed {top_q}. How is your farm doing today?"
        elif crops_list:
            top_crop = crops_list[0].get('crop_name', 'crops')
            greeting_text = f"Hello {farmer_name} ji! Welcome back to AgriSathi. How are your {top_crop} plants doing today?"
        else:
            greeting_text = f"Hello {farmer_name} ji! Welcome back to AgriSathi. How can I assist with your crops or weather today?"
    else:
        loc_note = f"\n- Registered Location Detected: {loc_str}" if loc_str else ""
        assistant.instructions = (
            SYSTEM_PROMPT
            + f"\n\n## Status: NEW FARMER (New Session).\n- CRITICAL REQUIREMENT: You DO NOT know the caller's name yet.{loc_note}\n- You MUST first ask the caller for their name: 'Hello! I am AgriSathi. May I know your name please?'\n- When the caller speaks their name, IMMEDIATELY call `save_caller_name(name=...)` to save it to their profile, and greet them warmly as [Name] ji."
        )
        assistant._base_instructions = assistant.instructions
        greeting_text = "Hello! I am AgriSathi. May I know your name please?"

    session.userdata["phone"] = phone
    session.userdata["language"] = "english"
    session.userdata["place"] = farmer_place
    session.userdata["state"] = farmer_state

    # Brief 600ms grace period to allow browser WebRTC track subscription & audio element attachment
    await asyncio.sleep(0.6)

    # Speak greeting immediately with barge-in enabled
    session.say(greeting_text, allow_interruptions=True)

    # 5. Call Duration Watchdog (Hangs up entire telephony call)
    async def _enforce_time_limit():
        try:
            await asyncio.sleep(Config.MAX_CALL_DURATION)
            logger.warning(f"Timeout ({Config.MAX_CALL_DURATION}s) reached. Hanging up.")
            await hangup_call(ctx.room.name)
        except asyncio.CancelledError:
            pass

    timer_task = asyncio.create_task(_enforce_time_limit())

    # 6. Cleanup & Summarization
    async def cleanup():
        timer_task.cancel()
        current_phone = session.userdata.get("phone", phone)
        try:
            await asyncio.wait_for(save_session_summary(current_phone, conversation_log), timeout=4.0)
        except Exception as e:
            logger.warning(f"Summary notice during cleanup: {e}")
        logger.info(f"Session cleaned up for {current_phone}")

    ctx.add_shutdown_callback(cleanup)
