"""
bulk_import.py — استيراد الحلقات بالجملة من ملف CSV
==================================================
يسمح للأدمن برفع مكتبة كاملة دفعة واحدة بدل إعادة توجيه كل حلقة يدوياً.

آلية العمل:
    الأعمدة الإلزامية:
        code               : رمز العمل (الكود المكوّن من 8 خانات) كما هو في قاعدة البيانات
        archive_message_id : رقم الرسالة داخل قناة الأرشيف ( bots يقرأ منها الملف )
    الأعمدة الاختيارية:
        season  (افتراضي 1) ، episode (تلقائي إن تُرك) ، quality (افتراضي 720p) ، title

لماذا معرّف رسالة الأرشيف وليس file_id؟
    لأن النسخ يتم من قناة الأرشيف عبر copy_message، وهو ما يجعل الملف
    متاحاً للبوتات الثلاثة جميعاً (file_id صالح للبوت الناشر وحده).

الاستخدام:
    1) من داخل تيليجرام: أرسل الأمر /import ثم ارفع ملف CSV.
    2) من سطر الأوامر:   python bulk_import.py episodes.csv

مثال على محتوى الملف:

    code,season,episode,quality,archive_message_id,title
    ABCD1234,1,1,1080p,101,الحلقة الأولى
    ABCD1234,1,2,1080p,102,الحلقة الثانية
"""

from __future__ import annotations

import asyncio
import csv
import io
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from database import Database

# مرادفات مقبولة لعمود "رمز العمل"
CODE_KEYS: tuple[str, ...] = ("code", "movie_code", "movie", "tmdb_code", "work")
# مرادفات مقبولة لعمود "رقم رسالة الأرشيف"
MESSAGE_KEYS: tuple[str, ...] = (
    "archive_message_id",
    "message_id",
    "archive_id",
    "msg_id",
    "archive_message",
)
SEASON_KEYS: tuple[str, ...] = ("season", "season_number", "s")
EPISODE_KEYS: tuple[str, ...] = ("episode", "episode_number", "ep", "e")
QUALITY_KEYS: tuple[str, ...] = ("quality", "q", "resolution")
TITLE_KEYS: tuple[str, ...] = ("title", "name", "episode_title")
FILE_ID_KEYS: tuple[str, ...] = ("file_id", "fileid", "telegram_file_id")


@dataclass
class ImportRow:
    """سطر واحد بعد التحقق من الحقول."""

    code: str
    archive_message_id: int
    season: int = 1
    episode: int = 0
    quality: str = "720p"
    title: str | None = None
    file_id: str | None = None


@dataclass
class ImportResult:
    """ملخّص عملية الاستيراد."""

    inserted: int = 0
    skipped: int = 0
    failed: int = 0
    touched_movies: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"أُضيفت {self.inserted} حلقة، "
            f"تُخطّي {self.skipped}، "
            f"فشل {self.failed}."
        )


def _pick(row: dict[str, Any], keys: Sequence[str]) -> str | None:
    """جلب أول قيمة موجودة من مجموعة أعمدة (مع مراعاة حالة الأحرف)."""
    lowered = {str(key).strip().lower(): value for key, value in row.items()}
    for key in keys:
        if key in lowered:
            value = lowered[key]
            if value is not None and str(value).strip() != "":
                return str(value).strip()
    return None


def parse_csv(content: str) -> tuple[list[ImportRow], list[str]]:
    """
    تحليل محتوى CSV إلى صفوف صالحة.

    تعيد (الصفوف، الأخطاء).
    """
    rows: list[ImportRow] = []
    errors: list[str] = []

    stream = io.StringIO(content)
    reader = csv.DictReader(stream)
    if reader.fieldnames is None:
        return rows, ["الملف فارغ أو لا يحتوي على ترويسة أعمدة."]

    for index, raw_row in enumerate(reader, start=2):
        code = _pick(raw_row, CODE_KEYS)
        message_id = _pick(raw_row, MESSAGE_KEYS)

        if not code or not message_id:
            errors.append(
                f"السطر {index}: يُشترط وجود عمود code وعمود archive_message_id."
            )
            continue

        try:
            message_id_int = int(str(message_id).split("_")[0])
        except ValueError:
            errors.append(f"السطر {index}: رقم رسالة الأرشيف ليس رقماً صحيحاً ({message_id}).")
            continue

        season_raw = _pick(raw_row, SEASON_KEYS)
        episode_raw = _pick(raw_row, EPISODE_KEYS)
        try:
            season = int(season_raw) if season_raw else 1
        except ValueError:
            errors.append(f"السطر {index}: رقم الموسم ليس رقماً صحيحاً.")
            continue
        try:
            episode = int(episode_raw) if episode_raw else 0
        except ValueError:
            errors.append(f"السطر {index}: رقم الحلقة ليس رقماً صحيحاً.")
            continue

        quality = _pick(raw_row, QUALITY_KEYS) or "720p"
        title = _pick(raw_row, TITLE_KEYS)
        file_id = _pick(raw_row, FILE_ID_KEYS)

        rows.append(
            ImportRow(
                code=code,
                archive_message_id=message_id_int,
                season=season,
                episode=episode,
                quality=quality,
                title=title,
                file_id=file_id,
            )
        )

    return rows, errors


