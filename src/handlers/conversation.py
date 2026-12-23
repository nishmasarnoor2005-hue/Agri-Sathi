# src/handlers/conversation.py
"""
Conversation Tracker & Dynamic Language Mirroring
--------------------------------------------------
Captures and formats conversation items for logging and processing,
and dynamically detects the user's spoken language on every turn.
"""
import asyncio
import logging
import re
from typing import Optional, Any

from src.emotion.emotion_config import EmotionCategory, VoiceStyle, EmotionConfig
from src.emotion.text_emotion import TextEmotionAnalyzer
from src.emotion.emotion_context import ContextualEmotionIntelligence
from src.emotion.emotion_detector import emotion_detector

logger = logging.getLogger("agrisathi.handlers.conversation")
_text_analyzer = TextEmotionAnalyzer()

def detect_spoken_language(text: str) -> str:
    """Detects the spoken language from text/transcript with robust thresholding."""
    if not text or not text.strip():
        return "english"

    lower = text.lower()

    # 1. Explicit verbal language requests (Highest Priority)
    if re.search(r"\b(malayalam|malayalamil|malayalamilum)\b", lower) or "മലയാള" in text:
        return "malayalam"
    if re.search(r"\b(kannada|kannadadalli|kannadalli)\b", lower) or "ಕನ್ನಡ" in text:
        return "kannada"
    if re.search(r"\b(hindi|hindi\s*mein|shuddh\s*hindi)\b", lower) or "हिंदी" in text:
        return "hindi"
    if re.search(r"\b(tamil|tamizhil)\b", lower) or "தமிழ்" in text:
        return "tamil"
    if re.search(r"\b(telugu|telugulo)\b", lower) or "తెలుగు" in text:
        return "telugu"
    if re.search(r"\b(marathi|marathit)\b", lower) or "मराठी" in text:
        return "marathi"
    if re.search(r"\b(speak\s*in\s*english|in\s*english|talk\s*in\s*english)\b", lower):
        return "english"

    # 2. Count Unicode script characters to prevent 1-character false positives
    script_counts = {
        "malayalam": sum(1 for c in text if "\u0D00" <= c <= "\u0D7F"),
        "kannada": sum(1 for c in text if "\u0C80" <= c <= "\u0CFF"),
        "hindi": sum(1 for c in text if "\u0900" <= c <= "\u097F"),
        "tamil": sum(1 for c in text if "\u0B80" <= c <= "\u0BFF"),
        "telugu": sum(1 for c in text if "\u0C00" <= c <= "\u0C7F"),
        "punjabi": sum(1 for c in text if "\u0A00" <= c <= "\u0A7F"),
        "bengali": sum(1 for c in text if "\u0980" <= c <= "\u09FF"),
    }
    top_lang, count = max(script_counts.items(), key=lambda x: x[1])
    if count >= 3:
        return top_lang

    # 3. Latin script text: check for Romanized regional keywords (Code-switching support)
    words = set(re.findall(r"\b[a-z]+\b", lower))
    hindi_roman = {
        "kya", "kaise", "kaisa", "batao", "bataiye", "mausam", "fasal",
        "kheti", "namaste", "chahiye", "hai", "hain", "mera", "meri",
        "hum", "aap", "kitna", "pani", "kisan", "beej", "daalein", "bhav"
    }
    kannada_roman = {
        "hegide", "hegidhe", "beku", "madbeku", "neeru", "bele", "yavaga",
        "eshtu", "bhav", "rate", "tumba", "namaskara", "gottha"
    }
    marathi_roman = {
        "kasa", "kase", "ahe", "sang", "paus", "pik", "kiti", "ahet", "kay"
    }
    malayalam_roman = {
        "engane", "undu", "enta", "namaskaram", "mazha", "vila", "vilakku",
        "parayu", "parayuka", "cheyyanam"
    }

    if len(words & malayalam_roman) >= 1:
        return "malayalam"
    if len(words & kannada_roman) >= 1:
        return "kannada"
    if len(words & hindi_roman) >= 2:
        return "hindi"
    if len(words & marathi_roman) >= 2:
        return "marathi"

    # Default for Latin script: English
    return "english"


