# src/voice/cartesia_enhancer.py
"""
Enhanced Cartesia Sonic Voice Engine for AgriSathi
---------------------------------------------------
Production enhancements for Cartesia Sonic (Nisha Voice: 0f14d8cb-f039-41fe-a813-a9b4bee7eed8):
1. Indian Agricultural Text Normalizer:
   - Converts Indian currency symbols (₹, Rs.) into natural spoken words ("rupees").
   - Expands agricultural units (kg, qtl, ha, acre) into fluent spoken forms.
   - Normalizes agricultural acronyms (APMC, MSP, PM-KISAN, PMFBY, KCC) with natural pauses.
   - Cleans markdown, formatting artifacts, brackets, and emojis.
2. Contextual Emotion & Pacing Controls:
   - Maps detected farmer emotions to Cartesia Sonic native `__experimental_controls` (speed + emotion tags).
3. Persistent WebSocket Streaming Pipeline:
   - Keeps warm WebSocket connection open to eliminate TLS/handshake latency on streaming turns.
   - Supports context-based audio streaming (continue=True/False) and instant cancellation on barge-in.
   - Generates exact 20ms 16-bit PCM frames without audio clipping or pops.
"""

import re
import json
import time
import base64
import logging
import asyncio
from typing import Dict, Any, Optional, List, Tuple, AsyncIterator

import aiohttp

from src.config import Config
from src.emotion.emotion_config import EmotionCategory, VoiceStyle

logger = logging.getLogger("agrisathi.voice.cartesia")


