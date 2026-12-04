"""
database.py — طبقة الوصول إلى البيانات (Data Access Layer)
==========================================================
مسؤوليات الوحدة:

    * إنشاء الجداول والفهارس (DDL) إن لم تكن موجودة.
    * كل عمليات القراءة والكتابة في placeholders آمنة (لا دمج نصوص SQL).
    * وضع WAL + busy timeout حتى تعمل البوتات الثلاثة على الملف نفسه بأمان.
    * لا تحتوي هذه الوحدة أي منطق تيليجرام؛ تُعيد قيماً جاهزة للاستخدام.

مخطط البيانات باختصار:

    users     : المستخدمون، اللغة، النقاط، الإحالة، سجل المشاهدة
    movies    : الأعمال (فيلم/مسلسل) وبياناتها من TMDB ومعرّف منشور القناة
    episodes  : الحلقات (file_id + معرّف رسالة قناة الأرشيف + الترقيم)
    ratings   : تقييمات المستخدمين (🔥 / 👍 / 👎)
    watchlist : قوائم المستخدمين
    view_log  : سجل المشاهدات الفريدة (لعداد المشاهدات الحقيقي)
    reports   : بلاغات الأعطال
    requests  : طلبات الأعمال
    settings  : إعدادات عامة قابلة للتبديل من لوحة الأدمن
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import aiosqlite

import config

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# أدوات مساعدة للوقت
# ---------------------------------------------------------------------------
def utcnow() -> datetime:
    """اللحظة الحالية بتوقيت UTC بدونnaive timezone."""
    return datetime.now(timezone.utc)


def to_iso(value: datetime | None) -> str | None:
    """تحويل كائن datetime إلى نص ISO8601 قابل للتخزين والمقارنة نصياً."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def from_iso(value: str | None) -> datetime | None:
    """تحويل نص ISO8601 مخزَّن إلى datetime (يعيد None عند الفشل)."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def hours_from_now(hours: int) -> datetime:
    """لحظة بعد عدد محدد من الساعات."""
    return utcnow() + timedelta(hours=hours)


# ---------------------------------------------------------------------------
# مخطط قاعدة البيانات
# ---------------------------------------------------------------------------
SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id           INTEGER PRIMARY KEY,
    username          TEXT,
    full_name         TEXT,
    language          TEXT    NOT NULL DEFAULT 'ar',
    points            INTEGER NOT NULL DEFAULT 0,
    is_vip            INTEGER NOT NULL DEFAULT 0,
    vip_until         TEXT,
    referrer_id       INTEGER,
    watch_pass_until  TEXT,
    link_used_at      TEXT,
    pending_movie_code TEXT,
    pending_movie_id  INTEGER,
    pending_episode_id INTEGER,
    watch_count       INTEGER NOT NULL DEFAULT 0,
    last_movie_id     INTEGER,
    last_episode_id   INTEGER,
    is_banned         INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS movies (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    code              TEXT    NOT NULL UNIQUE,
    tmdb_id           INTEGER,
    media_type        TEXT    NOT NULL DEFAULT 'movie',
    title_ar          TEXT    NOT NULL,
    title_en          TEXT,
    year              INTEGER,
    overview          TEXT    NOT NULL DEFAULT '',
    overview_en       TEXT    NOT NULL DEFAULT '',
    poster_path       TEXT,
    backdrop_path     TEXT,
    rating            REAL    NOT NULL DEFAULT 0,
    genres            TEXT    NOT NULL DEFAULT '[]',
    runtime           INTEGER,
    total_seasons     INTEGER NOT NULL DEFAULT 0,
    total_episodes    INTEGER NOT NULL DEFAULT 0,
    view_count        INTEGER NOT NULL DEFAULT 0,
    servers           TEXT    NOT NULL DEFAULT '[]',
    custom_caption    TEXT,
    main_chat_id      INTEGER,
    main_message_id   INTEGER,
    is_published      INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS episodes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id          INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    season            INTEGER NOT NULL DEFAULT 1,
    episode           INTEGER NOT NULL DEFAULT 0,
    title             TEXT,
    quality           TEXT    NOT NULL DEFAULT '720p',
    file_id           TEXT,
    file_unique_id    TEXT,
    archive_chat_id   INTEGER,
    archive_message_id INTEGER,
    size_mb           REAL    NOT NULL DEFAULT 0,
    duration          INTEGER,
    views             INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS ratings (
    user_id           INTEGER NOT NULL,
    movie_id          INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    emoji             TEXT    NOT NULL,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL,
    PRIMARY KEY (user_id, movie_id)
);

CREATE TABLE IF NOT EXISTS watchlist (
    user_id           INTEGER NOT NULL,
    movie_id          INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    created_at        TEXT    NOT NULL,
    PRIMARY KEY (user_id, movie_id)
);

CREATE TABLE IF NOT EXISTS view_log (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL,
    movie_id          INTEGER NOT NULL,
    episode_id        INTEGER,
    created_at        TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL,
    movie_id          INTEGER,
    episode_id        INTEGER,
    text              TEXT    NOT NULL,
    status            TEXT    NOT NULL DEFAULT 'open',
    created_at        TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS requests (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL,
    text              TEXT    NOT NULL,
    category          TEXT    NOT NULL DEFAULT 'عام',
    status            TEXT    NOT NULL DEFAULT 'open',
    created_at        TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    role        TEXT    NOT NULL,
    content     TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS archive_drafts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    archive_chat_id   INTEGER NOT NULL,
    archive_message_id INTEGER NOT NULL,
    file_id           TEXT,
    file_unique_id    TEXT,
    file_name         TEXT,
    quality           TEXT    NOT NULL DEFAULT '720p',
    size_mb           REAL    NOT NULL DEFAULT 0,
    duration          INTEGER,
    season            INTEGER,
    episode           INTEGER,
    media_type        TEXT    NOT NULL DEFAULT 'movie',
    title             TEXT    NOT NULL DEFAULT '',
    title_ar          TEXT,
    year              INTEGER,
    overview          TEXT    NOT NULL DEFAULT '',
    overview_en       TEXT    NOT NULL DEFAULT '',
    poster_path       TEXT,
    backdrop_path     TEXT,
    rating            REAL    NOT NULL DEFAULT 0,
    genres            TEXT    NOT NULL DEFAULT '[]',
    runtime           INTEGER,
    total_seasons     INTEGER NOT NULL DEFAULT 0,
    total_episodes    INTEGER NOT NULL DEFAULT 0,
    tmdb_id           INTEGER,
    custom_caption    TEXT,
    status            TEXT    NOT NULL DEFAULT 'pending',
    movie_id          INTEGER,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL,
    UNIQUE (archive_chat_id, archive_message_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key               TEXT PRIMARY KEY,
    value             TEXT
);

CREATE TABLE IF NOT EXISTS diagnostics (
    key               TEXT PRIMARY KEY,
    value             TEXT,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bot_heartbeats (
    token_hash        TEXT PRIMARY KEY,
    username          TEXT,
    role              TEXT,
    pid               INTEGER,
    updated_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_episodes_movie   ON episodes(movie_id, season, episode);
CREATE INDEX IF NOT EXISTS idx_view_log_movie   ON view_log(movie_id);
CREATE INDEX IF NOT EXISTS idx_view_log_user   ON view_log(user_id, movie_id);
CREATE INDEX IF NOT EXISTS idx_ratings_movie   ON ratings(movie_id);
CREATE INDEX IF NOT EXISTS idx_reports_status  ON reports(status);
CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status);
CREATE INDEX IF NOT EXISTS idx_users_referrer  ON users(referrer_id);
CREATE INDEX IF NOT EXISTS idx_chat_history_user ON chat_history(user_id, id);
CREATE INDEX IF NOT EXISTS idx_archive_drafts_status ON archive_drafts(status, created_at);
CREATE INDEX IF NOT EXISTS idx_episodes_archive ON episodes(archive_chat_id, archive_message_id);
"""


