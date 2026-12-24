import sqlite3
import logging
import os
import re
from datetime import datetime
from typing import Optional, List, Dict, Any
from src.utils.phone import normalize_phone_number, JUNK_NAME_TERMS

logger = logging.getLogger("agrisathi.db")

try:
    import psycopg2
    import psycopg2.extras
    import psycopg2.pool
    HAS_PSYCOPG2 = True
except ImportError:
    HAS_PSYCOPG2 = False


_SERIAL_TABLES = (
    "conversations",
    "farmer_crops",
    "advisory_records",
    "conversation_followups",
    "reminders",
    "reminder_call_logs",
)


class _PgCursorWrapper:
    """Wraps a psycopg2 RealDictCursor to accept SQLite-style '?' placeholders and lastrowid."""

    def __init__(self, cur):
        self._cur = cur
        self._lastrowid: Optional[int] = None

    def execute(self, query: str, params: Any = None):
        pg_query = query.replace("%", "%%").replace("?", "%s")
        self._lastrowid = None
        stripped = pg_query.lstrip()
        upper = stripped.upper()
        returning_id = False
        if upper.startswith("INSERT INTO ") and "RETURNING" not in upper:
            for tbl in _SERIAL_TABLES:
                if f"INSERT INTO {tbl}" in stripped.lower():
                    pg_query = pg_query.rstrip().rstrip(";") + " RETURNING id"
                    returning_id = True
                    break

        if params is not None:
            self._cur.execute(pg_query, params)
        else:
            self._cur.execute(pg_query)

        if returning_id:
            row = self._cur.fetchone()
            if row:
                self._lastrowid = row["id"]
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def fetchmany(self, size=None):
        return self._cur.fetchmany(size)

    @property
    def lastrowid(self) -> Optional[int]:
        return self._lastrowid

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def __getattr__(self, item):
        return getattr(self._cur, item)


class _PgConnWrapper:
    """Wraps a pooled psycopg2 connection to match sqlite3 context-manager semantics."""

    def __init__(self, pool, conn):
        self._pool = pool
        self._conn = conn
        self.row_factory = None

    def cursor(self) -> _PgCursorWrapper:
        return _PgCursorWrapper(self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor))

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        if self._conn is not None:
            self._pool.putconn(self._conn)
            self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type is not None:
                self._conn.rollback()
            else:
                self._conn.commit()
        finally:
            self.close()