def attach_conversation_tracker(
    session,
    conversation_log: list[str],
    assistant: Optional[Any] = None,
    tts_engine: Optional[Any] = None,
):
    """
    Attaches an event listener to the session to track messages,
    dynamically detect emotion & voice delivery styles, and align the session's active language.
    """
    @session.on("conversation_item_added")
    def on_item_added(event):
        try:
            item = event.item
            # Only log actual messages (filter out tool calls/outputs for the transcript)
            if item.type != "message":
                return

            role = item.role
            content = item.text_content or ""
            
            if content.strip():
                conversation_log.append(f"{role}: {content.strip()}")
                logger.debug(f"Logged [{role}]: {content[:50]}...")

                # When the user speaks, IMMEDIATELY synchronize the session's language & emotion
                if role == "user":
                    detected_lang = detect_spoken_language(content)
                    prev_lang = session.userdata.get("language")
                    session.userdata["language"] = detected_lang
                    logger.info(
                        f"Dynamic Language Sync: [{prev_lang}] -> [{detected_lang}] for turn: '{content[:40]}'"
                    )

                    # 1. Fast synchronous text emotion check (< 0.1ms)
                    prelim_cat, prelim_conf, _ = _text_analyzer.analyze(content, detected_lang)
                    prelim_style = ContextualEmotionIntelligence.map_context_to_style(prelim_cat, content)

                    session.userdata["emotion"] = prelim_cat.value
                    session.userdata["voice_style"] = prelim_style.value
                    session.userdata["emotion_confidence"] = prelim_conf

                    # Synchronize active TTS engine
                    active_tts = tts_engine or getattr(session, "tts", None)
                    if active_tts and hasattr(active_tts, "set_emotion_state"):
                        active_tts.set_emotion_state(
                            emotion=prelim_cat,
                            style=prelim_style,
                            language=detected_lang,
                        )

                    # Update Assistant instructions with contextual emotion block
                    if assistant is not None:
                        emotion_block = ContextualEmotionIntelligence.get_structured_prompt_block(
                            category=prelim_cat,
                            voice_style=prelim_style,
                            farming_context=content,
                        )
                        base_inst = getattr(assistant, "_base_instructions", None)
                        if base_inst is None:
                            assistant._base_instructions = assistant.instructions
                            base_inst = assistant.instructions
                        assistant.instructions = f"{base_inst}\n\n{emotion_block}"

                    # 2. Async full multi-modal detection task (fusion, history smoothing, timeouts)
                    async def _async_emotion_update():
                        try:
                            res = await emotion_detector.detect_emotion(
                                text=content,
                                conversation_history=list(conversation_log[-6:]),
                                language=detected_lang,
                            )
                            session.userdata["emotion"] = res.category.value
                            session.userdata["voice_style"] = res.voice_style.value
                            session.userdata["emotion_confidence"] = res.confidence

                            if active_tts and hasattr(active_tts, "set_emotion_state"):
                                active_tts.set_emotion_state(
                                    emotion=res.category,
                                    style=res.voice_style,
                                    language=detected_lang,
                                )

                            if assistant is not None:
                                updated_block = ContextualEmotionIntelligence.get_structured_prompt_block(
                                    category=res.category,
                                    voice_style=res.voice_style,
                                    farming_context=content,
                                )
                                base = getattr(assistant, "_base_instructions", assistant.instructions)
                                assistant.instructions = f"{base}\n\n{updated_block}"
                        except Exception as ae:
                            logger.debug(f"Async emotion task notice: {ae}")

                    asyncio.create_task(_async_emotion_update())

        except Exception as e:
            logger.warning(f"Tracker error: {e}")
