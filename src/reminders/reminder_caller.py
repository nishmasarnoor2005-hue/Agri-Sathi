# src/reminders/reminder_caller.py
"""
AgriSathi Smart Reminder & Automated Callback System - Outbound Telephony Dispatcher
------------------------------------------------------------------------------------
Executes automated outbound phone calls to farmers via Edesy Voice API (+917969663966)
to deliver scheduled voice reminders in their preferred language.
"""

import json
import logging
import asyncio
import urllib.request
import urllib.error
from typing import Dict, Any, Optional
from datetime import datetime

from src.config import Config
from src.edesy.config import EdesyConfig
from src.reminders.reminder_models import Reminder, CallStatus
from src.reminders.reminder_service import reminder_service

logger = logging.getLogger("agrisathi.reminders.caller")


class EdesyOutboundCaller:
    """Dispatches outbound phone calls via Edesy REST API to deliver AI voice reminders."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        mock_mode: bool = False,
    ):
        self.api_key = api_key or EdesyConfig.API_KEY
        self.base_url = (base_url or EdesyConfig.API_BASE_URL).rstrip("/")
        self.caller_id = getattr(Config, "EDESY_CALLER_ID", None) or EdesyConfig.PHONE_NUMBER
        self.application_id = EdesyConfig.PHONE_NUMBER_ID
        self.mock_mode = mock_mode  # Set to True in automated tests

    def generate_reminder_speech(self, reminder: Reminder, farmer_name: Optional[str] = None) -> str:
        """Generates friendly, culturally respectful reminder voice copy in the farmer's language."""
        name_greeting = f"{farmer_name} ji" if farmer_name and farmer_name.lower() not in ("farmer", "unknown", "none") else "किसान भाई"
        task = reminder.task_description.strip()
        lang = (reminder.language or "hindi").lower()

        if lang in ("hi", "hindi"):
            return (
                f"नमस्ते {name_greeting}! यह एग्री-साथी से आपका निर्धारित रिमाइंडर है: "
                f"आपको '{task}' का कार्य करना था। आपका दिन शुभ हो!"
            )
        elif lang in ("kn", "kannada"):
            return (
                f"ನಮಸ್ಕಾರ {name_greeting}! ಇದು ಅಗ್ರಿಸಾತಿಯಿಂದ ನಿಮ್ಮ ನಿಗದಿತ ಜ್ಞಾಪನೆ: "
                f"ನೀವು '{task}' ಕೆಲಸವನ್ನು ಮಾಡಬೇಕಾಗಿತ್ತು. ನಿಮ್ಮ ದಿನ ಶುಭವಾಗಿರಲಿ!"
            )
        else:
            name_en = f"{farmer_name} ji" if farmer_name else "Farmer"
            return (
                f"Namaste {name_en}! This is AgriSathi with your scheduled reminder: "
                f"You asked to be reminded to '{task}'. Have a great day!"
            )

    async def dispatch_reminder_call(
        self, reminder: Reminder, farmer_name: Optional[str] = None, retry_count: int = 0
    ) -> Dict[str, Any]:
        """
        Places the automated outbound telephone call to the farmer's registered number.
        """
        to_phone = reminder.phone_number
        voice_text = self.generate_reminder_speech(reminder, farmer_name)

        logger.info(
            f"[Outbound Dispatch] Reminder #{reminder.id} -> Calling {to_phone} from {self.caller_id} (Attempt #{retry_count + 1})"
        )

        # Mock Mode for Automated Unit & Integration Tests (PRD Section 14)
        if self.mock_mode:
            simulated_call_id = f"CA_MOCK_{reminder.id}_{int(datetime.utcnow().timestamp())}"
            logger.info(f"[Mock Telephony] Simulated call dispatched successfully: {simulated_call_id}")
            reminder_service.record_call_attempt(
                reminder_id=reminder.id,
                edesy_call_id=simulated_call_id,
                call_status=CallStatus.COMPLETED.value,
                duration=12.5,
                failure_reason=None,
                retry_count=retry_count,
            )
            return {
                "success": True,
                "edesy_call_id": simulated_call_id,
                "call_status": CallStatus.COMPLETED.value,
                "duration": 12.5,
            }

        # Build public stream URL or application webhook
        public_domain = getattr(EdesyConfig, "PUBLIC_DOMAIN", None) or getattr(Config, "EDESY_PUBLIC_DOMAIN", "")
        stream_url = EdesyConfig.get_stream_url(public_domain)

        # Build payload adhering strictly to Edesy POST /v1/calls documentation
        # Exactly one of: application_id, stream_url, text, etc.
        payload: Dict[str, Any] = {
            "to": to_phone,
            "from": self.caller_id,
            "text": voice_text,  # High-reliability primary speech delivery
        }

        # If a live public tunnel is running, attach status callback & stream context
        if public_domain and "trycloudflare" in public_domain:
            payload["status_callback"] = f"https://{public_domain}/api/edesy/call-status"

        endpoint = f"{self.base_url}/v1/calls"
        headers = {
            "x-api-key": self.api_key,
            "Content-Type": "application/json",
            "User-Agent": "AgriSathi-ReminderCaller/1.0",
        }

        try:
            req_data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(endpoint, data=req_data, headers=headers, method="POST")

            # Execute HTTP request in background executor so async loop is unblocked
            loop = asyncio.get_running_loop()
            resp_data, status_code = await loop.run_in_executor(None, self._send_http_request, req)

            if status_code in (200, 201):
                edesy_call_id = resp_data.get("data", {}).get("call_sid") or resp_data.get("call_sid") or resp_data.get("sid", "")
                call_status = resp_data.get("data", {}).get("status") or resp_data.get("status") or CallStatus.INITIATED.value

                logger.info(
                    f"✅ [Outbound Call Placed] Reminder #{reminder.id} | Call ID: {edesy_call_id} | Status: {call_status}"
                )
                reminder_service.record_call_attempt(
                    reminder_id=reminder.id,
                    edesy_call_id=edesy_call_id,
                    call_status=call_status,
                    duration=0.0,
                    failure_reason=None,
                    retry_count=retry_count,
                )
                return {
                    "success": True,
                    "edesy_call_id": edesy_call_id,
                    "call_status": call_status,
                }
            else:
                err_msg = resp_data.get("error", {}).get("message") or f"HTTP {status_code}"
                logger.error(f"❌ [Edesy API Rejected Call] Reminder #{reminder.id}: {err_msg}")
                reminder_service.record_call_attempt(
                    reminder_id=reminder.id,
                    edesy_call_id=None,
                    call_status=CallStatus.FAILED.value,
                    duration=0.0,
                    failure_reason=err_msg,
                    retry_count=retry_count,
                )
                return {
                    "success": False,
                    "edesy_call_id": None,
                    "call_status": CallStatus.FAILED.value,
                    "error": err_msg,
                }

        except urllib.error.HTTPError as http_err:
            err_body = http_err.read().decode("utf-8", errors="replace")
            logger.error(f"❌ [Edesy HTTP Error {http_err.code}] Reminder #{reminder.id}: {err_body}")
            reminder_service.record_call_attempt(
                reminder_id=reminder.id,
                edesy_call_id=None,
                call_status=CallStatus.FAILED.value,
                duration=0.0,
                failure_reason=f"HTTP {http_err.code}: {err_body[:200]}",
                retry_count=retry_count,
            )
            return {
                "success": False,
                "edesy_call_id": None,
                "call_status": CallStatus.FAILED.value,
                "error": err_body,
            }

        except Exception as exc:
            logger.error(f"❌ [Outbound Network Exception] Reminder #{reminder.id}: {exc}")
            reminder_service.record_call_attempt(
                reminder_id=reminder.id,
                edesy_call_id=None,
                call_status=CallStatus.FAILED.value,
                duration=0.0,
                failure_reason=str(exc),
                retry_count=retry_count,
            )
            return {
                "success": False,
                "edesy_call_id": None,
                "call_status": CallStatus.FAILED.value,
                "error": str(exc),
            }

    @staticmethod
    def _send_http_request(req: urllib.request.Request) -> (Dict[str, Any], int):
        with urllib.request.urlopen(req, timeout=12) as response:
            status = response.status
            body = response.read().decode("utf-8")
            data = json.loads(body) if body else {}
            return data, status


# Singleton caller instance
reminder_caller = EdesyOutboundCaller()