# ---------------------------------------------------------------------------
# صنف قاعدة البيانات
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# طبقة PostgreSQL (asyncpg)
# ---------------------------------------------------------------------------
# عند ضبط متغير البيئة DATABASE_URL (بصيغة postgresql://…) يتحوّل المشروع
# إلى قاعدة PostgreSQL سحابية:
#     * تُنشأ الجداول والفهارس تلقائياً عند الإقلاع.
#     * تُحوَّل صيغ الاستعلامات تلقائياً (؟ ← $1، INSERT OR IGNORE ← ON CONFLICT).
#     * تبقى واجهة Database كما هي تماماً فلا تتأثر بقية الوحدات.

try:
    import asyncpg
except ImportError:  # pragma: no cover - مكتبة اختيارية
    asyncpg = None  # type: ignore[assignment]


# جداول تحتوي عمود «id» — يُستخدم «RETURNING id» عند الإدراج في PostgreSQL
_PG_TABLES_WITH_ID: frozenset[str] = frozenset({
    "movies",
    "episodes",
    "view_log",
    "reports",
    "requests",
    "chat_history",
    "archive_drafts",
})

# الأعمدة التي يجب أن توجد في جداولها (تُضاف تلقائياً إن كانت ناقصة)
EXPECTED_COLUMNS: dict[str, dict[str, str]] = {
    "movies": {"overview_en": "TEXT NOT NULL DEFAULT ''"},
    "users": {
        "pending_movie_code": "TEXT",
        "pending_movie_id": "BIGINT",
        "pending_episode_id": "BIGINT",
    },
}


def _split_statements(sql: str) -> list[str]:
    """تقسيم نص SQL إلى جمل منفصلة على الفاصل المنقوط (مع احترام النصوص)."""
    statements: list[str] = []
    current: list[str] = []
    in_string = False
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "'":
            if in_string and index + 1 < length and sql[index + 1] == "'":
                current.append(char)
                current.append(sql[index + 1])
                index += 2
                continue
            in_string = not in_string
            current.append(char)
        elif char == ";" and not in_string:
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(char)
        index += 1
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def _translate_ddl(statement: str) -> str:
    """
    تحويل أمر DDL من SQLite إلى ما يقابله في PostgreSQL.

        INTEGER PRIMARY KEY AUTOINCREMENT ← BIGINT GENERATED ... AS IDENTITY
        INTEGER                          ← BIGINT (معرّفات تيليجرام تتجاوز 32 بت)
        REAL                             ← DOUBLE PRECISION
        PRAGMA ...                       ← يُحذف (لا وجود له في PostgreSQL)
    """
    text = statement.strip().rstrip(";").strip()
    if not text:
        return ""
    if text.upper().startswith("PRAGMA"):
        return ""
    text = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\bINTEGER\b", "BIGINT", text, flags=re.IGNORECASE)
    text = re.sub(r"\bREAL\b", "DOUBLE PRECISION", text, flags=re.IGNORECASE)
    return text


def _rewrite_max_min(text: str) -> str:
    """
    تحويل الدالة السِكالَر في SQLite إلى نظيرتها في PostgreSQL.

        MAX(a, b) ← GREATEST(a, b)      MIN(a, b) ← LEAST(a, b)

    أما MAX(column) (دالة تجميع) فتبقى كما هي.
    """
    pattern = re.compile(r"\b(MAX|MIN)\s*\(", re.IGNORECASE)
    result: list[str] = []
    index = 0
    while True:
        match = pattern.search(text, index)
        if match is None:
            result.append(text[index:])
            break
        result.append(text[index:match.start()])

        depth = 0
        comma_at = -1
        in_string = False
        position = match.end() - 1
        while position < len(text):
            char = text[position]
            if char == "'":
                in_string = not in_string
            elif not in_string:
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                    if depth == 0:
                        break
                elif char == "," and depth == 1 and comma_at < 0:
                    comma_at = position
            position += 1

        if comma_at < 0:
            # دالة تجميع عادية (MAX(column)) — تُترك كما هي
            result.append(text[match.start():position + 1])
        else:
            name = "GREATEST" if match.group(1).upper() == "MAX" else "LEAST"
            result.append(name)
            result.append(text[match.end() - 1:position + 1])
        index = position + 1
    return "".join(result)


def _convert_placeholders(text: str) -> str:
    """تحويل علامات ? إلى $1, $2 … (أسلوب asyncpg) مع تجاهل ما داخل النصوص."""
    result: list[str] = []
    counter = 0
    in_string = False
    for char in text:
        if char == "'":
            in_string = not in_string
            result.append(char)
        elif char == "?" and not in_string:
            counter += 1
            result.append(f"${counter}")
        else:
            result.append(char)
    return "".join(result)


def _translate_query(query: str) -> str:
    """
    تحويل استعلام SQLite إلى ما يقابله في PostgreSQL.

        INSERT OR IGNORE INTO x …  ← INSERT INTO x … ON CONFLICT DO NOTHING
        IFNULL(a, b)              ← COALESCE(a, b)
        MAX(a, b) / MIN(a, b)     ← GREATEST(a, b) / LEAST(a, b)
        LIKE                       ← ILIKE (LIKE في SQLite غير حسّاسة لحالة الأحرف)
        ?                          ← $1, $2, …
    """
    text = query.strip().rstrip(";").strip()
    if not text:
        return text

    ignore_conflict = False
    if re.match(r"^INSERT\s+OR\s+IGNORE\b", text, re.IGNORECASE):
        text = re.sub(
            r"^INSERT\s+OR\s+IGNORE\s+INTO\b",
            "INSERT INTO",
            text,
            count=1,
            flags=re.IGNORECASE,
        )
        ignore_conflict = True

    text = re.sub(r"\bIFNULL\s*\(", "COALESCE(", text, flags=re.IGNORECASE)
    text = _rewrite_max_min(text)
    text = re.sub(r"\bLIKE\b", "ILIKE", text, flags=re.IGNORECASE)
    text = _convert_placeholders(text)

    if ignore_conflict:
        text = f"{text} ON CONFLICT DO NOTHING"
    return text


def _insert_table(sql: str) -> str:
    """اسم الجدول المستهدَف في أمر INSERT (بالحروف الصغيرة)."""
    match = re.match(
        r'^INSERT\s+INTO\s+"?([A-Za-z_][A-Za-z0-9_]*)"?',
        sql,
        re.IGNORECASE,
    )
    return match.group(1).lower() if match else ""