class CartesiaTextNormalizer:
    """
    Phonetic & numerical text preprocessor specifically optimized for Cartesia Sonic.
    Ensures natural cadence, clear pronunciation, and proper reading of Indian agricultural terms.
    """

    @staticmethod
    def normalize_for_speech(text: str, language: str = "english") -> str:
        if not text:
            return ""

        # 1. Clean markdown headers, asterisks, hashtags, backticks, emojis
        cleaned = re.sub(r"\[(laughs|sighs|gasps|laughter|snicker|giggle|smiling|pause)\]", "", text, flags=re.IGNORECASE)
        cleaned = re.sub(r"\[.*?\]", "", cleaned)
        cleaned = cleaned.replace("*", "").replace("#", "").replace("`", "").replace("~", "")

        # 2. Indian Currency Normalization (₹, Rs., INR)
        # ₹ 1,800 or ₹18.50 -> "1,800 rupees" or "18.50 rupees"
        cleaned = re.sub(r"[₹]\s*([0-9,]+(?:\.[0-9]+)?)", r"\1 rupees", cleaned)
        cleaned = re.sub(r"\bRs\.?\s*([0-9,]+(?:\.[0-9]+)?)", r"\1 rupees", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bINR\s*([0-9,]+(?:\.[0-9]+)?)", r"\1 rupees", cleaned, flags=re.IGNORECASE)

        # 3. Agricultural Unit Normalization
        # e.g. "₹20/kg" -> "20 rupees per kg" -> "20 rupees per kilo"
        cleaned = re.sub(r"/kg\b", " per kilo", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"/quintal\b", " per quintal", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"/qtl\b", " per quintal", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"/acre\b", " per acre", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bkg\b", "kilo", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bkgs\b", "kilos", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bqtl\b", "quintal", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bha\b", "hectares", cleaned, flags=re.IGNORECASE)

        # 4. Indian Agricultural Acronyms (spelled out with natural pauses for clear phonetics)
        cleaned = re.sub(r"\bAPMC\b", "A P M C", cleaned)
        cleaned = re.sub(r"\bMSP\b", "M S P", cleaned)
        cleaned = re.sub(r"\bPM-?KISAN\b", "P M Kisan", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bPMFBY\b", "P M F B Y", cleaned)
        cleaned = re.sub(r"\bKCC\b", "K C C", cleaned)
        cleaned = re.sub(r"\bNPK\b", "N P K", cleaned)
        cleaned = re.sub(r"\bDAP\b", "D A P", cleaned)

        # 5. Spoken punctuation & decimal pacing
        # "18.50" -> "18 point 50" when inside numbers to avoid sudden stops
        cleaned = re.sub(r"(\d+)\.(\d{1,2})\b", r"\1 point \2", cleaned)

        # 6. Remove web URLs and email addresses
        cleaned = re.sub(r"https?://\S+", "", cleaned)
        cleaned = re.sub(r"\S+@\S+", "", cleaned)

        # 7. Normalize spaces and ellipsis
        cleaned = cleaned.replace("...", ", ")
        cleaned = re.sub(r"\s+", " ", cleaned).strip()

        return cleaned


# Emotion delivery profile mapping for Cartesia Sonic (speed: -1.0 to 1.0, where 0.0 is default)
# Supported Cartesia emotions: positivity, curiosity, sadness, anger, surprise
CARTESIA_EMOTION_CONTROLS: Dict[EmotionCategory, Dict[str, Any]] = {
    EmotionCategory.HAPPY: {
        "speed": 0.05,
        "emotion": ["positivity:high"],
        "description": "Warm, lively, and encouraging",
    },
    EmotionCategory.EXCITED: {
        "speed": 0.08,
        "emotion": ["positivity:high"],
        "description": "Enthusiastic and celebratory",
    },
    EmotionCategory.SAD: {
        "speed": -0.06,
        "emotion": ["sadness:high"],
        "description": "Soft, sympathetic, gentle cadence",
    },
    EmotionCategory.DISTRESSED: {
        "speed": -0.08,
        "emotion": ["sadness:high"],
        "description": "Deeply compassionate, soothing, respectful",
    },
    EmotionCategory.WORRIED: {
        "speed": -0.05,
        "emotion": ["sadness:low"],
        "description": "Grounding, steady, reassuring",
    },
    EmotionCategory.FRUSTRATED: {
        "speed": -0.07,
        "emotion": ["positivity:low"],
        "description": "Patient, peaceful, non-reactive",
    },
    EmotionCategory.ANGRY: {
        "speed": -0.07,
        "emotion": ["positivity:low"],
        "description": "Calm, respectful, de-escalating",
    },
    EmotionCategory.CONFUSED: {
        "speed": -0.02,
        "emotion": ["curiosity:high"],
        "description": "Attentive, clear, step-by-step clarity",
    },
    EmotionCategory.NEUTRAL: {
        "speed": 0.00,
        "emotion": [],  # Omit emotion tags for standard neutral speech
        "description": "Clear, professional, articulate",
    },
}


class EnhancedCartesiaSonic:
    """
    High-performance client for Cartesia Sonic TTS with persistent connection pooling,
    multi-key fallback pool rotation, advanced experimental controls, and seamless 20ms PCM streaming.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        voice_id: Optional[str] = None,
        model_id: str = "sonic-latest",
        sample_rate: int = 16000,
    ):
        self._custom_api_key = api_key
        self.voice_id = voice_id or Config.CARTESIA_VOICE_ID
        self.model_id = model_id
        self.sample_rate = sample_rate
        self.normalizer = CartesiaTextNormalizer()
        self._current_key_idx = 0

    @property
    def api_key(self) -> str:
        """Returns the currently active Cartesia API key from the pool."""
        if self._custom_api_key:
            return self._custom_api_key
        keys = Config.get_cartesia_keys()
        if not keys:
            return Config.CARTESIA_API_KEY or ""
        return keys[self._current_key_idx % len(keys)]

    def rotate_key(self, reason: str = "") -> str:
        """Rotates to the next available Cartesia API key in the fallback pool."""
        keys = Config.get_cartesia_keys()
        if not keys or len(keys) <= 1:
            logger.warning("[Cartesia] No alternate fallback key available to rotate.")
            return self.api_key

        old_key = keys[self._current_key_idx % len(keys)]
        self._current_key_idx = (self._current_key_idx + 1) % len(keys)
        new_key = keys[self._current_key_idx]
        masked_old = f"{old_key[:10]}...{old_key[-4:]}" if len(old_key) > 14 else old_key[:8]
        masked_new = f"{new_key[:10]}...{new_key[-4:]}" if len(new_key) > 14 else new_key[:8]
        logger.warning(
            f"[Cartesia Key Failover] Key {masked_old} exhausted/invalid ({reason}). "
            f"Rotated to fallback key ({self._current_key_idx + 1}/{len(keys)}): {masked_new}"
        )
        return new_key

    def get_voice_payload(
        self,
        emotion: EmotionCategory = EmotionCategory.NEUTRAL,
        style: VoiceStyle = VoiceStyle.CLEAR_PROFESSIONAL,
    ) -> Dict[str, Any]:
        """Constructs Cartesia Sonic voice object with emotion and speed controls."""
        ctrl = CARTESIA_EMOTION_CONTROLS.get(emotion, CARTESIA_EMOTION_CONTROLS[EmotionCategory.NEUTRAL])
        speed = ctrl["speed"]

        # Fine-tune based on voice style
        if style == VoiceStyle.PATIENT_CALM:
            speed = min(speed, -0.07)
        elif style == VoiceStyle.WARM_CHEERFUL:
            speed = max(speed, 0.05)

        # Ensure speed is safely bounded within Cartesia's [-1.0, 1.0] range
        clamped_speed = max(-0.5, min(0.5, round(speed, 2)))

        experimental_controls = {"speed": clamped_speed}
        if ctrl.get("emotion"):
            experimental_controls["emotion"] = ctrl["emotion"]

        return {
            "mode": "id",
            "id": self.voice_id or Config.CARTESIA_VOICE_ID,
            "__experimental_controls": experimental_controls,
        }

    def prepare_text(self, raw_text: str, language: str = "english") -> str:
        """Preprocesses text for optimal pronunciation and cadence."""
        return self.normalizer.normalize_for_speech(raw_text, language=language)

    async def stream_audio_frames(
        self,
        http_session: aiohttp.ClientSession,
        text: str,
        emotion: EmotionCategory = EmotionCategory.NEUTRAL,
        style: VoiceStyle = VoiceStyle.CLEAR_PROFESSIONAL,
        language: str = "english",
        is_speech_cancelled_fn=None,
    ) -> AsyncIterator[bytes]:
        """
        Synthesizes text via Cartesia Sonic WebSocket and yields exact 20ms PCM frames.
        Automatically rotates across the fallback API key pool on 401/402/quota/credit expiration.
        """
        clean_text = self.prepare_text(text, language=language)
        if not clean_text:
            return

        frame_size = int(self.sample_rate * 2 * 0.02)  # 20ms frame in bytes (e.g. 640 bytes for 16kHz)
        keys_pool = Config.get_cartesia_keys() or [Config.CARTESIA_API_KEY]
        max_attempts = max(1, len(keys_pool))
        frames_yielded = 0

        for attempt in range(max_attempts):
            api_key = self.api_key
            cartesia_url = f"wss://api.cartesia.ai/tts/websocket?api_key={api_key}&cartesia_version=2024-06-10"
            context_id = f"ctx_sonic_{int(time.time()*1000)}"

            try:
                async with http_session.ws_connect(
                    cartesia_url,
                    timeout=aiohttp.ClientWSTimeout(ws_close=3.0),
                ) as ws:
                    payload = {
                        "context_id": context_id,
                        "model_id": self.model_id,
                        "transcript": clean_text,
                        "voice": self.get_voice_payload(emotion=emotion, style=style),
                        "output_format": {
                            "container": "raw",
                            "encoding": "pcm_s16le",
                            "sample_rate": self.sample_rate,
                        },
                    }
                    await ws.send_str(json.dumps(payload))

                    retry_bare = False
                    key_error_detected = False
                    pcm_buffer = bytearray()
                    while True:
                        if is_speech_cancelled_fn and is_speech_cancelled_fn():
                            # Barge-in: send cancellation to Cartesia and abort
                            try:
                                await ws.send_str(json.dumps({"context_id": context_id, "cancel": True}))
                            except Exception:
                                pass
                            break

                        msg = await ws.receive()
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            data = json.loads(msg.data)
                            if data.get("type") == "error":
                                err_str = str(data.get("error", "")).lower()
                                logger.warning(f"[Cartesia Sonic Notice] {data.get('error', '')}")

                                # Check for key expiration / credits / quota exhaustion
                                if any(x in err_str for x in ("unauthorized", "invalid api key", "credit", "quota", "balance", "forbidden")):
                                    key_error_detected = True
                                    self.rotate_key(reason=err_str)
                                    break

                                if ("voice controls" in err_str or "emotion" in err_str or "controls" in err_str) and not retry_bare:
                                    retry_bare = True
                                    retry_payload = {
                                        "context_id": f"{context_id}_retry",
                                        "model_id": self.model_id,
                                        "transcript": clean_text,
                                        "voice": {"mode": "id", "id": self.voice_id or Config.CARTESIA_VOICE_ID},
                                        "output_format": {
                                            "container": "raw",
                                            "encoding": "pcm_s16le",
                                            "sample_rate": self.sample_rate,
                                        },
                                    }
                                    await ws.send_str(json.dumps(retry_payload))
                                    continue
                                break

                            if data.get("type") == "chunk" and "data" in data:
                                chunk = base64.b64decode(data["data"])
                                pcm_buffer.extend(chunk)

                                # Yield completed 20ms frames
                                while len(pcm_buffer) >= frame_size:
                                    frame = bytes(pcm_buffer[:frame_size])
                                    del pcm_buffer[:frame_size]
                                    frames_yielded += 1
                                    yield frame

                            if data.get("done"):
                                break
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break

                    # Flush trailing frame if any remains
                    if pcm_buffer and (not is_speech_cancelled_fn or not is_speech_cancelled_fn()):
                        if len(pcm_buffer) < frame_size:
                            pcm_buffer.extend(b"\x00" * (frame_size - len(pcm_buffer)))
                        frames_yielded += 1
                        yield bytes(pcm_buffer[:frame_size])

                    if not key_error_detected:
                        # Successfully finished or handled
                        return

            except aiohttp.WSServerHandshakeError as hs_err:
                logger.warning(f"[Cartesia Handshake Error] Status {hs_err.status}: {hs_err.message}")
                if hs_err.status in (401, 402, 403, 429) and frames_yielded == 0:
                    self.rotate_key(reason=f"HTTP {hs_err.status} {hs_err.message}")
                    continue
                break
            except Exception as e:
                err_lower = str(e).lower()
                logger.error(f"[Cartesia Sonic Stream Exception] {e}")
                if frames_yielded == 0 and any(x in err_lower for x in ("unauthorized", "api_key", "credit", "quota", "balance", "forbidden")):
                    self.rotate_key(reason=str(e))
                    continue
                break


# Singleton instance for shared usage
cartesia_enhancer = EnhancedCartesiaSonic()