class FarmerDB:
    """
    The 'Memory Bank' of AgriSathi.
    Handles persistent storage of farmer profiles, conversation history, and reminders
    using Neon PostgreSQL when DATABASE_URL is set, or SQLite locally.
    """

    def __init__(self, db_path: str = "data/agrisathi.db"):
        self.database_url = os.getenv("DATABASE_URL", "").strip()
        self.is_postgres = bool(
            self.database_url.startswith("postgresql://")
            or self.database_url.startswith("postgres://")
        )
        self.db_path = db_path
        self._pool = None

        if self.is_postgres:
            if not HAS_PSYCOPG2:
                raise RuntimeError("DATABASE_URL is set to PostgreSQL, but psycopg2-binary is not installed.")
            self._pool = psycopg2.pool.ThreadedConnectionPool(
                minconn=1,
                maxconn=10,
                dsn=self.database_url,
            )
            logger.info("Connected to Neon PostgreSQL database pool.")
        else:
            db_dir = os.path.dirname(db_path)
            if db_dir:
                os.makedirs(db_dir, exist_ok=True)

        self._init_db()

    def _get_connection(self):
        if self.is_postgres:
            return _PgConnWrapper(self._pool, self._pool.getconn())
        return sqlite3.connect(self.db_path)

    def _init_db(self):
        """Initializes the database schema"""
        id_col = "SERIAL PRIMARY KEY" if self.is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        float_col = "DOUBLE PRECISION" if self.is_postgres else "REAL"

        with self._get_connection() as conn:
            cursor = conn.cursor()

            # Table 1: Farmer Profiles
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS farmers (
                    phone TEXT PRIMARY KEY,
                    name TEXT,
                    place TEXT,
                    state TEXT,
                    crops TEXT,
                    latitude {float_col},
                    longitude {float_col},
                    preferred_language TEXT DEFAULT 'hindi',
                    acreage {float_col},
                    soil_type TEXT,
                    irrigation_type TEXT,
                    farming_experience TEXT,
                    registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Migration check for older local SQLite files
            if not self.is_postgres:
                cursor.execute("PRAGMA table_info(farmers)")
                cols = [row[1] for row in cursor.fetchall()]
                for col_name, col_type in [
                    ("latitude", "REAL"),
                    ("longitude", "REAL"),
                    ("acreage", "REAL"),
                    ("soil_type", "TEXT"),
                    ("irrigation_type", "TEXT"),
                    ("farming_experience", "TEXT"),
                ]:
                    if col_name not in cols:
                        cursor.execute(f"ALTER TABLE farmers ADD COLUMN {col_name} {col_type}")

            # Table 2: Conversations
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS conversations (
                    id {id_col},
                    phone TEXT,
                    summary TEXT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (phone) REFERENCES farmers (phone)
                )
            ''')

            # Table 3: Active & Historical Crops (Crop Timeline)
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS farmer_crops (
                    id {id_col},
                    phone TEXT,
                    crop_name TEXT,
                    acreage {float_col},
                    sowing_date TEXT,
                    current_stage TEXT DEFAULT 'vegetative',
                    status TEXT DEFAULT 'active',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (phone) REFERENCES farmers (phone)
                )
            ''')

            # Table 4: Advisory Records (Previous Advice & Treatments)
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS advisory_records (
                    id {id_col},
                    phone TEXT,
                    crop TEXT,
                    topic TEXT,
                    problem TEXT,
                    recommendation TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (phone) REFERENCES farmers (phone)
                )
            ''')

            # Table 5: Conversation Follow-ups (Pending & Resolved commitments)
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS conversation_followups (
                    id {id_col},
                    phone TEXT,
                    question_or_topic TEXT,
                    promised_action TEXT,
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    resolved_at TIMESTAMP,
                    FOREIGN KEY (phone) REFERENCES farmers (phone)
                )
            ''')

            # Table 6: Smart Reminders (Scheduled & Recurring automated call reminders)
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS reminders (
                    id {id_col},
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
                )
            ''')

            # Table 7: Reminder Call Logs (Outbound attempts, Edesy IDs & durations)
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS reminder_call_logs (
                    id {id_col},
                    reminder_id INTEGER NOT NULL,
                    attempt_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    edesy_call_id TEXT,
                    call_status TEXT DEFAULT 'initiated',
                    duration {float_col} DEFAULT 0.0,
                    failure_reason TEXT,
                    retry_count INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (reminder_id) REFERENCES reminders (id)
                )
            ''')

            # Indexes for ultra-fast scheduler lookups and query efficiency
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_reminders_phone ON reminders(phone_number);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_reminders_status_next ON reminders(status, next_call_at);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_call_logs_reminder ON reminder_call_logs(reminder_id);")
            
            # Migrations are handled by schema above for new setups
            conn.commit()
            logger.info("Database initialized successfully")

    def get_farmer(self, phone: str) -> Optional[Dict]:
        """Fetches a farmer's profile and their last 5 conversation summaries with phone normalization."""
        norm_phone = normalize_phone_number(phone)
        digits_only = re.sub(r"\D", "", phone or "")
        last10 = digits_only[-10:] if len(digits_only) >= 10 else None

        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            # 1. Primary lookup by normalized phone
            cursor.execute("SELECT * FROM farmers WHERE phone = ?", (norm_phone,))
            farmer = cursor.fetchone()
            
            # 2. Fallback to raw phone if different
            if not farmer and phone and phone != norm_phone:
                cursor.execute("SELECT * FROM farmers WHERE phone = ?", (phone,))
                farmer = cursor.fetchone()

            # 3. Fallback to last 10 digits match (resolves 0XXXXXXXXXX vs +91XXXXXXXXXX)
            if not farmer and last10:
                cursor.execute("SELECT * FROM farmers WHERE phone LIKE ?", (f"%{last10}",))
                farmer = cursor.fetchone()
                if farmer and farmer["phone"] != norm_phone:
                    # Migrate old key to canonical normalized format
                    try:
                        old_p = farmer["phone"]
                        cursor.execute("UPDATE farmers SET phone = ? WHERE phone = ?", (norm_phone, old_p))
                        cursor.execute("UPDATE conversations SET phone = ? WHERE phone = ?", (norm_phone, old_p))
                        cursor.execute("UPDATE farmer_crops SET phone = ? WHERE phone = ?", (norm_phone, old_p))
                        cursor.execute("UPDATE advisory_records SET phone = ? WHERE phone = ?", (norm_phone, old_p))
                        cursor.execute("UPDATE conversation_followups SET phone = ? WHERE phone = ?", (norm_phone, old_p))
                        conn.commit()
                        logger.info(f"Automatically migrated phone key {old_p} -> {norm_phone}")
                    except Exception as me:
                        logger.debug(f"Phone migration notice: {me}")

            if not farmer:
                return None
            
            target_phone = farmer["phone"]

            cursor.execute('''
                SELECT summary FROM conversations 
                WHERE phone = ? 
                ORDER BY timestamp DESC, id DESC LIMIT 5
            ''', (target_phone,))
            summaries = [row['summary'] for row in cursor.fetchall()]

            # Fetch active crops
            cursor.execute('''
                SELECT id, crop_name, acreage, sowing_date, current_stage, status 
                FROM farmer_crops 
                WHERE phone = ? AND status = 'active'
                ORDER BY id DESC
            ''', (target_phone,))
            active_crops = [dict(row) for row in cursor.fetchall()]

            # Fetch recent advisories given
            cursor.execute('''
                SELECT id, crop, topic, problem, recommendation, created_at 
                FROM advisory_records 
                WHERE phone = ? 
                ORDER BY created_at DESC LIMIT 5
            ''', (target_phone,))
            recent_advisories = [dict(row) for row in cursor.fetchall()]

            # Fetch pending follow-up commitments
            cursor.execute('''
                SELECT id, question_or_topic, promised_action, created_at 
                FROM conversation_followups 
                WHERE phone = ? AND status = 'pending'
                ORDER BY created_at DESC LIMIT 3
            ''', (target_phone,))
            pending_followups = [dict(row) for row in cursor.fetchall()]
            
            return {
                "name": farmer['name'],
                "place": farmer['place'],
                "state": farmer['state'],
                "latitude": farmer['latitude'] if 'latitude' in farmer.keys() else None,
                "longitude": farmer['longitude'] if 'longitude' in farmer.keys() else None,
                "crops": farmer['crops'],
                "acreage": farmer['acreage'] if 'acreage' in farmer.keys() else None,
                "soil_type": farmer['soil_type'] if 'soil_type' in farmer.keys() else None,
                "irrigation_type": farmer['irrigation_type'] if 'irrigation_type' in farmer.keys() else None,
                "farming_experience": farmer['farming_experience'] if 'farming_experience' in farmer.keys() else None,
                "preferred_language": farmer['preferred_language'] or 'hindi',
                "history": summaries,
                "active_crops": active_crops,
                "recent_advisories": recent_advisories,
                "pending_followups": pending_followups
            }

    def add_farmer_crop(self, phone: str, crop_name: str, acreage: float = None, sowing_date: str = "", current_stage: str = "vegetative") -> int:
        """Adds an active crop record for the farmer."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO farmer_crops (phone, crop_name, acreage, sowing_date, current_stage, status)
                VALUES (?, ?, ?, ?, ?, 'active')
            ''', (phone, crop_name.strip().title(), acreage, sowing_date, current_stage))
            crop_id = cursor.lastrowid
            
            # Also update legacy crops string in farmers table
            cursor.execute("SELECT crops FROM farmers WHERE phone = ?", (phone,))
            row = cursor.fetchone()
            existing_crops = [c.strip() for c in (row[0] or "").split(",") if c.strip()] if row else []
            if crop_name.strip().title() not in existing_crops:
                existing_crops.append(crop_name.strip().title())
                cursor.execute("UPDATE farmers SET crops = ? WHERE phone = ?", (", ".join(existing_crops), phone))
                
            conn.commit()
            logger.info(f"Added crop '{crop_name}' for farmer {phone}")
            return crop_id

    def update_crop_stage(self, crop_id: int, current_stage: str):
        """Updates the current phenological growth stage of a farmer's crop."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE farmer_crops SET current_stage = ? WHERE id = ?", (current_stage, crop_id))
            conn.commit()
            logger.info(f"Updated crop {crop_id} stage to '{current_stage}'")

    def add_advisory_record(self, phone: str, crop: str, topic: str, problem: str, recommendation: str) -> int:
        """Stores a specific advice given to the farmer for recall in future calls."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO advisory_records (phone, crop, topic, problem, recommendation)
                VALUES (?, ?, ?, ?, ?)
            ''', (phone, crop, topic, problem, recommendation))
            adv_id = cursor.lastrowid
            conn.commit()
            logger.info(f"Saved advisory record #{adv_id} for {phone}: {topic} on {crop}")
            return adv_id

    def add_followup(self, phone: str, question_or_topic: str, promised_action: str) -> int:
        """Records a pending commitment or follow-up question for the next call."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO conversation_followups (phone, question_or_topic, promised_action, status)
                VALUES (?, ?, ?, 'pending')
            ''', (phone, question_or_topic, promised_action))
            fid = cursor.lastrowid
            conn.commit()
            logger.info(f"Created follow-up #{fid} for {phone}: {question_or_topic}")
            return fid

    def resolve_followup(self, followup_id: int):
        """Marks a pending follow-up as resolved."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE conversation_followups 
                SET status = 'resolved', resolved_at = CURRENT_TIMESTAMP 
                WHERE id = ?
            ''', (followup_id,))
            conn.commit()
            logger.info(f"Resolved follow-up #{followup_id}")

    def update_farming_details(self, phone: str, acreage: float = None, soil_type: str = None, irrigation_type: str = None, experience: str = None):
        """Updates agronomic background characteristics of the farmer."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            updates = []
            params = []
            if acreage is not None:
                updates.append("acreage = ?")
                params.append(acreage)
            if soil_type:
                updates.append("soil_type = ?")
                params.append(soil_type)
            if irrigation_type:
                updates.append("irrigation_type = ?")
                params.append(irrigation_type)
            if experience:
                updates.append("farming_experience = ?")
                params.append(experience)
            if updates:
                params.append(phone)
                cursor.execute(f"UPDATE farmers SET {', '.join(updates)} WHERE phone = ?", tuple(params))
                conn.commit()
                logger.info(f"Updated farming memory for {phone}: {updates}")

    def register_farmer(self, phone: str, name: str, place: str = "", state: str = "", crops: str = "", language: str = "hindi"):
        """Creates or updates a farmer's profile"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO farmers (phone, name, place, state, crops, preferred_language)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (phone) DO UPDATE SET
                    name = EXCLUDED.name,
                    place = EXCLUDED.place,
                    state = EXCLUDED.state,
                    crops = EXCLUDED.crops,
                    preferred_language = EXCLUDED.preferred_language
            ''', (phone, name, place, state, crops, language))
            conn.commit()
            logger.info(f"Farmer {name} ({phone}) registered/updated in {place}, {state}")

    def update_farmer_location(self, phone: str, place: str, state: str = "", lat: float = None, lon: float = None):
        """Stores or updates the farmer's registered location and coordinates."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT phone, name FROM farmers WHERE phone = ?", (phone,))
            row = cursor.fetchone()
            if row:
                cursor.execute('''
                    UPDATE farmers
                    SET place = ?, state = ?, latitude = ?, longitude = ?
                    WHERE phone = ?
                ''', (place, state, lat, lon, phone))
            else:
                cursor.execute('''
                    INSERT INTO farmers (phone, name, place, state, latitude, longitude, preferred_language)
                    VALUES (?, '', ?, ?, ?, ?, 'hindi')
                ''', (phone, place, state, lat, lon))
            conn.commit()
            logger.info(f"Updated registered location for {phone}: {place}, {state} (lat: {lat}, lon: {lon})")

    def save_farmer_name(self, phone: str, name: str):
        """Saves or updates just the farmer's name, inserting a row if new."""
        clean_name = (name or "").strip().strip(".,!?:;\"' ")
        if not clean_name or clean_name.lower() in JUNK_NAME_TERMS:
            logger.info(f"Ignored invalid farmer name '{name}' for {phone}")
            return

        norm_phone = normalize_phone_number(phone)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT phone FROM farmers WHERE phone = ?", (norm_phone,))
            row = cursor.fetchone()
            if row:
                cursor.execute("UPDATE farmers SET name = ? WHERE phone = ?", (clean_name.title(), norm_phone))
            else:
                cursor.execute(
                    "INSERT INTO farmers (phone, name, place, state, crops, preferred_language) VALUES (?, ?, '', '', '', 'hindi')",
                    (norm_phone, clean_name.title())
                )
            conn.commit()
            logger.info(f"Saved farmer name: '{clean_name.title()}' for {norm_phone}")

    def update_language(self, phone: str, language: str):
        """Updates ONLY the preferred language - can be called mid-conversation"""
        norm_phone = normalize_phone_number(phone)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE farmers SET preferred_language = ? WHERE phone = ?
            ''', (language, norm_phone))
            conn.commit()
            logger.info(f"Language updated to {language} for {norm_phone}")

    def update_farmer_details(self, phone: str, name: str = None, place: str = None, state: str = None, crops: str = None):
        """Updates specific fields of a farmer's profile"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Dynamic query building
            updates = []
            params = []
            
            if name:
                updates.append("name = ?")
                params.append(name)
            if place:
                updates.append("place = ?")
                params.append(place)
            if state:
                updates.append("state = ?")
                params.append(state)
            if crops:
                updates.append("crops = ?")
                params.append(crops)
                
            if not updates:
                return # Nothing to update
                
            params.append(phone)
            query = f"UPDATE farmers SET {', '.join(updates)} WHERE phone = ?"
            
            cursor.execute(query, tuple(params))
            if cursor.rowcount == 0:
                cursor.execute(
                    "INSERT INTO farmers (phone, name, place, state, crops, preferred_language) VALUES (?, ?, ?, ?, ?, 'hindi')",
                    (phone, name or '', place or '', state or '', crops or '')
                )
            conn.commit()
            logger.info(f"Updated profile for {phone}: {updates}")

    def add_summary(self, phone: str, summary: str):
        """
        Records a new conversation summary.
        Enforces a limit of 5 conversations per farmer - oldest gets deleted.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            # Ensure farmer row exists for strict PostgreSQL foreign key constraint
            cursor.execute('''
                INSERT INTO farmers (phone, name, place, state, crops, preferred_language)
                VALUES (?, '', '', '', '', 'hindi')
                ON CONFLICT (phone) DO NOTHING
            ''', (phone,))

            # 1. Insert the new summary first
            cursor.execute('''
                INSERT INTO conversations (phone, summary)
                VALUES (?, ?)
            ''', (phone, summary))
            
            # 2. Enforce the 5-conversation limit by deleting oldest entries
            # We keep only the 5 most recent by timestamp
            cursor.execute('''
                DELETE FROM conversations 
                WHERE phone = ? AND id NOT IN (
                    SELECT id FROM conversations 
                    WHERE phone = ? 
                    ORDER BY timestamp DESC, id DESC 
                    LIMIT 5
                )
            ''', (phone, phone))
            
            conn.commit()
            logger.info(f"Summary added for {phone} (5-message limit enforced)")

    def get_all_farmers(self) -> List[Dict]:
        """Fetches all registered farmers"""
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM farmers ORDER BY registered_at DESC")
            return [dict(row) for row in cursor.fetchall()]

    def get_all_conversations(self, limit: int = 100) -> List[Dict]:
        """Fetches recent conversations with farmer details joined"""
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("""
                SELECT c.id, c.phone, c.summary, c.timestamp,
                       f.name, f.place, f.state, f.crops, f.preferred_language
                FROM conversations c
                LEFT JOIN farmers f ON c.phone = f.phone
                ORDER BY c.timestamp DESC, c.id DESC
                LIMIT ?
            """, (limit,))
            return [dict(row) for row in cursor.fetchall()]

    def get_stats(self) -> Dict:
        """Returns statistics for dashboard metrics"""
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS cnt FROM farmers")
            total_farmers = cursor.fetchone()["cnt"]

            cursor.execute("SELECT COUNT(*) AS cnt FROM conversations")
            total_conversations = cursor.fetchone()["cnt"]

            cursor.execute("""
                SELECT preferred_language, COUNT(*) AS cnt
                FROM farmers
                WHERE preferred_language IS NOT NULL AND preferred_language != ''
                GROUP BY preferred_language
                ORDER BY cnt DESC
            """)
            languages = {row["preferred_language"]: row["cnt"] for row in cursor.fetchall()}

            return {
                "total_farmers": total_farmers,
                "total_conversations": total_conversations,
                "languages": languages,
            }



# Singleton instance
db = FarmerDB()
