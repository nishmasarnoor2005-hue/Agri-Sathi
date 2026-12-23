# src/emotion/emotion_detector.py
"""
Unified Emotion Detection Engine
---------------------------------
Orchestrates text emotion analysis, acoustic speech feature recognition,
multi-modal fusion, and response style selection with strict timeout protection.
Guarantees sub-300ms execution so real-time voice latency is never compromised.
"""

import time
import asyncio
import logging
from typing import Dict, Any, Optional, List
import numpy as np

from src.emotion.emotion_config import (
    EmotionCategory,
    VoiceStyle,
    EmotionResult,
    EmotionConfig,
)
from src.emotion.text_emotion import TextEmotionAnalyzer
from src.emotion.speech_emotion import AcousticFeatureEmotionRecognizer
from src.emotion.emotion_classifier import MultiModalEmotionClassifier
from src.emotion.emotion_context import ContextualEmotionIntelligence

logger = logging.getLogger("agrisathi.emotion.detector")


class EmotionDetector:
    """
    Main entry point for emotional intelligence processing in AgriSathi.
    """

    def __init__(self):
        self.text_analyzer = TextEmotionAnalyzer()
        self.speech_analyzer = AcousticFeatureEmotionRecognizer()
        self.classifier = MultiModalEmotionClassifier()

    async def detect_emotion(
        self,
        text: str,
        audio_samples: Optional[np.ndarray] = None,
        sample_rate: int = 16000,
        word_timings: Optional[List[Dict[str, Any]]] = None,
        conversation_history: Optional[List[str]] = None,
        language: str = "english",
    ) -> EmotionResult:
        """
        Runs multi-modal emotion detection with hard timeout enforcement.
        If emotion intelligence is disabled or processing exceeds timeout,
        gracefully returns NEUTRAL without blocking the voice agent.
        """
        # If disabled via config, return neutral immediately (0 latency)
        if not EmotionConfig.is_emotion_intelligence_enabled():
            return EmotionResult(
                category=EmotionCategory.NEUTRAL,
                confidence=1.0,
                source="disabled_fallback",
                voice_style=VoiceStyle.CLEAR_PROFESSIONAL,
            )

        start_time = time.perf_counter()
        timeout = EmotionConfig.get_emotion_timeout()

        try:
            return await asyncio.wait_for(
                self._run_analysis(
                    text=text,
                    audio_samples=audio_samples,
                    sample_rate=sample_rate,
                    word_timings=word_timings,
                    conversation_history=conversation_history,
                    language=language,
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            logger.warning(
                f"[EmotionDetector TIMEOUT] Analysis exceeded {timeout}s ({elapsed_ms:.1f}ms). Defaulting to NEUTRAL."
            )
            return EmotionResult(
                category=EmotionCategory.NEUTRAL,
                confidence=0.75,
                source="timeout_fallback",
                voice_style=VoiceStyle.CLEAR_PROFESSIONAL,
                features={"timeout_ms": round(elapsed_ms, 2)},
            )
        except Exception as e:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            logger.error(f"[EmotionDetector ERROR] Failure in emotion detection: {e}", exc_info=True)
            return EmotionResult(
                category=EmotionCategory.NEUTRAL,
                confidence=0.70,
                source="error_fallback",
                voice_style=VoiceStyle.CLEAR_PROFESSIONAL,
                features={"error": str(e)},
            )

    async def _run_analysis(
        self,
        text: str,
        audio_samples: Optional[np.ndarray],
        sample_rate: int,
        word_timings: Optional[List[Dict[str, Any]]],
        conversation_history: Optional[List[str]],
        language: str,
    ) -> EmotionResult:
        start_time = time.perf_counter()

        # 1. Text Analysis
        if EmotionConfig.is_text_emotion_enabled() and text.strip():
            text_cat, text_conf, text_features = self.text_analyzer.analyze(text, language=language)
        else:
            text_cat, text_conf, text_features = EmotionCategory.NEUTRAL, 0.5, {"reason": "text_disabled"}

        # 2. Speech Acoustic Analysis
        if EmotionConfig.is_speech_emotion_enabled() and audio_samples is not None:
            speech_cat, speech_conf, speech_features = self.speech_analyzer.analyze_audio(
                audio_samples=audio_samples,
                sample_rate=sample_rate,
                word_timings=word_timings,
            )
        else:
            speech_cat, speech_conf, speech_features = (
                EmotionCategory.NEUTRAL,
                0.40,
                {"reason": "speech_disabled_or_no_audio"},
            )

        # 3. Multi-modal Fusion
        final_cat, final_conf, source, fusion_meta = self.classifier.fuse(
            text_category=text_cat,
            text_confidence=text_conf,
            text_features=text_features,
            speech_category=speech_cat,
            speech_confidence=speech_conf,
            speech_features=speech_features,
            conversation_history=conversation_history,
        )

        # 4. Contextual Voice Style Resolution
        voice_style, _, style_meta = ContextualEmotionIntelligence.resolve_response_style(
            category=final_cat,
            text=text,
            confidence=final_conf,
        )

        elapsed_ms = (time.perf_counter() - start_time) * 1000.0

        all_features = {
            "text": text_features,
            "speech": speech_features,
            "fusion": fusion_meta,
            "style": style_meta,
            "elapsed_ms": round(elapsed_ms, 2),
        }

        logger.info(
            f"[EmotionDetector] Detected: {final_cat.value.upper()} (conf: {final_conf:.2f}, style: {voice_style.value}) in {elapsed_ms:.1f}ms [source: {source}]"
        )

        return EmotionResult(
            category=final_cat,
            confidence=final_conf,
            source=source,
            voice_style=voice_style,
            features=all_features,
        )


# Global singleton instance for easy import
emotion_detector = EmotionDetector()