class PostgresBackend:
    """
    غلاف مبسّط حول asyncpg يوحّد الواجهة مع aiosqlite.

    كل الاستعلامات تمر عبر محوّل SQL أولاً، وتُنفَّذ على اتصال من مجمّع
    (Pool) دائم مفتوح بصلاحية الكتابة الفورية (autocommit) تماماً مثل SQLite.

    المجمّع (Connection Pool):
        * يُنشأ **مرة واحدة** عند الإقلاع في «connect()»، ويفتح اتصالين
          فوراً (min_size=2) فيبقى جاهزاً للاستخدام.
        * كل استعلام يستعير اتصالاً جاهزاً من المجمّع ويعيده بعد الانتهاء
          — بلا فتح اتصال جديد في كل مرة (وهو ما كان يُبطئ ردّ البوت).
        * statement_cache_size=0 يعطّل تخزين العبارات المُجهَّزة، وهو
          الإعداد الآمن مع PgBouncer / Supabase (transaction pooling).
        * max_size=10 يحدّ من عدد الاتصالات المفتوحة على الخادم.
    """

    # إعدادات المجمّع: اتصالات دائمة + حدّ أقصى + تعطيل ذاكرة العبارات
    POOL_MIN_SIZE = 2
    POOL_MAX_SIZE = 10
    POOL_STATEMENT_CACHE_SIZE = 0

    def __init__(self, url: str) -> None:
        self.url = url
        self._pool: Any = None

    @property
    def pool(self) -> Any:
        if self._pool is None:
            raise RuntimeError("قاعدة البيانات غير متصلة. استدعِ connect() أولاً.")
        return self._pool

    async def connect(self) -> None:
        """فتح مجمّع اتصالات PostgreSQL دائم (مرة واحدة عند الإقلاع)."""
        if asyncpg is None:
            raise RuntimeError(
                "مكتبة asyncpg غير مثبتة. ثبّتها قبل التشغيل: pip install asyncpg"
            )
        if self._pool is not None:
            # المجمّع مفتوح بالفعل — لا يُنشأ مرتين (يمنع تضخّم الاتصالات)
            return
        self._pool = await asyncpg.create_pool(
            dsn=self.url,
            min_size=self.POOL_MIN_SIZE,
            max_size=self.POOL_MAX_SIZE,
            statement_cache_size=self.POOL_STATEMENT_CACHE_SIZE,
            command_timeout=30,
        )
        logger.info(
            "تم فتح مجمّع اتصالات PostgreSQL (min=%s, max=%s)",
            self.POOL_MIN_SIZE,
            self.POOL_MAX_SIZE,
        )

    async def close(self) -> None:
        """إغلاق مجمّع الاتصالات بأمان."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def fetch(
        self, query: str, params: Sequence[Any] = ()
    ) -> list[dict[str, Any]]:
        """تنفيذ استعلام قراءة وإرجاع كل الصفوف."""
        rows = await self.pool.fetch(query, *tuple(params))
        return [dict(row) for row in rows]

    async def fetchrow(
        self, query: str, params: Sequence[Any] = ()
    ) -> dict[str, Any] | None:
        """تنفيذ استعلام قراءة وإرجاع أول صف (أو None)."""
        row = await self.pool.fetchrow(query, *tuple(params))
        return dict(row) if row is not None else None

    async def execute(self, query: str, params: Sequence[Any] = ()) -> int:
        """تنفيذ أمر كتابة وإرجاع عدد الصفوف المتأثرة."""
        status = await self.pool.execute(query, *tuple(params))
        # مثال: «UPDATE 3» أو «INSERT 0 1»
        parts = str(status).split()
        try:
            return int(parts[-1])
        except (ValueError, IndexError):
            return 0

class Database:
    """
    غلاف (Wrapper) حول SQLite غير متزامنة عبر aiosqlite.

    تُنشَئ النسخة في main.py وتُمرَّر إلى المعالجات عبر الـ Middleware.
    """

    def __init__(self, path: Path | str, url: str | None = None) -> None:
        self.path: Path = Path(path)
        self._conn: aiosqlite.Connection | None = None
        self._pg: PostgresBackend | None = None
        self._lock = asyncio.Lock()

        # رابط PostgreSQL: يُمرَّر صراحةً من الإعدادات، وإلا يُقرأ من
        # متغير البيئة DATABASE_URL عبر طبقة الإعدادات.
        if url is None:
            url = getattr(config.settings, "database_url", "") or ""
        self.url: str = (url or "").strip()
        self.is_postgres: bool = self.url.lower().startswith("postgres")

    # ------------------------------------------------------------------
    # إدارة الاتصال
    # ------------------------------------------------------------------
    async def connect(self) -> None:
        """
        فتح الاتصال وضبط إعداداته.

        PostgreSQL سحابي (عبر DATABASE_URL) أو SQLite محلي — أيّهما ضبط.
        """
        if self.is_postgres:
            self._pg = PostgresBackend(self.url)
            await self._pg.connect()
            logger.info("تم الاتصال بقاعدة البيانات PostgreSQL بنجاح")
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.execute("PRAGMA busy_timeout=10000")
        await self._conn.execute("PRAGMA foreign_keys=ON")

    async def close(self) -> None:
        """إغلاق الاتصال بأمان."""
        if self._pg is not None:
            await self._pg.close()
            self._pg = None
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def init(self) -> None:
        """إنشاء الجداول والفهارس إن لم تكن موجودة، ثم ترقية الأعمدة الناقصة."""
        if self.is_postgres:
            await self._init_postgres()
            return
        await self._conn.executescript(SCHEMA)
        await self._migrate()

    async def _init_postgres(self) -> None:
        """
        إنشاء جداول PostgreSQL وفهارسها عند الإقلاع.

        يُحوَّل مخطط SQLite نفسه إلى صيغة PostgreSQL (CREATE TABLE IF NOT
        EXISTS …) فلا حاجة لكتابة مخطط ثانٍ قد يختلف عن الأول.
        """
        if self._pg is None:
            raise RuntimeError("قاعدة البيانات غير متصلة. استدعِ connect() أولاً.")
        for statement in _split_statements(SCHEMA):
            sql = _translate_ddl(statement)
            if not sql:
                continue
            await self._pg.execute(sql)
        await self._migrate_postgres()

    async def _migrate_postgres(self) -> None:
        """إضافة الأعمدة الناقصة في جداول PostgreSQL (ADD COLUMN IF NOT EXISTS)."""
        if self._pg is None:
            raise RuntimeError("قاعدة البيانات غير متصلة. استدعِ connect() أولاً.")
        for table, columns in EXPECTED_COLUMNS.items():
            for column, definition in columns.items():
                await self._pg.execute(
                    f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS "
                    f"{column} {definition}"
                )

    async def _migrate(self) -> None:
        """
        ترقية قواعد البيانات المنشأة قبل الإصدار الحالي.

        تُفحص الأعمدة الموجودة فعلياً عبر PRAGMA table_info، ثم يُضاف
        الناقص فقط — فلا تُفقد أي بيانات حالية ولا تتكرر الأعمدة.
        """
        for table, columns in EXPECTED_COLUMNS.items():
            async with self._lock:
                async with self._conn.execute(
                    f"PRAGMA table_info({table})"
                ) as cursor:
                    rows = await cursor.fetchall()
            existing = {str(row[1]) for row in rows}
            for column, definition in columns.items():
                if column in existing:
                    continue
                async with self._lock:
                    await self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                    )
                    await self._conn.commit()
                logger.info("تمت ترقية قاعدة البيانات: أُضيف العمود %s.%s", table, column)

    # ------------------------------------------------------------------
    # أدوات تنفيذ داخلية
    # ------------------------------------------------------------------
    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("قاعدة البيانات غير متصلة. استدعِ connect() أولاً.")
        return self._conn

    async def _fetch_one(self, query: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        # PostgreSQL: بلا قفل — المجمّع يوزّع الاستعلامات على اتصالاته
        # المفتوحة بالتوازي، فالقفل هنا كان يُبطئ الرد بلا داعٍ.
        if self._pg is not None:
            return await self._pg.fetchrow(
                _translate_query(query), tuple(params)
            )
        async with self._lock:
            async with self.conn.execute(query, tuple(params)) as cursor:
                row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def _fetch_all(self, query: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        # PostgreSQL: بلا قفل (انظر _fetch_one)
        if self._pg is not None:
            return await self._pg.fetch(
                _translate_query(query), tuple(params)
            )
        async with self._lock:
            async with self.conn.execute(query, tuple(params)) as cursor:
                rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def _execute(self, query: str, params: Sequence[Any] = ()) -> int:
        """تنفيذ أمر كتابة وإرجاع عدد الصفوف المتأثرة."""
        # PostgreSQL: بلا قفل (انظر _fetch_one)
        if self._pg is not None:
            return await self._pg.execute(
                _translate_query(query), tuple(params)
            )
        async with self._lock:
            cursor = await self.conn.execute(query, tuple(params))
            await self.conn.commit()
            return cursor.rowcount

    async def _insert(self, query: str, params: Sequence[Any] = ()) -> int:
        """تنفيذ أمر إدراج وإرجاع المعرّف الجديد."""
        # PostgreSQL: بلا قفل (انظر _fetch_one)
        if self._pg is not None:
            sql = _translate_query(query)
            if _insert_table(sql) in _PG_TABLES_WITH_ID:
                row = await self._pg.fetchrow(
                    f"{sql} RETURNING id", tuple(params)
                )
                return int((row or {}).get("id") or 0)
            await self._pg.execute(sql, tuple(params))
            return 0
        async with self._lock:
            cursor = await self.conn.execute(query, tuple(params))
            await self.conn.commit()
            return int(cursor.lastrowid or 0)

    async def export_dump(self) -> dict[str, list[dict[str, Any]]]:
        """
        تصدير محتوى الجداول الرئيسية (يُستخدم في النسخ الاحتياطي).

        في وضع PostgreSQL لا يوجد ملف قاعدة بيانات محلي، فتُصدَّر الصفوف
        في صورة JSON تُرسل للأدمن.
        """
        tables = (
            "users", "movies", "episodes", "ratings", "watchlist",
            "view_log", "reports", "requests", "chat_history",
            "settings", "archive_drafts",
        )
        dump: dict[str, list[dict[str, Any]]] = {}
        for table in tables:
            dump[table] = await self._fetch_all(f"SELECT * FROM {table}")
        return dump

    # ==================================================================
    # المستخدمون
    # ==================================================================
    async def ensure_user(
        self,
        user_id: int,
        username: str | None = None,
        full_name: str | None = None,
        language: str | None = None,
    ) -> dict[str, Any]:
        """
        إنشاء سجل المستخدم إن لم يكن موجوداً، وتحديث الاسم والم.Username.
        تُعيد بيانات المستخدم دائماً.
        """
        now = to_iso(utcnow())
        existing = await self.get_user(user_id)
        if existing is None:
            await self._insert(
                """
                INSERT INTO users (user_id, username, full_name, language,
                                   points, is_vip, watch_count, is_banned,
                                   created_at, updated_at)
                VALUES (?, ?, ?, ?, 0, 0, 0, 0, ?, ?)
                """,
                (user_id, username, full_name, language or "ar", now, now),
            )
        else:
            await self._execute(
                """
                UPDATE users
                   SET username = ?, full_name = ?, updated_at = ?
                 WHERE user_id = ?
                """,
                (username, full_name, now, user_id),
            )
        user = await self.get_user(user_id)
        assert user is not None
        return user

    async def get_user(self, user_id: int) -> dict[str, Any] | None:
        return await self._fetch_one("SELECT * FROM users WHERE user_id = ?", (user_id,))

    async def get_language(self, user_id: int) -> str:
        """لغة المستخدم، مع الافتراضي "ar"."""
        row = await self._fetch_one("SELECT language FROM users WHERE user_id = ?", (user_id,))
        if not row or not row.get("language"):
            return "ar"
        return row["language"]

    async def set_language(self, user_id: int, language: str) -> None:
        await self._execute(
            "UPDATE users SET language = ?, updated_at = ? WHERE user_id = ?",
            (language, to_iso(utcnow()), user_id),
        )

    async def add_points(self, user_id: int, amount: int) -> int:
        """إضافة نقاط إلى الرصيد وإرجاع الرصيد الجديد."""
        if amount == 0:
            row = await self._fetch_one("SELECT points FROM users WHERE user_id = ?", (user_id,))
            return int(row["points"]) if row else 0
        await self._execute(
            "UPDATE users SET points = MAX(0, points + ?), updated_at = ? WHERE user_id = ?",
            (amount, to_iso(utcnow()), user_id),
        )
        row = await self._fetch_one("SELECT points FROM users WHERE user_id = ?", (user_id,))
        return int(row["points"]) if row else 0

    async def get_points(self, user_id: int) -> int:
        row = await self._fetch_one("SELECT points FROM users WHERE user_id = ?", (user_id,))
        return int(row["points"]) if row else 0

    async def set_pending_movie_code(self, user_id: int, code: str | None) -> None:
        """
        حفظ رمز العمل المطلوب》(فيلم/مسلسل) بانتظار تحقق الاشتراك.

        يُحفظ في قاعدة البيانات (لا في الذاكرة فقط) حتى لا يضيع الطلب
        إذا أُعيد تشغيل البوت بين رسالة الاشتراك وزر التحقق.
        """
        now = to_iso(utcnow())
        await self._execute(
            "UPDATE users SET pending_movie_code = ?, updated_at = ? WHERE user_id = ?",
            (code or None, now, user_id),
        )

    async def get_pending_movie_code(self, user_id: int) -> str | None:
        row = await self._fetch_one(
            "SELECT pending_movie_code FROM users WHERE user_id = ?", (user_id,)
        )
        if not row:
            return None
        value = row.get("pending_movie_code")
        return str(value) if value else None

    async def set_referrer(self, user_id: int, referrer_id: int, points: int) -> int:
        """
        ربط المستخدم بالمُحيل وتسجيل النقاط المستحقة للمُحيل.

        تعيد عدد النقاط التي مُنحت للمُحيل (0 إذا كان الربط غير صالح).
        """
        if not referrer_id or referrer_id == user_id:
            return 0
        referrer = await self.get_user(referrer_id)
        if referrer is None:
            return 0
        current = await self.get_user(user_id)
        if current and current.get("referrer_id"):
            return 0  # لا تُحتسب الإحالة مرتين
        now = to_iso(utcnow())
        await self._execute(
            """
            INSERT INTO users (user_id, referrer_id, language, points, is_vip,
                               watch_count, is_banned, created_at, updated_at)
            VALUES (?, ?, 'ar', 0, 0, 0, 0, ?, ?)
            ON CONFLICT(user_id) DO UPDATE
               SET referrer_id = excluded.referrer_id,
                   updated_at = excluded.updated_at
            """,
            (user_id, referrer_id, now, now),
        )
        return await self.add_points(referrer_id, points)

    async def count_referrals(self, user_id: int) -> int:
        row = await self._fetch_one(
            "SELECT COUNT(*) AS total FROM users WHERE referrer_id = ?", (user_id,)
        )
        return int(row["total"]) if row else 0

    async def increment_watch_count(self, user_id: int) -> int:
        """زيادة عدّاد مشاهدات المستخدم (أساس نظام الرتب)."""
        await self._execute(
            "UPDATE users SET watch_count = watch_count + 1, updated_at = ? WHERE user_id = ?",
            (to_iso(utcnow()), user_id),
        )
        row = await self._fetch_one("SELECT watch_count FROM users WHERE user_id = ?", (user_id,))
        return int(row["watch_count"]) if row else 0

    async def get_watch_count(self, user_id: int) -> int:
        row = await self._fetch_one("SELECT watch_count FROM users WHERE user_id = ?", (user_id,))
        return int(row["watch_count"]) if row else 0

    async def set_last_watched(self, user_id: int, movie_id: int, episode_id: int | None) -> None:
        """حفظ آخر حلقة شاهدها المستخدم (خاصية «أكمل المشاهدة»)."""
        await self._execute(
            "UPDATE users SET last_movie_id = ?, last_episode_id = ?, updated_at = ? WHERE user_id = ?",
            (movie_id, episode_id, to_iso(utcnow()), user_id),
        )

    async def get_last_watched(self, user_id: int) -> dict[str, Any] | None:
        """آخر مشاهدة للمستخدم مع بيانات العمل والحلقة."""
        return await self._fetch_one(
            """
            SELECT u.last_movie_id, u.last_episode_id,
                   m.title_ar, m.title_en, m.code, m.poster_path, m.media_type,
                   e.season, e.episode, e.quality, e.title AS episode_title
              FROM users u
              LEFT JOIN movies   m ON m.id = u.last_movie_id
              LEFT JOIN episodes e ON e.id = u.last_episode_id
             WHERE u.user_id = ?
            """,
            (user_id,),
        )

    async def set_banned(self, user_id: int, banned: bool) -> None:
        await self._execute(
            "UPDATE users SET is_banned = ?, updated_at = ? WHERE user_id = ?",
            (1 if banned else 0, to_iso(utcnow()), user_id),
        )

    async def is_banned(self, user_id: int) -> bool:
        row = await self._fetch_one("SELECT is_banned FROM users WHERE user_id = ?", (user_id,))
        return bool(row and row.get("is_banned"))

    # ==================================================================
    # الأعمال (أفلام ومسلسلات)
    # ==================================================================
    async def create_movie(
        self,
        *,
        code: str,
        media_type: str,
        title_ar: str,
        title_en: str | None = None,
        year: int | None = None,
        overview: str = "",
        overview_en: str = "",
        poster_path: str | None = None,
        backdrop_path: str | None = None,
        rating: float = 0.0,
        genres: Iterable[str] = (),
        runtime: int | None = None,
        total_seasons: int = 0,
        total_episodes: int = 0,
        tmdb_id: int | None = None,
        servers: Iterable[str] = (),
    ) -> int:
        """إنشاء سجل عمل جديد وإرجاع معرّفه."""
        now = to_iso(utcnow())
        return await self._insert(
            """
            INSERT INTO movies (code, tmdb_id, media_type, title_ar, title_en, year,
                                overview, overview_en, poster_path, backdrop_path,
                                rating, genres, runtime, total_seasons,
                                total_episodes, servers, is_published,
                                created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                code, tmdb_id, media_type, title_ar, title_en, year,
                overview, overview_en, poster_path, backdrop_path, float(rating),
                json.dumps(list(genres), ensure_ascii=False),
                runtime, int(total_seasons), int(total_episodes),
                json.dumps(list(servers), ensure_ascii=False),
                now, now,
            ),
        )

    async def get_movie(self, movie_id: int) -> dict[str, Any] | None:
        row = await self._fetch_one("SELECT * FROM movies WHERE id = ?", (movie_id,))
        return self._hydrate_movie(row) if row else None

    async def get_movie_by_code(self, code: str) -> dict[str, Any] | None:
        row = await self._fetch_one("SELECT * FROM movies WHERE code = ?", (code,))
        return self._hydrate_movie(row) if row else None

    async def list_movies(
        self,
        limit: int = 50,
        offset: int = 0,
        published_only: bool = True,
        media_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        قائمة الأعمال المنشورة.

        media_type يتيح تصفية النتائج (movie / tv).
        """
        query = "SELECT * FROM movies"
        params: list[Any] = []
        conditions: list[str] = []
        if published_only:
            conditions.append("is_published = 1")
        if media_type:
            conditions.append("media_type = ?")
            params.append(media_type)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([int(limit), int(offset)])
        rows = await self._fetch_all(query, params)
        return [self._hydrate_movie(row) for row in rows]

    async def search_movies(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """بحث نصي في الاسم العربي والإنجليزي."""
        pattern = f"%{query.strip()}%"
        rows = await self._fetch_all(
            """
            SELECT * FROM movies
             WHERE is_published = 1
               AND (title_ar LIKE ? OR title_en LIKE ? OR overview LIKE ?)
             ORDER BY rating DESC, view_count DESC
             LIMIT ?
            """,
            (pattern, pattern, pattern, int(limit)),
        )
        return [self._hydrate_movie(row) for row in rows]

    async def random_movie(self) -> dict[str, Any] | None:
        """اختيار عمل عشوائي من المنشورة (خاصية «ماذا أشاهد اليوم؟»)."""
        row = await self._fetch_one(
            "SELECT * FROM movies WHERE is_published = 1 ORDER BY RANDOM() LIMIT 1"
        )
        return self._hydrate_movie(row) if row else None

    async def update_movie(self, movie_id: int, **fields: Any) -> None:
        """
        تحديث حقول العمل. تُتجاهل الحقول غير المعروفة تلقائياً.

        الحقول المدعومة: title_ar, title_en, year, overview, poster_path,
        backdrop_path, rating, genres (قائمة), runtime, total_seasons,
        total_episodes, servers (قائمة), is_published, main_chat_id,
        main_message_id.
        """
        allowed = {
            "title_ar", "title_en", "year", "overview", "overview_en",
            "poster_path", "backdrop_path", "rating", "genres", "runtime",
            "total_seasons", "total_episodes", "servers", "is_published",
            "main_chat_id", "main_message_id", "tmdb_id", "custom_caption",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if isinstance(value, bool):
                # PostgreSQL لا يقبل القيم المنطقية في الأعمدة الرقمية
                value = 1 if value else 0
            if key in {"genres", "servers"} and not isinstance(value, str):
                value = json.dumps(list(value), ensure_ascii=False)
            updates[key] = value
        if not updates:
            return
        assignments = ", ".join(f"{key} = ?" for key in updates)
        params = list(updates.values())
        params.append(to_iso(utcnow()))
        params.append(movie_id)
        await self._execute(
            f"UPDATE movies SET {assignments}, updated_at = ? WHERE id = ?",
            params,
        )

    async def set_movie_main_message(self, movie_id: int, chat_id: int, message_id: int) -> None:
        """حفظ معرّف المنشور في القناة الرئيسية تمهيداً لتحديثه لاحقاً."""
        await self._execute(
            """
            UPDATE movies
               SET main_chat_id = ?, main_message_id = ?, is_published = 1, updated_at = ?
             WHERE id = ?
            """,
            (chat_id, message_id, to_iso(utcnow()), movie_id),
        )

    async def get_movie_by_main_message(self, chat_id: int, message_id: int) -> dict[str, Any] | None:
        row = await self._fetch_one(
            "SELECT * FROM movies WHERE main_chat_id = ? AND main_message_id = ?",
            (chat_id, message_id),
        )
        return self._hydrate_movie(row) if row else None

    async def count_movies(self, published_only: bool = False) -> int:
        query = "SELECT COUNT(*) AS total FROM movies"
        if published_only:
            query += " WHERE is_published = 1"
        row = await self._fetch_one(query)
        return int(row["total"]) if row else 0

    async def delete_movie(self, movie_id: int) -> None:
        await self._execute("DELETE FROM movies WHERE id = ?", (movie_id,))

    @staticmethod
    def _hydrate_movie(row: dict[str, Any]) -> dict[str, Any]:
        """تحويل حقول JSON النصية إلى قوائم بايثون."""
        movie = dict(row)
        for key in ("genres", "servers"):
            raw = movie.get(key)
            if isinstance(raw, str):
                try:
                    movie[key] = json.loads(raw)
                except (ValueError, TypeError):
                    movie[key] = []
            elif raw is None:
                movie[key] = []
        return movie

    # ==================================================================
    # الحلقات
    # ==================================================================
    async def add_episode(
        self,
        movie_id: int,
        *,
        season: int = 1,
        episode: int = 0,
        title: str | None = None,
        quality: str = "720p",
        file_id: str | None = None,
        file_unique_id: str | None = None,
        archive_chat_id: int | None = None,
        archive_message_id: int | None = None,
        size_mb: float = 0.0,
        duration: int | None = None,
    ) -> int:
        """إضافة حلقة جديدة وإرجاع معرّفها."""
        return await self._insert(
            """
            INSERT INTO episodes (movie_id, season, episode, title, quality, file_id,
                                  file_unique_id, archive_chat_id, archive_message_id,
                                  size_mb, duration, views, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                movie_id, int(season), int(episode), title, quality, file_id,
                file_unique_id, archive_chat_id, archive_message_id,
                float(size_mb), duration, to_iso(utcnow()),
            ),
        )

    async def get_episodes(self, movie_id: int) -> list[dict[str, Any]]:
        return await self._fetch_all(
            """
            SELECT * FROM episodes
             WHERE movie_id = ?
             ORDER BY season ASC, episode ASC, id ASC
            """,
            (movie_id,),
        )

    async def get_episode(self, episode_id: int) -> dict[str, Any] | None:
        return await self._fetch_one("SELECT * FROM episodes WHERE id = ?", (episode_id,))

    async def get_episode_by_number(
        self, movie_id: int, season: int, episode: int
    ) -> dict[str, Any] | None:
        return await self._fetch_one(
            "SELECT * FROM episodes WHERE movie_id = ? AND season = ? AND episode = ? ORDER BY id LIMIT 1",
            (movie_id, int(season), int(episode)),
        )

    async def get_episode_variants(
        self, movie_id: int, season: int, episode: int
    ) -> list[dict[str, Any]]:
        """
        كل النسخ المتاحة للحلقة نفسها (بجودات مختلفة).

        تُستخدم لعرض قائمة الجودات للمستخدم قبل التشغيل.
        """
        return await self._fetch_all(
            """
            SELECT * FROM episodes
             WHERE movie_id = ? AND season = ? AND episode = ?
             ORDER BY id ASC
            """,
            (movie_id, int(season), int(episode)),
        )

    async def get_last_episode(self, movie_id: int) -> dict[str, Any] | None:
        return await self._fetch_one(
            """
            SELECT * FROM episodes WHERE movie_id = ?
             ORDER BY season DESC, episode DESC, id DESC LIMIT 1
            """,
            (movie_id,),
        )

    async def next_episode_number(self, movie_id: int, season: int = 1) -> int:
        """ترقيم تلقائي: أكبر رقم حلقة موجود في الموسم + واحد."""
        row = await self._fetch_one(
            "SELECT MAX(episode) AS max_ep FROM episodes WHERE movie_id = ? AND season = ?",
            (movie_id, int(season)),
        )
        current = int(row["max_ep"]) if row and row.get("max_ep") is not None else 0
        return current + 1

    async def get_seasons(self, movie_id: int) -> list[int]:
        rows = await self._fetch_all(
            "SELECT DISTINCT season FROM episodes WHERE movie_id = ? ORDER BY season ASC",
            (movie_id,),
        )
        return [int(row["season"]) for row in rows]

    async def count_episodes(self, movie_id: int | None = None) -> int:
        if movie_id is None:
            row = await self._fetch_one("SELECT COUNT(*) AS total FROM episodes")
        else:
            row = await self._fetch_one(
                "SELECT COUNT(*) AS total FROM episodes WHERE movie_id = ?", (movie_id,)
            )
        return int(row["total"]) if row else 0

    async def increment_episode_views(self, episode_id: int) -> None:
        await self._execute(
            "UPDATE episodes SET views = views + 1 WHERE id = ?", (episode_id,)
        )

    async def delete_episode(self, episode_id: int) -> None:
        await self._execute("DELETE FROM episodes WHERE id = ?", (episode_id,))

    # ==================================================================
    # مسودات الأرشيف (الفهرسة التلقائية لقناة الأرشيف)
    # ==================================================================
    async def create_archive_draft(
        self,
        *,
        archive_chat_id: int,
        archive_message_id: int,
        file_id: str | None = None,
        file_unique_id: str | None = None,
        file_name: str | None = None,
        quality: str = "720p",
        size_mb: float = 0.0,
        duration: int | None = None,
        season: int | None = None,
        episode: int | None = None,
        media_type: str = "movie",
        title: str = "",
        title_ar: str | None = None,
        year: int | None = None,
        overview: str = "",
        overview_en: str = "",
        poster_path: str | None = None,
        backdrop_path: str | None = None,
        rating: float = 0.0,
        genres: Iterable[str] = (),
        runtime: int | None = None,
        total_seasons: int = 0,
        total_episodes: int = 0,
        tmdb_id: int | None = None,
    ) -> int:
        """
        حفظ مسودة فهرسة جديدة من قناة الأرشيف وإرجاع معرّفها.

        لا تُنشأ نسخة مكرّرة لنفس رسالة الأرشيف (قيد UNIQUE).
        """
        now = to_iso(utcnow())
        return await self._insert(
            """
            INSERT OR IGNORE INTO archive_drafts (
                archive_chat_id, archive_message_id, file_id, file_unique_id,
                file_name, quality, size_mb, duration, season, episode,
                media_type, title, title_ar, year, overview, overview_en,
                poster_path, backdrop_path, rating, genres, runtime,
                total_seasons, total_episodes, tmdb_id, status, created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                int(archive_chat_id), int(archive_message_id), file_id,
                file_unique_id, file_name, quality, float(size_mb), duration,
                season, episode, media_type, title, title_ar, year, overview,
                overview_en, poster_path, backdrop_path, float(rating),
                json.dumps(list(genres), ensure_ascii=False), runtime,
                int(total_seasons), int(total_episodes), tmdb_id, now, now,
            ),
        )

    async def get_archive_draft(self, draft_id: int) -> dict[str, Any] | None:
        """جلب مسودة بمعرّفها."""
        row = await self._fetch_one(
            "SELECT * FROM archive_drafts WHERE id = ?", (int(draft_id),)
        )
        return self._hydrate_draft(row) if row else None

    async def find_archive_draft(
        self, archive_chat_id: int, archive_message_id: int
    ) -> dict[str, Any] | None:
        """البحث عن مسودة مرتبطة برسالة في قناة الأرشيف."""
        row = await self._fetch_one(
            """
            SELECT * FROM archive_drafts
             WHERE archive_chat_id = ? AND archive_message_id = ?
            """,
            (int(archive_chat_id), int(archive_message_id)),
        )
        return self._hydrate_draft(row) if row else None

    async def list_archive_drafts(
        self,
        status: str | None = "pending",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """قائمة مسودات الأرشيف (الأحدث أولاً)."""
        query = "SELECT * FROM archive_drafts"
        params: list[Any] = []
        if status:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(int(limit))
        rows = await self._fetch_all(query, params)
        return [self._hydrate_draft(row) for row in rows]

    async def count_archive_drafts(self, status: str = "pending") -> int:
        """عدد المسودات المعلّقة."""
        row = await self._fetch_one(
            "SELECT COUNT(*) AS total FROM archive_drafts WHERE status = ?",
            (status,),
        )
        return int(row["total"]) if row else 0

    async def update_archive_draft(self, draft_id: int, **fields: Any) -> None:
        """تحديث حقول مسودة الأرشيف (تُتجاهل الحقول غير المعروفة)."""
        allowed = {
            "file_id", "file_unique_id", "file_name", "quality", "size_mb",
            "duration", "season", "episode", "media_type", "title", "title_ar", "year", "overview",
            "overview_en", "poster_path", "backdrop_path", "rating", "genres",
            "runtime", "total_seasons", "total_episodes", "tmdb_id",
            "custom_caption", "status", "movie_id",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if isinstance(value, bool):
                # PostgreSQL لا يقبل القيم المنطقية في الأعمدة الرقمية
                value = 1 if value else 0
            if key == "genres":
                value = json.dumps(list(value or []), ensure_ascii=False)
            elif key == "rating":
                value = float(value or 0)
            updates[key] = value

        if not updates:
            return

        assignments = ", ".join(f"{key} = ?" for key in updates)
        params = list(updates.values()) + [to_iso(utcnow()), int(draft_id)]
        await self._execute(
            f"UPDATE archive_drafts SET {assignments}, updated_at = ? WHERE id = ?",
            params,
        )

    async def delete_archive_draft(self, draft_id: int) -> None:
        """حذف مسودة الأرشيف."""
        await self._execute(
            "DELETE FROM archive_drafts WHERE id = ?", (int(draft_id),)
        )

    async def archive_message_has_episode(
        self, archive_chat_id: int, archive_message_id: int
    ) -> bool:
        """هل رُبطت رسالة الأرشيف بحلقة يدوياً؟ (لتفادي التكرار)."""
        row = await self._fetch_one(
            """
            SELECT id FROM episodes
             WHERE archive_chat_id = ? AND archive_message_id = ?
             LIMIT 1
            """,
            (int(archive_chat_id), int(archive_message_id)),
        )
        return row is not None


    async def find_archive_draft_by_file_unique_id(
        self, file_unique_id: str
    ) -> dict[str, Any] | None:
        """
        البحث عن مسودة سابقة بنفس معرّف الملف (file_unique_id).

        يُستعمل لمنع فهرسة الملف نفسه أكثر من مرة.
        """
        if not file_unique_id:
            return None
        row = await self._fetch_one(
            """
            SELECT * FROM archive_drafts
             WHERE file_unique_id = ?
             ORDER BY id DESC LIMIT 1
            """,
            (str(file_unique_id),),
        )
        return self._hydrate_draft(row) if row else None

    async def find_archive_draft_by_tmdb_id(
        self, tmdb_id: int
    ) -> dict[str, Any] | None:
        """
        البحث عن مسودة سابقة بنفس معرّف TMDB.

        يُستعمل لمنع تكرار نفس العمل في القناة (مثلاً حلقات المسلسل نفسه).
        """
        if not tmdb_id:
            return None
        row = await self._fetch_one(
            """
            SELECT * FROM archive_drafts
             WHERE tmdb_id = ?
             ORDER BY id DESC LIMIT 1
            """,
            (int(tmdb_id),),
        )
        return self._hydrate_draft(row) if row else None

    async def episode_exists_by_file_unique_id(self, file_unique_id: str) -> bool:
        """هل الملف مضاف مسبقاً كحلقة في أي عمل؟ (منع التكرار)"""
        if not file_unique_id:
            return False
        row = await self._fetch_one(
            "SELECT id FROM episodes WHERE file_unique_id = ? LIMIT 1",
            (str(file_unique_id),),
        )
        return row is not None

    async def published_movie_by_tmdb_id(
        self, tmdb_id: int
    ) -> dict[str, Any] | None:
        """العمل المنشور مسبقاً بنفس معرّف TMDB (منع تكرار المنشور)."""
        if not tmdb_id:
            return None
        row = await self._fetch_one(
            """
            SELECT * FROM movies
             WHERE tmdb_id = ? AND is_published = 1
             ORDER BY id DESC LIMIT 1
            """,
            (int(tmdb_id),),
        )
        return row

    async def link_archive_draft(
        self, archive_chat_id: int, archive_message_id: int
    ) -> None:
        """
        وسم المسودة المرتبطة برسالة أرشيف，已成为 مرجعاً لحلقة manual.

        Thus تختفي من قائمة «المسودات الجاهزة» حتى لا يُنشر العمل مرتين.
        """
        await self._execute(
            """
            UPDATE archive_drafts
               SET status = 'linked', updated_at = ?
             WHERE archive_chat_id = ? AND archive_message_id = ?
               AND status = 'pending'
            """,
            (to_iso(utcnow()), int(archive_chat_id), int(archive_message_id)),
        )

    @staticmethod
    def _hydrate_draft(row: dict[str, Any]) -> dict[str, Any]:
        """تحويل حقل التصنيفات النصي إلى قائمة."""
        draft = dict(row)
        raw = draft.get("genres")
        if isinstance(raw, str):
            try:
                draft["genres"] = json.loads(raw)
            except (ValueError, TypeError):
                draft["genres"] = []
        elif raw is None:
            draft["genres"] = []
        return draft

    # ==================================================================
    # التقييمات
    # ==================================================================
    async def set_rating(self, user_id: int, movie_id: int, emoji: str) -> bool:
        """
        تسجيل تقييم المستخدم. تعيد True إذا كان تقييماً جديداً،
        و False إذا كان تحديثاً لتقييم سابق.
        """
        existing = await self.get_rating(user_id, movie_id)
        now = to_iso(utcnow())
        if existing is None:
            await self._insert(
                """
                INSERT INTO ratings (user_id, movie_id, emoji, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, movie_id, emoji, now, now),
            )
            return True
        await self._execute(
            "UPDATE ratings SET emoji = ?, updated_at = ? WHERE user_id = ? AND movie_id = ?",
            (emoji, now, user_id, movie_id),
        )
        return False

    async def get_rating(self, user_id: int, movie_id: int) -> dict[str, Any] | None:
        return await self._fetch_one(
            "SELECT * FROM ratings WHERE user_id = ? AND movie_id = ?", (user_id, movie_id)
        )

    async def get_movie_rating_summary(self, movie_id: int) -> dict[str, Any]:
        """ملخّص تقييمات العمل: المجموع والعدد وتوزيع الرموز."""
        row = await self._fetch_one(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN emoji = '🔥' THEN 1 ELSE 0 END) AS fire,
                   SUM(CASE WHEN emoji = '👍' THEN 1 ELSE 0 END) AS like,
                   SUM(CASE WHEN emoji = '👎' THEN 1 ELSE 0 END) AS dislike
              FROM ratings WHERE movie_id = ?
            """,
            (movie_id,),
        )
        if not row:
            return {"total": 0, "fire": 0, "like": 0, "dislike": 0}
        return {
            "total": int(row.get("total") or 0),
            "fire": int(row.get("fire") or 0),
            "like": int(row.get("like") or 0),
            "dislike": int(row.get("dislike") or 0),
        }

    async def count_ratings(self) -> int:
        row = await self._fetch_one("SELECT COUNT(*) AS total FROM ratings")
        return int(row["total"]) if row else 0

    # ==================================================================
    # القوائم
    # ==================================================================
    async def toggle_watchlist(self, user_id: int, movie_id: int) -> bool:
        """
        التبديل بين الإضافة والحذف من قائمة المستخدم.
        تعيد True عند الإضافة و False عند الحذف.
        """
        existing = await self._fetch_one(
            "SELECT 1 AS present FROM watchlist WHERE user_id = ? AND movie_id = ?",
            (user_id, movie_id),
        )
        if existing:
            await self._execute(
                "DELETE FROM watchlist WHERE user_id = ? AND movie_id = ?", (user_id, movie_id)
            )
            return False
        await self._insert(
            "INSERT INTO watchlist (user_id, movie_id, created_at) VALUES (?, ?, ?)",
            (user_id, movie_id, to_iso(utcnow())),
        )
        return True

    async def is_in_watchlist(self, user_id: int, movie_id: int) -> bool:
        row = await self._fetch_one(
            "SELECT 1 AS present FROM watchlist WHERE user_id = ? AND movie_id = ?",
            (user_id, movie_id),
        )
        return row is not None

    async def get_watchlist(self, user_id: int) -> list[dict[str, Any]]:
        rows = await self._fetch_all(
            """
            SELECT m.* FROM watchlist w
              JOIN movies m ON m.id = w.movie_id
             WHERE w.user_id = ?
             ORDER BY w.created_at DESC
            """,
            (user_id,),
        )
        return [self._hydrate_movie(row) for row in rows]

    # ==================================================================
    # المشاهدات
    # ==================================================================
    async def register_view(self, user_id: int, movie_id: int, episode_id: int | None) -> bool:
        """
        تسجيل مشاهدة. تُحتسب المشاهدة مرة واحدة لكل (مستخدم، عمل، حلقة)
        حتى لا يتضخّم العدّاد بإعادة التشغيل المتكررة.
        تعيد True إذا كانت مشاهدة جديدة.
        """
        is_new = False
        row = await self._fetch_one(
            "SELECT 1 AS present FROM view_log WHERE user_id = ? AND movie_id = ? AND IFNULL(episode_id, -1) = IFNULL(?, -1)",
            (user_id, movie_id, episode_id),
        )
        if row is None:
            await self._insert(
                "INSERT INTO view_log (user_id, movie_id, episode_id, created_at) VALUES (?, ?, ?, ?)",
                (user_id, movie_id, episode_id, to_iso(utcnow())),
            )
            is_new = True
            await self._execute(
                "UPDATE movies SET view_count = view_count + 1, updated_at = ? WHERE id = ?",
                (to_iso(utcnow()), movie_id),
            )
        if episode_id:
            await self.increment_episode_views(episode_id)
        return is_new

    async def get_movie_views(self, movie_id: int) -> int:
        row = await self._fetch_one(
            "SELECT COUNT(*) AS total FROM view_log WHERE movie_id = ?", (movie_id,)
        )
        return int(row["total"]) if row else 0

    async def get_total_views(self) -> int:
        row = await self._fetch_one("SELECT COUNT(*) AS total FROM view_log")
        return int(row["total"]) if row else 0

    # ==================================================================
    # البلاغات والطلبات
    # ==================================================================
    async def add_report(
        self,
        user_id: int,
        text: str,
        movie_id: int | None = None,
        episode_id: int | None = None,
    ) -> int:
        return await self._insert(
            """
            INSERT INTO reports (user_id, movie_id, episode_id, text, status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
            """,
            (user_id, movie_id, episode_id, text, to_iso(utcnow())),
        )

    async def get_reports(self, limit: int = 20, only_open: bool = True) -> list[dict[str, Any]]:
        query = "SELECT * FROM reports"
        params: list[Any] = []
        if only_open:
            query += " WHERE status = 'open'"
        query += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        return await self._fetch_all(query, params)

    async def count_reports(self, only_open: bool = True) -> int:
        query = "SELECT COUNT(*) AS total FROM reports"
        if only_open:
            query += " WHERE status = 'open'"
        row = await self._fetch_one(query)
        return int(row["total"]) if row else 0

    async def close_report(self, report_id: int) -> None:
        await self._execute(
            "UPDATE reports SET status = 'closed' WHERE id = ?", (report_id,)
        )

    async def add_request(self, user_id: int, text: str, category: str = "عام") -> int:
        return await self._insert(
            """
            INSERT INTO requests (user_id, text, category, status, created_at)
            VALUES (?, ?, ?, 'open', ?)
            """,
            (user_id, text, category, to_iso(utcnow())),
        )

    async def get_requests(self, limit: int = 20, only_open: bool = True) -> list[dict[str, Any]]:
        """الطلبات الواردة — الأحدث أولاً."""
        query = "SELECT r.* FROM requests r"
        params: list[Any] = []
        if only_open:
            query += " WHERE r.status = 'open'"
        query += " ORDER BY r.id DESC LIMIT ?"
        params.append(int(limit))
        return await self._fetch_all(query, params)

    async def count_requests(self, only_open: bool = True) -> int:
        query = "SELECT COUNT(*) AS total FROM requests"
        if only_open:
            query += " WHERE status = 'open'"
        row = await self._fetch_one(query)
        return int(row["total"]) if row else 0

    async def close_request(self, request_id: int) -> None:
        await self._execute(
            "UPDATE requests SET status = 'closed' WHERE id = ?", (request_id,)
        )

    # ==================================================================
    # الإعدادات العامة
    # ==================================================================
    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = await self._fetch_one("SELECT value FROM settings WHERE key = ?", (key,))
        if not row:
            return default
        return row.get("value") if row.get("value") is not None else default

    async def set_setting(self, key: str, value: str) -> None:
        await self._execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, str(value)),
        )

    async def get_bool_setting(self, key: str, default: bool = False) -> bool:
        raw = await self.get_setting(key)
        if raw is None:
            return default
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    async def toggle_bool_setting(self, key: str, default: bool = False) -> bool:
        """تبديل إعداد منطقي وإرجاع القيمة الجديدة."""
        current = await self.get_bool_setting(key, default)
        new_value = not current
        await self.set_setting(key, "1" if new_value else "0")
        return new_value

    # ==================================================================
    # نظام الاشتراكات: المشاهدات اليومية وطلبات الدفع
    # ==================================================================
    # ==================================================================
    # سجل محادثة المساعد الذكي
    # ==================================================================
    async def add_chat_message(
        self, user_id: int, role: str, content: str
    ) -> int:
        """
        حفظ رسالة في سجل محادثة المساعد الذكي.

        يُحفظ السجل في قاعدة البيانات المشتركة، فيفهم المساعد الحوار
        المتواصل حتى بين البوتات الثلاثة وبعد إعادة التشغيل.
        """
        return await self._insert(
            """
            INSERT INTO chat_history (user_id, role, content, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (int(user_id), role, str(content), to_iso(utcnow())),
        )

    async def get_chat_history(
        self, user_id: int, limit: int = 6
    ) -> list[dict[str, Any]]:
        """
        آخر رسائل المحادثة للمستخدم (الأقدم أولاً).

        الافتراضي آخر 6 رسائل، وهي الكمية التي تُمرَّر إلى المساعد
        ليفهم سياق الحوار.
        """
        rows = await self._fetch_all(
            """
            SELECT role, content FROM chat_history
             WHERE user_id = ?
             ORDER BY id DESC
             LIMIT ?
            """,
            (int(user_id), int(limit)),
        )
        rows.reverse()
        return rows

    async def trim_chat_history(self, user_id: int, keep: int = 30) -> None:
        """الإبقاء على آخر (keep) رسالة فقط لكل مستخدم."""
        await self._execute(
            """
            DELETE FROM chat_history
             WHERE user_id = ?
               AND id NOT IN (
                   SELECT id FROM chat_history
                    WHERE user_id = ?
                    ORDER BY id DESC
                    LIMIT ?
               )
            """,
            (int(user_id), int(user_id), int(keep)),
        )

    async def clear_chat_history(self, user_id: int) -> None:
        """مسح سجل محادثة مستخدم معيّن."""
        await self._execute(
            "DELETE FROM chat_history WHERE user_id = ?", (int(user_id),)
        )

    # ==================================================================
    # نبض البوتات (للتشخيص)
    # ==================================================================
    # ==================================================================
    async def upsert_heartbeat(
        self,
        token_hash: str,
        username: str | None = None,
        role: str = "primary",
        pid: int | None = None,
    ) -> None:
        """
        تسجيل نبضة حياة البوت.

        يُستخدم في صفحة الحالة لعرض البوتات العاملة فعلياً ومتى آخر نبضة
        لها — مفيد جداً في النشر متعدد البوتات.
        """
        await self._execute(
            """
            INSERT INTO bot_heartbeats (token_hash, username, role, pid, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(token_hash) DO UPDATE SET
                username = excluded.username,
                role = excluded.role,
                pid = excluded.pid,
                updated_at = excluded.updated_at
            """,
            (token_hash, username, role, pid, to_iso(utcnow())),
        )

    async def get_heartbeats(self) -> list[dict[str, Any]]:
        """قائمة آخر نبضة لكل بوت."""
        return await self._fetch_all(
            "SELECT * FROM bot_heartbeats ORDER BY role ASC, username ASC"
        )

    async def clear_heartbeat(self, token_hash: str) -> None:
        await self._execute(
            "DELETE FROM bot_heartbeats WHERE token_hash = ?", (token_hash,)
        )

    # ==================================================================
    # التشخيص (مشارك بين العمليات)
    # ==================================================================
    async def set_diagnostic(self, key: str, value: str) -> None:
        """حفظ قيمة تشخيصية (تُعرض في صفحة الحالة)."""
        await self._execute(
            """
            INSERT INTO diagnostics (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, str(value), to_iso(utcnow())),
        )

    async def get_diagnostics(self) -> dict[str, str]:
        """كل القيم التشخيصية المحفوظة."""
        rows = await self._fetch_all("SELECT key, value FROM diagnostics")
        return {row["key"]: row.get("value") or "" for row in rows}

    # ==================================================================
    # إحصاءات عامة
    # ==================================================================
    async def get_stats(self) -> dict[str, Any]:
        """حزمة إحصاءات شاملة تُعرض في لوحة الأدمن."""
        users_row = await self._fetch_one("SELECT COUNT(*) AS total FROM users")
        points_row = await self._fetch_one("SELECT COALESCE(SUM(points), 0) AS total FROM users")
        return {
            "users": int(users_row["total"]) if users_row else 0,
            "movies": await self.count_movies(),
            "episodes": await self.count_episodes(),
            "views": await self.get_total_views(),
            "ratings": await self.count_ratings(),
            "requests": await self.count_requests(only_open=False),
            "reports": await self.count_reports(only_open=False),
            "points": int(points_row["total"]) if points_row else 0,
        }
