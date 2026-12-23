# src/emotion/emotion_config.py
"""
Configuration and Data Structures for Emotion Intelligence System
------------------------------------------------------------------
Defines supported emotional categories, voice delivery styles,
and environment-based operational toggles for AgriSathi.
"""

import os
from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, Any, Optional
import time


class EmotionCategory(str, Enum):
    HAPPY = "happy"
    SAD = "sad"
    WORRIED = "worried"
    FRUSTRATED = "frustrated"
    ANGRY = "angry"
    CONFUSED = "confused"
    EXCITED = "excited"
    NEUTRAL = "neutral"
    DISTRESSED = "distressed"


class VoiceStyle(str, Enum):
    WARM_CHEERFUL = "warm_cheerful"
    GENTLE_EMPATHETIC = "gentle_empathetic"
    CALM_REASSURING = "calm_reassuring"
    CONCERNED_HELPFUL = "concerned_helpful"
    PATIENT_CALM = "patient_calm"
    CLEAR_PROFESSIONAL = "clear_professional"
    PLAYFUL_LAUGH = "playful_laugh"


@dataclass
class EmotionResult:
    """Represents a computed emotion assessment."""
    category: EmotionCategory = EmotionCategory.NEUTRAL
    confidence: float = 1.0
    source: str = "default"  # 'text', 'speech', 'fused', 'fallback'
    voice_style: VoiceStyle = VoiceStyle.CLEAR_PROFESSIONAL
    features: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.category.value if isinstance(self.category, EmotionCategory) else str(self.category),
            "confidence": round(self.confidence, 3),
            "source": self.source,
            "voice_style": self.voice_style.value if isinstance(self.voice_style, VoiceStyle) else str(self.voice_style),
            "features": self.features,
            "timestamp": self.timestamp,
        }


class EmotionConfig:
    """Environment-based feature toggles and operational thresholds."""
    
    @staticmethod
    def is_emotion_intelligence_enabled() -> bool:
        return os.getenv("ENABLE_EMOTION_INTELLIGENCE", "true").strip().lower() in ("true", "1", "yes")

    @staticmethod
    def is_speech_emotion_enabled() -> bool:
        return os.getenv("ENABLE_SPEECH_EMOTION_DETECTION", "true").strip().lower() in ("true", "1", "yes")

    @staticmethod
    def is_text_emotion_enabled() -> bool:
        return os.getenv("ENABLE_TEXT_EMOTION_DETECTION", "true").strip().lower() in ("true", "1", "yes")

    @staticmethod
    def is_bark_enabled() -> bool:
        return os.getenv("ENABLE_BARK_TTS", "false").strip().lower() in ("true", "1", "yes")

    @staticmethod
    def get_primary_tts_provider() -> str:
        return os.getenv("PRIMARY_TTS_PROVIDER", "cartesia").strip().lower()

    @staticmethod
    def get_bark_model_path() -> str:
        return os.getenv("BARK_MODEL_PATH", "suno/bark-small").strip()

    @staticmethod
    def get_confidence_threshold() -> float:
        try:
            return float(os.getenv("EMOTION_CONFIDENCE_THRESHOLD", "0.55"))
        except ValueError:
            return 0.55

    @staticmethod
    def get_emotion_timeout() -> float:
        try:
            return float(os.getenv("EMOTION_ANALYSIS_TIMEOUT", "0.35"))
        except ValueError:
            return 0.35

    @staticmethod
    def get_expressive_audio_timeout() -> float:
        try:
            return float(os.getenv("EXPRESSIVE_AUDIO_TIMEOUT", "2.50"))
        except ValueError:
            return 2.50
