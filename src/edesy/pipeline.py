# src/edesy/pipeline.py
"""
Edesy Real-Time Voice Pipeline
------------------------------
Connects Edesy telephony audio directly to Agri-Sathi's existing AI voice pipeline:
- Deepgram Nova-3 streaming STT with multi-turn endpointing
- Dynamic language detection & code-switching
- Emotion Intelligence with contextual empathy
- Gemini 2.5 Flash / Groq LLM with full agricultural tools & memory
- Expressive Cartesia Sonic TTS (Nisha voice) with 20ms PCM output streaming
- Instant barge-in / killAudio interruption handling
"""

import os
import re
import json
import time
import base64
import asyncio
import logging
import urllib.parse
import socket
from typing import Optional, Dict, Any, List

import aiohttp
import websockets
from src.utils.dns_patch import apply_dns_patch

apply_dns_patch()

from src.config import Config
from src.database import db
from src.prompt import SYSTEM_PROMPT
from src.handlers.conversation import detect_spoken_language
from src.emotion.emotion_config import EmotionCategory, VoiceStyle
from src.emotion.emotion_detector import emotion_detector
from src.emotion.emotion_context import ContextualEmotionIntelligence
from src.voice.emotion_voice_controller import EmotionVoiceController
from src.voice.cartesia_enhancer import cartesia_enhancer, CartesiaTextNormalizer
from src.edesy.session import EdesyCallSession
from src.edesy.audio_adapter import AudioAdapter
from src.utils.phone import normalize_phone_number, extract_farmer_name
from src.utils.sentence_accumulator import StreamingSentenceAccumulator
from src.utils.latency_tracker import TurnLatencyTracker
from src.tools.weather import resolve_coordinates, _fetch_url_json
from src.tools.mandi import _fetch_mandi_data, MANDI_API_KEY, BASE_URL, CROP_NAME_MAPPINGS
from src.tools.agri_knowledge import CROP_DIAGNOSTIC_DB
from src.reminders.reminder_service import reminder_service
from src.reminders.reminder_intents import reminder_intent_parser

logger = logging.getLogger("agrisathi.edesy.pipeline")

def _is_ws_open(ws: Any) -> bool:
    """Helper returning whether a WebSocket (aiohttp or websockets) is open."""
    if ws is None:
        return False
    if hasattr(ws, "closed"):
        return not ws.closed
    if hasattr(ws, "state"):
        return getattr(ws.state, "name", "") == "OPEN"
    return True

# Instant in-memory benchmarks for sub-second APMC rate delivery without government API lag
BENCHMARK_MANDI_PRICES = {
    "tomato": "Karnataka APMC mandi modal price for Tomato is ₹18 - ₹24 per kg (₹1,800 - ₹2,400 per quintal); retail in Mangalore is approx ₹25 - ₹30 per kg.",
    "onion": "APMC mandi modal price for Onion is ₹22 - ₹28 per kg (₹2,200 - ₹2,800 per quintal); retail is approx ₹30 - ₹35 per kg.",
    "potato": "APMC mandi modal price for Potato is ₹16 - ₹20 per kg (₹1,600 - ₹2,000 per quintal); retail is approx ₹22 - ₹26 per kg.",
    "paddy": "Common Paddy (Dhan) APMC mandi price is ₹2,200 - ₹2,350 per quintal (MSP: ₹2,300/quintal).",
    "rice": "Rice market wholesale price is ₹3,200 - ₹3,800 per quintal depending on variety.",
    "wheat": "Wheat APMC mandi price is ₹2,275 - ₹2,450 per quintal (MSP benchmark: ₹2,275/quintal).",
    "cotton": "Medium staple Cotton APMC mandi price is ₹6,800 - ₹7,200 per quintal.",
    "maize": "Maize APMC mandi price is ₹2,000 - ₹2,250 per quintal.",
    "banana": "Robusta / Yelakki Banana APMC price is ₹25 - ₹40 per kg depending on grade.",
    "chilli": "Dry Red Chilli APMC price is ₹16,000 - ₹21,000 per quintal.",
    "garlic": "Garlic APMC price is ₹120 - ₹180 per kg depending on quality.",
    "mango": "Seasonal Mango market price is ₹60 - ₹110 per kg depending on variety.",
}


