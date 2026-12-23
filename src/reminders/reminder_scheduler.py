# src/reminders/reminder_scheduler.py
"""
AgriSathi Smart Reminder & Automated Callback System - Persistent Scheduler Engine
-----------------------------------------------------------------------------------
Background scheduling daemon that processes due reminders, executes atomic database
state transitions to prevent duplicates, handles retries, and advances recurring schedules.
Recovers automatically after server restarts.
"""

import asyncio
import logging
from datetime import datetime
from typing import Optional
import zoneinfo

from src.config import Config
from src.database import db
from src.reminders.reminder_models import Reminder, ReminderStatus
from src.reminders.reminder_service import reminder_service
from src.reminders.reminder_caller import reminder_caller

logger = logging.getLogger("agrisathi.reminders.scheduler")


class ReminderScheduler:
    """Persistent background scheduler for AgriSathi automated callback reminders."""

    def __init__(self, poll_interval: Optional[int] = None):
        self.poll_interval = poll_interval or getattr(Config, "REMINDER_POLL_INTERVAL", 10)
        self.timezone = getattr(Config, "REMINDER_DEFAULT_TIMEZONE", "Asia/Kolkata")
        self._is_running = False
        self._loop_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Starts the persistent background scheduler loop."""
        if self._is_running:
            logger.warning("[Scheduler] Reminder scheduler is already running.")
            return

        self._is_running = True
        logger.info(f"⏰ [Scheduler Started] Polling due reminders every {self.poll_interval}s ({self.timezone})")

        # 1. Server restart recovery: Reset any orphaned 'PROCESSING' reminders back to 'PENDING'
        self._recover_orphaned_reminders()

        # 2. Launch background polling loop
        self._loop_task = asyncio.create_task(self._scheduler_loop())

    async def stop(self) -> None:
        """Gracefully stops the scheduler loop."""
        self._is_running = False
        if self._loop_task and not self._loop_task.done():
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
        logger.info("⏹️ [Scheduler Stopped] Reminder scheduler stopped.")

    def _recover_orphaned_reminders(self) -> None:
        """Recovers reminders that were interrupted mid-processing when server restarted."""
        with db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE reminders
                SET status = 'PENDING', updated_at = ?
                WHERE status = 'PROCESSING'
                """,
                (datetime.now(zoneinfo.ZoneInfo("UTC")).isoformat(),),
            )
            recovered_count = cursor.rowcount
            conn.commit()

        if recovered_count > 0:
            logger.info(f"🔄 [Server Restart Recovery] Recovered {recovered_count} interrupted reminders back to PENDING.")

    async def _scheduler_loop(self) -> None:
        """Main periodic polling tick."""
        while self._is_running:
            try:
                await self.process_due_reminders()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[Scheduler Loop Error] Unexpected exception: {e}", exc_info=True)

            try:
                await asyncio.sleep(self.poll_interval)
            except asyncio.CancelledError:
                break

    async def process_due_reminders(self, cutoff_time: Optional[datetime] = None) -> int:
        """
        Queries and dispatches calls for all due reminders.
        Returns the number of reminders processed.
        """
        now_dt = cutoff_time or datetime.now(zoneinfo.ZoneInfo(self.timezone))
        due_list = reminder_service.get_due_reminders(now_dt)

        if not due_list:
            return 0

        logger.info(f"[Scheduler Tick] Found {len(due_list)} due reminder(s) at {now_dt.isoformat()}")
        processed_count = 0

        for reminder in due_list:
            # Atomic lock acquisition: only one worker processes this reminder
            acquired = reminder_service.mark_reminder_processing(reminder.id)
            if not acquired:
                # Already claimed or cancelled
                continue

            processed_count += 1
            # Run dispatch asynchronously so multiple reminders execute concurrently
            asyncio.create_task(self._execute_single_reminder(reminder))

        return processed_count

    async def _execute_single_reminder(self, reminder: Reminder) -> None:
        """Handles outbound dispatch, call outcome logging, and recurrence transition."""
        try:
            # 1. Lookup farmer profile to obtain their name for personalized greeting
            farmer = db.get_farmer(reminder.phone_number)
            farmer_name = farmer.get("name") if farmer else None

            # 2. Count prior retry attempts
            with db._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) FROM reminder_call_logs WHERE reminder_id = ?",
                    (reminder.id,),
                )
                retry_count = cursor.fetchone()[0]

            # 3. Dispatch call via Edesy
            result = await reminder_caller.dispatch_reminder_call(
                reminder=reminder,
                farmer_name=farmer_name,
                retry_count=retry_count,
            )

            # 4. Advance recurrence schedule or handle retries
            reminder_service.advance_or_complete_reminder(
                reminder_id=reminder.id,
                call_success=result.get("success", False),
            )

        except Exception as e:
            logger.error(f"[Execute Reminder Error] Failed processing Reminder #{reminder.id}: {e}", exc_info=True)
            # Revert or record failure
            reminder_service.advance_or_complete_reminder(
                reminder_id=reminder.id,
                call_success=False,
            )


# Singleton scheduler instance
reminder_scheduler = ReminderScheduler()
