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
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import aiosqlite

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
    work_type         TEXT    NOT NULL DEFAULT 'movie',
    title_ar          TEXT    NOT NULL,
    title_en          TEXT,
    year              INTEGER,
    overview          TEXT    NOT NULL DEFAULT '',
    overview_en       TEXT    NOT NULL DEFAULT '',
    poster_path       TEXT,
    poster_file_id    TEXT,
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
    episode_number    INTEGER NOT NULL DEFAULT 0,
    manual_number     INTEGER NOT NULL DEFAULT 0,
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
    poster_file_id    TEXT,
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

-- سجل المنشورات المنشورة في القنوات العامة.
-- يُحفظ في ملف النسخ الاحتياطي (cinemaone.db) مع بيانات العمل ورمز
-- التشغيل (start param)، فيمكن تحديث أزرار الروابط العميقة لاحقاً
-- بلا إعادة نشر (الأمر /update_links) — مثلاً بعد استبدال البوت بتوكن جديد.
CREATE TABLE IF NOT EXISTS published_posts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id       INTEGER NOT NULL,   -- channel_id: القناة التي نُشر فيها المنشور
    message_id    INTEGER NOT NULL,   -- message_id: رقم رسالة المنشور فيها
    start_param   TEXT,               -- رمز العمل (start param) في رابط الزر
    button_text   TEXT,               -- نص الزر الأصلي (نصّه كما في المنشور)
    lang          TEXT,               -- لغة المنشور الأصلية (لنص الأزرار)
    markup_json   TEXT,               -- لوحة الأزرار كاملة (JSON) للحفاظ على الشكل
    movie_id      INTEGER,            -- العمل المرتبط بالمنشور (إن وُجد)
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (chat_id, message_id)
);

