# src/handlers/summary.py
"""
Session Summary Handler (Structured Memory Extractor)
-----------------------------------------------------
Asynchronously extracts conversational insights, diagnoses,
treatments given, and pending follow-ups for cross-call continuity.
"""

import json
import logging
from datetime import datetime
from livekit.agents import llm
from livekit.plugins import openai as lk_openai
from src.config import Config
from src.database import db

logger = logging.getLogger("agrisathi.handlers.summary")


async def save_session_summary(phone: str, conversation_log: list[str]):
    """
    Analyzes conversation transcripts, saves a concise summary to the database,
    and extracts structured memory (crops, problems, advice, follow-ups).
    """
    if not conversation_log or len(conversation_log) < 2:
        summary = "Brief call, no significant interaction"
        db.add_summary(phone, summary)
        return

    try:
        conversation_text = "\n".join(conversation_log[-20:])
        
        prompt = f"""You are an agricultural conversation analyst for an Indian farmer helpline.
Analyze this call transcript and output a single JSON object.

Rules:
1. "summary": One crisp factual sentence (max 15 words) describing the call.
2. "crops": List of crops discussed (e.g. ["Tomato"], ["Paddy"]). Empty list if none.
3. "problems": List of agricultural problems/diseases discussed (e.g. ["Leaf curl", "Urea shortage"]).
4. "advice": The key recommendation provided to the farmer. Empty string if none.
5. "followup": Any promised next step or follow-up question for the next call. Empty string if none.

Conversation:
{conversation_text}

Output JSON format ONLY (no markdown code blocks, just raw JSON):
{{"summary": "...", "crops": [...], "problems": [...], "advice": "...", "followup": "..."}}"""

        summary_ctx = llm.ChatContext()
        summary_ctx.add_message(role="user", content=prompt)

        from src.utils.resilient_llm import resilient_engine
        llm_client = resilient_engine

        response = llm_client.chat(chat_ctx=summary_ctx)
        
        raw_output = ""
        async for chunk in response:
            if hasattr(chunk, "delta") and chunk.delta and chunk.delta.content:
                raw_output += chunk.delta.content
            elif hasattr(chunk, "choices") and chunk.choices and chunk.choices[0].delta.content:
                raw_output += chunk.choices[0].delta.content

        raw_output = raw_output.strip().strip("`").strip()
        if raw_output.startswith("json"):
            raw_output = raw_output[4:].strip()

        # Parse JSON output
        parsed = {}
        try:
            parsed = json.loads(raw_output)
        except Exception:
            # Fallback regex / split if raw text
            parsed = {"summary": raw_output[:120].strip()}

        summary_text = parsed.get("summary", f"Call on {datetime.now().strftime('%Y-%m-%d %H:%M')}").strip()
        db.add_summary(phone, summary_text)
        logger.info(f"Summary saved for {phone}: {summary_text}")

        # Auto-persist structured memories
        crops = parsed.get("crops", [])
        for c in crops:
            if c and isinstance(c, str):
                try:
                    db.add_farmer_crop(phone, c)
                except Exception as e:
                    logger.debug(f"Crop memory auto-save notice: {e}")

        advice = parsed.get("advice", "")
        problems = parsed.get("problems", [])
        if advice and phone and phone != "caller":
            crop_name = crops[0] if crops else "General"
            prob_desc = ", ".join(problems) if problems else "Advisory"
            try:
                db.add_advisory_record(phone, crop=crop_name, topic=prob_desc, problem=prob_desc, recommendation=advice)
            except Exception as e:
                logger.debug(f"Advisory record auto-save notice: {e}")

        followup = parsed.get("followup", "")
        if followup and phone and phone != "caller":
            try:
                db.add_followup(phone, question_or_topic=followup, promised_action=advice)
            except Exception as e:
                logger.debug(f"Followup auto-save notice: {e}")

    except Exception as e:
        logger.error(f"Summary generation error: {e}")
        fallback = f"Call on {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        db.add_summary(phone, fallback)