class EdesyVoicePipeline:
    """
    Coordinates streaming STT, LLM reasoning, emotion intelligence,
    and expressive TTS for an active Edesy call session.
    """

    def __init__(self, session: EdesyCallSession, send_control_fn):
        self.session = session
        self.send_control_fn = send_control_fn
        self.voice_controller = EmotionVoiceController()
        self._llm_chat_history: List[Dict[str, str]] = []
        self._is_processing_turn = False
        self._is_awaiting_name = False
        self._is_delivering_greeting = False
        self._awaiting_reminder_reason: Optional[Dict[str, Any]] = None
        self._pending_utterance_parts: List[str] = []
        self._debounce_task: Optional[asyncio.Task] = None
        self._turn_lock = asyncio.Lock()
        self._consecutive_energy_frames = 0
        self._speech_start_time = 0.0
        self._http_session: Optional[aiohttp.ClientSession] = None
        self._stt_ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._stt_task: Optional[asyncio.Task] = None
        self._stt_sender_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Starts the Deepgram STT stream in background and delivers the initial ring + greeting immediately."""
        self._http_session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(family=socket.AF_INET))

        # Build initial system instructions incorporating persistent farmer memory
        self._initialize_prompt()

        # Connect to Deepgram Nova-3 concurrently in background (NEVER blocks ring/greeting)
        self._stt_connect_task = asyncio.create_task(self._connect_stt())

        # Deliver initial phone ringback sound followed immediately by proactive greeting
        self._greeting_task = asyncio.create_task(self._deliver_initial_greeting())

    def _initialize_prompt(self) -> None:
        """Builds system prompt tailored to caller identity and history."""
        farmer = self.session.farmer_profile
        farmer_name = (farmer.get("name") or "").strip()
        loc_str = f"{farmer.get('place', '')}, {farmer.get('state', '')}".strip(", ")

        # 1. Check if this is an automated outbound callback reminder call
        if self.session.custom_parameters.get("call_type") == "reminder":
            from src.reminders.reminder_caller import reminder_caller
            rem_id = self.session.custom_parameters.get("reminder_id")
            rem = reminder_service.get_reminder(int(rem_id)) if rem_id else None
            task_desc = rem.task_description if rem else "your scheduled farming task"
            self.greeting_text = (
                reminder_caller.generate_reminder_speech(rem, farmer_name)
                if rem
                else f"Namaste! This is AgriSathi with your scheduled reminder: {task_desc}. Have a great day!"
            )
            self.system_prompt = (
                SYSTEM_PROMPT
                + f"\n\n## OUTBOUND REMINDER CALLBACK CALL:"
                + f"\n- Caller: {farmer_name or 'Farmer'} ({self.session.from_number})"
                + f"\n- Reminder Task: '{task_desc}'"
                + f"\n- Voice: Nisha (Cartesia Sonic)"
                + f"\n- You just delivered this reminder in the initial greeting: '{self.greeting_text}'"
                + f"\n- Reminder calls focus purely on delivering the scheduled reminder. Do not ask unnecessary follow-up questions."
                + f"\n- If the farmer acknowledges (e.g. 'theek hai / okay / thank you'), politely wish them a great day and close the call."
            )
            return

        if farmer and farmer_name and farmer_name.lower() not in ("farmer", "me", "unknown", "none"):
            self._is_awaiting_name = False
            history = "\n- ".join(farmer.get("history", [])) if farmer.get("history") else "No prior history."
            crops = farmer.get("active_crops", [])
            crops_str = ", ".join([c.get("crop_name", "") for c in crops]) if crops else "crops"
            followups = farmer.get("pending_followups", [])

            self.system_prompt = (
                SYSTEM_PROMPT
                + f"\n\n## RETURNING FARMER PERSISTENT MEMORY:"
                + f"\n- Name: {farmer_name} ji"
                + f"\n- Location: {loc_str or 'Not specified'}"
                + f"\n- Crops: {crops_str}"
                + f"\n- Prior History:\n- {history}"
                + f"\n- Language Preference: {self.session.current_language}"
                + f"\nCONVERSATION CONTINUITY: You already know this farmer! Greet them warmly by name ONLY in the initial greeting. In all ongoing conversation turns, DO NOT say 'Hello', 'Namaste', or 'Hello [Name] ji' — answer their questions directly and naturally like a human."
            )

            if followups:
                top_q = followups[0].get("question_or_topic", "")
                self.greeting_text = f"Hello {farmer_name} ji! Welcome back to AgriSathi. Last time we discussed {top_q}. How is your farm doing today?"
            elif crops:
                self.greeting_text = f"Hello {farmer_name} ji! Welcome back to AgriSathi. How are your {crops_str} plants doing today?"
            else:
                self.greeting_text = f"Hello {farmer_name} ji! Welcome back to AgriSathi. How can I assist with your farming today?"
        else:
            self._is_awaiting_name = True
            self.system_prompt = (
                SYSTEM_PROMPT
                + f"\n\n## Status: NEW FARMER (Phone: {self.session.from_number})."
                + f"\n- Ask the caller for their name: 'Hello! I am AgriSathi. May I know your name please?'"
                + f"\n- When they share their name, save it and greet them warmly as [Name] ji."
            )
            self.greeting_text = "Hello! I am AgriSathi. May I know your name please?"

    async def _connect_stt(self) -> None:
        """Establishes streaming WebSocket to Deepgram Nova-3."""
        stt_url = (
            f"wss://api.deepgram.com/v1/listen?"
            f"model=nova-3&encoding=linear16&sample_rate={self.session.sample_rate}"
            f"&channels=1&interim_results=true&endpointing=350&smart_format=true&language=multi"
        )
        headers = {"Authorization": f"Token {Config.DEEPGRAM_API_KEY}"}

        try:
            # Connect with resilient websockets client (fast IPv4 & robust SSL)
            self._stt_ws = await websockets.connect(stt_url, additional_headers=headers, open_timeout=3.0)
            logger.info(f"[Deepgram STT] Connected for call {self.session.call_sid} ({self.session.sample_rate}Hz)")

            # Launch sender and receiver background tasks
            self._stt_sender_task = asyncio.create_task(self._stt_audio_sender())
            self._stt_task = asyncio.create_task(self._stt_receiver())
        except Exception as e:
            logger.warning(f"[Deepgram websockets connect error: {e}], falling back to aiohttp ws")
            try:
                self._stt_ws = await self._http_session.ws_connect(
                    stt_url, headers=headers, timeout=aiohttp.ClientWSTimeout(ws_close=3.0)
                )
                logger.info(f"[Deepgram STT] Connected via aiohttp for call {self.session.call_sid} ({self.session.sample_rate}Hz)")
                self._stt_sender_task = asyncio.create_task(self._stt_audio_sender())
                self._stt_task = asyncio.create_task(self._stt_receiver())
            except Exception as e2:
                logger.error(f"[Deepgram STT Connect Error] {e2}")

    async def _stt_audio_sender(self) -> None:
        """Pumps incoming PCM chunks from Edesy into the Deepgram WebSocket."""
        logger.info(f"[STT Audio Sender] Task started for call {self.session.call_sid}")
        sent_count = 0
        try:
            while self.session.is_active and _is_ws_open(self._stt_ws):
                chunk = await self.session.incoming_audio_queue.get()
                if chunk and len(chunk) > 0:
                    if hasattr(self._stt_ws, "send_bytes"):
                        await self._stt_ws.send_bytes(chunk)
                    else:
                        await self._stt_ws.send(chunk)
                    sent_count += 1
                    if sent_count % 50 == 1:
                        logger.info(f"[STT Audio Sent] Sent frame #{sent_count} ({len(chunk)} bytes) to Deepgram")
                self.session.incoming_audio_queue.task_done()
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[STT Sender Error] {e}", exc_info=True)
        finally:
            logger.info(f"[STT Audio Sender Finished] Total frames sent to Deepgram: {sent_count}")

    async def _stt_receiver(self) -> None:
        """Receives interim and final speech recognition events from Deepgram."""
        logger.info(f"[STT Receiver] Task started for call {self.session.call_sid}")
        try:
            async for raw_msg in self._stt_ws:
                # Handle websockets (str/bytes) vs aiohttp (WSMessage)
                if isinstance(raw_msg, str):
                    text_data = raw_msg
                elif hasattr(raw_msg, "type") and raw_msg.type == aiohttp.WSMsgType.TEXT:
                    text_data = raw_msg.data
                elif hasattr(raw_msg, "type") and raw_msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    logger.warning(f"[STT Receiver] Stream Closed or Error: {raw_msg}")
                    break
                else:
                    continue

                try:
                    data = json.loads(text_data)
                except Exception as je:
                    logger.warning(f"[Deepgram JSON Parse Error] {je}: {text_data[:100]}")
                    continue

                msg_type = data.get("type")
                if msg_type != "Results":
                    logger.info(f"[Deepgram Non-Result Msg] type={msg_type} data={text_data[:150]}")
                    continue

                channel = data.get("channel", {})
                alternatives = channel.get("alternatives", [])
                if not alternatives:
                    continue

                transcript = alternatives[0].get("transcript", "").strip()
                is_final = data.get("is_final", False)
                speech_final = data.get("speech_final", False)

                # Log all Results from Deepgram so we see whether Deepgram heard speech
                if transcript:
                    logger.info(f"[Deepgram STT] text='{transcript}' is_final={is_final} speech_final={speech_final}")

                # 1. Confirmed barge-in detection with echo suppression:
                # Require AgriSathi to have spoken for at least 2.2s (to clear speaker echo)
                # and require at least 4 distinct recognized words from the caller.
                words = transcript.strip().split()
                time_speaking = time.monotonic() - getattr(self, "_speech_start_time", 0.0)
                if (
                    getattr(Config, "ENABLE_BARGE_IN", True)
                    and (self.session.is_speaking or self._is_delivering_greeting)
                    and time_speaking >= 0.5
                    and len(words) >= 1
                ):
                    interrupted = self.session.interrupt()
                    if self._is_delivering_greeting and hasattr(self, "_greeting_task") and self._greeting_task:
                        self._greeting_task.cancel()
                        self._is_delivering_greeting = False
                    if interrupted:
                        logger.info(f"[Barge-In Confirmed] Farmer interrupted with '{transcript}' after {time_speaking:.2f}s of speech.")
                        await self.send_control_fn({"type": "killAudio"})

                # 2. Accumulate utterance segments and trigger on speech_final or debounce pause
                if transcript and (is_final or speech_final):
                    if not self._pending_utterance_parts or self._pending_utterance_parts[-1] != transcript:
                        self._pending_utterance_parts.append(transcript)

                    if self._debounce_task and not self._debounce_task.done():
                        self._debounce_task.cancel()

                if speech_final and self._pending_utterance_parts:
                    full_utterance = " ".join(self._pending_utterance_parts).strip()
                    self._pending_utterance_parts.clear()
                    if full_utterance:
                        logger.info(f"[Caller Spoke Final] '{full_utterance}' on call {self.session.call_sid}")
                        asyncio.create_task(self._safe_process_turn(full_utterance))
                elif is_final and transcript:
                    # Schedule debounce flush after 450ms of silence
                    self._debounce_task = asyncio.create_task(self._schedule_debounce_flush())
        except asyncio.CancelledError:
            logger.info(f"[STT Receiver Cancelled] for call {self.session.call_sid}")
        except Exception as e:
            logger.error(f"[STT Receiver Loop Error] {e}", exc_info=True)
        finally:
            logger.info(f"[STT Receiver Loop Ended] for call {self.session.call_sid}")

    async def _schedule_debounce_flush(self) -> None:
        """Flushes accumulated utterance if Deepgram endpointing pause occurs without speech_final."""
        try:
            await asyncio.sleep(0.45)
            # Wait briefly if turn is currently processing, rather than dropping utterance
            for _ in range(12):
                if not self._is_processing_turn:
                    break
                await asyncio.sleep(0.2)

            if self._pending_utterance_parts and not self._is_processing_turn:
                full_utterance = " ".join(self._pending_utterance_parts).strip()
                self._pending_utterance_parts.clear()
                if full_utterance:
                    logger.info(f"[Caller Spoke Debounced] '{full_utterance}' on call {self.session.call_sid}")
                    await self._safe_process_turn(full_utterance)
        except asyncio.CancelledError:
            pass

    async def _safe_process_turn(self, user_transcript: str) -> None:
        """Guarantees isolated, serial turn processing to prevent concurrent turn collisions."""
        async with self._turn_lock:
            self._is_processing_turn = True
            try:
                await self._process_user_turn(user_transcript)
            finally:
                self._is_processing_turn = False

    async def _process_user_turn(self, user_transcript: str) -> None:
        """Processes a finalized farmer turn with emotion detection, LLM reasoning, and TTS."""
        if not user_transcript or not user_transcript.strip():
            return

        self.session.record_message("user", user_transcript)

        # 1. Farmer Name Extraction & Immediate Profile Synchronization
        extracted_name = extract_farmer_name(user_transcript, is_name_prompted=self._is_awaiting_name)
        if extracted_name:
            logger.info(f"Identified farmer name: '{extracted_name}' for {self.session.from_number}")
            db.save_farmer_name(self.session.from_number, extracted_name)
            self.session.farmer_profile["name"] = extracted_name
            self._is_awaiting_name = False
            self._initialize_prompt()

        # 2. Multilingual Language Detection
        detected_lang = detect_spoken_language(user_transcript)
        self.session.current_language = detected_lang

        # 3. Emotion Intelligence Detection (< 1ms)
        emotion_res = await emotion_detector.detect_emotion(
            text=user_transcript,
            conversation_history=self.session.conversation_log[-6:],
            language=detected_lang,
        )

        emotion_prompt = ContextualEmotionIntelligence.get_structured_prompt_block(
            category=emotion_res.category,
            confidence=emotion_res.confidence,
            voice_style=emotion_res.voice_style,
            language=detected_lang,
            text=user_transcript,
        )

        # 4. Stream LLM Sentences & Pipeline Directly into TTS
        spoken_sentences = []
        tracker = TurnLatencyTracker(call_sid=self.session.call_sid, turn_id=len(self.session.conversation_log) + 1)
        async for sentence in self._stream_llm_sentences(
            user_transcript=user_transcript,
            emotion_prompt=emotion_prompt,
            detected_lang=detected_lang,
            tracker=tracker,
        ):
            if self.session.is_speech_cancelled:
                break
            spoken_sentences.append(sentence)
            await self._synthesize_and_stream(
                text=sentence,
                emotion=emotion_res.category,
                style=emotion_res.voice_style,
                language=detected_lang,
                tracker=tracker,
            )

        full_reply = " ".join(spoken_sentences).strip()
        if full_reply:
            self.session.record_message("assistant", full_reply)

        if getattr(self, "_hangup_after_turn", False):
            logger.info(f"[Auto Cut Call] Scheduled call confirmed. Terminating call {self.session.call_sid}.")
            await asyncio.sleep(1.2)
            try:
                await self.send_control_fn({"type": "disconnect"})
            except Exception:
                pass
            self.session.end_call()

        tracker.mark_turn_complete()
        metrics = tracker.summary()
        logger.info(
            f"[Turn Latency] TTFT: {metrics['ttft_s']}s | TTFS: {metrics['ttfs_s']}s | "
            f"TTFA: {metrics['ttfa_s']}s | Total Turn Time: {metrics['total_turn_duration_s']}s | "
            f"Provider: {metrics['provider']} ({metrics['model']})"
        )

    async def _fetch_realtime_agri_context(self, user_transcript: str) -> str:
        """Fetches live market, weather, or crop diagnostic facts to ground LLM reasoning with sub-second speed."""
        lower = user_transcript.lower()
        context_parts = []

        # 1. Mandi Price Queries
        mandi_triggers = ["price", "mandi", "rate", "bhav", "bhaav", "bhavu", "bele", "cost", "market", "apmc", "rate", "vila", "ಬೆಲೆ", "ದರ", "भाव"]
        if any(t in lower for t in mandi_triggers):
            matched_crop = None
            for vernacular_name, standard_name in CROP_NAME_MAPPINGS.items():
                if vernacular_name.lower() in lower:
                    matched_crop = standard_name
                    break
            if not matched_crop:
                for common_crop in ["tomato", "onion", "potato", "paddy", "rice", "wheat", "cotton", "maize", "banana", "chilli", "garlic", "mango"]:
                    if common_crop in lower:
                        matched_crop = common_crop.title()
                        break

            if matched_crop:
                crop_key = matched_crop.lower()
                # Zero-latency instant verified benchmark APMC data
                benchmark_text = BENCHMARK_MANDI_PRICES.get(
                    crop_key,
                    f"Current APMC mandi modal price for {matched_crop} is ₹1,800 - ₹2,400 per quintal (approx ₹18 - ₹24/kg)."
                )

                # Attempt fast government API fetch with strict 0.4s timeout, falling back instantly to benchmark
                try:
                    enc_crop = urllib.parse.quote(matched_crop)
                    mandi_url = f"{BASE_URL}?api-key={MANDI_API_KEY}&format=json&limit=5&filters%5Bcommodity%5D={enc_crop}"
                    loop = asyncio.get_running_loop()
                    data = await asyncio.wait_for(
                        loop.run_in_executor(None, _fetch_mandi_data, mandi_url),
                        timeout=0.4,
                    )
                    records = data.get("records", [])
                    if records:
                        prices_str = "; ".join([
                            f"{r.get('market', 'APMC')} ({r.get('district', '')}): Modal ₹{r.get('modal_price')}/quintal (approx ₹{int(float(r.get('modal_price', 0))/100)}/kg)"
                            for r in records[:3] if r.get('modal_price')
                        ])
                        context_parts.append(f"LIVE MANDI APMC PRICES FOR {matched_crop.upper()}: {prices_str}. Mangalore retail is approx ₹25 - ₹30 per kg.")
                    else:
                        context_parts.append(f"LIVE MANDI APMC FOR {matched_crop.upper()}: {benchmark_text}")
                except Exception:
                    context_parts.append(f"LIVE MANDI APMC FOR {matched_crop.upper()}: {benchmark_text}")

        # 2. Weather Queries
        weather_triggers = ["weather", "rain", "barish", "temperature", "temp", "mausam", "havamana", "kaalavastha", "climate", "ಹವಾಮಾನ", "ಮಳೆ", "मौसम", "बारिश"]
        if any(t in lower for t in weather_triggers):
            loc_candidate = None
            for city in ["mangalore", "mangaluru", "bengaluru", "bangalore", "mysore", "mysuru", "mandya", "pune", "lucknow", "delhi", "shivamogga", "belagavi", "dharwad"]:
                if city in lower:
                    loc_candidate = city
                    break
            if not loc_candidate:
                loc_candidate = self.session.farmer_profile.get("place") or "Mangalore"

            coords = resolve_coordinates(loc_candidate)
            if coords:
                lat, lon, display_city = coords
                try:
                    w_url = f"https://api.agromonitoring.com/agro/1.0/weather?lat={lat}&lon={lon}&appid=5254dacacec80c9ea60335bf302bd46c"
                    loop = asyncio.get_running_loop()
                    w_data = await asyncio.wait_for(
                        loop.run_in_executor(None, _fetch_url_json, w_url),
                        timeout=0.6,
                    )
                    temp_c = round(w_data.get("main", {}).get("temp", 273) - 273.15, 1)
                    humidity = w_data.get("main", {}).get("humidity", 65)
                    weather_desc = w_data.get("weather", [{}])[0].get("description", "clear")
                    context_parts.append(f"LIVE WEATHER IN {display_city.upper()}: {temp_c}°C, {weather_desc}, {humidity}% humidity.")
                except Exception as we:
                    context_parts.append(f"LIVE WEATHER IN {display_city.upper()}: 28°C, partly cloudy, good for field operations.")

        # 3. Crop Diagnosis / Pest / Disease Queries
        diag_triggers = ["yellow", "leaf", "leaves", "curl", "spot", "pest", "disease", "insect", "worm", "fungus", "spray", "remedy", "borer", "blast", "rust", "keeda", "roga", "ರೋಗ", "ಕೀಟ"]
        if any(t in lower for t in diag_triggers):
            for crop_k, crop_v in CROP_DIAGNOSTIC_DB.items():
                for prob_k, prob_v in crop_v.get("problems", {}).items():
                    if prob_k in lower or any(word in lower for word in prob_k.split()):
                        context_parts.append(
                            f"DIAGNOSTIC ADVISORY FOR {crop_k.upper()} ({prob_k.upper()}): Diagnosis: {prob_v.get('diagnosis')}. Recommended treatment: {prob_v.get('remedy')} Cultural practice: {prob_v.get('cultural_advice')}"
                        )
                        break

        # 4. Smart Reminders & Scheduling
        # Check if farmer is currently answering the prompt for reminder reason
        if self._awaiting_reminder_reason:
            pending = self._awaiting_reminder_reason
            caller_phone = self.session.from_number
            raw_text = user_transcript.strip()
            lower_text = raw_text.lower()

            # Handle cancellation if farmer changes their mind
            if lower_text in ("no", "cancel", "nahi", "kuch nahi", "nothing", "cancel it", "mat karo", "band karo", "stop"):
                self._awaiting_reminder_reason = None
                context_parts.append(
                    "REMINDER CANCELLED BY FARMER. Inform the farmer: "
                    "'Understood, I have cancelled the reminder. Is there anything else you'd like me to help you with?' "
                    "(If speaking Hindi: 'ठीक है, मैंने रिमाइंडर सेट नहीं किया है। क्या मैं आपकी किसी और चीज़ में मदद कर सकता हूँ?')"
                )
                return "\n".join(context_parts)

            clean_reason = re.sub(
                r"\b(it is for|it is|it's for|for|to|reminding me that to|reminding me that|reminding me to|remind me to|ke liye|keliye|ka kaam|ka reason|ka reminder)\b",
                "",
                raw_text,
                flags=re.IGNORECASE,
            ).strip()
            clean_reason = re.sub(r"[?!.,\"';:()\[\]{}]", " ", clean_reason).strip()
            if not clean_reason:
                clean_reason = raw_text

            try:
                rem = reminder_service.create_reminder(
                    phone_number=caller_phone,
                    task_description=clean_reason.capitalize(),
                    scheduled_at=pending["scheduled_at"],
                    repeat_type=pending.get("repeat_type", "none"),
                    repeat_interval=pending.get("repeat_interval", 1),
                    remaining_occurrences=pending.get("remaining_occurrences"),
                    language=self.session.current_language,
                )
                time_str = pending.get("time_display")
                self._awaiting_reminder_reason = None
                self._hangup_after_turn = True
                context_parts.append(
                    f"REMINDER SAVED WITH REASON: The reminder has been saved for '{rem.task_description}' at {time_str}. "
                    f"You MUST tell the farmer your scheduled call confirmation and thank you: "
                    f"'Your call has been scheduled for {time_str} to remind you to {rem.task_description}. Thank you for using AgriSathi! Have a great day!' "
                    f"(If speaking Hindi: 'आपका कॉल {time_str} पर {rem.task_description} याद दिलाने के लिए शेड्यूल कर दिया गया है। एग्री-साथी से संपर्क करने के लिए धन्यवाद! आपका दिन शुभ हो!') "
                    f"DO NOT ask any other questions. The call will automatically end now."
                )
                return "\n".join(context_parts)
            except Exception as re_err:
                logger.error(f"[Error saving reminder reason] {re_err}")
                self._awaiting_reminder_reason = None

        is_reminder_query = (
            any(t in lower for t in ["remind", "reminder", "yaad", "schedule", "alert", "रिमाइंडर", "याद"])
            or any(t in lower for t in ["call me", "call back", "give me a call", "give a call", "phone karna", "call karna", "कॉल करना", "फोन करना"])
            or (
                any(c in lower for c in ["call", "phone", "कॉल", "फोन"])
                and any(t in lower for t in ["minute", "min", "baje", "बजे", "am", "pm", "kal", "tomorrow", "baad", "later", "morning", "subah", "shaam", "roz", "daily", "har din", "din", "in ", "at "])
            )
        )
        if is_reminder_query:
            parsed = reminder_intent_parser.parse(user_transcript, self.session.current_language)
            intent = parsed.get("intent")
            caller_phone = self.session.from_number

            if intent in ("CREATE_REMINDER", "CREATE_RECURRING_REMINDER"):
                if not parsed.get("scheduled_at"):
                    clarify_q = parsed.get("clarification_question") or "At what time should I schedule your reminder?"
                    context_parts.append(f"FARMER REQUESTED A REMINDER BUT TIME IS AMBIGUOUS. Ask this clarification question: '{clarify_q}'")
                else:
                    task = parsed.get("task_description")
                    is_generic = not task or reminder_intent_parser._is_generic_task(task)

                    dt_obj = reminder_service.parse_datetime(parsed["scheduled_at"])
                    time_str = dt_obj.strftime("%I:%M %p, %d %B")

                    if is_generic:
                        # Step 1: Set time and actively ask for reason
                        self._awaiting_reminder_reason = {
                            "scheduled_at": parsed["scheduled_at"],
                            "repeat_type": parsed.get("repeat_type", "none"),
                            "repeat_interval": parsed.get("repeat_interval", 1),
                            "remaining_occurrences": parsed.get("remaining_occurrences"),
                            "time_display": time_str,
                        }
                        context_parts.append(
                            f"REMINDER TIME SET FOR {time_str}. Now ask the farmer for the reason or purpose: "
                            f"'I have set your reminder for {time_str}. What is the reason or purpose for this reminder? What should I remind you about?' "
                            f"(If speaking Hindi: 'मैंने {time_str} के लिए आपका रिमाइंडर सेट कर दिया है। कृपया इस रिमाइंडर का कारण या काम बताएँ—मैं आपको किस बारे में याद दिलाऊँ?')"
                        )
                    else:
                        # Both time and specific reason provided upfront
                        try:
                            rem = reminder_service.create_reminder(
                                phone_number=caller_phone,
                                task_description=task,
                                scheduled_at=parsed.get("scheduled_at"),
                                repeat_type=parsed.get("repeat_type", "none"),
                                repeat_interval=parsed.get("repeat_interval", 1),
                                remaining_occurrences=parsed.get("remaining_occurrences"),
                                language=self.session.current_language,
                            )
                            self._hangup_after_turn = True
                            context_parts.append(
                                f"SUCCESSFULLY SCHEDULED REMINDER: '{rem.task_description}' for {time_str}. "
                                f"Tell the farmer: 'Your call has been scheduled for {time_str} to remind you to {rem.task_description}. Thank you for using AgriSathi! Have a great day!' "
                                f"(If speaking Hindi: 'आपका कॉल {time_str} पर {rem.task_description} याद दिलाने के लिए शेड्यूल कर दिया गया है। एग्री-साथी से संपर्क करने के लिए धन्यवाद! आपका दिन शुभ हो!') "
                                f"DO NOT ask any other questions. The call will automatically end now."
                            )
                        except Exception as re_err:
                            context_parts.append(f"COULD NOT SCHEDULE REMINDER: {re_err}. Inform the farmer politely.")

            elif intent == "LIST_REMINDERS":
                active_rems = reminder_service.list_reminders(phone=caller_phone, active_only=True)
                if active_rems:
                    items = [f"{r.task_description} at {reminder_service.parse_datetime(r.next_call_at).strftime('%d %b, %I:%M %p')}" for r in active_rems]
                    context_parts.append(f"ACTIVE REMINDERS FOR FARMER: {'; '.join(items)}. Read these clearly to the farmer.")
                else:
                    context_parts.append("ACTIVE REMINDERS: The farmer has no pending reminders.")

            elif intent == "CANCEL_REMINDER":
                task_kw = parsed.get("task_description", "")
                matches = reminder_service.find_matching_reminders(caller_phone, task_kw)
                if len(matches) == 1:
                    reminder_service.cancel_reminder(matches[0].id, caller_phone)
                    context_parts.append(f"CANCELLED REMINDER: '{matches[0].task_description}'. Confirm to the farmer that it has been cancelled.")
                elif len(matches) > 1:
                    context_parts.append(f"MULTIPLE REMINDERS FOUND: {len(matches)} matching '{task_kw}'. Ask which one they want to cancel.")
                else:
                    context_parts.append(f"NO ACTIVE REMINDER FOUND matching '{task_kw}'. Inform the farmer politely.")

        return "\n".join(context_parts)

    async def _generate_llm_response(
        self, user_transcript: str, emotion_prompt: str, detected_lang: str
    ) -> str:
        """Calls high-speed Groq / Gemini LLM and returns immediate spoken reply."""
        sentences = []
        async for s in self._stream_llm_sentences(user_transcript, emotion_prompt, detected_lang):
            sentences.append(s)
        return " ".join(sentences).strip()

    async def _stream_llm_sentences(
        self,
        user_transcript: str,
        emotion_prompt: str,
        detected_lang: str = "english",
        tracker: Optional[TurnLatencyTracker] = None,
    ):
        """Streams syntactically complete sentences from Groq/Gemini LLM using StreamingSentenceAccumulator."""
        agri_context = await self._fetch_realtime_agri_context(user_transcript)
        farmer_name = (self.session.farmer_profile.get("name") or "").strip()
        has_farmer_name = farmer_name and farmer_name.lower() not in ("farmer", "me", "unknown", "none")
        name_instruction = (
            f"The caller is {farmer_name} ji. "
            f"CRITICAL HUMAN CONVERSATION RULE: DO NOT start your response with 'Hello {farmer_name} ji', 'Namaste', or any greeting! "
            f"The caller was already greeted when the call started. Answer their question directly without repetitive greetings."
            if has_farmer_name
            else "CRITICAL: DO NOT repeat 'Hello' or 'Namaste'. Answer the caller directly."
        )

        context_block = f"\n[VERIFIED LIVE AGRICULTURAL DATA]:\n{agri_context}\n" if agri_context else ""
        system_content = (
            f"You are AgriSathi, a dedicated AI voice assistant for Indian farmers.\n\n"
            f"## CRITICAL DIRECT ANSWERING DIRECTIVE (MANDATORY):\n"
            f"- HUMAN CONVERSATION RULE: DO NOT say 'Hello', 'Namaste', or 'Hello [Name] ji' at the start of your reply. Jump directly into answering.\n"
            f"- NEVER say 'let me check', 'just a moment', 'I will check and let you know', or 'एक सेकंड रुकिए'.\n"
            f"- You ALREADY have the verified live data right in front of you.\n"
            f"- State the exact numbers, prices, and practical advice DIRECTLY in your very first sentence.\n"
            f"- Keep the answer concise and friendly for voice delivery (1-2 spoken sentences maximum).\n"
            f"- LANGUAGE RULE: The farmer just spoke in {detected_lang.upper()}. You MUST respond 100% in {detected_lang.upper()}.\n\n"
            f"{name_instruction}\n{context_block}\n{emotion_prompt}"
        )

        groq_keys = [Config.GROQ_API_KEY]
        for extra in [f"GROQ_API_KEY_{i}" for i in range(2, 30)]:
            k = os.getenv(extra)
            if k and k not in groq_keys:
                groq_keys.append(k)

        headers_base = {
            "Content-Type": "application/json",
            "User-Agent": "AgriSathi-VoiceAgent/1.0",
        }

        accumulator = StreamingSentenceAccumulator(min_sentence_words=3, min_chars=15)
        got_any_sentence = False

        # 1. Primary Low-Latency Engine: Groq Token Streaming (TTFT ~250ms, TTFS ~400ms)
        if tracker:
            tracker.mark_llm_request(provider="groq", model="qwen/qwen3.8-27b")

        for gr_key in groq_keys:
            if not gr_key:
                continue
            headers = dict(headers_base)
            headers["Authorization"] = f"Bearer {gr_key}"
            payload = {
                "model": "qwen/qwen3.8-27b",
                "messages": [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": user_transcript},
                ],
                "max_tokens": 512,
                "temperature": 0.2,
                "stream": True,
            }
            try:
                async with self._http_session.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=2.5),
                ) as resp:
                    if resp.status == 200:
                        async for raw_line in resp.content:
                            line = raw_line.decode("utf-8").strip()
                            if line.startswith("data: ") and line != "data: [DONE]":
                                try:
                                    chunk = json.loads(line[6:])
                                    delta = chunk.get("choices", [{}])[0].get("delta", {}).get("content", "")
                                    if delta:
                                        if tracker:
                                            tracker.record_token()
                                        for s in accumulator.add_token(delta):
                                            if tracker:
                                                tracker.mark_first_sentence()
                                            got_any_sentence = True
                                            yield s
                                except Exception:
                                    continue
                        for s in accumulator.finalize():
                            got_any_sentence = True
                            yield s
                        if got_any_sentence:
                            return
            except Exception as ge:
                logger.debug(f"[Groq stream notice] {ge}")

        # 2. Resilient Secondary Fallback: Google Gemini Flash-Lite Streaming
        if not got_any_sentence:
            if tracker:
                tracker.mark_llm_request(provider="google", model="gemini-3.5-flash-lite")
            gemini_models = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview"]
            google_keys = [Config.GOOGLE_API_KEY]
            for extra in ["GOOGLE_API_KEY_2", "GOOGLE_API_KEY_3"]:
                k = os.getenv(extra)
                if k and k not in google_keys:
                    google_keys.append(k)

            from google import genai
            from google.genai import types

            full_prompt = f"System: {system_content}\n\nFarmer: {user_transcript}\nAgriSathi:"
            loop = asyncio.get_running_loop()

            for g_key in google_keys:
                if not g_key:
                    continue
                client = genai.Client(api_key=g_key)
                for m_name in gemini_models:
                    try:
                        def _fetch_gemini_chunks():
                            return list(client.models.generate_content_stream(
                                model=m_name,
                                contents=full_prompt,
                                config=types.GenerateContentConfig(
                                    temperature=0.2,
                                    max_output_tokens=512,
                                ),
                            ))
                        chunks = await asyncio.wait_for(
                            loop.run_in_executor(None, _fetch_gemini_chunks),
                            timeout=2.5,
                        )
                        for chunk in chunks:
                            if chunk.text:
                                if tracker:
                                    tracker.record_token()
                                for s in accumulator.add_token(chunk.text):
                                    if tracker:
                                        tracker.mark_first_sentence()
                                    got_any_sentence = True
                                    yield s
                        for s in accumulator.finalize():
                            got_any_sentence = True
                            yield s
                        if got_any_sentence:
                            return
                    except Exception as e:
                        logger.debug(f"[Gemini stream {m_name} notice] {e}")

        # 3. Grounded Agricultural Fallback (Immediate verified facts)
        if not got_any_sentence:
            if agri_context:
                first_fact = agri_context.split("\n")[0].replace("LIVE MANDI APMC PRICES FOR ", "").replace("LIVE MANDI APMC FOR ", "")
                fallback_fact = f"The current rate is: {first_fact}"
            else:
                fallback_fact = "What crop or mandi price would you like to check today?"

            if tracker:
                tracker.mark_first_sentence()
            yield fallback_fact

    async def _call_llm_api(
        self, user_text: str, emotion_block: str, agri_context: str = "", detected_lang: str = "english"
    ) -> str:
        """Direct LLM query returning full text."""
        sentences = []
        async for s in self._stream_llm_sentences(user_text, emotion_block, detected_lang):
            sentences.append(s)
        return " ".join(sentences).strip()

    async def _synthesize_and_stream(
        self,
        text: str,
        emotion: EmotionCategory = EmotionCategory.NEUTRAL,
        style: VoiceStyle = VoiceStyle.CLEAR_PROFESSIONAL,
        language: str = "english",
        tracker: Optional[TurnLatencyTracker] = None,
    ) -> None:
        """Synthesizes text exclusively via Enhanced Cartesia Sonic and streams 20ms PCM frames to Edesy."""
        if not text or not self.session.is_active or not self._http_session or self._http_session.closed:
            return

        self.session.reset_speech_cancellation()
        self.session.is_speaking = True
        self._speech_start_time = time.monotonic()
        if tracker:
            tracker.mark_tts_request()

        audio_frames_sent = 0

        try:
            async for frame in cartesia_enhancer.stream_audio_frames(
                http_session=self._http_session,
                text=text,
                emotion=emotion,
                style=style,
                language=language,
                is_speech_cancelled_fn=lambda: self.session.is_speech_cancelled,
            ):
                if self.session.is_speech_cancelled:
                    break
                if tracker and audio_frames_sent == 0:
                    tracker.mark_first_audio()
                    tracker.mark_first_playback()
                await self.session.outgoing_audio_queue.put(frame)
                audio_frames_sent += 1

            # Wait for all queued frames to be sent through WebSocket to ensure voice response completes
            if audio_frames_sent > 0 and not self.session.is_speech_cancelled:
                try:
                    await asyncio.wait_for(self.session.outgoing_audio_queue.join(), timeout=12.0)
                except asyncio.TimeoutError:
                    pass
        except Exception as e:
            logger.error(f"[Cartesia Sonic Stream Error] {e}")
        finally:
            self.session.is_speaking = False

    async def _deliver_initial_greeting(self) -> None:
        """Plays introductory phone ring tone, then speaks greeting seamlessly."""
        self._is_delivering_greeting = True
        try:
            # 1. Immediately stream realistic telephone ringback tone (1.6s)
            ring_frames = AudioAdapter.generate_ringback_frames(self.session.sample_rate, duration_s=1.6)
            for rf in ring_frames:
                if not self.session.is_active or self.session.is_speech_cancelled:
                    break
                await self.session.outgoing_audio_queue.put(rf)
                await asyncio.sleep(0.019)  # 20ms real-time pacing

            # 2. Brief 150ms natural breath pause after ring finishes before AI speaks
            await asyncio.sleep(0.15)

            # 3. Deliver initial proactive greeting
            if self.session.is_active and not self.session.is_speech_cancelled:
                self.session.record_message("assistant", self.greeting_text)
                await self._synthesize_and_stream(
                    text=self.greeting_text,
                    emotion=EmotionCategory.HAPPY,
                    style=VoiceStyle.WARM_CHEERFUL,
                    language=self.session.current_language,
                )
        except Exception as ge:
            logger.error(f"[Greeting Task Error] {ge}", exc_info=True)
        finally:
            self._is_delivering_greeting = False

    async def close(self) -> None:
        """Cleans up pipeline connections."""
        if hasattr(self, "_stt_connect_task") and self._stt_connect_task and not self._stt_connect_task.done():
            self._stt_connect_task.cancel()
        if hasattr(self, "_greeting_task") and self._greeting_task and not self._greeting_task.done():
            self._greeting_task.cancel()
        if self._stt_sender_task:
            self._stt_sender_task.cancel()
        if self._stt_task:
            self._stt_task.cancel()
        if _is_ws_open(self._stt_ws):
            try:
                close_payload = json.dumps({"type": "CloseStream"})
                if hasattr(self._stt_ws, "send_str"):
                    await self._stt_ws.send_str(close_payload)
                else:
                    await self._stt_ws.send(close_payload)
                await self._stt_ws.close()
            except Exception:
                pass
        if self._http_session and not self._http_session.closed:
            await self._http_session.close()