-- قائمة المراجعة اليدوية: الفيديوهات التي وصلت من اليوزربوت ولم
-- يُعثر لها على تطابق في TMDB، فتنتظر مراجعة الأدمن ونشرها يدوياً.
CREATE TABLE IF NOT EXISTS auto_review_queue (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER,
    chat_id         INTEGER,
    message_id      INTEGER,
    file_id         TEXT,
    file_unique_id  TEXT,
    file_name       TEXT,
    caption         TEXT,
    title_guess     TEXT,
    year_guess      INTEGER,
    size_mb         REAL    NOT NULL DEFAULT 0,
    duration        INTEGER,
    status          TEXT    NOT NULL DEFAULT 'pending',
    note            TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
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

-- نقاط توقف سكرابر اليوزربوت (userbot_scraper.py):
-- لكل قناة أرشيف آخر رسالة تمت معالجتها، فيكمل السحب من حيث توقّف
-- في التشغيل التالي بلا إعادة معالجة ولا تكرار.
-- النطاق 'history:daily' يُستخدم كعدّاد يومي لسقف السحب (15 فيلماً/يوم).
CREATE TABLE IF NOT EXISTS scraper_checkpoints (
    scope           TEXT PRIMARY KEY,   -- 'history:<القناة>' أو 'history:daily'
    channel         TEXT,
    last_message_id INTEGER NOT NULL DEFAULT 0,
    processed_count INTEGER NOT NULL DEFAULT 0,
    day             TEXT,               -- يوم العدّ (YYYY-MM-DD)
    day_count       INTEGER NOT NULL DEFAULT 0,
    note            TEXT,
    updated_at      TEXT NOT NULL
);

-- سجل المنشورات التي عالجها السكرابر (سواء من وضع المراقبة أو من وضع
-- الأرشيف) — يمنع إرسال نفس المنشور مرتين إلى بوت الهدف.
CREATE TABLE IF NOT EXISTS scraper_processed (
    scope       TEXT NOT NULL,
    channel     TEXT NOT NULL,
    message_id  INTEGER NOT NULL,
    title       TEXT,
    status      TEXT    NOT NULL DEFAULT 'done',
    created_at  TEXT    NOT NULL,
    PRIMARY KEY (scope, channel, message_id)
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
CREATE INDEX IF NOT EXISTS idx_auto_review_status ON auto_review_queue(status, created_at);
CREATE INDEX IF NOT EXISTS idx_episodes_archive ON episodes(archive_chat_id, archive_message_id);
CREATE INDEX IF NOT EXISTS idx_scraper_processed_status ON scraper_processed(scope, status, created_at);
"""


# ---------------------------------------------------------------------------
# صنف قاعدة البيانات
# ---------------------------------------------------------------------------
# التخزين المحلي حصرياً: SQLite غير متزامنة عبر aiosqlite (ملف cinemaone.db).
# لا يوجد أي اتصال بقاعدة بيانات خارجية — يُتجاهل DATABASE_URL تماماً،
# فكل استعلام يتم من القرص مباشرةً في أجزاء من الثانية.
# ---------------------------------------------------------------------------

# الأعمدة التي يجب أن توجد في جداولها (تُضاف تلقائياً إن كانت ناقصة)
EXPECTED_COLUMNS: dict[str, dict[str, str]] = {
    # عمود نوع العمل (فيلم/مسلسل/أنمي) — يُضاف بلا حذف أي بيانات قائمة،
    # والأعمال القديمة تبقى «فيلم» (القيمة الافتراضية).
    "movies": {
        "overview_en": "TEXT NOT NULL DEFAULT ''",
        "work_type": "TEXT NOT NULL DEFAULT 'movie'",
        # بوستر مخصّص رفعه الأدمن (file_id) — يُضاف بلا حذف أي بيانات قائمة،
        # ويأخذ الأولوية على بوستر TMDB عند العرض.
        "poster_file_id": "TEXT",
    },
    "users": {
        "pending_movie_code": "TEXT",
        "pending_movie_id": "BIGINT",
        "pending_episode_id": "BIGINT",
    },
    # عمود رقم الحلقة الحقيقي — يُضاف بلا حذف أي بيانات قائمة.
    # عمود «الرقم اليدوي» — يُضاف كذلك بأمان: يبقى صف كل حلقة قديم
    # كما هو (القيمة الافتراضية 0 = ترقيم تلقائي حسب ترتيب الإرسال).
    "episodes": {
        "episode_number": "INTEGER NOT NULL DEFAULT 0",
        "manual_number": "INTEGER NOT NULL DEFAULT 0",
    },
    # بوستر مخصّص لمسودة الأرشيف (file_id) — نفس منطق جدول movies.
    "archive_drafts": {
        "poster_file_id": "TEXT",
    },
    # لغة المنشور الأصلي — تُستخدم في إعادة بناء الأزرار القديمة عند تحديث
    # الروابط، فتبقى نصوص الأزرار كما نُشرت بلا تغيير.
    "published_posts": {
        "lang": "TEXT",
    },
}


# ---------------------------------------------------------------------------
# رقم الحلقة الحقيقي
# ---------------------------------------------------------------------------
# العمود `episode` هو العمود التاريخي، و`episode_number` هو العمود الرسمي
# الجديد. العمودان متطابقان دائماً (يكتبهما add_episode معاً)، لكن القراءة
# تفضّل `episode_number` وترجع إلى `episode` للصفوف القديمة التي لم تُرقَّم
# بعد — فلا تظهر أبداً أرقام ثابتة مثل «الحلقة 1» لكل الحلقات.
EPISODE_NUMBER_SQL = "COALESCE(NULLIF(episode_number, 0), episode)"


def episode_number_of(episode: Any) -> int:
    """
    رقم الحلقة الحقيقي من صف حلقة (dict أو Row).

    يقرأ `episode_number` أولاً، ثم `episode` القديمة. يعيد 0 إذا لم يكن
    هناك رقم محفوظ — وصفر لا يُعرض أبداً كرقم حلقة.
    """
    if episode is None:
        return 0
    getter = episode.get if hasattr(episode, "get") else lambda key: None
    for key in ("episode_number", "episode"):
        try:
            value = getter(key)
        except TypeError:  # pragma: no cover - صف غير متوقع
            value = None
        if value is None:
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number
    return 0


# ---------------------------------------------------------------------------
# نوع العمل (فيلم / مسلسل / أنمي)
# ---------------------------------------------------------------------------
# يُحفظ في العمود work_type بجدول الأعمال، وقيمته الافتراضية «فيلم»
# فتُعتبر كل الأعمال القديمة أفلاماً دون أي تعديل على بياناتها.
WORK_TYPE_MOVIE = "movie"
WORK_TYPE_SERIES = "series"
WORK_TYPE_ANIME = "anime"
WORK_TYPES: tuple[str, ...] = (WORK_TYPE_MOVIE, WORK_TYPE_SERIES, WORK_TYPE_ANIME)


def normalize_work_type(value: Any) -> str:
    """
    توحيد نوع العمل إلى إحدى القيم الثلاث: فيلم / مسلسل / أنمي.

    أي قيمة غير معروفة (أو فارغة) تُعتبر «فيلم» — وهو نفس سلوك
    الأعمال القديمة التي لا تحمل نوعاً محفوظاً.
    """
    text = str(value or "").strip().lower()
    if text in {WORK_TYPE_SERIES, "tv", "series"}:
        return WORK_TYPE_SERIES
    if text in {WORK_TYPE_ANIME, "anime"}:
        return WORK_TYPE_ANIME
    return WORK_TYPE_MOVIE


class Database:
    """
    غلاف (Wrapper) حول SQLite غير متزامنة عبر aiosqlite.

    التخزين محلي حصرياً: ملف واحد (cinemaone.db) على القرص، بلا أي اتصال
    بقاعدة بيانات خارجية. كل استعلام يُنفَّذ مباشرةً على الملف، فتبقى
    استجابة البوت في أجزاء من الثانية.

    تُنشَئ النسخة في main.py وتُمرَّر إلى المعالجات عبر الـ Middleware.
    """

    def __init__(self, path: Path | str, url: str | None = None) -> None:
        self.path: Path = Path(path)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

        # رابط قاعدة بيانات خارجي (قديم) — يُتجاهل تماماً.
        # البوت يعمل على SQLite المحلي فقط لضمان السرعة.
        if url:
            logger.warning(
                "تم تجاهل رابط قاعدة البيانات الخارجي — البوت يعمل على "
                "SQLite المحلي فقط: %s",
                self.path,
            )
        self.url: str = ""
        # دائماً False: لا يوجد وضع PostgreSQL في هذا المشروع.
        self.is_postgres: bool = False

        # مُنبّه تغييرات قاعدة البيانات (يُستخدم لجدولة النسخ الاحتياطي).
        self._mutation_listener: Callable[[str], None] | None = None

    # ------------------------------------------------------------------
    # إدارة الاتصال
    # ------------------------------------------------------------------
    async def connect(self) -> None:
        """
        فتح الاتصال وضبط إعداداته.

        SQLite محلي فقط (aiosqlite) — بلا أي اتصال خارجي.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.execute("PRAGMA busy_timeout=10000")
        await self._conn.execute("PRAGMA foreign_keys=ON")

    async def close(self) -> None:
        """إغلاق الاتصال بأمان."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def init(self) -> None:
        """إنشاء الجداول والفهارس إن لم تكن موجودة، ثم ترقية الأعمدة الناقصة."""
        await self._conn.executescript(SCHEMA)
        await self._migrate()
        await self._sync_episode_numbers()
        await self._ensure_episode_number_index()

    async def _ensure_episode_number_index(self) -> None:
        """
        فهرس رقم الحلقة الرسمي — يُنشأ بعد الترقية فقط.

        (لو أُنشئ ضمن SCHEMA لفشل على قواعد البيانات القديمة التي لا
        تملك العمود بعد، لأن executescript يسبق الترقية.)
        """
        async with self._lock:
            await self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_episodes_number
                    ON episodes(movie_id, season, episode_number)
                """
            )
            await self._conn.commit()

    async def _sync_episode_numbers(self) -> None:
        """
        مزامنة عمود `episode_number` مع العمود التاريخي `episode`.

        تُنفَّذ بعد كل ترقية: تنسخ أرقام الحلقات المحفوظة إلى العمود الجديد
        فقط حين يكون فارغاً — بلا حذف أو تعديل لأي رقم قائم، فتبقى البيانات
        القديمة كما هي تماماً وتقرأ الطبقات العليا الرقم الصحيح مباشرةً.
        """
        async with self._lock:
            await self._conn.execute(
                """
                UPDATE episodes
                   SET episode_number = episode
                 WHERE COALESCE(episode_number, 0) = 0
                   AND COALESCE(episode, 0) > 0
                """
            )
            await self._conn.commit()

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
        async with self._lock:
            async with self.conn.execute(query, tuple(params)) as cursor:
                row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def _fetch_all(self, query: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        async with self._lock:
            async with self.conn.execute(query, tuple(params)) as cursor:
                rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def _execute(self, query: str, params: Sequence[Any] = ()) -> int:
        """تنفيذ أمر كتابة وإرجاع عدد الصفوف المتأثرة."""
        async with self._lock:
            cursor = await self.conn.execute(query, tuple(params))
            await self.conn.commit()
            return cursor.rowcount

    async def _insert(self, query: str, params: Sequence[Any] = ()) -> int:
        """تنفيذ أمر إدراج وإرجاع المعرّف الجديد."""
        async with self._lock:
            cursor = await self.conn.execute(query, tuple(params))
            await self.conn.commit()
            return int(cursor.lastrowid or 0)

    # ------------------------------------------------------------------
    # مُنبّه تغييرات قاعدة البيانات (للنسخ الاحتياطي التلقائي)
    # ------------------------------------------------------------------
    def set_mutation_listener(
        self, listener: Callable[[str], None] | None
    ) -> None:
        """
        تسجيل دالة تُستدعى عند أي تغيير مهم في البيانات.

        تُستدعى بـ«movie» أو «episode» أو «settings»، وهي مسؤولة عن
        جدولة النسخة الاحتياطية (مع debounce) دون أن تتأخر أي عملية.
        """
        self._mutation_listener = listener

    def _notify_mutation(self, kind: str) -> None:
        """إبلاغ مُنبّه التغييرات (مع تجاهل أي خطأ في المُستقبِل)."""
        listener = self._mutation_listener
        if listener is None:
            return
        try:
            listener(kind)
        except Exception as exc:  # pragma: no cover - المستقبِل اختياري
            logger.warning("تعذّر إبلاغ مُنبّه تغييرات قاعدة البيانات: %s", exc)

    async def export_dump(self) -> dict[str, list[dict[str, Any]]]:
        """
        تصدير محتوى الجداول الرئيسية (يُستخدم في النسخ الاحتياطي النصّي).

        النسخة الأساسية الآن ملف SQLite (cinemaone.db) يُرفع كما هو،
        وهذه الدالة تبقى كخطة بديلة (JSON) عند تعذّر نسخ الملف.
        """
        tables = (
            "users", "movies", "episodes", "ratings", "watchlist",
            "view_log", "reports", "requests", "chat_history",
            "settings", "archive_drafts", "published_posts",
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
        """
        حفظ آخر حلقة شاهدها المستخدم (خاصية «متابعة المشاهدة»).

        يُنشأ سجل المستخدم إن لم يكن موجوداً، فلا تضيع آخر مشاهدة
        لمستخدم لم يضغط /start بعد. لا تُحذف أي بيانات.
        """
        await self.ensure_user(user_id)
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
                   e.season, e.episode, e.episode_number, e.quality,
                   e.title AS episode_title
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
        poster_file_id: str | None = None,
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
        movie_id = await self._insert(
            """
            INSERT INTO movies (code, tmdb_id, media_type, title_ar, title_en, year,
                                overview, overview_en, poster_path, poster_file_id,
                                backdrop_path, rating, genres, runtime, total_seasons,
                                total_episodes, servers, is_published,
                                created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                code, tmdb_id, media_type, title_ar, title_en, year,
                overview, overview_en, poster_path, poster_file_id,
                backdrop_path, float(rating),
                json.dumps(list(genres), ensure_ascii=False),
                runtime, int(total_seasons), int(total_episodes),
                json.dumps(list(servers), ensure_ascii=False),
                now, now,
            ),
        )
        # إضافة عمل جديد → تُجدوَل نسخة احتياطية (debounce)
        self._notify_mutation("movie")
        return movie_id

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

    async def list_top_rated(self, limit: int = 10) -> list[dict[str, Any]]:
        """
        الأعمال المنشورة الأعلى تقييماً (لزر «🔥 الأعلى تقييماً»).

        تُرتَّب تنازلياً حسب تقييم TMDB ثم حسب عدد المشاهدات. قراءة
        فقط — لا تُغيّر أي بيانات.
        """
        rows = await self._fetch_all(
            """
            SELECT * FROM movies
             WHERE is_published = 1
             ORDER BY rating DESC, view_count DESC, id DESC
             LIMIT ?
            """,
            (int(limit),),
        )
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
        poster_file_id, backdrop_path, rating, genres (قائمة), runtime,
        total_seasons, total_episodes, servers (قائمة), is_published,
        main_chat_id, main_message_id.
        """
        allowed = {
            "title_ar", "title_en", "year", "overview", "overview_en",
            "poster_path", "poster_file_id", "backdrop_path", "rating", "genres", "runtime",
            "total_seasons", "total_episodes", "servers", "is_published",
            "main_chat_id", "main_message_id", "tmdb_id", "custom_caption",
            "work_type", "media_type",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if isinstance(value, bool):
                # SQLite: القيم المنطقية تُخزَّن كأعداد (0/1)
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
        # تعديل/نشر عمل → تُجدوَل نسخة احتياطية (debounce)
        self._notify_mutation("movie")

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

    async def set_movie_work_type(self, movie_id: int, work_type: str) -> str:
        """
        حفظ نوع العمل (فيلم/مسلسل/أنمي) وإرجاع القيمة المحفوظة.

        يُوحَّد النوع أولاً (فهي القيم المعروفة فقط)، فتُحفظ الأنواع
        القديمة أو المجهولة على أنها «فيلم» — بلا حذف لأي بيانات قائمة.
        """
        value = normalize_work_type(work_type)
        await self._execute(
            """
            UPDATE movies SET work_type = ?, updated_at = ? WHERE id = ?
            """,
            (value, to_iso(utcnow()), int(movie_id)),
        )
        self._notify_mutation("movie")
        return value

    async def get_movie_by_main_message(self, chat_id: int, message_id: int) -> dict[str, Any] | None:
        row = await self._fetch_one(
            "SELECT * FROM movies WHERE main_chat_id = ? AND main_message_id = ?",
            (chat_id, message_id),
        )
        return self._hydrate_movie(row) if row else None

    async def count_movies(
        self,
        published_only: bool = False,
        media_type: str | None = None,
    ) -> int:
        """
        عدد الأعمال.

        media_type يتيح تصفية النتائج (movie / tv) — يُستعمل في قائمة
        «📺 المسلسلات» التي كان 호출ها يرمي خطأ TypeError.
        """
        query = "SELECT COUNT(*) AS total FROM movies"
        conditions: list[str] = []
        params: list[Any] = []
        if published_only:
            conditions.append("is_published = 1")
        if media_type:
            conditions.append("media_type = ?")
            params.append(media_type)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        row = await self._fetch_one(query, params)
        return int(row["total"]) if row else 0

    async def delete_movie(self, movie_id: int) -> None:
        await self._execute("DELETE FROM movies WHERE id = ?", (movie_id,))
        self._notify_mutation("movie")

    async def delete_movie_with_episodes(self, movie_id: int) -> dict[str, Any]:
        """
        حذف عمل وكل ما يتعلق به: الحلقات والتقييمات وقوائم المشاهدة
        وسجل المشاهدات.

        تُحذف الحلقات والصفوف المرتبطة صراحةً (لا اعتماداً على
        ON DELETE CASCADE وحده) حتى يبقى الحذف مضموناً مهما كانت حالة
        مفاتيح الأجنبية في الاتصال، وبلا المساس بأي عمل آخر.

        تعيد قاموساً فيه:
            deleted   : هل حُذف العمل فعلاً
            episodes  : عدد الحلقات المحذوفة
            movie     : بيانات العمل قبل الحذف
            chat_id   : معرّف قناة المنشور (main_chat_id)
            message_id: رقم رسالة المنشور (main_message_id)
        """
        movie = await self.get_movie(movie_id)
        if movie is None:
            return {
                "deleted": False,
                "episodes": 0,
                "movie": None,
                "chat_id": None,
                "message_id": None,
            }

        async with self._lock:
            cursor = await self.conn.execute(
                "DELETE FROM episodes WHERE movie_id = ?", (int(movie_id),)
            )
            episodes = cursor.rowcount or 0
            await self.conn.execute(
                "DELETE FROM ratings WHERE movie_id = ?", (int(movie_id),)
            )
            await self.conn.execute(
                "DELETE FROM watchlist WHERE movie_id = ?", (int(movie_id),)
            )
            await self.conn.execute(
                "DELETE FROM view_log WHERE movie_id = ?", (int(movie_id),)
            )
            await self.conn.execute(
                "DELETE FROM movies WHERE id = ?", (int(movie_id),)
            )
            await self.conn.commit()

        # إبلاغ مُنبّه التغييرات ⇒ تتحدّث النسخة الاحتياطية التلقائية
        self._notify_mutation("movie")

        return {
            "deleted": True,
            "episodes": int(episodes),
            "movie": movie,
            "chat_id": movie.get("main_chat_id"),
            "message_id": movie.get("main_message_id"),
        }

    def notify_mutation(self, kind: str = "movie") -> None:
        """
        إبلاغ مُنبّه تغييرات قاعدة البيانات (واجهة عامة).

        يُستدعى بعد العمليات الكبيرة (مثل حذف عمل) لتحديث النسخة
        الاحتياطية التلقائية فوراً بدل انتظار الموعد الدوري.
        """
        self._notify_mutation(kind)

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
        episode_number: int | None = None,
        title: str | None = None,
        quality: str = "720p",
        file_id: str | None = None,
        file_unique_id: str | None = None,
        archive_chat_id: int | None = None,
        archive_message_id: int | None = None,
        size_mb: float = 0.0,
        duration: int | None = None,
        manual_number: int = 0,
    ) -> int:
        """
        إضافة حلقة جديدة وإرجاع معرّفها.

        رقم الحلقة يُكتب في العمودين `episode_number` (العمود الرسمي الجديد)
        و`episode` (العمود التاريخي) معاً — فلا تختلف القيمتان أبداً،
        وتبقى الاستعلامات القديمة على `episode` صحيحة.

        `manual_number` = 1 إذا كان الرقم قد حُدّد يدوياً (من نص الحلقة أو
        بتعديل الأدمن) — إشارة للعرض فقط، ولا تؤثر في الترقيم التلقائي.
        """
        number = int(episode_number) if episode_number is not None else int(episode)
        episode_id = await self._insert(
            """
            INSERT INTO episodes (movie_id, season, episode, episode_number, manual_number,
                                  title, quality, file_id, file_unique_id,
                                  archive_chat_id, archive_message_id,
                                  size_mb, duration, views, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                movie_id, int(season), number, number, 1 if int(manual_number) else 0,
                title, quality, file_id, file_unique_id,
                archive_chat_id, archive_message_id,
                float(size_mb), duration, to_iso(utcnow()),
            ),
        )
        # إضافة حلقة → تُجدوَل نسخة احتياطية (debounce)
        self._notify_mutation("episode")
        return episode_id

    async def get_episodes(self, movie_id: int) -> list[dict[str, Any]]:
        return await self._fetch_all(
            f"""
            SELECT * FROM episodes
             WHERE movie_id = ?
             ORDER BY season ASC, {EPISODE_NUMBER_SQL} ASC, id ASC
            """,
            (movie_id,),
        )

    async def get_episode(self, episode_id: int) -> dict[str, Any] | None:
        return await self._fetch_one("SELECT * FROM episodes WHERE id = ?", (episode_id,))

    async def get_episode_by_number(
        self, movie_id: int, season: int, episode: int
    ) -> dict[str, Any] | None:
        return await self._fetch_one(
            f"""
            SELECT * FROM episodes
             WHERE movie_id = ? AND season = ? AND {EPISODE_NUMBER_SQL} = ?
             ORDER BY id LIMIT 1
            """,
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
            f"""
            SELECT * FROM episodes
             WHERE movie_id = ? AND season = ? AND {EPISODE_NUMBER_SQL} = ?
             ORDER BY id ASC
            """,
            (movie_id, int(season), int(episode)),
        )

    async def get_last_episode(self, movie_id: int) -> dict[str, Any] | None:
        return await self._fetch_one(
            f"""
            SELECT * FROM episodes WHERE movie_id = ?
             ORDER BY season DESC, {EPISODE_NUMBER_SQL} DESC, id DESC LIMIT 1
            """,
            (movie_id,),
        )

    async def last_episode_number(self, movie_id: int, season: int) -> int:
        """
        رقم آخر حلقة محفوظة في الموسم المعيّن (0 إن لم توجد حلقات).

        هذا هو المصدر الوحيد لترقيم الحلقات التلقائي: الرقم التالي =
        آخر حلقة محفوظة في نفس الموسم + واحد — بلا أي رقم ثابت مسبق.
        """
        row = await self._fetch_one(
            f"""
            SELECT MAX({EPISODE_NUMBER_SQL}) AS max_ep
              FROM episodes WHERE movie_id = ? AND season = ?
            """,
            (movie_id, int(season)),
        )
        current = int(row["max_ep"]) if row and row.get("max_ep") is not None else 0
        return current if current > 0 else 0

    async def next_episode_number(self, movie_id: int, season: int) -> int:
        """
        ترقيم تلقائي: آخر حلقة محفوظة في الموسم + واحد.

        لا يوجد أي رقم ثابت هنا — الرقم يُشتق من آخر حلقة محفوظة فعلاً
        في نفس الموسم، فترقيم الحلقات يتبع ما هو محفوظ في القاعدة.
        """
        return await self.last_episode_number(movie_id, season) + 1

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
        self._notify_mutation("episode")

    async def get_last_episode_of_season(
        self, movie_id: int, season: int
    ) -> dict[str, Any] | None:
        """
        آخر حلقة محفوظة في الموسم المعيّن (الأعلى رقماً ثم الأحدث إيداعاً).

        تُستعمل في زر «حذف آخر حلقة» داخل وضع تجهيز الحلقات.
        """
        return await self._fetch_one(
            f"""
            SELECT * FROM episodes
             WHERE movie_id = ? AND season = ?
             ORDER BY {EPISODE_NUMBER_SQL} DESC, id DESC
             LIMIT 1
            """,
            (int(movie_id), int(season)),
        )

    async def update_episode_number(
        self,
        episode_id: int,
        number: int,
        *,
        season: int | None = None,
        manual: bool = True,
    ) -> None:
        """
        تعديل رقم حلقة محفوظة.

        يُكتب الرقم الجديد في العمودين `episode_number` و`episode` معاً
        (يبقيان متطابقين دائماً)، ويُحدَّث الموسم إن مُرِّر.

        `manual` = True يسجّل أن الرقم حُدّد يدوياً (يظهر بعلامة ✏️ في
        المعاينة) — وهو للعرض فقط ولا يغيّر منطق الترقيم التلقائي.

        لا تُحذف أي بيانات هنا: التحديث يغيّر رقم الحلقة فقط.
        """
        value = int(number)
        if value <= 0:
            raise ValueError("رقم الحلقة يجب أن يكون أكبر من صفر.")
        if season is None:
            await self._execute(
                """
                UPDATE episodes
                   SET episode_number = ?, episode = ?, manual_number = ?
                 WHERE id = ?
                """,
                (value, value, 1 if manual else 0, int(episode_id)),
            )
        else:
            await self._execute(
                """
                UPDATE episodes
                   SET episode_number = ?, episode = ?, season = ?, manual_number = ?
                 WHERE id = ?
                """,
                (value, value, int(season), 1 if manual else 0, int(episode_id)),
            )
        self._notify_mutation("episode")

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
            "overview_en", "poster_path", "poster_file_id", "backdrop_path",
            "rating", "genres", "runtime", "total_seasons", "total_episodes",
            "tmdb_id", "custom_caption", "status", "movie_id",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if isinstance(value, bool):
                # SQLite: القيم المنطقية تُخزَّن كأعداد (0/1)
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

    # ==================================================================
    # سجل المنشورات المنشورة (لتحديث روابط الأزرار لاحقاً)
    # ==================================================================
    async def save_published_post(
        self,
        chat_id: int,
        message_id: int,
        *,
        start_param: str | None = None,
        button_text: str | None = None,
        lang: str | None = None,
        markup_json: str | None = None,
        movie_id: int | None = None,
    ) -> int:
        """
        تسجيل منشور في القناة (channel_id + message_id + نص الزر).

        تُحفظ البيانات في قاعدة البيانات، فتكون ضمن ملف النسخ الاحتياطي
        (cinemaone.db) مع بيانات العمل ورمز التشغيل (start param)، فيمكن
        تحديث أزرار الروابط العميقة لاحقاً بلا إعادة نشر.

        تُحدَّث السجلات المكرّرة (نفس الرسالة) بدل تكرارها.
        """
        now = to_iso(utcnow())
        await self._execute(
            """
            INSERT INTO published_posts (
                chat_id, message_id, start_param, button_text,
                lang, markup_json, movie_id, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, message_id) DO UPDATE SET
                start_param = excluded.start_param,
                button_text = excluded.button_text,
                lang = excluded.lang,
                markup_json = excluded.markup_json,
                movie_id = excluded.movie_id,
                updated_at = excluded.updated_at
            """,
            (
                int(chat_id), int(message_id), start_param or None,
                button_text or None, lang or None, markup_json or None,
                int(movie_id) if movie_id else None, now, now,
            ),
        )
        self._notify_mutation("movie")
        row = await self._fetch_one(
            "SELECT id FROM published_posts WHERE chat_id = ? AND message_id = ?",
            (int(chat_id), int(message_id)),
        )
        return int(row["id"]) if row else 0

    async def list_published_posts(self) -> list[dict[str, Any]]:
        """قائمة المنشورات المحفوظة (الأقدم أولاً) لتحديث روابطها."""
        rows = await self._fetch_all(
            "SELECT * FROM published_posts ORDER BY id"
        )
        return [dict(row) for row in rows]

    async def count_published_posts(self) -> int:
        """عدد المنشورات المحفوظة."""
        row = await self._fetch_one(
            "SELECT COUNT(*) AS total FROM published_posts"
        )
        return int(row["total"]) if row else 0

    async def delete_published_post(self, chat_id: int, message_id: int) -> None:
        """حذف منشور من السجل (بعد حذف رسالته من القناة)."""
        await self._execute(
            "DELETE FROM published_posts WHERE chat_id = ? AND message_id = ?",
            (int(chat_id), int(message_id)),
        )

    async def published_post_for_tmdb_id(
        self, tmdb_id: int
    ) -> dict[str, Any] | None:
        """
        منشور سابق مرتبط بعمل بنفس معرّف TMDB.

        تُستخدم لمنع تكرار النشر التلقائي: إن وُجد صف في
        published_posts joined مع movies بنفس tmdb_id فالك العمل
        منشور بالفعل ولا يجوز نشره مرة أخرى.
        """
        if not tmdb_id:
            return None
        row = await self._fetch_one(
            """
            SELECT p.* FROM published_posts p
              JOIN movies m ON m.id = p.movie_id
             WHERE m.tmdb_id = ?
             ORDER BY p.id DESC LIMIT 1
            """,
            (int(tmdb_id),),
        )
        return dict(row) if row else None

    async def published_post_for_movie_id(
        self, movie_id: int
    ) -> dict[str, Any] | None:
        """منشور مرتبط بعمل معيّن (لمنع تكرار النشر للحالة نفسها)."""
        if not movie_id:
            return None
        row = await self._fetch_one(
            """
            SELECT * FROM published_posts
             WHERE movie_id = ?
             ORDER BY id DESC LIMIT 1
            """,
            (int(movie_id),),
        )
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # قائمة المراجعة اليدوية (النشر التلقائي)
    # ------------------------------------------------------------------
    async def add_auto_review_item(
        self,
        *,
        user_id: int | None = None,
        chat_id: int | None = None,
        message_id: int | None = None,
        file_id: str | None = None,
        file_unique_id: str | None = None,
        file_name: str | None = None,
        caption: str | None = None,
        title_guess: str | None = None,
        year_guess: int | None = None,
        size_mb: float = 0.0,
        duration: int | None = None,
        note: str | None = None,
    ) -> int:
        """حفظ ملف بلا تطابق في قائمة المراجعة اليدوية."""
        now = to_iso(utcnow())
        item_id = await self._insert(
            """
            INSERT INTO auto_review_queue (
                user_id, chat_id, message_id, file_id, file_unique_id,
                file_name, caption, title_guess, year_guess,
                size_mb, duration, status, note, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
            """,
            (
                int(user_id) if user_id else None,
                int(chat_id) if chat_id else None,
                int(message_id) if message_id else None,
                file_id or None,
                file_unique_id or None,
                file_name or None,
                caption or None,
                title_guess or None,
                int(year_guess) if year_guess else None,
                float(size_mb or 0.0),
                int(duration) if duration else None,
                note or None,
                now, now,
            ),
        )
        self._notify_mutation("auto_review")
        return item_id

    async def list_auto_review_items(
        self,
        status: str = "pending",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """عناصر قائمة المراجعة اليدوية (الأحدث أولاً)."""
        rows = await self._fetch_all(
            """
            SELECT * FROM auto_review_queue
             WHERE status = ?
             ORDER BY id DESC LIMIT ?
            """,
            (str(status or "pending"), int(limit)),
        )
        return [dict(row) for row in rows]

    async def count_auto_review_items(self, status: str = "pending") -> int:
        """عدد عناصر قائمة المراجعة اليدوية."""
        row = await self._fetch_one(
            "SELECT COUNT(*) AS total FROM auto_review_queue WHERE status = ?",
            (str(status or "pending"),),
        )
        return int(row["total"]) if row else 0

    async def get_auto_review_item(self, item_id: int) -> dict[str, Any] | None:
        """عنصر واحد من قائمة المراجعة اليدوية."""
        row = await self._fetch_one(
            "SELECT * FROM auto_review_queue WHERE id = ?",
            (int(item_id),),
        )
        return dict(row) if row else None

    async def set_auto_review_status(
        self,
        item_id: int,
        status: str,
        note: str | None = None,
    ) -> None:
        """تحديث حالة عنصر المراجعة (pending / published / skipped)."""
        await self._execute(
            """
            UPDATE auto_review_queue
               SET status = ?, note = COALESCE(?, note), updated_at = ?
             WHERE id = ?
            """,
            (str(status), note, to_iso(utcnow()), int(item_id)),
        )
        self._notify_mutation("auto_review")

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
        # تعديل إعدادات → تُجدوَل نسخة احتياطية (debounce)
        self._notify_mutation("settings")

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

    # ==================================================================
    # سكرابر اليوزربوت (نقاط التوقف وسجل المعالجة)
    # ==================================================================
    # يستخدمها userbot_scraper.py فقط:
    #   * scraper_checkpoints : نقطة التوقف لكل قناة (آخر رسالة معالجة)
    #                          + عدّاد السقف اليومي.
    #   * scraper_processed   : سجل المنشورات المعالجة (منع التكرار).
    # ==================================================================
    async def get_scraper_checkpoint(self, scope: str) -> dict[str, Any] | None:
        """صف نقطة التوقف لمجال معيّن (مثلاً 'history:@my_channel')."""
        return await self._fetch_one(
            "SELECT * FROM scraper_checkpoints WHERE scope = ?", (scope,)
        )

    async def set_scraper_checkpoint(
        self,
        scope: str,
        *,
        channel: str | None = None,
        last_message_id: int | None = None,
        processed_count: int | None = None,
        note: str | None = None,
    ) -> None:
        """
        حفظ/تحديث نقطة التوقف.

        القيم المُمرّرة بـ None لا تُغيّر الموجود (تُترك كما هي)،
        فالعناصر المرجعية None تعني «بلا تغيير».
        """
        await self._execute(
            """
            INSERT INTO scraper_checkpoints
                (scope, channel, last_message_id, processed_count, note, updated_at)
            VALUES (?, ?, COALESCE(?, 0), COALESCE(?, 0), ?, ?)
            ON CONFLICT(scope) DO UPDATE SET
                channel = COALESCE(excluded.channel, scraper_checkpoints.channel),
                last_message_id = CASE WHEN ? IS NULL
                                       THEN scraper_checkpoints.last_message_id
                                       ELSE excluded.last_message_id END,
                processed_count = CASE WHEN ? IS NULL
                                       THEN scraper_checkpoints.processed_count
                                       ELSE excluded.processed_count END,
                note = COALESCE(excluded.note, scraper_checkpoints.note),
                updated_at = excluded.updated_at
            """,
            (
                scope,
                channel,
                last_message_id,
                processed_count,
                note,
                to_iso(utcnow()),
                last_message_id,
                processed_count,
            ),
        )

    async def get_scraper_daily_count(self, scope: str, day: str) -> int:
        """عدد ما سُجّل اليوم في هذا النطاق (صفر إن كان يوماً مختلفاً)."""
        row = await self._fetch_one(
            "SELECT day, day_count FROM scraper_checkpoints WHERE scope = ?", (scope,)
        )
        if not row or (row.get("day") or "") != day:
            return 0
        return int(row.get("day_count") or 0)

    async def bump_scraper_daily(self, scope: str, day: str) -> int:
        """زيادة عدّاد اليوم (يعيد العدد الجديد). تغيّر اليوم ⇒ يبدأ من 1."""
        await self._execute(
            """
            INSERT INTO scraper_checkpoints (scope, day, day_count, updated_at)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(scope) DO UPDATE SET
                day_count = CASE WHEN scraper_checkpoints.day = excluded.day
                                 THEN scraper_checkpoints.day_count + 1
                                 ELSE 1 END,
                day = excluded.day,
                updated_at = excluded.updated_at
            """,
            (scope, day, to_iso(utcnow())),
        )
        row = await self._fetch_one(
            "SELECT day_count FROM scraper_checkpoints WHERE scope = ?", (scope,)
        )
        return int(row["day_count"]) if row else 1

    async def reserve_scraper_slot(self, scope: str, day: str, limit: int) -> bool:
        """
        حجز «مقعد» ضمن السقف اليومي.

        يعيد True إن كان العدّ أقل من الحد (وعندها يزيد العدّاد)،
        وFalse إن بلغ الحد — فلا يُرسل شيء اليوم.
        """
        current = await self.get_scraper_daily_count(scope, day)
        if current >= limit:
            return False
        await self.bump_scraper_daily(scope, day)
        return True

    async def mark_scraper_processed(
        self,
        scope: str,
        channel: str,
        message_id: int,
        *,
        title: str | None = None,
        status: str = "done",
    ) -> bool:
        """
        تسجيل رسالة تمت معالجتها.

        يعيد True إن كانت جديدة، وFalse إن كانت مسجّلة مسبقاً
        (وهو ما يمنع إرسال نفس المنشور مرتين).
        """
        async with self._lock:
            cursor = await self.conn.execute(
                """
                INSERT OR IGNORE INTO scraper_processed
                    (scope, channel, message_id, title, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    scope,
                    channel,
                    int(message_id),
                    (title or "")[:200] or None,
                    status,
                    to_iso(utcnow()),
                ),
            )
            await self.conn.commit()
            return int(cursor.rowcount or 0) > 0

    async def is_scraper_processed(
        self, scope: str, channel: str, message_id: int
    ) -> bool:
        """هل سبق تسجيل هذه الرسالة كمعالجة؟"""
        row = await self._fetch_one(
            "SELECT 1 AS x FROM scraper_processed "
            "WHERE scope = ? AND channel = ? AND message_id = ?",
            (scope, channel, int(message_id)),
        )
        return row is not None

    async def get_scraper_processed_status(
        self, scope: str, channel: str, message_id: int
    ) -> str | None:
        """حالة المعالجة المحفوظة لرسالة (None إن لم تُعالَج)."""
        row = await self._fetch_one(
            "SELECT status FROM scraper_processed "
            "WHERE scope = ? AND channel = ? AND message_id = ?",
            (scope, channel, int(message_id)),
        )
        return row.get("status") if row else None

    async def count_scraper_processed(
        self, scope: str | None = None, status: str | None = None
    ) -> int:
        """عدد المنشورات المعالجة (اختيارياً مفلترة بالنطاق أو الحالة)."""
        clauses: list[str] = []
        params: list[Any] = []
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        row = await self._fetch_one(
            f"SELECT COUNT(*) AS total FROM scraper_processed{where}", tuple(params)
        )
        return int(row["total"]) if row else 0

    async def list_scraper_processed(
        self, scope: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """آخر المنشورات المعالجة (الأحدث أولاً) — للتشخيص والمراجعة."""
        if scope:
            return await self._fetch_all(
                "SELECT * FROM scraper_processed WHERE scope = ? "
                "ORDER BY created_at DESC, message_id DESC LIMIT ?",
                (scope, int(limit)),
            )
        return await self._fetch_all(
            "SELECT * FROM scraper_processed "
            "ORDER BY created_at DESC, message_id DESC LIMIT ?",
            (int(limit),),
        )
