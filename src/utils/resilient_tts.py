# src/utils/resilient_tts.py
"""
Dedicated Cartesia Sonic Voice Engine for AgriSathi
---------------------------------------------------
Provides exclusive Cartesia Sonic TTS synthesis with active health probing,
sub-second streaming latency, and expressive Indian multilingual voice delivery.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional
import aiohttp

from livekit.agents import (
    APIConnectOptions,
    DEFAULT_API_CONNECT_OPTIONS,
    tts,
)
from livekit.plugins.cartesia import TTS as CartesiaTTS
from src.config import Config

logger = logging.getLogger("agrisathi.resilient_tts")


class ResilientTTS(tts.TTS):
    """
    Dedicated Cartesia Sonic TTS coordinating streaming voice delivery
    with proactive health and connection monitoring.
    """

    def __init__(
        self,
        *,
        cartesia_api_key: Optional[str] = None,
        cartesia_voice: Optional[str] = None,
        cartesia_model: str = "sonic-latest",
        deepgram_api_key: Optional[str] = None,  # Kept for backward-compatible call signatures, unused
        sample_rate: int = 24000,
    ) -> None:
        self.c_model = cartesia_model
        self.c_voice = cartesia_voice or Config.CARTESIA_VOICE_ID
        self._keys = Config.get_cartesia_keys()
        if cartesia_api_key and cartesia_api_key not in self._keys:
            self._keys.insert(0, cartesia_api_key)
        self._key_idx = 0

        self.c_key = self._keys[0] if self._keys else (cartesia_api_key or Config.CARTESIA_API_KEY)
        self.cartesia_tts = CartesiaTTS(
            model=cartesia_model,
            voice=self.c_voice,
            api_key=self.c_key,
            sample_rate=sample_rate,
        ) if self.c_key else None
        self.primary_tts = self.cartesia_tts
        self.fallback_tts = self.cartesia_tts  # Cartesia Sonic exclusively

        self.total_calls = 0
        self.last_error: Optional[str] = None
        self.is_healthy = True

        caps = self.cartesia_tts.capabilities if self.cartesia_tts else tts.TTSCapabilities(streaming=True, aligned_transcript=True)
        super().__init__(
            capabilities=caps,
            sample_rate=sample_rate,
            num_channels=1,
        )

        if self.c_key:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._probe_primary_health())
            except RuntimeError:
                pass

    def rotate_key(self, reason: str = "") -> Optional[str]:
        """Rotates to next Cartesia API key in pool and recreates CartesiaTTS instance."""
        if not self._keys or len(self._keys) <= 1:
            return None
        self._key_idx = (self._key_idx + 1) % len(self._keys)
        self.c_key = self._keys[self._key_idx]
        logger.warning(
            f"[ResilientTTS Key Rotation] Switched to Cartesia fallback key ({self._key_idx + 1}/{len(self._keys)}): "
            f"{self.c_key[:12]}... (Reason: {reason})"
        )
        self.cartesia_tts = CartesiaTTS(
            model=self.c_model,
            voice=self.c_voice,
            api_key=self.c_key,
            sample_rate=self.sample_rate,
        )
        self.primary_tts = self.cartesia_tts
        self.fallback_tts = self.cartesia_tts
        return self.c_key

    async def _probe_primary_health(self):
        """Probes Cartesia WebSocket for connectivity and credit status across pool."""
        if not self._keys:
            self.is_healthy = False
            return

        import json
        for _ in range(len(self._keys)):
            url = f"wss://api.cartesia.ai/tts/websocket?api_key={self.c_key}&cartesia_version=2024-06-10"
            try:
                async with aiohttp.ClientSession() as sess:
                    async with sess.ws_connect(url, timeout=aiohttp.ClientWSTimeout(ws_close=3.0)) as ws:
                        probe_pkt = {
                            "model_id": self.c_model,
                            "transcript": "hello",
                            "voice": {"mode": "id", "id": self.c_voice},
                            "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": self.sample_rate},
                            "language": "en",
                            "context_id": "probe_check",
                            "continue": False,
                        }
                        await ws.send_str(json.dumps(probe_pkt))
                        msg = await ws.receive(timeout=3.0)
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            data = json.loads(msg.data)
                            if data.get("type") == "error":
                                raise RuntimeError(data.get("error", "Cartesia credit check failed"))
                        self.is_healthy = True
                        logger.info(f"[ResilientTTS] Cartesia Sonic verified with active credits on key {self.c_key[:12]}...")
                        return
            except Exception as e:
                self.is_healthy = False
                self.last_error = str(e)
                logger.warning(f"[ResilientTTS Health Notice] Key {self.c_key[:12]}... failed check: {e}")
                self.rotate_key(reason=str(e))

    @property
    def model(self) -> str:
        return self.cartesia_tts.model if self.cartesia_tts else "sonic-latest"

    @property
    def provider(self) -> str:
        return "Cartesia Sonic"

    def stream(
        self, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.SynthesizeStream:
        self.total_calls += 1
        if self.cartesia_tts:
            return self.cartesia_tts.stream(conn_options=conn_options)
        raise RuntimeError("Cartesia Sonic TTS is not configured. Missing CARTESIA_API_KEY.")

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        self.total_calls += 1
        if self.cartesia_tts:
            return self.cartesia_tts.synthesize(text, conn_options=conn_options)
        raise RuntimeError("Cartesia Sonic TTS is not configured. Missing CARTESIA_API_KEY.")