async def import_rows(
    db: Database,
    rows: Iterable[ImportRow],
    archive_chat_id: int,
    *,
    dry_run: bool = False,
) -> ImportResult:
    """
    إدراج الصفوف في قاعدة البيانات.

    عند dry_run=True لا يُكتب أي شيء (مفيد للمعاينة قبل التنفيذ).
    """
    result = ImportResult()

    # فهرس سريع للحلقات الموجودة لكل عمل — يجعل إعادة الاستيراد آمنة
    episodes_cache: dict[int, list[dict[str, Any]]] = {}

    for row in rows:
        movie = await db.get_movie_by_code(row.code)
        if movie is None:
            result.failed += 1
            result.errors.append(
                f"لا يوجد عمل برمز «{row.code}» (السطر يخص archive_message_id={row.archive_message_id})."
            )
            continue

        if movie["id"] not in episodes_cache:
            episodes_cache[movie["id"]] = await db.get_episodes(movie["id"])
        known = episodes_cache[movie["id"]]

        # تكرار بنفس رقم رسالة الأرشيف (حتى لو كان رقم الحلقة تلقائياً)
        duplicate = any(
            int(item.get("archive_message_id") or 0) == row.archive_message_id
            for item in known
        )
        # تكرار بنفس رقم (الموسم، الحلقة)
        if not duplicate and row.episode:
            duplicate = any(
                int(item.get("season") or 1) == row.season
                and int(item.get("episode") or 0) == row.episode
                for item in known
            )

        if duplicate:
            result.skipped += 1
            continue

        episode_number = row.episode
        if not episode_number:
            episode_number = await db.next_episode_number(movie["id"], row.season)

        if dry_run:
            result.inserted += 1
            if movie["id"] not in result.touched_movies:
                result.touched_movies.append(movie["id"])
            continue

        await db.add_episode(
            movie["id"],
            season=row.season,
            episode=episode_number,
            title=row.title,
            quality=row.quality,
            file_id=row.file_id,
            archive_chat_id=archive_chat_id,
            archive_message_id=row.archive_message_id,
        )
        result.inserted += 1
        known.append(
            {
                "season": row.season,
                "episode": episode_number,
                "archive_message_id": row.archive_message_id,
            }
        )
        if movie["id"] not in result.touched_movies:
            result.touched_movies.append(movie["id"])

    return result


def read_csv_file(path: str | Path) -> str:
    """قراءة ملف CSV من القرص (مع دعم UTF-8 و BOM)."""
    return Path(path).read_text(encoding="utf-8-sig")


# ---------------------------------------------------------------------------
# واجهة سطر الأوامر
# ---------------------------------------------------------------------------
async def cli() -> int:
    """تشغيل الاستيراد من سطر الأوامر."""
    import config

    if len(sys.argv) < 2:
        print("الاستخدام: python bulk_import.py episodes.csv [--dry-run]")
        return 1

    path = sys.argv[1]
    dry_run = "--dry-run" in sys.argv[2:]

    settings = config.settings
    # رابط PostgreSQL السحابي (إن ضبط) وإلا SQLite المحلي
    db = Database(settings.database_path, settings.database_url)
    await db.connect()
    await db.init()

    try:
        rows, errors = parse_csv(read_csv_file(path))
        print(f"صفوف صالحة: {len(rows)} | أخطاء parsing: {len(errors)}")
        for message in errors[:20]:
            print("  ⚠️", message)

        result = await import_rows(
            db, rows, settings.archive_channel_id, dry_run=dry_run
        )
        print(result.summary())
        print(f"أعمال تأثّرت: {result.touched_movies}")
        for message in result.errors[:20]:
            print("  ❌", message)
    finally:
        await db.close()

    return 0 if result.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(cli()))
