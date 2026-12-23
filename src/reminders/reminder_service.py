# src/reminders/reminder_service.py
"""
AgriSathi Smart Reminder & Automated Callback System - Business Logic Service
-----------------------------------------------------------------------------
Handles reminder creation, validation, querying, cancellation, updates,
atomic state transitions, and ownership enforcement.
"""

import sqlite3
import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
import zoneinfo

from src.config import Config
from src.database import db
from src.utils.phone import normalize_phone_number
from src.reminders.reminder_models import (
    Reminder,
    ReminderCallLog,
    ReminderStatus,
    RepeatType,
    CallStatus,
)

logger = logging.getLogger("agrisathi.reminders.service")


class ReminderService:
    """Core service for managing farmer reminders and lifecycle transitions."""

    def __init__(self, db_instance=None):
        self.db = db_instance or db

    def _get_connection(self) -> sqlite3.Connection:
        conn = self.db._get_connection()
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def parse_datetime(dt_val: Any, default_tz: str = "Asia/Kolkata") -> datetime:
        """Parses various datetime string formats into timezone-aware datetime."""
        if isinstance(dt_val, datetime):
            if dt_val.tzinfo is None:
                return dt_val.replace(tzinfo=zoneinfo.ZoneInfo(default_tz))
            return dt_val

        dt_str = str(dt_val).strip()
        tz = zoneinfo.ZoneInfo(default_tz)

        # Standard ISO-8601 parsing
        try:
            parsed = datetime.fromisoformat(dt_str)
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=tz)
            return parsed
        except ValueError:
            pass

        # SQLite standard format: YYYY-MM-DD HH:MM:SS
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(dt_str, fmt)
                return parsed.replace(tzinfo=tz)
            except ValueError:
                continue

        raise ValueError(f"Unable to parse datetime: '{dt_str}'")

    def create_reminder(
        self,
        phone_number: str,
        task_description: str,
        scheduled_at: Any,
        repeat_type: str = "none",
        repeat_interval: int = 1,
        remaining_occurrences: Optional[int] = None,
        language: str = "hindi",
        timezone: str = "Asia/Kolkata",
        farmer_id: Optional[str] = None,
    ) -> Reminder:
        """
        Creates and persists a new scheduled reminder for a verified farmer phone number.
        """
        norm_phone = normalize_phone_number(phone_number)
        if not norm_phone or len(norm_phone) < 10:
            raise ValueError(f"Invalid phone number: {phone_number}")

        if not task_description or not task_description.strip():
            raise ValueError("Task description cannot be empty.")

        tz_name = timezone or Config.REMINDER_DEFAULT_TIMEZONE
        dt_scheduled = self.parse_datetime(scheduled_at, default_tz=tz_name)
        now_in_tz = datetime.now(zoneinfo.ZoneInfo(tz_name))

        # Check if scheduled in past
        if dt_scheduled < (now_in_tz - timedelta(seconds=30)):
            raise ValueError(f"Cannot schedule reminder in the past: {dt_scheduled.isoformat()} < {now_in_tz.isoformat()}")

        # Enforce calling hours validation / advisory log
        call_hour = dt_scheduled.hour
        start_hr = getattr(Config, "REMINDER_CALL_PERMITTED_START_HOUR", 6)
        end_hr = getattr(Config, "REMINDER_CALL_PERMITTED_END_HOUR", 21)
        if call_hour < start_hr or call_hour >= end_hr:
            logger.warning(
                f"[Reminder Notice] Scheduled call hour {call_hour}:00 for {norm_phone} is outside standard hours ({start_hr}:00-{end_hr}:00)."
            )

        f_id = farmer_id or norm_phone
        r_type = repeat_type.lower() if repeat_type else "none"
        if r_type not in ("none", "daily", "weekly", "custom"):
            r_type = "none"

        sched_iso = dt_scheduled.isoformat()
        next_call_iso = sched_iso
        created_at_iso = now_in_tz.isoformat()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO reminders (
                    farmer_id, phone_number, task_description, scheduled_at,
                    timezone, repeat_type, repeat_interval, remaining_occurrences,
                    next_call_at, language, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f_id,
                    norm_phone,
                    task_description.strip(),
                    sched_iso,
                    tz_name,
                    r_type,
                    int(repeat_interval or 1),
                    remaining_occurrences,
                    next_call_iso,
                    language or "hindi",
                    ReminderStatus.PENDING.value,
                    created_at_iso,
                    created_at_iso,
                ),
            )
            reminder_id = cursor.lastrowid
            conn.commit()

        logger.info(
            f"[Reminder Created] ID: {reminder_id} | Phone: {norm_phone} | Next: {next_call_iso} | Task: '{task_description.strip()}'"
        )
        return self.get_reminder(reminder_id)

    def get_reminder(self, reminder_id: int, phone: Optional[str] = None) -> Optional[Reminder]:
        """Fetches a reminder by ID, optionally validating farmer phone ownership."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,))
            row = cursor.fetchone()
            if not row:
                return None

            reminder = Reminder.from_row(dict(row))
            if phone:
                norm_phone = normalize_phone_number(phone)
                digits_phone = "".join(filter(str.isdigit, phone))[-10:]
                digits_rem = "".join(filter(str.isdigit, reminder.phone_number))[-10:]
                if reminder.phone_number != norm_phone and digits_phone != digits_rem:
                    raise PermissionError(f"Access denied: Reminder #{reminder_id} does not belong to {phone}")

            return reminder

    def list_reminders(
        self, phone: Optional[str] = None, status: Optional[str] = None, active_only: bool = True
    ) -> List[Reminder]:
        """Lists reminders filtered by phone, status, or active states (defaults to active only)."""
        query = "SELECT * FROM reminders WHERE 1=1"
        params: List[Any] = []

        if phone:
            norm_phone = normalize_phone_number(phone)
            digits = "".join(filter(str.isdigit, phone))[-10:]
            query += " AND (phone_number = ? OR phone_number LIKE '%' || ?)"
            params.extend([norm_phone, digits])

        if status and status.upper() != "ALL":
            query += " AND status = ?"
            params.append(status.upper())
        elif active_only:
            query += f" AND status IN ('{ReminderStatus.PENDING.value}', '{ReminderStatus.PROCESSING.value}')"

        query += " ORDER BY next_call_at ASC"

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [Reminder.from_row(dict(r)) for r in cursor.fetchall()]

    def update_reminder(
        self, reminder_id: int, phone: str, updates: Dict[str, Any]
    ) -> Optional[Reminder]:
        """Updates reminder parameters with ownership verification."""
        existing = self.get_reminder(reminder_id, phone=phone)
        if not existing:
            return None

        allowed_fields = {
            "task_description",
            "scheduled_at",
            "next_call_at",
            "timezone",
            "repeat_type",
            "repeat_interval",
            "remaining_occurrences",
            "language",
            "status",
        }

        set_clauses = []
        params = []
        for key, val in updates.items():
            if key in allowed_fields:
                if key in ("scheduled_at", "next_call_at") and val:
                    val = self.parse_datetime(val, default_tz=existing.timezone).isoformat()
                set_clauses.append(f"{key} = ?")
                params.append(val)

        if not set_clauses:
            return existing

        set_clauses.append("updated_at = ?")
        params.append(datetime.now(zoneinfo.ZoneInfo("UTC")).isoformat())
        params.append(reminder_id)

        sql = f"UPDATE reminders SET {', '.join(set_clauses)} WHERE id = ?"
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            conn.commit()

        logger.info(f"[Reminder Updated] ID: {reminder_id} | Fields: {list(updates.keys())}")
        return self.get_reminder(reminder_id)

    def cancel_reminder(self, reminder_id: int, phone: str) -> bool:
        """Cancels a scheduled or recurring reminder."""
        existing = self.get_reminder(reminder_id, phone=phone)
        if not existing:
            return False

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE reminders
                SET status = ?, updated_at = ?
                WHERE id = ?
                """,
                (ReminderStatus.CANCELLED.value, datetime.now(zoneinfo.ZoneInfo("UTC")).isoformat(), reminder_id),
            )
            conn.commit()

        logger.info(f"[Reminder Cancelled] ID: {reminder_id} by caller {phone}")
        return True

    def delete_reminder(self, reminder_id: int, phone: Optional[str] = None) -> bool:
        """
        Permanently deletes a reminder from the database.
        Used for automatically removing completed reminders from the active reminders list.
        """
        if phone:
            existing = self.get_reminder(reminder_id, phone=phone)
            if not existing:
                return False

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            conn.commit()
            deleted = cursor.rowcount > 0

        if deleted:
            logger.info(f"[Reminder Deleted] ID: {reminder_id} permanently removed from reminders.")
        return deleted

    def find_matching_reminders(self, phone: str, keyword: str) -> List[Reminder]:
        """Finds active reminders for a farmer matching a given task keyword."""
        norm_phone = normalize_phone_number(phone)
        digits = "".join(filter(str.isdigit, phone))[-10:]
        clean_kw = keyword.strip().lower()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM reminders
                WHERE (phone_number = ? OR phone_number LIKE '%' || ?)
                  AND status = 'PENDING'
                  AND LOWER(task_description) LIKE '%' || ? || '%'
                ORDER BY next_call_at ASC
                """,
                (norm_phone, digits, clean_kw),
            )
            return [Reminder.from_row(dict(r)) for r in cursor.fetchall()]

    def get_due_reminders(self, cutoff_time: Optional[datetime] = None) -> List[Reminder]:
        """Retrieves all pending reminders ready for outbound call processing."""
        now_dt = cutoff_time or datetime.now(zoneinfo.ZoneInfo(Config.REMINDER_DEFAULT_TIMEZONE))
        now_iso = now_dt.isoformat()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM reminders
                WHERE status = 'PENDING'
                  AND next_call_at <= ?
                ORDER BY next_call_at ASC
                """,
                (now_iso,),
            )
            return [Reminder.from_row(dict(r)) for r in cursor.fetchall()]

    def mark_reminder_processing(self, reminder_id: int) -> bool:
        """
        Atomic state transition: PENDING -> PROCESSING.
        Guarantees only a single scheduler worker acquires the lock for execution.
        """
        now_iso = datetime.now(zoneinfo.ZoneInfo("UTC")).isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE reminders
                SET status = 'PROCESSING', updated_at = ?
                WHERE id = ? AND status = 'PENDING'
                """,
                (now_iso, reminder_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def record_call_attempt(
        self,
        reminder_id: int,
        edesy_call_id: Optional[str],
        call_status: str,
        duration: float = 0.0,
        failure_reason: Optional[str] = None,
        retry_count: int = 0,
    ) -> ReminderCallLog:
        """Records an outbound telephony attempt into reminder_call_logs."""
        now_iso = datetime.now(zoneinfo.ZoneInfo("UTC")).isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO reminder_call_logs (
                    reminder_id, attempt_timestamp, edesy_call_id,
                    call_status, duration, failure_reason, retry_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reminder_id,
                    now_iso,
                    edesy_call_id,
                    call_status,
                    duration,
                    failure_reason,
                    retry_count,
                ),
            )
            log_id = cursor.lastrowid

            cursor.execute(
                "UPDATE reminders SET last_called_at = ?, updated_at = ? WHERE id = ?",
                (now_iso, now_iso, reminder_id),
            )
            conn.commit()

        logger.info(
            f"[Call Log Recorded] LogID: {log_id} | ReminderID: {reminder_id} | Status: {call_status} | EdesyID: {edesy_call_id}"
        )
        return ReminderCallLog(
            id=log_id,
            reminder_id=reminder_id,
            attempt_timestamp=now_iso,
            edesy_call_id=edesy_call_id,
            call_status=call_status,
            duration=duration,
            failure_reason=failure_reason,
            retry_count=retry_count,
        )

    def get_call_logs(self, reminder_id: int) -> List[ReminderCallLog]:
        """Fetches all call logs for a specific reminder."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM reminder_call_logs WHERE reminder_id = ? ORDER BY id ASC",
                (reminder_id,),
            )
            return [ReminderCallLog.from_row(dict(r)) for r in cursor.fetchall()]

    def advance_or_complete_reminder(self, reminder_id: int, call_success: bool) -> Reminder:
        """
        Calculates recurrence transitions or handles retries on failed calls.
        Preserves recurring reminders even when a single attempt fails.
        """
        reminder = self.get_reminder(reminder_id)
        if not reminder:
            raise ValueError(f"Reminder #{reminder_id} not found.")

        # Count total attempts made for this occurrence
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM reminder_call_logs WHERE reminder_id = ?",
                (reminder_id,),
            )
            total_attempts = cursor.fetchone()[0]

        now_dt = datetime.now(zoneinfo.ZoneInfo(reminder.timezone))

        if call_success:
            # Call succeeded: advance recurrence or complete and automatically delete
            if reminder.repeat_type in (RepeatType.NONE.value, "none"):
                new_status = ReminderStatus.COMPLETED.value
                self.update_reminder(reminder_id, reminder.phone_number, {"status": new_status})
                # Requirement 1: Automatically delete completed reminder once reminder call is completed
                self.delete_reminder(reminder_id)
                logger.info(f"[Reminder Auto-Deleted on Completion] ID: {reminder_id} call completed; removed from active reminders.")
                reminder.status = new_status
                return reminder

            # Recurring reminder: calculate next cycle
            rem_occ = reminder.remaining_occurrences
            if rem_occ is not None:
                rem_occ -= 1
                if rem_occ <= 0:
                    new_status = ReminderStatus.COMPLETED.value
                    self.update_reminder(
                        reminder_id,
                        reminder.phone_number,
                        {"status": new_status, "remaining_occurrences": 0},
                    )
                    # Requirement 1: Automatically delete recurring reminder when all occurrences are completed
                    self.delete_reminder(reminder_id)
                    logger.info(f"[Reminder Auto-Deleted on Completion] ID: {reminder_id} all occurrences completed; removed from active reminders.")
                    reminder.remaining_occurrences = 0
                    reminder.status = new_status
                    return reminder

            next_dt = self._calculate_next_occurrence(
                self.parse_datetime(reminder.scheduled_at, reminder.timezone),
                now_dt,
                reminder.repeat_type,
                reminder.repeat_interval,
            )

            self.update_reminder(
                reminder_id,
                reminder.phone_number,
                {
                    "status": ReminderStatus.PENDING.value,
                    "next_call_at": next_dt.isoformat(),
                    "remaining_occurrences": rem_occ,
                },
            )
            return self.get_reminder(reminder_id)

        else:
            # Call failed / unanswered: check retry policy
            max_retries = getattr(Config, "REMINDER_MAX_RETRIES", 3)
            retry_intervals = getattr(Config, "REMINDER_RETRY_INTERVALS", [300, 600])

            if total_attempts < max_retries:
                # Schedule retry after backoff interval
                idx = min(total_attempts - 1, len(retry_intervals) - 1)
                backoff_secs = retry_intervals[idx] if idx >= 0 else 300
                retry_at = now_dt + timedelta(seconds=backoff_secs)

                logger.info(
                    f"[Reminder Retry Scheduled] ID: {reminder_id} | Attempt {total_attempts + 1}/{max_retries} at {retry_at.isoformat()}"
                )
                self.update_reminder(
                    reminder_id,
                    reminder.phone_number,
                    {
                        "status": ReminderStatus.PENDING.value,
                        "next_call_at": retry_at.isoformat(),
                    },
                )
                return self.get_reminder(reminder_id)

            else:
                # Retries exhausted for this occurrence
                if reminder.repeat_type not in (RepeatType.NONE.value, "none"):
                    # Preserve recurring schedule even when today's attempt failed
                    next_dt = self._calculate_next_occurrence(
                        self.parse_datetime(reminder.scheduled_at, reminder.timezone),
                        now_dt,
                        reminder.repeat_type,
                        reminder.repeat_interval,
                    )
                    logger.warning(
                        f"[Reminder Retries Exhausted for Cycle] ID: {reminder_id} | Preserving future recurrence at {next_dt.isoformat()}"
                    )
                    self.update_reminder(
                        reminder_id,
                        reminder.phone_number,
                        {
                            "status": ReminderStatus.PENDING.value,
                            "next_call_at": next_dt.isoformat(),
                        },
                    )
                    return self.get_reminder(reminder_id)
                else:
                    new_status = ReminderStatus.FAILED.value
                    logger.error(f"[Reminder Failed Completely] ID: {reminder_id} after {total_attempts} attempts.")
                    self.update_reminder(reminder_id, reminder.phone_number, {"status": new_status})
                    return self.get_reminder(reminder_id)

    @staticmethod
    def _calculate_next_occurrence(
        base_time: datetime, current_time: datetime, repeat_type: str, repeat_interval: int
    ) -> datetime:
        """Computes next future occurrence matching the base time's hour/minute."""
        interval = max(1, repeat_interval)
        if repeat_type == "daily":
            target = base_time + timedelta(days=interval)
        elif repeat_type == "weekly":
            target = base_time + timedelta(weeks=interval)
        elif repeat_type == "custom":
            target = base_time + timedelta(days=interval)
        else:
            target = base_time + timedelta(days=1)

        while target <= current_time:
            if repeat_type == "daily":
                target += timedelta(days=interval)
            elif repeat_type == "weekly":
                target += timedelta(weeks=interval)
            elif repeat_type == "custom":
                target += timedelta(days=interval)
            else:
                target += timedelta(days=1)

        return target


# Singleton service instance
reminder_service = ReminderService()
