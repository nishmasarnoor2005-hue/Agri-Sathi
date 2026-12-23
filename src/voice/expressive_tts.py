# src/voice/expressive_tts.py
"""
Expressive Multi-Engine TTS for AgriSathi
------------------------------------------
Coordinates Cartesia Sonic (Production Primary), Deepgram Aura (Failover),
and Suno Bark (Experimental Expressive Audio).
Applies emotion-aware voice delivery styles, pacing, and bracket sanitization.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional, Any, AsyncIterator

from livekit.agents import (
    APIConnectOptions,
    DEFAULT_API_CONNECT_OPTIONS,
    tts,
)
from src.emotion.emotion_config import EmotionCategory, VoiceStyle, EmotionConfig
from src.utils.resilient_tts import ResilientTTS
from src.voice.bark_provider import BarkProvider
from src.voice.emotion_voice_controller import EmotionVoiceController
from src.voice.cartesia_enhancer import CartesiaTextNormalizer

logger = logging.getLogger("agrisathi.voice.expressive")


class _ExpressiveStreamWrapper:
    """
    Wraps an active synthesis stream to apply text sanitization,
    emotional inflection rules, and non-verbal cue handling.
    """

    def __init__(
        self,
        inner_stream: tts.SynthesizeStream,
        voice_controller: EmotionVoiceController,
        emotion: EmotionCategory,
        style: VoiceStyle,
        language: str,
    ):
        self._inner = inner_stream
        self._voice_controller = voice_controller
        self._emotion = emotion
        self._style = style
        self._language = language

    def push_text(self, text: str) -> None:
        """Sanitizes text, normalizes Indian agricultural phonetics, and pushes words into Cartesia."""
        clean_text, params = self._voice_controller.prepare_voice_delivery(
            raw_text=text,
            detected_emotion=self._emotion,
            target_style=self._style,
            language=self._language,
        )
        norm_text = CartesiaTextNormalizer.normalize_for_speech(clean_text, language=self._language)
        if norm_text:
            self._inner.push_text(norm_text)

    def flush(self) -> None:
        self._inner.flush()

    def end_input(self) -> None:
        self._inner.end_input()

    async def aclose(self) -> None:
        if hasattr(self._inner, "aclose"):
            await self._inner.aclose()

    async def __aenter__(self):
        if hasattr(self._inner, "__aenter__"):
            await self._inner.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if hasattr(self._inner, "__aexit__"):
            return await self._inner.__aexit__(exc_type, exc_val, exc_tb)

    def __aiter__(self) -> AsyncIterator[tts.SynthesizedAudio]:
        return self._inner.__aiter__()

    async def __anext__(self) -> tts.SynthesizedAudio:
        return await self._inner.__anext__()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class ExpressiveTTS(tts.TTS):
    """
    Emotion-aware TTS engine uniting ResilientTTS, EmotionVoiceController, and BarkProvider.
    """

    def __init__(
        self,
        *,
        cartesia_api_key: Optional[str] = None,
        cartesia_voice: Optional[str] = None,
        deepgram_api_key: Optional[str] = None,
        sample_rate: int = 24000,
    ) -> None:
        self.resilient_tts = ResilientTTS(
            cartesia_api_key=cartesia_api_key,
            cartesia_voice=cartesia_voice,
            deepgram_api_key=deepgram_api_key,
            sample_rate=sample_rate,
        )
        self.voice_controller = EmotionVoiceController()
        self.bark_provider = BarkProvider()

        # Active emotional context for current turn
        self.current_emotion = EmotionCategory.NEUTRAL
        self.current_style = VoiceStyle.CLEAR_PROFESSIONAL
        self.current_language = "english"

        super().__init__(
            capabilities=self.resilient_tts.capabilities,
            sample_rate=sample_rate,
            num_channels=1,
        )

    def set_emotion_state(
        self,
        emotion: EmotionCategory,
        style: VoiceStyle,
        language: str = "english",
    ) -> None:
        """Sets the active emotional state for subsequent speech turns."""
        self.current_emotion = emotion
        self.current_style = style
        self.current_language = language
        logger.debug(
            f"[ExpressiveTTS] Set state: {emotion.value} | Style: {style.value} | Lang: {language}"
        )

    @property
    def model(self) -> str:
        return self.resilient_tts.model

    @property
    def provider(self) -> str:
        return self.resilient_tts.provider

    async def probe_health(self) -> None:
        """Runs pre-flight connection and credit health checks."""
        await self.resilient_tts._probe_primary_health()

    def stream(
        self, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> Any:
        inner_stream = self.resilient_tts.stream(conn_options=conn_options)
        return _ExpressiveStreamWrapper(
            inner_stream=inner_stream,
            voice_controller=self.voice_controller,
            emotion=self.current_emotion,
            style=self.current_style,
            language=self.current_language,
        )

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        clean_text, _ = self.voice_controller.prepare_voice_delivery(
            raw_text=text,
            detected_emotion=self.current_emotion,
            target_style=self.current_style,
            language=self.current_language,
        )
        norm_text = CartesiaTextNormalizer.normalize_for_speech(clean_text, language=self.current_language)
        return self.resilient_tts.synthesize(norm_text, conn_options=conn_options)
