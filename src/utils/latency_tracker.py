# src/utils/latency_tracker.py
"""
High-Precision Voice Turn Latency Tracker
------------------------------------------
Measures monotonic timestamps across the entire conversational turn:
- STT finalization
- LLM dispatch -> Time to First Token (TTFT)
- Time to First Sentence (TTFS)
- TTS dispatch -> Time to First Audio Frame (TTFA)
- Total turn-around time to first audible speech
Safe for production: Never logs private farmer details or API keys.
"""

import time
import logging
from typing import Optional, Dict, Any

logger = logging.getLogger("agrisathi.latency")


class TurnLatencyTracker:
    """
    Monitors latency checkpoints for a single conversational turn.
    Uses monotonic high-resolution perf_counter clock.
    """

    def __init__(self, call_sid: str = "", turn_id: int = 1):
        self.call_sid = call_sid
        self.turn_id = turn_id
        self.t_turn_start = time.perf_counter()
        self.t_llm_request: Optional[float] = None
        self.t_first_token: Optional[float] = None
        self.t_first_sentence: Optional[float] = None
        self.t_tts_request: Optional[float] = None
        self.t_first_audio: Optional[float] = None
        self.t_first_playback: Optional[float] = None
        self.t_turn_complete: Optional[float] = None

        self.provider_used: str = "unknown"
        self.model_used: str = "unknown"
        self.tokens_emitted: int = 0
        self.sentences_emitted: int = 0
        self.audio_bytes: int = 0

    def mark_llm_request(self, provider: str = "", model: str = "") -> None:
        self.t_llm_request = time.perf_counter()
        if provider:
            self.provider_used = provider
        if model:
            self.model_used = model

    def mark_first_token(self) -> None:
        if self.t_first_token is None:
            self.t_first_token = time.perf_counter()

    def record_token(self) -> None:
        self.tokens_emitted += 1
        if self.t_first_token is None:
            self.t_first_token = time.perf_counter()

    def mark_first_sentence(self) -> None:
        if self.t_first_sentence is None:
            self.t_first_sentence = time.perf_counter()
        self.sentences_emitted += 1

    def mark_tts_request(self) -> None:
        if self.t_tts_request is None:
            self.t_tts_request = time.perf_counter()

    def mark_first_audio(self) -> None:
        if self.t_first_audio is None:
            self.t_first_audio = time.perf_counter()

    def mark_first_playback(self) -> None:
        if self.t_first_playback is None:
            self.t_first_playback = time.perf_counter()

    def mark_turn_complete(self, total_audio_bytes: int = 0) -> None:
        self.t_turn_complete = time.perf_counter()
        if total_audio_bytes:
            self.audio_bytes = total_audio_bytes

    # Calculated Latency Metrics (Seconds)
    @property
    def ttft(self) -> Optional[float]:
        """Time to First Token from LLM request start."""
        if self.t_llm_request and self.t_first_token:
            return round(self.t_first_token - self.t_llm_request, 3)
        return None

    @property
    def ttfs(self) -> Optional[float]:
        """Time to First Complete Sentence from LLM request start."""
        if self.t_llm_request and self.t_first_sentence:
            return round(self.t_first_sentence - self.t_llm_request, 3)
        return None

    @property
    def ttfa(self) -> Optional[float]:
        """Time to First Audio Frame from TTS request start."""
        if self.t_tts_request and self.t_first_audio:
            return round(self.t_first_audio - self.t_tts_request, 3)
        return None

    @property
    def time_to_first_audible_response(self) -> Optional[float]:
        """Total latency from farmer finishing speaking to first audible sound."""
        first_aud = self.t_first_playback or self.t_first_audio
        if first_aud and self.t_turn_start:
            return round(first_aud - self.t_turn_start, 3)
        return None

    @property
    def total_turn_duration(self) -> Optional[float]:
        """Total duration of complete generation and synthesis."""
        if self.t_turn_complete and self.t_turn_start:
            return round(self.t_turn_complete - self.t_turn_start, 3)
        return None

    def get_metrics_summary(self) -> Dict[str, Any]:
        """Snapshot of latency telemetry for logging and dashboards."""
        return {
            "call_sid": self.call_sid,
            "provider": self.provider_used,
            "model": self.model_used,
            "ttft_sec": self.ttft,
            "ttft_s": self.ttft,
            "ttfs_sec": self.ttfs,
            "ttfs_s": self.ttfs,
            "ttfa_sec": self.ttfa,
            "ttfa_s": self.ttfa,
            "first_audible_response_sec": self.time_to_first_audible_response,
            "first_audio_latency_s": self.time_to_first_audible_response,
            "total_turn_sec": self.total_turn_duration,
            "total_turn_duration_s": self.total_turn_duration,
            "tokens_emitted": self.tokens_emitted,
            "sentences_emitted": self.sentences_emitted,
            "audio_bytes": self.audio_bytes,
        }

    def summary(self) -> Dict[str, Any]:
        """Convenience alias for get_metrics_summary."""
        return self.get_metrics_summary()

    def log_summary(self) -> None:
        """Emits structured performance log entry."""
        m = self.get_metrics_summary()
        first_aud = m["first_audible_response_sec"]
        status = "⚡ SUB-SECOND" if first_aud and first_aud < 1.0 else "⏱️ NORMAL"
        logger.info(
            f"[{status} TURN LATENCY] First Audio: {first_aud}s | "
            f"TTFT: {m['ttft_sec']}s | TTFS: {m['ttfs_sec']}s | TTFA: {m['ttfa_sec']}s | "
            f"Provider: {m['provider']}/{m['model']} | Total: {m['total_turn_sec']}s"
        )
