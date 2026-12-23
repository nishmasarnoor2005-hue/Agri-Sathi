# src/reminders/reminder_models.py
"""
AgriSathi Smart Reminder & Automated Callback System - Models & Schema
----------------------------------------------------------------------
Defines database schemas, models, and status enumerations for persistent reminders
and outbound telephony call logs.
"""

from dataclasses import dataclass, asdict
from datetime import datetime
from enum import Enum
from typing import Optional, Dict, Any, List


class ReminderStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class RepeatType(str, Enum):
    NONE = "none"
    DAILY = "daily"
    WEEKLY = "weekly"
    CUSTOM = "custom"


class CallStatus(str, Enum):
    INITIATED = "initiated"
    RINGING = "ringing"
    IN_PROGRESS = "in-progress"
    COMPLETED = "completed"
    ANSWERED = "answered"
    UNANSWERED = "unanswered"
    BUSY = "busy"
    FAILED = "failed"
    REJECTED = "rejected"


@dataclass
class Reminder:
    id: Optional[int]
    farmer_id: str
    phone_number: str
    task_description: str
    scheduled_at: str  # ISO-8601 string
    timezone: str = "Asia/Kolkata"
    repeat_type: str = "none"  # none, daily, weekly, custom
    repeat_interval: int = 1
    remaining_occurrences: Optional[int] = None
    next_call_at: str = ""  # ISO-8601 string
    language: str = "hindi"
    status: str = ReminderStatus.PENDING.value
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    last_called_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> "Reminder":
        return cls(
            id=row["id"],
            farmer_id=row["farmer_id"],
            phone_number=row["phone_number"],
            task_description=row["task_description"],
            scheduled_at=row["scheduled_at"],
            timezone=row.get("timezone", "Asia/Kolkata"),
            repeat_type=row.get("repeat_type", "none"),
            repeat_interval=row.get("repeat_interval", 1),
            remaining_occurrences=row.get("remaining_occurrences"),
            next_call_at=row.get("next_call_at", row["scheduled_at"]),
            language=row.get("language", "hindi"),
            status=row.get("status", ReminderStatus.PENDING.value),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
            last_called_at=row.get("last_called_at"),
        )


@dataclass
class ReminderCallLog:
    id: Optional[int]
    reminder_id: int
    attempt_timestamp: str
    edesy_call_id: Optional[str] = None
    call_status: str = CallStatus.INITIATED.value
    duration: float = 0.0
    failure_reason: Optional[str] = None
    retry_count: int = 0
    created_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> "ReminderCallLog":
        return cls(
            id=row["id"],
            reminder_id=row["reminder_id"],
            attempt_timestamp=row["attempt_timestamp"],
            edesy_call_id=row.get("edesy_call_id"),
            call_status=row.get("call_status", CallStatus.INITIATED.value),
            duration=float(row.get("duration", 0.0)),
            failure_reason=row.get("failure_reason"),
            retry_count=int(row.get("retry_count", 0)),
            created_at=row.get("created_at"),
        )


# Database DDL for safe initialization & migrations
CREATE_REMINDERS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    farmer_id TEXT NOT NULL,
    phone_number TEXT NOT NULL,
    task_description TEXT NOT NULL,
    scheduled_at TIMESTAMP NOT NULL,
    timezone TEXT DEFAULT 'Asia/Kolkata',
    repeat_type TEXT DEFAULT 'none',
    repeat_interval INTEGER DEFAULT 1,
    remaining_occurrences INTEGER,
    next_call_at TIMESTAMP NOT NULL,
    language TEXT DEFAULT 'hindi',
    status TEXT DEFAULT 'PENDING',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_called_at TIMESTAMP,
    FOREIGN KEY (phone_number) REFERENCES farmers (phone)
);
"""

CREATE_REMINDER_CALL_LOGS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS reminder_call_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reminder_id INTEGER NOT NULL,
    attempt_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    edesy_call_id TEXT,
    call_status TEXT DEFAULT 'initiated',
    duration REAL DEFAULT 0.0,
    failure_reason TEXT,
    retry_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (reminder_id) REFERENCES reminders (id)
);
"""

CREATE_REMINDERS_INDEXES_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_reminders_phone ON reminders(phone_number);",
    "CREATE INDEX IF NOT EXISTS idx_reminders_status_next ON reminders(status, next_call_at);",
    "CREATE INDEX IF NOT EXISTS idx_call_logs_reminder ON reminder_call_logs(reminder_id);",
]
