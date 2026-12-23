# tests/test_reminders.py
"""
Comprehensive Automated Test Suite for AgriSathi Smart Reminder & Automated Callback System
-----------------------------------------------------------------------------------------
Validates all 15 scenarios mandated by the PRD:
1. Reminder in five minutes
2. Reminder tomorrow at 9 AM
3. Daily reminder for five days
4. Weekly recurring reminder
5. Reminder cancellation
6. Reminder rescheduling
7. Multiple reminders for one farmer
8. Server restart and recovery
9. Duplicate call prevention (atomic locking test)
10. Edesy API failure handling
11. Unanswered call and retry policy
12. Invalid phone number rejection
13. Farmer ownership validation
14. Multilingual reminder extraction (Hindi, English) & outbound voice generation
15. Timezone correctness (Asia/Kolkata)
"""

import unittest
import asyncio
import urllib.error
from datetime import datetime, timedelta
import zoneinfo
from unittest.mock import patch, MagicMock

from src.config import Config
from src.database import db
from src.server import app
from src.reminders.reminder_models import (
    Reminder,
    ReminderCallLog,
    ReminderStatus,
    RepeatType,
    CallStatus,
)
from src.reminders.reminder_service import ReminderService, reminder_service
from src.reminders.reminder_scheduler import ReminderScheduler
from src.reminders.reminder_caller import EdesyOutboundCaller, reminder_caller
from src.reminders.reminder_intents import (
    ReminderIntentParser,
    reminder_intent_parser,
)
from src.tools.reminder_tools import (
    schedule_farmer_reminder,
    list_farmer_reminders,
    cancel_farmer_reminder,
)


