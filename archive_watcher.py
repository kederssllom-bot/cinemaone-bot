"""
archive_watcher.py — المراقبة التلقائية لقناة الأرشيف (الفهرسة الجماعية)
=========================================================================
عندما يرفع الأدمن (أو يُعاد توجيه) ملف فيديو إلى قناة الأرشيف، يلتقطه البوت
الناشر تلقائياً، ويستخرج اسم العمل وسنته من اسم الملف أو التعليق، ثم يبحث
عنه في TMDB ويحفظ النتيجة في جدول «مسودات الأرشيف» (archive_drafts) جاهزة
للمراجعة والنشر من لوحة الأدمن.

القواعد:
    * البوت الناشر فقط هو من يفهرس (البوتات الاحتياطية لا تفعل).
    * رسائل البوت نفسه (نسخ الإضافة اليدوية) تُتجاهل — لا تعارض مع
      الإضافة اليدوية الحالية.
    * الرسائل المرتبطة بحلقة يدوياً تُتجاهل أيضاً.
    * رسائل النسخ الاحتياطي لقاعدة البيانات (#CINEMAONE_DB_BACKUP وملفات
      .db) تُتجاهل تماماً — فهي ليست أعمالاً.
    * كل رسالة تُوضع في طابور (asyncio.Queue) وعامل خلفي واحد يعالج
      الرسائل بالتسلسل، فلا يسقط أي فيلم عند إعادة توجيه دفعة كبيرة.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from aiogram import Router
from aiogram.types import Message

from archive_parser import ParsedName, looks_like_video, parse_media_name
from database import Database
from db_backup import is_backup_message
from keyboards import admin_archive_drafts_button
from services import is_self_archive_post

logger = logging.getLogger(__name__)

router = Router(name="archive")


# ---------------------------------------------------------------------------
# كتم إشعارات المسودات أثناء الفهرسة الجماعية
# ---------------------------------------------------------------------------
# عند رفع دفعة ملفات إلى قناة الأرشيف يتولّد عدد كبير من المسودات دفعةً
# واحدة، فإذا رنّ جرس إشعار لكل مسودة امتلأ طابور تيليجرام وأُلقيت
# بقية الرسائل بخطأ «Rate Limit».
#
# الحل: إشعار صامت (disable_notification=True) ورسالة مختصرة، مع نافذة
# زمنية واحدة فقط: أثناء الفهرسة الجماعية يُكتم الإشعار ويُحسب عدد
# المسودات المعلّقة، ثم يُذكر العدد في الإشعار التالي — فلا تضيع معلومة
# ولا يتكدّس الطابور.
NOTIFY_INTERVAL_SECONDS = 60
_last_notify_at: float = 0.0
_pending_drafts: int = 0


def notify_interval_seconds(settings: Any) -> int:
    """نافذة كتم الإشعارات (بالثواني) — قابلة للضبط من الإعدادات."""
    raw = getattr(settings, "archive_notify_interval", NOTIFY_INTERVAL_SECONDS)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = NOTIFY_INTERVAL_SECONDS
    return max(0, value)


# ---------------------------------------------------------------------------
# طابور معالجة الأرشيف
# ---------------------------------------------------------------------------
# عند إعادة توجيه 30-50 ملفاً دفعة واحدة، لا يجوز أن يُفهرس أكثر من ملف
# واحد في اللحظة نفسها (طلبات TMDB + كتابة في القاعدة + إشعارات للأدمن).
# لذلك تُوضع كل رسالة في طابور غير محدود، ويستهلكها عامل خلفي واحد
# الرسائل واحدة تلو الأخرى بالتسلسل — فلا تسقط أي رسالة أبداً مهما
# كان عددها.
_archive_queue: "asyncio.Queue[Message]" = asyncio.Queue()
_worker_task: asyncio.Task | None = None


def archive_queue_size() -> int:
    """عدد الرسائل المنتظرة في الطابور (للتشخيص)."""
    return _archive_queue.qsize()


async def start_archive_worker(db: Database, settings: Any, tmdb: Any) -> None:
    """
    بدء العامل الخلفي الذي يعالج رسائل الأرشيف بالتسلسل.

    يُستدعى عند الإقلاع (قبل استقبال الرسائل) من main.py.
    """
    global _worker_task
    if _worker_task is not None and not _worker_task.done():
        return
    _worker_task = asyncio.create_task(
        _archive_worker(db, settings, tmdb),
        name="archive-watcher",
    )
    logger.info("بدأ عامل طابور الأرشيف.")


async def stop_archive_worker() -> None:
    """إيقاف العامل الخلفي عند إغلاق البوت."""
    global _worker_task
    if _worker_task is None:
        return
    _worker_task.cancel()
    try:
        await _worker_task
    except (asyncio.CancelledError, Exception):  # pragma: no cover - إيقاف
        pass
    _worker_task = None


async def _archive_worker(db: Database, settings: Any, tmdb: Any) -> None:
    """
    العامل الخلفي: يأخذ الرسائل من الطابور ويعالجها واحدة تلو الأخرى.

    أي خطأ في رسالة واحدة لا يوقف العامل ولا يُسقط بقية الرسائل.
    """
    while True:
        message = await _archive_queue.get()
        try:
            await process_archive_message(message, db, settings, tmdb)
        except asyncio.CancelledError:  # pragma: no cover - إيقاف
            raise
        except Exception as exc:  # pragma: no cover - حماية العامل
            logger.error(
                "خطأ أثناء معالجة رسالة الأرشيف %s: %s",
                getattr(message, "message_id", "?"),
                exc,
            )
        finally:
            _archive_queue.task_done()


@router.channel_post()
async def on_archive_channel_post(
    message: Message,
    db: Database,
    settings: Any,
    tmdb: Any,
) -> None:
    """
    التقاط ملف فيديو جديد في قناة الأرشيف ووضعه في طابور الفهرسة.

    الفهرسة نفسها (TMDB + قاعدة البيانات) تتم في العامل الخلفي بالتسلسل
    حتى لا يسقط أي فيلم عند إعادة توجيه دفعة كبيرة دفعة واحدة.
    """
    archive_chat = int(getattr(settings, "archive_channel_id", 0) or 0)
    if not archive_chat:
        return
    try:
        chat_id = int(message.chat.id)
    except (TypeError, ValueError):
        return
    if chat_id != archive_chat:
        return

    # البوت الناشر وحده من يفهرس (البوتات الاحتياطية لا تحتاج ذلك)
    if not getattr(settings, "is_primary", False):
        return

    # رسائل النسخ الاحتياطي لقاعدة البيانات (ملفات .db) تُتجاهل تماماً
    if is_backup_message(message):
        logger.debug(
            "تجاهل رسالة نسخة احتياطية في الأرشيف: %s",
            getattr(message, "message_id", "?"),
        )
        return

    media = message.video or message.document or message.animation
    if media is None:
        return
    file_id = getattr(media, "file_id", None)
    if not file_id:
        return

    file_name = getattr(media, "file_name", None)
    # المرفقات غير الفيديو (ترجمة، صورة، ...) لا تُفهرس
    if message.video is None and not looks_like_video(file_name):
        return

    if _worker_task is not None and not _worker_task.done():
        _archive_queue.put_nowait(message)
        logger.debug(
            "أُضيفت رسالة الأرشيف %s إلى الطابور (%d منتظر).",
            getattr(message, "message_id", "?"),
            _archive_queue.qsize(),
        )
        return

    # لا يوجد عامل يعمل (تشغيل يدوي/اختبار) → معالجة مباشرة كي لا تضيع
    await process_archive_message(message, db, settings, tmdb)


async def process_archive_message(
    message: Message,
    db: Database,
    settings: Any,
    tmdb: Any,
) -> None:
    """
    فهرسة رسالة أرشيف واحدة (تسمية العمل عبر TMDB وحفظها كمسودة).

    تُستدعى من العامل الخلفي (يستهلك الطابور بالتسلسل).
    """
    archive_chat = int(getattr(settings, "archive_channel_id", 0) or 0)
    if not archive_chat:
        return
    try:
        chat_id = int(message.chat.id)
    except (TypeError, ValueError):
        return
    if chat_id != archive_chat:
        return

    # رسائل النسخ الاحتياطي (ملفات .db) لا تُفهرس أبداً
    if is_backup_message(message):
        return

    media = message.video or message.document or message.animation
    if media is None:
        return
    file_id = getattr(media, "file_id", None)
    if not file_id:
        return

    file_name = getattr(media, "file_name", None)
    # المرفقات غير الفيديو (ترجمة، صورة، ...) لا تُفهرس
    if message.video is None and not looks_like_video(file_name):
        return

    message_id = int(message.message_id)

    # نسخة وضعها البوت بنفسه (الإضافة اليدوية) → تُتجاهل
    if is_self_archive_post(chat_id, message_id):
        return

    # رسالة مرتبطة بحلقة يدوياً → لا تُفهرس (تفادياً للتكرار)
    if await db.archive_message_has_episode(chat_id, message_id):
        return

    # مسودة سابقة لنفس الرسالة → لا تكرار
    if await db.find_archive_draft(chat_id, message_id) is not None:
        return

    parsed = parse_media_name(file_name, message.caption)
    if not parsed.title:
        logger.info("تعذّر استخراج اسم العمل من رسالة الأرشيف %s", message_id)
        return

    # منع التكرار (1): الملف نفسه مضاف مسبقاً (حلقة أو مسودة)
    file_unique_id = getattr(media, "file_unique_id", None)
    if file_unique_id:
        if await db.episode_exists_by_file_unique_id(file_unique_id):
            logger.info(
                "تجاهل رسالة الأرشيف %s: الملف مضاف مسبقاً كحلقة", message_id
            )
            return
        if await db.find_archive_draft_by_file_unique_id(file_unique_id) is not None:
            logger.info(
                "تجاهل رسالة الأرشيف %s: توجد مسودة سابقة بنفس الملف", message_id
            )
            return

    details = await lookup_tmdb_media(tmdb, parsed)

    # منع التكرار (2): نفس عمل TMDB مُفهرس مسبقاً أو منشور في القناة
    tmdb_id = (details or {}).get("tmdb_id")
    if tmdb_id:
        if await db.find_archive_draft_by_tmdb_id(tmdb_id) is not None:
            logger.info(
                "تجاهل رسالة الأرشيف %s: يوجد عمل TMDB نفسه في المسودات (%s)",
                message_id, tmdb_id,
            )
            return
        if await db.published_movie_by_tmdb_id(tmdb_id) is not None:
            logger.info(
                "تجاهل رسالة الأرشيف %s: العمل منشور مسبقاً في القناة (%s)",
                message_id, tmdb_id,
            )
            return

    draft_id = await db.create_archive_draft(
        archive_chat_id=chat_id,
        archive_message_id=message_id,
        file_id=file_id,
        file_unique_id=getattr(media, "file_unique_id", None),
        file_name=(file_name or message.caption or "")[:240],
        quality=parsed.quality,
        size_mb=round((getattr(media, "file_size", 0) or 0) / (1024 * 1024), 2),
        duration=getattr(media, "duration", None),
        season=parsed.season,
        episode=parsed.episode,
        media_type=str((details or {}).get("media_type") or "movie"),
        title=str((details or {}).get("title") or parsed.title),
        title_ar=(details or {}).get("title_ar"),
        year=(details or {}).get("year") or parsed.year,
        overview=str((details or {}).get("overview") or ""),
        overview_en=str((details or {}).get("overview_en") or ""),
        poster_path=(details or {}).get("poster_path"),
        backdrop_path=(details or {}).get("backdrop_path"),
        rating=float((details or {}).get("rating") or 0),
        genres=list((details or {}).get("genres") or []),
        runtime=(details or {}).get("runtime"),
        total_seasons=int((details or {}).get("total_seasons") or 0),
        total_episodes=int((details or {}).get("total_episodes") or 0),
        tmdb_id=(details or {}).get("tmdb_id"),
    )
    # يُقرأ السجل بالرقم المرتبط بالرسالة (INSERT OR IGNORE قد يُتجاهل)
    saved = await db.find_archive_draft(chat_id, message_id)
    if saved is None:
        return
    draft_id = int(saved["id"])

    logger.info(
        "فُهرست رسالة الأرشيف %s باسم: %s", message_id, parsed.title
    )
    await _notify_admin(message.bot, settings, db, draft_id)


# الحد الأدنى لعدد حروف الاستعلام الاحتياطي (حتى لا تُطابَق نتائج عشوائية)
MIN_FALLBACK_QUERY_LEN = 4


def search_queries(parsed: ParsedName) -> list[str]:
    """
    ترتيب استعلامات البحث عن العمل في TMDB (الأدق أولاً).

    1) الاسم الكامل مع السنة.
    2) الاسم الكامل بدون السنة (سنة خاطئة أو عمل غير مفهرس بالسنة).
    3) الاسم بعد إسقاط أول كلمة ثم أول كلمتين — فقد يبقى اسم موقع في
       بداية الاسم (مثل «Cima4u Movie Title») فيُبحث ببقية الكلمات.
    """
    queries: list[str] = []

    def add(value: str) -> None:
        value = re.sub(r"\s+", " ", (value or "")).strip()
        if value and value not in queries:
            queries.append(value)

    title = (parsed.title or "").strip()
    if not title:
        return queries

    add(parsed.searchable)
    if parsed.year:
        add(title)

    words = title.split()
    for drop in (1, 2):
        if len(words) <= drop:
            break
        candidate = " ".join(words[drop:])
        if len(candidate) < MIN_FALLBACK_QUERY_LEN:
            continue
        add(candidate)
        if parsed.year:
            add(f"{candidate} ({parsed.year})")

    return queries


async def _tmdb_search(
    tmdb: Any,
    query: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """بحث آمن في TMDB (لا يرمي استثناءات إلى الخارج)."""
    try:
        results = await tmdb.search(query, limit=limit)
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل البحث في TMDB أثناء فهرسة الأرشيف: %s", exc)
        return []
    return list(results or [])


async def lookup_tmdb_media(
    tmdb: Any,
    parsed: ParsedName,
) -> dict[str, Any] | None:
    """
    البحث عن العمل في TMDB وجلب تفاصيله الكاملة.

    تُجرَّب استعلامات البحث بالترتيب (الاسم الكامل ← بدون السنة ←
    بالكلمات الأخيرة من الاسم) حتى يُطابَق الفيلم تلقائياً حتى لو بقي
    اسم موقع في بداية الاسم. تُعتمد أول نتيجة (مرتّبة بالشهرة) ثم
    تُجلب تفاصيلها بالإنجليزية.
    """
    if tmdb is None or not parsed.title:
        return None

    results: list[dict[str, Any]] = []
    for query in search_queries(parsed):
        results = await _tmdb_search(tmdb, query)
        if results:
            logger.info("تمت مطابقة «%s» بالبحث عن: %s", parsed.title, query)
            break

    if not results:
        logger.info("لا توجد نتيجة في TMDB لـ: %s", parsed.searchable)
        return None

    best = results[0]
    try:
        details = await tmdb.get_details(
            str(best.get("media_type") or "movie"),
            int(best.get("tmdb_id") or 0),
        )
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل جلب تفاصيل TMDB أثناء فهرسة الأرشيف: %s", exc)
        details = None

    return details or best


async def _notify_admin(
    bot: Any,
    settings: Any,
    db: Database,
    draft_id: int,
) -> None:
    """
    إشعار المالك بوجود مسودة جديدة جاهزة — صامت ومختصر.

    * ``disable_notification=True``: لا صوت تنبيه ولا إشعار في الواجهة
      (يمنع ازدحام طابور تيليجرام أثناء الفهرسة الجماعية).
    * الرسالة مختصرة: سطر العنوان فقط بلا اسم الملف الطويل.
    * نافذة كتم: لا إشعار جديد قبل انقضاء المدة، ويُذكر عدد المسودات
      المعلّقة في الإشعار التالي حتى لا تضيع.
    """
    global _last_notify_at, _pending_drafts

    admin_id = int(getattr(settings, "admin_id", 0) or 0)
    if not admin_id or bot is None:
        return

    draft = await db.get_archive_draft(draft_id)
    if draft is None:
        return

    lang = "ar"
    try:
        lang = await db.get_language(admin_id)
    except Exception:  # pragma: no cover - قاعدة البيانات
        pass

    # المسودة تُحسب ضمن المعلّق ما لم يُرسل إشعار بها الآن
    _pending_drafts += 1

    interval = notify_interval_seconds(settings)
    now = time.monotonic()
    if interval and (now - _last_notify_at) < interval:
        logger.info(
            "كُتم إشعار المسودة %s (فهرسة جماعية — %s مسودة معلّقة)",
            draft_id, _pending_drafts,
        )
        return
    _last_notify_at = now

    title = draft.get("title") or "—"
    year = draft.get("year")
    suffix = f" ({year})" if year else ""
    matched = "✅" if draft.get("tmdb_id") else "⚠️"

    pending = max(0, _pending_drafts - 1)
    text = (
        f"{matched} <b>مسودة أرشيف جديدة</b>\n"
        f"🎬 {title}{suffix}"
    )
    if pending:
        text += f"\n➕ <i>+{pending} مسودة أخرى في الانتظار</i>"

    _pending_drafts = 0

    try:
        await bot.send_message(
            chat_id=admin_id,
            text=text,
            parse_mode="HTML",
            reply_markup=admin_archive_drafts_button(lang),
            disable_notification=True,
        )
    except Exception as exc:  # pragma: no cover - شبكة فقط
        logger.warning("تعذّر إشعار الأدمن بمسودة الأرشيف: %s", exc)
