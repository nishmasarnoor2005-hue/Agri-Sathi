# src/edesy/session.py
"""
Edesy Call Session Management
------------------------------
Maintains per-call conversational context, audio queues, barge-in flags,
and lifecycle synchronization with Agri-Sathi persistent memory.
"""

import time
import json
import asyncio
import logging
from typing import Dict, Any, List, Optional
from src.database import db
from src.handlers.summary import save_session_summary
from src.edesy.audio_adapter import AudioAdapter
from src.utils.phone import normalize_phone_number

logger = logging.getLogger("agrisathi.edesy.session")


class EdesyCallSession:
    """Represents an independent phone call session initiated from Edesy."""

    def __init__(
        self,
        call_sid: str,
        from_number: str,
        to_number: str,
        sample_rate: int = 16000,
        direction: str = "inbound",
        internal_call_sid: Optional[str] = None,
        custom_parameters: Optional[Dict[str, Any]] = None,
    ):
        self.call_sid = call_sid
        self.internal_call_sid = internal_call_sid or call_sid
        self.from_number = normalize_phone_number(from_number)
        self.to_number = normalize_phone_number(to_number)
        self.direction = direction
        self.sample_rate = sample_rate if sample_rate in (8000, 16000) else 16000
        self.custom_parameters = custom_parameters or {}

        # Language normalization map
        lang_map = {
            "kn": "kannada", "hi": "hindi", "en": "english",
            "ml": "malayalam", "ta": "tamil", "te": "telugu",
            "mr": "marathi", "pa": "punjabi", "bn": "bengali",
        }

        # Load existing farmer memory
        self.farmer_profile = db.get_farmer(self.from_number) or {}

        # Priority: Explicit custom_parameters language > saved preferred_language > default english
        if self.custom_parameters.get("language"):
            pref_lang = self.custom_parameters["language"]
            self.current_language = lang_map.get(pref_lang.lower(), pref_lang.lower())
        elif self.farmer_profile.get("preferred_language"):
            self.current_language = self.farmer_profile["preferred_language"].lower()
        else:
            self.current_language = "english"

        self.created_at = time.time()

        # Session State
        self.is_active = True
        self.is_speaking = False
        self.interruption_count = 0
        self.total_frames_sent = 0
        self.total_frames_received = 0

        # Conversation log for persistence
        self.conversation_log: List[str] = []

        # Bounded audio queue (max 100 frames ~ 2 seconds buffer to prevent memory bloat)
        self.outgoing_audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=150)
        self.incoming_audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=150)

        # Active synthesis cancellation event
        self._current_speech_cancel = asyncio.Event()

        logger.info(
            f"[Session Created] Call SID: {self.call_sid} | Caller: {self.from_number} | "
            f"Rate: {self.sample_rate}Hz | Lang: {self.current_language}"
        )

    @classmethod
    def from_metadata(cls, metadata: Dict[str, Any]) -> "EdesyCallSession":
        """Factory creating session from Edesy's initial JSON metadata frame."""
        start_obj = metadata.get("start") or {}
        call_sid = metadata.get("callSid") or start_obj.get("callSid") or f"call_{int(time.time()*1000)}"
        from_number = metadata.get("from") or start_obj.get("from") or "+919876543210"
        to_number = metadata.get("to") or start_obj.get("to") or "+917969663966"
        sample_rate = int(metadata.get("sampleRate") or start_obj.get("mediaFormat", {}).get("sampleRate") or 16000)
        direction = metadata.get("direction") or ("outbound" if to_number and "+917969663966" in from_number else "inbound")

        customer_data = metadata.get("customerData") or start_obj.get("customerData") or {}
        internal_sid = customer_data.get("call_sid") or start_obj.get("streamSid")
        
        custom_params = {}
        raw_params = customer_data.get("custom_parameters") or start_obj.get("customParameters")
        if isinstance(raw_params, str):
            try:
                custom_params = json.loads(raw_params)
            except Exception:
                custom_params = {"raw": raw_params}
        elif isinstance(raw_params, dict):
            custom_params = raw_params

        # For outbound reminder calls, farmer number is to_number
        effective_caller = to_number if direction == "outbound" else from_number

        return cls(
            call_sid=call_sid,
            from_number=effective_caller,
            to_number=to_number,
            sample_rate=sample_rate,
            direction=direction,
            internal_call_sid=internal_sid,
            custom_parameters=custom_params,
        )

    def interrupt(self) -> bool:
        """
        Signals barge-in when caller interrupts Agri-Sathi while speaking.
        Clears the outgoing audio queue immediately and notifies cancellation.
        Returns True if active speech was interrupted.
        """
        was_speaking = self.is_speaking
        self.is_speaking = False
        self._current_speech_cancel.set()

        # Drain pending audio frames from queue
        drained_count = 0
        while not self.outgoing_audio_queue.empty():
            try:
                self.outgoing_audio_queue.get_nowait()
                self.outgoing_audio_queue.task_done()
                drained_count += 1
            except (asyncio.QueueEmpty, ValueError):
                break

        if was_speaking or drained_count > 0:
            self.interruption_count += 1
            logger.info(
                f"[Barge-In] Farmer interrupted AgriSathi on call {self.call_sid}. "
                f"Drained {drained_count} queued frames. Sending killAudio."
            )
            return True
        return False

    def reset_speech_cancellation(self) -> None:
        """Resets cancellation event for next turn."""
        self._current_speech_cancel.clear()

    @property
    def is_speech_cancelled(self) -> bool:
        return self._current_speech_cancel.is_set()

    def record_message(self, role: str, text: str) -> None:
        """Appends turn to the conversation transcript."""
        if text and text.strip():
            entry = f"{role}: {text.strip()}"
            self.conversation_log.append(entry)
            logger.debug(f"[Call {self.call_sid}] Logged {entry[:60]}...")

    def handle_dtmf(self, digit: str) -> None:
        """Processes incoming DTMF keypad tone."""
        logger.info(f"[DTMF Received] Digit: '{digit}' on call {self.call_sid}")
        self.record_message("caller_dtmf", f"[Keypad pressed: {digit}]")

    async def finalize_session(self) -> None:
        """Saves conversation summary and cleans up session resources."""
        if not self.is_active:
            return
        self.is_active = False
        duration_s = round(time.time() - self.created_at, 1)
        logger.info(
            f"[Session Finalizing] Call SID: {self.call_sid} | Duration: {duration_s}s | "
            f"Turns: {len(self.conversation_log)} | Interruptions: {self.interruption_count} | "
            f"Frames In: {self.total_frames_received} | Frames Out: {self.total_frames_sent}"
        )

        try:
            if self.conversation_log:
                await asyncio.wait_for(save_session_summary(self.from_number, self.conversation_log), timeout=2.5)
        except Exception as e:
            logger.debug(f"Summary notice during finalize: {e}")
            logger.warning(f"Error saving session summary for {self.from_number}: {e}")