class TestAgriSathiReminders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tz = zoneinfo.ZoneInfo("Asia/Kolkata")
        cls.test_phone = "+919876543210"
        cls.test_phone_b = "+919123456789"
        cls.client = app.test_client()

    def setUp(self):
        # Clean up any test reminders
        with db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM reminder_call_logs WHERE reminder_id IN (SELECT id FROM reminders WHERE phone_number IN (?, ?))",
                (self.test_phone, self.test_phone_b),
            )
            cursor.execute(
                "DELETE FROM reminders WHERE phone_number IN (?, ?)",
                (self.test_phone, self.test_phone_b),
            )
            conn.commit()

    # -------------------------------------------------------------
    # Scenario 1: Reminder in five minutes
    # -------------------------------------------------------------
    def test_01_reminder_in_five_minutes(self):
        """1. Reminder in five minutes: parsing, persistence and scheduled time."""
        now = datetime.now(self.tz)
        target_time = now + timedelta(minutes=5)

        # Test intent parsing
        parsed = reminder_intent_parser.parse(
            "Remind me to water my crops in five minutes",
            language="english",
        )
        self.assertEqual(parsed["intent"], "CREATE_REMINDER")
        self.assertIn("water", parsed["task_description"].lower())
        self.assertIsNotNone(parsed["scheduled_at"])

        # Create via service
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Water crops in five minutes",
            scheduled_at=target_time.isoformat(),
            language="english",
            timezone="Asia/Kolkata",
        )
        self.assertIsNotNone(reminder.id)
        self.assertEqual(reminder.status, ReminderStatus.PENDING.value)
        self.assertEqual(reminder.repeat_type, "none")
        self.assertEqual(reminder.phone_number, self.test_phone)

        # Verify retrieved from DB
        fetched = reminder_service.get_reminder(reminder.id)
        self.assertEqual(fetched.task_description, "Water crops in five minutes")

    # -------------------------------------------------------------
    # Scenario 2: Reminder tomorrow at 9 AM
    # -------------------------------------------------------------
    def test_02_reminder_tomorrow_at_9am(self):
        """2. Reminder tomorrow at 9 AM: date math and time handling."""
        # Test intent parsing
        parsed = reminder_intent_parser.parse(
            "Call me tomorrow at 9 AM to apply fertilizer",
            language="english",
        )
        self.assertEqual(parsed["intent"], "CREATE_REMINDER")
        self.assertIn("fertilizer", parsed["task_description"].lower())
        self.assertIsNotNone(parsed["scheduled_at"])

        # Verify parsed time is 9:00 AM
        dt_parsed = reminder_service.parse_datetime(parsed["scheduled_at"])
        self.assertEqual(dt_parsed.hour, 9)
        self.assertEqual(dt_parsed.minute, 0)

        # Save reminder
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description=parsed["task_description"],
            scheduled_at=parsed["scheduled_at"],
            language="english",
        )
        self.assertEqual(reminder.status, ReminderStatus.PENDING.value)

    # -------------------------------------------------------------
    # Scenario 3: Daily reminder for five days
    # -------------------------------------------------------------
    def test_03_daily_reminder_for_five_days(self):
        """3. Daily reminder for five days: recurrence setup and occurrence advancement."""
        now = datetime.now(self.tz)
        start_time = now + timedelta(hours=1)

        # Create recurring reminder
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Water wheat crops daily",
            scheduled_at=start_time.isoformat(),
            repeat_type="daily",
            repeat_interval=1,
            remaining_occurrences=5,
            language="hindi",
        )
        self.assertEqual(reminder.repeat_type, "daily")
        self.assertEqual(reminder.remaining_occurrences, 5)

        # Simulate call success -> advance recurrence
        updated = reminder_service.advance_or_complete_reminder(reminder.id, call_success=True)
        self.assertEqual(updated.remaining_occurrences, 4)
        self.assertEqual(updated.status, ReminderStatus.PENDING.value)

        # Verify next_call_at was bumped by 1 day
        next_dt = reminder_service.parse_datetime(updated.next_call_at)
        prev_dt = reminder_service.parse_datetime(reminder.scheduled_at)
        self.assertAlmostEqual((next_dt - prev_dt).total_seconds(), 86400, delta=60)

        # Advance 4 more times to complete all occurrences
        for expected_rem in [3, 2, 1]:
            updated = reminder_service.advance_or_complete_reminder(reminder.id, call_success=True)
            self.assertEqual(updated.remaining_occurrences, expected_rem)
            self.assertEqual(updated.status, ReminderStatus.PENDING.value)

        # Final occurrence completes the reminder
        final = reminder_service.advance_or_complete_reminder(reminder.id, call_success=True)
        self.assertEqual(final.remaining_occurrences, 0)
        self.assertEqual(final.status, ReminderStatus.COMPLETED.value)

    # -------------------------------------------------------------
    # Scenario 4: Weekly recurring reminder
    # -------------------------------------------------------------
    def test_04_weekly_recurring_reminder(self):
        """4. Weekly recurring reminder: schedule advance by 7 days."""
        now = datetime.now(self.tz)
        start_time = now + timedelta(days=1)

        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Check irrigation drip lines",
            scheduled_at=start_time.isoformat(),
            repeat_type="weekly",
            repeat_interval=1,
            language="kannada",
        )
        self.assertEqual(reminder.repeat_type, "weekly")
        self.assertIsNone(reminder.remaining_occurrences)

        # Advance after success
        updated = reminder_service.advance_or_complete_reminder(reminder.id, call_success=True)
        self.assertEqual(updated.status, ReminderStatus.PENDING.value)

        next_dt = reminder_service.parse_datetime(updated.next_call_at)
        prev_dt = reminder_service.parse_datetime(reminder.scheduled_at)
        # Difference should be 7 days (604800 seconds)
        self.assertAlmostEqual((next_dt - prev_dt).total_seconds(), 7 * 86400, delta=60)

    # -------------------------------------------------------------
    # Scenario 5: Reminder cancellation
    # -------------------------------------------------------------
    def test_05_reminder_cancellation(self):
        """5. Reminder cancellation: farmer cancels active reminder."""
        now = datetime.now(self.tz)
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Apply urea fertilizer",
            scheduled_at=(now + timedelta(hours=2)).isoformat(),
        )
        self.assertEqual(reminder.status, ReminderStatus.PENDING.value)

        # Cancel reminder
        success = reminder_service.cancel_reminder(reminder.id, phone=self.test_phone)
        self.assertTrue(success)

        cancelled = reminder_service.get_reminder(reminder.id)
        self.assertEqual(cancelled.status, ReminderStatus.CANCELLED.value)

        # Scheduler must NOT pick up cancelled reminders
        due_list = reminder_service.get_due_reminders()
        cancelled_in_due = any(r.id == reminder.id for r in due_list)
        self.assertFalse(cancelled_in_due)

    # -------------------------------------------------------------
    # Scenario 6: Reminder rescheduling
    # -------------------------------------------------------------
    def test_06_reminder_rescheduling(self):
        """6. Reminder rescheduling: updating scheduled time."""
        now = datetime.now(self.tz)
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Spray pesticide",
            scheduled_at=(now + timedelta(hours=2)).isoformat(),
        )

        new_time = now + timedelta(hours=5)
        updated = reminder_service.update_reminder(
            reminder.id,
            phone=self.test_phone,
            updates={"scheduled_at": new_time.isoformat(), "next_call_at": new_time.isoformat()},
        )
        self.assertIsNotNone(updated)
        dt_updated = reminder_service.parse_datetime(updated.scheduled_at)
        self.assertEqual(dt_updated.hour, new_time.hour)
        self.assertEqual(dt_updated.minute, new_time.minute)

    # -------------------------------------------------------------
    # Scenario 7: Multiple reminders for one farmer
    # -------------------------------------------------------------
    def test_07_multiple_reminders_for_one_farmer(self):
        """7. Multiple reminders for one farmer: listing and matching."""
        now = datetime.now(self.tz)
        r1 = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Water the sugarcane field",
            scheduled_at=(now + timedelta(hours=1)).isoformat(),
        )
        r2 = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Check soil moisture sensor",
            scheduled_at=(now + timedelta(hours=3)).isoformat(),
        )

        farmer_reminders = reminder_service.list_reminders(phone=self.test_phone, active_only=True)
        self.assertGreaterEqual(len(farmer_reminders), 2)
        r_ids = [r.id for r in farmer_reminders]
        self.assertIn(r1.id, r_ids)
        self.assertIn(r2.id, r_ids)

        # Test finding matching reminder by keyword
        matches = reminder_service.find_matching_reminders(self.test_phone, "sugarcane")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].id, r1.id)

    # -------------------------------------------------------------
    # Scenario 8: Server restart and recovery
    # -------------------------------------------------------------
    def test_08_server_restart_and_recovery(self):
        """8. Server restart recovery: resets orphaned PROCESSING state back to PENDING."""
        now = datetime.now(self.tz)
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Harvest mustard seeds",
            scheduled_at=(now + timedelta(minutes=1)).isoformat(),
        )

        # Mark as PROCESSING (simulating server crash mid-dispatch)
        reminder_service.mark_reminder_processing(reminder.id)
        current = reminder_service.get_reminder(reminder.id)
        self.assertEqual(current.status, ReminderStatus.PROCESSING.value)

        # Instantiate scheduler to simulate server restart
        fresh_scheduler = ReminderScheduler()
        fresh_scheduler._recover_orphaned_reminders()

        # Check that orphaned task was safely recovered to PENDING
        recovered = reminder_service.get_reminder(reminder.id)
        self.assertEqual(recovered.status, ReminderStatus.PENDING.value)

    # -------------------------------------------------------------
    # Scenario 9: Duplicate call prevention (atomic locking test)
    # -------------------------------------------------------------
    def test_09_duplicate_call_prevention(self):
        """9. Duplicate call prevention: atomic check-and-set locks against race conditions."""
        now = datetime.now(self.tz)
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Irrigate cotton crop",
            scheduled_at=(now + timedelta(minutes=1)).isoformat(),
        )

        # Worker 1 grabs the reminder
        acquired_by_worker_1 = reminder_service.mark_reminder_processing(reminder.id)
        self.assertTrue(acquired_by_worker_1)

        # Worker 2 simultaneously attempts to grab the same reminder
        acquired_by_worker_2 = reminder_service.mark_reminder_processing(reminder.id)
        self.assertFalse(acquired_by_worker_2)

    # -------------------------------------------------------------
    # Scenario 10: Edesy API failure handling
    # -------------------------------------------------------------
    def test_10_edesy_api_failure(self):
        """10. Edesy API failure: graceful handling and failure logging without crashing."""
        now = datetime.now(self.tz)
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Watering reminder",
            scheduled_at=(now + timedelta(minutes=5)).isoformat(),
        )

        caller = EdesyOutboundCaller()
        caller.mock_mode = False

        http_err = urllib.error.HTTPError(
            url="https://voice-api.edesy.in/v1/calls",
            code=500,
            msg="Internal Server Error",
            hdrs={},
            fp=MagicMock(read=lambda: b'{"error": "Telephony Gateway Error"}'),
        )

        with patch.object(EdesyOutboundCaller, "_send_http_request", side_effect=http_err):
            result = asyncio.run(caller.dispatch_reminder_call(reminder))

        self.assertFalse(result["success"])
        self.assertEqual(result["call_status"], CallStatus.FAILED.value)

    # -------------------------------------------------------------
    # Scenario 11: Unanswered call and retry policy
    # -------------------------------------------------------------
    def test_11_unanswered_call_and_retry(self):
        """11. Unanswered call and retry: records attempt and schedules retry."""
        now = datetime.now(self.tz)
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Check temperature in greenhouse",
            scheduled_at=now.isoformat(),
        )

        # Record failed attempt 1 (unanswered)
        log1 = reminder_service.record_call_attempt(
            reminder_id=reminder.id,
            edesy_call_id="edesy_call_test_01",
            call_status=CallStatus.UNANSWERED.value,
            failure_reason="No answer after 45s",
            retry_count=1,
        )
        self.assertEqual(log1.call_status, CallStatus.UNANSWERED.value)

        # Advance with call_success=False
        updated = reminder_service.advance_or_complete_reminder(reminder.id, call_success=False)
        self.assertEqual(updated.status, ReminderStatus.PENDING.value)
        next_dt = reminder_service.parse_datetime(updated.next_call_at)
        self.assertGreater(next_dt, now)

        # Check call logs retrieval
        logs = reminder_service.get_call_logs(reminder.id)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].edesy_call_id, "edesy_call_test_01")

    # -------------------------------------------------------------
    # Scenario 12: Invalid phone number rejection
    # -------------------------------------------------------------
    def test_12_invalid_phone_number_rejection(self):
        """12. Invalid phone number rejection: rejects invalid inputs with ValueError."""
        now = datetime.now(self.tz)
        future_iso = (now + timedelta(hours=1)).isoformat()

        # Short invalid phone
        with self.assertRaises(ValueError):
            reminder_service.create_reminder(
                phone_number="12345",
                task_description="Test",
                scheduled_at=future_iso,
            )

        # Empty phone
        with self.assertRaises(ValueError):
            reminder_service.create_reminder(
                phone_number="",
                task_description="Test",
                scheduled_at=future_iso,
            )

    # -------------------------------------------------------------
    # Scenario 13: Farmer ownership validation
    # -------------------------------------------------------------
    def test_13_farmer_ownership_validation(self):
        """13. Farmer ownership validation: prevents unauthorized access to other farmers' reminders."""
        now = datetime.now(self.tz)
        # Farmer A creates a reminder
        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Farmer A private reminder",
            scheduled_at=(now + timedelta(hours=2)).isoformat(),
        )

        # Farmer A can view it
        own = reminder_service.get_reminder(reminder.id, phone=self.test_phone)
        self.assertIsNotNone(own)

        # Farmer B tries to view Farmer A's reminder -> PermissionError
        with self.assertRaises(PermissionError):
            reminder_service.get_reminder(reminder.id, phone=self.test_phone_b)

        # Farmer B tries to cancel Farmer A's reminder -> PermissionError
        with self.assertRaises(PermissionError):
            reminder_service.cancel_reminder(reminder.id, phone=self.test_phone_b)

        # Farmer B tries to update Farmer A's reminder -> PermissionError
        with self.assertRaises(PermissionError):
            reminder_service.update_reminder(
                reminder.id,
                phone=self.test_phone_b,
                updates={"task_description": "Hacked reminder"},
            )

    # -------------------------------------------------------------
    # Scenario 14: Multilingual reminder extraction & message generation
    # -------------------------------------------------------------
    def test_14_multilingual_reminder_extraction(self):
        """14. Multilingual reminder extraction: Hindi & English NLP parsing & speech generation."""
        # Hindi natural voice request: "10 minute mein"
        hindi_text = "10 minute mein fasal ko paani dena yaad dilana"
        parsed_hi = reminder_intent_parser.parse(hindi_text, language="hindi")
        self.assertEqual(parsed_hi["intent"], "CREATE_REMINDER")
        self.assertIsNotNone(parsed_hi["scheduled_at"])

        # Confirmation prompt in Hindi
        sched_dt = reminder_service.parse_datetime(parsed_hi["scheduled_at"])
        hi_prompt = ReminderIntentParser.generate_confirmation_prompt(
            task="फसल को पानी देना",
            scheduled_at=sched_dt,
            language="hindi",
        )
        self.assertIn("रिमाइंडर", hi_prompt)

        # Outbound message generation for calls across languages
        caller = EdesyOutboundCaller(mock_mode=True)
        r_hi = Reminder(
            id=1, farmer_id="1", phone_number=self.test_phone,
            task_description="फसल को पानी देना", scheduled_at="2026-11-25T10:00:00",
            language="hindi"
        )
        hi_msg = caller.generate_reminder_speech(r_hi, "रमेश")
        self.assertIn("एग्री-साथी", hi_msg)

        r_kn = Reminder(
            id=2, farmer_id="2", phone_number=self.test_phone,
            task_description="ಬೆಳೆಗಳಿಗೆ ನೀರುಣಿಸುವುದು", scheduled_at="2026-11-25T10:00:00",
            language="kannada"
        )
        kn_msg = caller.generate_reminder_speech(r_kn)
        self.assertIn("ಅಗ್ರಿಸಾತಿ", kn_msg)

        r_en = Reminder(
            id=3, farmer_id="3", phone_number=self.test_phone,
            task_description="Water wheat crops", scheduled_at="2026-11-25T10:00:00",
            language="english"
        )
        en_msg = caller.generate_reminder_speech(r_en)
        self.assertIn("AgriSathi", en_msg)

    # -------------------------------------------------------------
    # Scenario 15: Timezone correctness
    # -------------------------------------------------------------
    def test_15_timezone_correctness(self):
        """15. Timezone correctness: enforces Asia/Kolkata timezone and accurate ISO conversion."""
        now_ist = datetime.now(self.tz)
        sched_time = (now_ist + timedelta(hours=2)).isoformat()

        reminder = reminder_service.create_reminder(
            phone_number=self.test_phone,
            task_description="Check borewell pump",
            scheduled_at=sched_time,
            timezone="Asia/Kolkata",
        )
        self.assertEqual(reminder.timezone, "Asia/Kolkata")

        # Parsing back preserves the timezone (+05:30)
        dt = reminder_service.parse_datetime(reminder.scheduled_at, default_tz=reminder.timezone)
        self.assertEqual(dt.utcoffset().total_seconds(), 19800)

    # -------------------------------------------------------------
    # REST API & Webhook Tests
    # -------------------------------------------------------------
    def test_16_rest_api_lifecycle(self):
        """REST API endpoints: POST, GET, PUT, DELETE, and logs."""
        now = datetime.now(self.tz)
        target = (now + timedelta(hours=3)).isoformat()

        # POST /api/reminders
        res = self.client.post(
            "/api/reminders",
            json={
                "phone_number": self.test_phone,
                "task_description": "REST API Test Reminder",
                "scheduled_at": target,
                "language": "english",
            },
        )
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        self.assertTrue(data["success"])
        rem_id = data["reminder"]["id"]

        # GET /api/reminders
        res = self.client.get(f"/api/reminders?phone={self.test_phone}")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(any(r["id"] == rem_id for r in res.get_json()["reminders"]))

        # GET /api/reminders/<id>
        res = self.client.get(f"/api/reminders/{rem_id}", headers={"X-Farmer-Phone": self.test_phone})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["reminder"]["task_description"], "REST API Test Reminder")

        # PUT /api/reminders/<id>
        res = self.client.put(
            f"/api/reminders/{rem_id}",
            json={
                "phone_number": self.test_phone,
                "task_description": "Updated REST API Reminder",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["reminder"]["task_description"], "Updated REST API Reminder")

        # GET /api/reminders/<id>/calls
        res = self.client.get(f"/api/reminders/{rem_id}/calls", headers={"X-Farmer-Phone": self.test_phone})
        self.assertEqual(res.status_code, 200)
        self.assertIn("call_logs", res.get_json())

        # DELETE /api/reminders/<id>
        res = self.client.delete(f"/api/reminders/{rem_id}", json={"phone_number": self.test_phone})
        self.assertEqual(res.status_code, 200)

        # Verify cancelled
        res = self.client.get(f"/api/reminders/{rem_id}", headers={"X-Farmer-Phone": self.test_phone})
        self.assertEqual(res.get_json()["reminder"]["status"], ReminderStatus.CANCELLED.value)

        # POST /api/edesy/call-status (Webhook)
        res = self.client.post(
            "/api/edesy/call-status",
            json={
                "call_id": "edesy_wh_12345",
                "status": "completed",
                "duration": 45.2,
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["status"], "received")

    # -------------------------------------------------------------
    # LiveKit Voice Agent Function Tool Tests
    # -------------------------------------------------------------
    def test_17_livekit_voice_agent_tools(self):
        """Voice Agent Function Tools: schedule, list, cancel tools used by LiveKit."""
        mock_ctx = MagicMock()
        mock_ctx.session.userdata = {"phone": self.test_phone, "language": "hindi"}

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            # Test schedule tool
            sched_result = loop.run_until_complete(
                schedule_farmer_reminder.__wrapped__(
                    mock_ctx,
                    task="Apply zinc fertilizer",
                    time_or_delay="in 10 minutes",
                )
            )
            self.assertIn("रिमाइंडर सेट कर दिया है", sched_result)

            # Test list tool
            list_result = loop.run_until_complete(
                list_farmer_reminders.__wrapped__(mock_ctx)
            )
            self.assertIn("सक्रिय रिमाइंडर", list_result)
            self.assertIn("zinc fertilizer", list_result)

            # Test cancel tool
            cancel_result = loop.run_until_complete(
                cancel_farmer_reminder.__wrapped__(
                    mock_ctx,
                    task_keyword="zinc",
                )
            )
            self.assertIn("रद्द कर दिया गया है", cancel_result)
        finally:
            loop.close()


if __name__ == "__main__":
    unittest.main()
