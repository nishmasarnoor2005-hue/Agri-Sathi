# src/voice/emotion_voice_controller.py
"""
Emotion-Aware Voice Delivery Controller
----------------------------------------
Plans voice delivery parameters (Cartesia Sonic speed/pacing, tone styles),
applies emotional smoothing across consecutive conversational turns,
and sanitizes non-verbal bracket annotations for production TTS.
"""

import re
import logging
from typing import Dict, Any, Tuple, Optional
from collections import deque

from src.emotion.emotion_config import EmotionCategory, VoiceStyle

logger = logging.getLogger("agrisathi.voice.controller")

# Cartesia Sonic supported speed multipliers by voice style
VOICE_STYLE_CONTROLS: Dict[VoiceStyle, Dict[str, Any]] = {
    VoiceStyle.WARM_CHEERFUL: {"speed": 1.05, "description": "Lively, upbeat, positive"},
    VoiceStyle.GENTLE_EMPATHETIC: {"speed": 0.95, "description": "Soft, considerate, gentle cadence"},
    VoiceStyle.CALM_REASSURING: {"speed": 0.93, "description": "Steady, grounding, soothing"},
    VoiceStyle.CONCERNED_HELPFUL: {"speed": 0.97, "description": "Attentive, proactive, caring"},
    VoiceStyle.PATIENT_CALM: {"speed": 0.92, "description": "Very patient, calm, non-reactive"},
    VoiceStyle.CLEAR_PROFESSIONAL: {"speed": 1.00, "description": "Standard articulate conversational"},
    VoiceStyle.PLAYFUL_LAUGH: {"speed": 1.03, "description": "Warm smiling inflection"},
}


class EmotionVoiceController:
    """
    Coordinates voice delivery style and continuity across the conversation.
    """

    def __init__(self, history_len: int = 4):
        self._style_history: deque[VoiceStyle] = deque(maxlen=history_len)
        self._emotion_history: deque[EmotionCategory] = deque(maxlen=history_len)

    def prepare_voice_delivery(
        self,
        raw_text: str,
        detected_emotion: EmotionCategory,
        target_style: VoiceStyle,
        language: str = "english",
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Processes text for TTS synthesis:
        1. Smooths emotional delivery between turns (prevents erratic swings).
        2. Applies valid Cartesia Sonic speech parameters (e.g. speed).
        3. Sanitizes bracket artifacts like [laughs] or markdown symbols so speech is crystal clear.
        Returns (clean_text_for_tts, voice_parameters).
        """
        # 1. Emotional Smoothing
        smoothed_style = self._apply_emotional_smoothing(target_style, detected_emotion)
        self._style_history.append(smoothed_style)
        self._emotion_history.append(detected_emotion)

        # 2. Get delivery parameters
        style_config = VOICE_STYLE_CONTROLS.get(smoothed_style, VOICE_STYLE_CONTROLS[VoiceStyle.CLEAR_PROFESSIONAL])
        speed = style_config["speed"]

        # 3. Clean Text for TTS
        # Strip stage directions / brackets like [laughs], [sighs], [gasps], **bold**, etc.
        clean_text = self.sanitize_speech_text(raw_text)

        voice_params = {
            "style": smoothed_style.value,
            "speed": speed,
            "language": language,
            "description": style_config["description"],
        }

        return clean_text, voice_params

    def _apply_emotional_smoothing(self, target_style: VoiceStyle, detected_emotion: EmotionCategory) -> VoiceStyle:
        """
        Prevents excessive whiplash between consecutive responses.
        For example: going directly from GENTLE_EMPATHETIC to PLAYFUL_LAUGH is tempered to WARM_CHEERFUL.
        """
        if not self._style_history:
            return target_style

        prev_style = self._style_history[-1]

        # Guardrail: Do not jump straight from grief/loss into playful laughter
        if prev_style in (VoiceStyle.GENTLE_EMPATHETIC, VoiceStyle.CALM_REASSURING):
            if target_style == VoiceStyle.PLAYFUL_LAUGH:
                logger.info("[VoiceController Smoothing] Tempered PLAYFUL_LAUGH to WARM_CHEERFUL following empathetic turn.")
                return VoiceStyle.WARM_CHEERFUL

        # If previous was PATIENT_CALM (angry farmer), ease back slowly to CLEAR_PROFESSIONAL before CHEERFUL
        if prev_style == VoiceStyle.PATIENT_CALM and target_style == VoiceStyle.WARM_CHEERFUL:
            return VoiceStyle.CLEAR_PROFESSIONAL

        return target_style

    @staticmethod
    def sanitize_speech_text(text: str) -> str:
        """
        Removes non-verbal bracket annotations and markdown formatting
        so TTS does not speak out brackets, asterisks, or markdown.
        """
        if not text:
            return ""

        # Remove stage direction brackets e.g. [laughs], [sighs], [smiling]
        clean = re.sub(r"\[(laughs|sighs|gasps|clears throat|laughter|snicker|giggle|smiling|pause)\]", "", text, flags=re.IGNORECASE)
        # Remove any lingering square bracket tags
        clean = re.sub(r"\[.*?\]", "", clean)
        # Remove markdown asterisks, hashes, backticks
        clean = clean.replace("*", "").replace("#", "").replace("`", "")
        # Remove multiple consecutive spaces
        clean = re.sub(r"\s+", " ", clean).strip()

        return clean
