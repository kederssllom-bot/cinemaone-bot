"""
tests/episode_number_check.py — فحص رقم الحلقة الحقيقي
====================================================
يتحقق من:
    * ترقية قاعدة بيانات قديمة (بلا عمود episode_number) بلا فقدان بيانات.
    * كتابة رقم الحلقة في العمودين episode و episode_number معاً.
    * الترقيم التلقائي = آخر حلقة محفوظة في نفس الموسم + واحد.
    * قراءة الرقم الحقيقي من الصفوف عبر episode_number_of.

التشغيل:

    python -m tests.episode_number_check
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import Database, episode_number_of  # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    if condition:
        PASSED.append(label)
        print(f"  ✅ {label}")
    else:
        FAILED.append(label)
        print(f"  ❌ {label}")


# مخطط قديم: جدول episodes بلا عمود episode_number (كما كان قبل الترقية)
OLD_SCHEMA = """
CREATE TABLE movies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    title_ar TEXT,
    title_en TEXT,
    year INTEGER,
    overview TEXT NOT NULL DEFAULT '',
    overview_en TEXT NOT NULL DEFAULT '',
    poster_path TEXT,
    backdrop_path TEXT,
    rating REAL NOT NULL DEFAULT 0,
    genres TEXT NOT NULL DEFAULT '[]',
    runtime INTEGER,
    media_type TEXT NOT NULL DEFAULT 'movie',
    total_seasons INTEGER NOT NULL DEFAULT 0,
    total_episodes INTEGER NOT NULL DEFAULT 0,
    tmdb_id INTEGER,
    custom_caption TEXT,
    main_chat_id INTEGER,
    main_message_id INTEGER,
    is_published INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    season INTEGER NOT NULL DEFAULT 1,
    episode INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    quality TEXT NOT NULL DEFAULT '720p',
    file_id TEXT,
    file_unique_id TEXT,
    archive_chat_id INTEGER,
    archive_message_id INTEGER,
    size_mb REAL NOT NULL DEFAULT 0,
    duration INTEGER,
    views INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""


def build_old_database(path: Path) -> None:
    """بناء قاعدة بيانات بالمخطط القديم (بلا عمود episode_number)."""
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    conn.execute(
        """INSERT INTO movies (code, title_ar, title_en, created_at, updated_at)
           VALUES ('OLD', 'عمل قديم', 'Old', '2024-01-01', '2024-01-01')"""
    )
    conn.execute(
        """INSERT INTO episodes (movie_id, season, episode, quality, file_id, created_at)
           VALUES (1, 1, 4, '720p', 'F4', '2024-01-01')"""
    )
    conn.execute(
        """INSERT INTO episodes (movie_id, season, episode, quality, file_id, created_at)
           VALUES (1, 1, 9, '1080p', 'F9', '2024-01-01')"""
    )
    conn.commit()
    conn.close()


async def run_checks(db: Database) -> None:
    """فحص الترقية والترقيم بعد تهيئة القاعدة."""
    async with db.conn.execute("PRAGMA table_info(episodes)") as cursor:
        columns = {row[1] for row in await cursor.fetchall()}
    check(
        "episode_number" in columns,
        "ترقية العمود episode_number بدون حذف البيانات",
    )

    rows = await db._fetch_all("SELECT * FROM episodes ORDER BY id")
    check(len(rows) == 2, "لم تحذف أي حلقة قديمة")
    check(
        [int(r["episode"]) for r in rows] == [4, 9],
        "الأرقام القديمة لم تتغير",
    )
    check(
        [int(r["episode_number"]) for r in rows] == [4, 9],
        "نسخ أرقام الحلقات القديمة إلى العمود الجديد",
    )

    check(episode_number_of(rows[0]) == 4, "القراءة تقرأ رقم الحلقة الحقيقي")
    check(episode_number_of({"episode": 0, "episode_number": 6}) == 6, "المساعد يقرأ عمود episode_number أولاً")
    check(episode_number_of({"episode": 3}) == 3, "المساعد يرجع للعمود القديم")
    check(episode_number_of({}) == 0, "غياب الرقم يعطي 0 بلا رقم اختراعي")

    check(await db.last_episode_number(1, 1) == 9, "آخر حلقة محفوظة في الموسم")
    check(await db.next_episode_number(1, 1) == 10, "الترقيم التلقائي = آخر حلقة + 1")
    check(await db.next_episode_number(1, 2) == 1, "موسم جديد يبدأ برقم 1 من المخرونة من الموسم")

    episode_id = await db.add_episode(1, season=1, episode_number=10, quality="720p")
    check(episode_id > 0, "إضافة حلقة برقم حديد")
    check(await db.next_episode_number(1, 1) == 11, "الترقيم يتبع العمود الجديد")

    stored = await db.get_episode(episode_id)
    check(
        int(stored["episode"]) == 10 and int(stored["episode_number"]) == 10,
        "العمودان يحملان نفسه واحد",
    )

    found = await db.get_episode_by_number(1, 1, 9)
    check(found is not None and int(found["id"]) == 2, "البحث عن الحلقة برقمها الحقيقي")

    variants = await db.get_episode_variants(1, 1, 9)
    check(len(variants) == 1, "نسخ الجودات تعرف برقم الحلقة")


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "old.db"
        build_old_database(path)

        db = Database(path)
        await db.connect()
        try:
            await db.init()
            await run_checks(db)
        finally:
            await db.close()

    print("\n" + "=" * 60)
    print(f"نسح: {len(PASSED)}  | فشل: {len(FAILED)}")
    if FAILED:
        print("الاختبارات الفاشلة:")
        for label in FAILED:
            print(f"  - {label}")
    print("=" * 60)
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
