"""
auto_publisher.py — النشر التلقائي من حساب اليوزربوت
======================================================
الفكرة:
    حين يرسل حساب اليوزربوت (المعرّف في USERBOT_ID) ملف فيديو إلى البوت،
    يتولّى البوت المهمة كاملةً بلا أي تدخل يدوي:

        1) استخراج اسم الفيلم وسنة الإنتاج من الوصف (الكابشن) أو اسم الملف.
        2) جلب البوستر والمعلومات من TMDB عبر نفس نظام البوت المعتمد
           (tmdb.lookup + tmdb.get_details) — بلا أي مصدر بيانات آخر.
        3) التحقق من عدم التكرار في سجل المنشورات (published_posts) ومن
           جدول الأعمال المنشورة، فلا يُنشر العمل مرتين.
        4) توليد رمز العمل ورابط start الخاص بالبوت، وبناء البوستر
           والقالب والأزرار المعتمدة (نفس دوال لوحة الأدمن)، والنشر في
           القناة فوراً.
        5) إن لم يجد تطابقاً في TMDB: يحفظ الملف في قائمة المراجعة
           اليدوية (auto_review_queue) ويرسل تنبيهاً للأدمن.

قاعدة الأمان:
    لا يتداخل هذا المسار مع أي تدفّق أدمن جارٍ — فإذا كان الأدمن في
    midst رفع حلقات (حالة FSM نشطة) تُتجاهل الرسالة هنا وتُعالَج
    بتدفّق الأدمن المعتاد.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from admin_handlers import (
    detect_quality,
    extract_season_episode,
    generate_code,
    media_payload,
    publish_movie,
    refresh_channel_post,
    resolve_episode_number,
    resolve_publish_channel,
)
from database import WORK_TYPE_MOVIE, WORK_TYPE_SERIES, Database
from locales import normalize_language, tr
from middlewares import is_admin
from services import notify_admin, register_self_archive_post
from tmdb_api import TMDBClient

logger = logging.getLogger(__name__)

router = Router(name="auto_publisher")

# لغة المنشور في القناة (القناة عربية بالأساس)
CHANNEL_LANG = "ar"

# امتدادات الفيديو المقبولة (حين يُرسل الملف كـ document)
VIDEO_EXTENSIONS: tuple[str, ...] = (
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v",
    ".mpg", ".mpeg", ".ts", ".wmv", ".flv", ".3gp",
)

# ---------------------------------------------------------------------------
# تنظيف نص الوصف واسم الملف
# ---------------------------------------------------------------------------
# كلمات زائدة تُحذف من بداية الوصف (نوع العمل)
_NOISE_PREFIX_RE = re.compile(
    r"^\s*(?:فيلم|مسلسل|انمي|film|movie|tv\s*series|series|anime)\b[\s:\-–—|]*",
    re.IGNORECASE,
)

# كلمات زائدة تُحذف من نهاية الوصف (الجودة والوصف المختصر)
_NOISE_SUFFIX_RE = re.compile(
    r"[\s:\-–—|]*"
    r"(?:"
    r"(?:بجودة|جودة|حصري|كامل|مترجم)"
    r"(?:\s+(?:\d{3,4}p|4k|hd|fhd|uhd|full\s*hd|blu\s*ray|web\s*dl|webrip|"
    r"hdrip|bdrip|x26[45]|h26[45]|hevc|aac|ac3|dts))?"
    r"|full\s*hd|blu\s*ray|web\s*dl|webrip|hdrip|bdrip"
    r"|\d{3,4}p|4k"
    r")[\s:\-–—|]*$",
    re.IGNORECASE,
)

# علامات الإصدار في أسماء الملفات — يُقصّ الاسم عند أولها
_RELEASE_TOKEN_RE = re.compile(
    r"(?i)(?:^|[.\s\-_])"
    r"(?:2160p|1080p|720p|480p|360p|4k|uhd|fhd|hd|x264|x265|h264|h265|hevc|"
    r"bluray|blu-ray|brrip|bdrip|webrip|web-?dl|webdl|amzn|hdtv|dvdrip|dvd|"
    r"hdrip|aac\d?|ac3|dts(?:hd)?|subs?|dubbed?|multi|dual|truedub|"
    r"10bit|8bit|proper|repack|extended|uncut|remastered|imax|rarbg|"
    r"www\.[a-z0-9.]+|@[a-z0-9_]+)"
    r"(?:[.\s\-_]|$)"
)

_FILE_EXT_RE = re.compile(
    r"\.(?:mp4|mkv|avi|mov|webm|m4v|mpg|mpeg|ts|wmv|flv|3gp)$", re.IGNORECASE
)

# فاصل «|» في وصف قنوات المصدر — ما بعده تفاصيل (نسخة/ترجمة) لا اسم عمل
_CAPTION_PIPE_RE = re.compile(r"\s*[|｜]\s*")

# شرطة تفصل الاسم عن الوصف (مثل: Movie 2026 - النسخة الخاصة)
_CAPTION_DASH_RE = re.compile(r"\s+[-–—]{1,2}\s+")

# كلمات البيانات الوصفية داخل الوصف (نسخة/ترجمة/جودة) وعلامات الدقة
_CAPTION_QUALITY_RE = re.compile(
    r"(?:"
    r"النسخ|ترجم|جود|حصري|دقة"
    r"|\b\d{3,4}[pP]\b|\b4[kK]\b|\b[fF][hH][dD]\b|\b[uU][hH][dD]\b"
    r"|\bblu[\s\-]?ray\b|\bweb[\s\-]?(?:dl|rip|hd)\b|\b[xX]26[45]\b"
    r"|\bhevc\b|\baac\b|\bac3\b|\bdts\b"
    r")",
    re.IGNORECASE,
)

# سنة وحدها بعد الشرطة (Movie 2026 - 2018) — تُحفظ مع الاسم
_YEAR_ONLY_RE = re.compile(r"^\d{4}$")


def _split_caption_noise(value: str) -> str:
    """
    قصّ الجزء الزائد من الوصف.

    ما بعد «|» هو تفاصيل عن النسخة والترجمة، وما بعد « - » هو وصف
    الجودة — فلا علاقة له باسم العمل. (تُحفظ السنة إن كانت كل ما بعد الشرطة.)
    """
    parts = [part for part in _CAPTION_PIPE_RE.split(value) if part.strip()]
    if parts:
        value = parts[0].strip()

    match = _CAPTION_DASH_RE.search(value)
    if match:
        tail = value[match.end():].strip()
        head = value[: match.start()].strip()
        if _YEAR_ONLY_RE.match(tail) and not re.search(r"\b\d{4}\b", head):
            # السنة وحدها بعد الشرطة ⇒ تُنقل إلى الاسم
            head = f"{head} {tail}"
        value = head
    return value


def _word_start(value: str, index: int) -> int:
    """بداية الكلمة التي يقع عندها الفهرس (حتى لا يُقصّ داخل الكلمة)."""
    start = index
    while start > 0 and (value[start - 1].isalnum() or value[start - 1] in "_*"):
        start -= 1
    return start


def _cut_at_caption_quality(value: str) -> str:
    """قصّ الوصف من أول كلمة جودة/ترجمة/نسخة."""
    match = _CAPTION_QUALITY_RE.search(value)
    if not match:
        return value
    return value[: _word_start(value, match.start())].strip()


def clean_caption_line(line: str) -> str:
    """تنظيف سطر من الوصف ليصبح اسم عمل قابلاً للبحث في TMDB."""
    value = (line or "").strip()
    if not value:
        return ""
    value = _NOISE_PREFIX_RE.sub("", value)
    value = _NOISE_SUFFIX_RE.sub("", value)
    # ما بعد الفواصل وكلمات الجودة لا علاقة له باسم العمل
    value = _split_caption_noise(value)
    value = _cut_at_caption_quality(value)
    # الرموز الخاصة (* و _) تشوّش البحث في TMDB
    value = re.sub(r"[*_]+", " ", value)
    value = value.strip(" \t\n\r:;-–—_|.")
    return re.sub(r"\s+", " ", value).strip()


def clean_file_name(name: str) -> str:
    """
    تنظيف اسم الملف إلى اسم العمل.

    يُحذف الامتداد، ثم يُقصّ الاسم عند أول علامة إصدار
    (1080p / BluRay / WEB-DL ...)، وتُحوّل النقاط والشرطات إلى مسافات.
    """
    text = (name or "").strip().rsplit("/", 1)[-1]
    if not text:
        return ""
    stem = _FILE_EXT_RE.sub("", text)
    match = _RELEASE_TOKEN_RE.search(stem)
    if match:
        stem = stem[: match.start()]
    stem = re.sub(r"[\[\(\{][^\]\)\}]*[\]\)\}]", " ", stem)
    stem = re.sub(r"[._]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip(" -_.")
    return stem


def extract_identity(
    caption: str | None,
    file_name: str | None,
) -> tuple[str, int | None]:
    """
    استخراج (اسم العمل، سنة الإنتاج) من الوصف ثم من اسم الملف.

    الأولوية للوصف (الكابشن): كل سطر يُجرَّب على حدة، وأول سطر ينتج
    اسماً صالحاً هو المعتمد. وإن لم ينتج الوصف شيئاً يُجرَّب اسم الملف.
    """
    for source, cleaner in (
        (caption, clean_caption_line),
        (file_name, clean_file_name),
    ):
        if not source:
            continue
        for line in str(source).splitlines():
            cleaned = cleaner(line)
            if len(cleaned) < 2:
                continue
            title, year = TMDBClient.clean_query(cleaned)
            if not title or len(title) < 2 or title.isdigit():
                continue
            return title, year
    return "", None


# ---------------------------------------------------------------------------
# مطابقة TMDB
# ---------------------------------------------------------------------------
async def resolve_details(
    tmdb: Any,
    title: str,
    year: int | None,
) -> dict[str, Any] | None:
    """
    جلب تفاصيل العمل من TMDB عبر نظام البحث المعتمد في البوت.

    تُفضَّل النتيجة المطابقة للسنة إن وُجدت، ثم تُجلب تفاصيلها الكاملة
    (الاسم الإنجليزي + البوستر + القصة + التصنيفات) بنفس دالة
    get_details المستخدمة في لوحة الأدمن.
    """
    if not title:
        return None

    try:
        results = await tmdb.lookup(title, limit=5)
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل البحث في TMDB (%s): %s", title, exc)
        return None

    if not results:
        return None

    if year:
        exact = [
            item for item in results if int(item.get("year") or 0) == int(year)
        ]
        if exact:
            results = exact

    chosen = results[0]
    media_type = str(chosen.get("media_type") or "movie")
    tmdb_id = int(chosen.get("tmdb_id") or 0)

    details: dict[str, Any] | None = None
    if tmdb_id:
        try:
            details = await tmdb.get_details(media_type, tmdb_id)
        except Exception as exc:  # pragma: no cover - خدمة خارجية
            logger.error("فشل جلب تفاصيل TMDB (%s): %s", tmdb_id, exc)
            details = None

    if not details:
        details = dict(chosen)

    if not details.get("tmdb_id") and tmdb_id:
        details["tmdb_id"] = tmdb_id
    if not details.get("media_type"):
        details["media_type"] = media_type
    return details


async def find_duplicate(
    db: Database,
    details: dict[str, Any],
) -> dict[str, Any] | None:
    """
    منع تكرار النشر — هل العمل منشور بالفعل؟

    يُفحص أولاً سجل المنشورات (published_posts) عبر معرّف TMDB، ثم
    جدول الأعمال المنشورة (مطابقة الاسم والسنة احتياطاً).
    """
    tmdb_id = int(details.get("tmdb_id") or 0)
    if tmdb_id:
        post = await db.published_post_for_tmdb_id(tmdb_id)
        if post:
            movie_id = int(post.get("movie_id") or 0)
            if movie_id:
                movie = await db.get_movie(movie_id)
                if movie:
                    return movie
            return post
        movie = await db.published_movie_by_tmdb_id(tmdb_id)
        if movie:
            return movie

    title = str(
        details.get("title_en") or details.get("title") or ""
    ).strip().lower()
    if not title:
        return None

    year = details.get("year")
    for candidate in await db.list_movies(limit=200, offset=0, published_only=True):
        cand_title = str(
            candidate.get("title_en") or candidate.get("title_ar") or ""
        ).strip().lower()
        if cand_title != title:
            continue
        cand_year = candidate.get("year")
        if year and cand_year and int(cand_year) != int(year):
            continue
        return candidate
    return None


# ---------------------------------------------------------------------------
# إرفاق الملف كحلقة على العمل
# ---------------------------------------------------------------------------
async def archive_reference(
    bot: Any,
    settings: Any,
    chat_id: int | None,
    message_id: int | None,
) -> tuple[int | None, int | None]:
    """
    ضمان وجود نسخة من الملف داخل قناة الأرشيف.

    الـ file_id صالح للبوت الذي استقبل الرسالة وحده، فتُنسخ الرسالة
    إلى قناة الأرشيف ليتمكّن البوتات الثلاثة من تسليم الملف.
    """
    archive_chat = int(getattr(settings, "archive_channel_id", 0) or 0)
    if not archive_chat or not chat_id or not message_id:
        return None, None
    try:
        copied = await bot.copy_message(
            chat_id=archive_chat,
            from_chat_id=int(chat_id),
            message_id=int(message_id),
        )
        register_self_archive_post(archive_chat, int(copied.message_id))
        return archive_chat, int(copied.message_id)
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("تعذّر حفظ الملف في قناة الأرشيف: %s", exc)
        return None, None


async def attach_video(
    bot: Any,
    db: Database,
    settings: Any,
    movie_id: int,
    *,
    payload: dict[str, Any],
    caption: str,
    media_type: str,
    chat_id: int | None,
    message_id: int | None,
) -> int | None:
    """
    حفظ الملف كحلقة على العمل (مع نسخته في قناة الأرشيف).

    رقم الموسم والحلقة يُستخرجان من الوصف ثم من اسم الملف، وإلا فيُرقَّم
    الملف تلقائياً بعد آخر حلقة محفوظة (نفس سلوك لوحة الأدمن).
    """
    detected_season, detected_episode = extract_season_episode(caption)
    if detected_season is None and detected_episode is None:
        detected_season, detected_episode = extract_season_episode(
            payload.get("name")
        )

    season = int(detected_season or 1)
    if media_type != "tv":
        season = 1

    number = await resolve_episode_number(db, movie_id, season, detected_episode)
    quality = detect_quality(payload.get("name") or caption or "")
    archive_chat, archive_message = await archive_reference(
        bot, settings, chat_id, message_id
    )

    return await db.add_episode(
        movie_id,
        season=season,
        episode=number,
        episode_number=number,
        title=episode_title_from_caption(caption),
        quality=quality,
        file_id=payload.get("file_id"),
        file_unique_id=payload.get("file_unique_id"),
        archive_chat_id=archive_chat,
        archive_message_id=archive_message,
        size_mb=round(float(payload.get("size") or 0) / (1024 * 1024), 2),
        duration=payload.get("duration"),
    )


def episode_title_from_caption(caption: str) -> str | None:
    """أول سطر من الوصف يُعتبر عنوان الحلقة (بلا حدّ أقصى هنا)."""
    value = (caption or "").strip()
    if not value:
        return None
    return value.splitlines()[0][:120]


# ---------------------------------------------------------------------------
# خط النشر
# ---------------------------------------------------------------------------
def post_link(chat_id: Any, message_id: Any) -> str:
    """رابط مباشر للمنشور في القناة."""
    try:
        chat = int(chat_id)
        msg = int(message_id)
    except (TypeError, ValueError):
        return ""
    if chat >= 0:
        return ""
    return f"https://t.me/c/{abs(chat)}/{msg}"


async def publish_work(
    bot: Any,
    db: Database,
    settings: Any,
    tmdb: Any,
    *,
    title: str,
    year: int | None,
    payload: dict[str, Any],
    caption: str,
    chat_id: int | None,
    message_id: int | None,
    lang: str = CHANNEL_LANG,
) -> dict[str, Any]:
    """
    خط النشر الكامل: بحث → منع تكرار → إنشاء العمل → إرفاق الملف → نشر.

    تعيد قاموساً بالحالة:
        published — نُشر العمل في القناة
        duplicate — العمل منشور مسبقاً (الملف أُضيف كحلقة عليه)
        unmatched — لا يوجد تطابق في TMDB
        failed    — فشل النشر (يبقى العمل في القاعدة للمراجعة)
    """
    details = await resolve_details(tmdb, title, year)
    if not details:
        return {
            "status": "unmatched",
            "title": title,
            "year": year,
            "movie": None,
            "link": "",
        }

    media_type = str(details.get("media_type") or "movie")
    duplicate = await find_duplicate(db, details)
    if duplicate:
        movie_id = int(duplicate.get("id") or 0)
        if movie_id:
            await attach_video(
                bot,
                db,
                settings,
                movie_id,
                payload=payload,
                caption=caption,
                media_type=media_type,
                chat_id=chat_id,
                message_id=message_id,
            )
            try:
                existing = await db.get_movie(movie_id)
                if existing:
                    await refresh_channel_post(bot, settings, db, existing, lang)
            except Exception as exc:  # pragma: no cover - تحديث المنشور
                logger.warning("تعذّر تحديث المنشور السابق: %s", exc)
        return {
            "status": "duplicate",
            "title": details.get("title_en") or details.get("title") or title,
            "year": details.get("year") or year,
            "movie": duplicate,
            "link": post_link(
                duplicate.get("main_chat_id"), duplicate.get("main_message_id")
            ),
        }

    code = await generate_code(db)
    title_en = (
        details.get("title_en")
        or details.get("title")
        or details.get("original_title")
        or "—"
    )
    title_ar = details.get("title_ar") or details.get("original_title") or title_en

    movie_id = await db.create_movie(
        code=code,
        media_type=media_type,
        title_ar=title_ar,
        title_en=title_en,
        year=details.get("year"),
        overview=details.get("overview") or "",
        overview_en=details.get("overview_en") or "",
        poster_path=details.get("poster_path"),
        backdrop_path=details.get("backdrop_path"),
        rating=float(details.get("rating") or 0),
        genres=details.get("genres") or [],
        runtime=details.get("runtime"),
        total_seasons=int(details.get("total_seasons") or 0),
        total_episodes=int(details.get("total_episodes") or 0),
        tmdb_id=details.get("tmdb_id"),
    )

    await attach_video(
        bot,
        db,
        settings,
        movie_id,
        payload=payload,
        caption=caption,
        media_type=media_type,
        chat_id=chat_id,
        message_id=message_id,
    )

    movie = await db.get_movie(movie_id)
    target = "series" if media_type == "tv" else "movie"
    channel, _fallback = await resolve_publish_channel(db, settings, target)
    work_type = WORK_TYPE_SERIES if media_type == "tv" else WORK_TYPE_MOVIE

    ok, error = await publish_movie(
        bot,
        settings,
        db,
        movie,
        lang,
        channel=channel,
        work_type=work_type,
    )

    movie = await db.get_movie(movie_id) or movie
    if not ok:
        return {
            "status": "failed",
            "error": error,
            "title": title_en,
            "year": details.get("year"),
            "movie": movie,
            "link": "",
        }

    return {
        "status": "published",
        "title": title_en,
        "year": details.get("year"),
        "movie": movie,
        "link": post_link(
            movie.get("main_chat_id"), movie.get("main_message_id")
        ),
    }


# ---------------------------------------------------------------------------
# المساعدات الخاصة بالمستخدم
# ---------------------------------------------------------------------------
def userbot_id_of(settings: Any) -> int:
    """معرّف اليوزربوت من الإعدادات (صفر = معطّل)."""
    try:
        return int(getattr(settings, "userbot_id", 0) or 0)
    except (TypeError, ValueError):
        return 0


def is_userbot(event: Any, settings: Any) -> bool:
    """هل مرسل الرسالة هو حساب اليوزربوت؟"""
    uid = userbot_id_of(settings)
    if not uid:
        return False
    sender = getattr(event, "from_user", None)
    if sender is None:
        return False
    return int(getattr(sender, "id", 0) or 0) == uid


async def admin_lang(db: Database, settings: Any) -> str:
    """لغة الأدمن المفضّلة (لإشعاراته) — العربية افتراضياً."""
    try:
        record = await db.get_user(int(getattr(settings, "admin_id", 0) or 0))
    except Exception:  # pragma: no cover - قاعدة البيانات
        record = None
    if record:
        return normalize_language(record.get("language"))
    return "ar"


def payload_with_duration(message: Message) -> dict[str, Any]:
    """بيانات الملف مع مدته (لحفظها في قاعدة البيانات وقائمة المراجعة)."""
    payload = media_payload(message)
    video = getattr(message, "video", None)
    document = getattr(message, "document", None)
    duration = None
    if video is not None:
        duration = video.duration
    elif document is not None:
        duration = document.duration
    payload["duration"] = duration
    return payload


async def queue_for_review(
    db: Database,
    settings: Any,
    bot: Any,
    *,
    payload: dict[str, Any],
    caption: str,
    title: str,
    year: int | None,
    message: Message,
    lang: str,
    note: str,
) -> int:
    """حفظ الملف في قائمة المراجعة اليدوية + تنبيه الأدمن."""
    item_id = await db.add_auto_review_item(
        user_id=getattr(message.from_user, "id", None),
        chat_id=getattr(message.chat, "id", None),
        message_id=getattr(message, "message_id", None),
        file_id=payload.get("file_id"),
        file_unique_id=payload.get("file_unique_id"),
        file_name=payload.get("name"),
        caption=caption,
        title_guess=title,
        year_guess=year,
        size_mb=round(float(payload.get("size") or 0) / (1024 * 1024), 2),
        duration=payload.get("duration"),
        note=note,
    )

    pending = await db.count_auto_review_items("pending")
    await notify_admin(
        bot,
        settings,
        tr(
            "auto_review_alert",
            await admin_lang(db, settings),
            item=item_id,
            title=title or "—",
            year=year or "—",
            file=payload.get("name") or "—",
            size=round(float(payload.get("size") or 0) / (1024 * 1024), 1),
            note=note,
            pending=pending,
        ),
    )
    return item_id


# ---------------------------------------------------------------------------
# المعالجات
# ---------------------------------------------------------------------------
async def handle_incoming_video(
    message: Message,
    *,
    db: Database,
    settings: Any,
    tmdb: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """معالجة ملف فيديو وارِد من اليوزربوت — النشر التلقائي الكامل."""
    if not is_userbot(message, settings):
        return

    # النشر التلقائي من البوت الناشر فقط (البوت الاحتياطي لا ينشر).
    if not getattr(settings, "is_primary", True):
        logger.warning(
            "تجاهل ملف اليوزربوت: البوت الحالي ليس البوت الناشر (primary)."
        )
        return

    # لا تتداخل مع أي تدفّق أدمن جارٍ (رفع حلقات مثلاً).
    try:
        current = await state.get_state()
    except Exception:  # pragma: no cover - حماية
        current = None
    if current is not None:
        return

    payload = payload_with_duration(message)
    if not payload.get("file_id"):
        return

    caption = (message.caption or "").strip()
    file_name = payload.get("name") or ""
    title, year = extract_identity(caption, file_name)
    logger.info(
        "يوزربوت: ملف «%s» — الاسم المستنتج: %s | السنة: %s",
        file_name or "-",
        title or "-",
        year or "-",
    )

    if not title:
        await queue_for_review(
            db,
            settings,
            message.bot,
            payload=payload,
            caption=caption,
            title="",
            year=None,
            message=message,
            lang=lang,
            note="تعذّر استخراج اسم العمل من الوصف أو اسم الملف.",
        )
        return

    result = await publish_work(
        message.bot,
        db,
        settings,
        tmdb,
        title=title,
        year=year,
        payload=payload,
        caption=caption,
        chat_id=getattr(message.chat, "id", None),
        message_id=getattr(message, "message_id", None),
    )

    status = result.get("status")
    admin_language = await admin_lang(db, settings)
    if status == "published":
        await notify_admin(
            message.bot,
            settings,
            tr(
                "auto_publish_published",
                admin_language,
                title=result.get("title") or "—",
                year=result.get("year") or "—",
                link=result.get("link") or "—",
            ),
        )
        return

    if status == "duplicate":
        await notify_admin(
            message.bot,
            settings,
            tr(
                "auto_publish_duplicate",
                admin_language,
                title=result.get("title") or "—",
                year=result.get("year") or "—",
                link=result.get("link") or "—",
            ),
        )
        return

    if status == "failed":
        await notify_admin(
            message.bot,
            settings,
            tr(
                "auto_publish_failed",
                admin_language,
                title=result.get("title") or "—",
                error=result.get("error") or "—",
            ),
        )
        return

    # لا يوجد تطابق → قائمة المراجعة اليدوية + تنبيه.
    await queue_for_review(
        db,
        settings,
        message.bot,
        payload=payload,
        caption=caption,
        title=title,
        year=year,
        message=message,
        lang=lang,
        note="لم يُعثر على تطابق في TMDB.",
    )


@router.message(F.video)
async def on_userbot_video(
    message: Message,
    db: Database,
    settings: Any,
    tmdb: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """فيديو وارد من اليوزربوت → نشر تلقائي."""
    await handle_incoming_video(
        message, db=db, settings=settings, tmdb=tmdb, lang=lang, state=state
    )


@router.message(F.document)
async def on_userbot_document(
    message: Message,
    db: Database,
    settings: Any,
    tmdb: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """ملف فيديو مُرسل كـ document → نشر تلقائي."""
    document = message.document
    mime = (document.mime_type or "") if document else ""
    name = (document.file_name or "") if document else ""
    if not mime.startswith("video/") and not name.lower().endswith(VIDEO_EXTENSIONS):
        return
    await handle_incoming_video(
        message, db=db, settings=settings, tmdb=tmdb, lang=lang, state=state
    )


# ---------------------------------------------------------------------------
# أوامر الأدمن لقائمة المراجعة اليدوية
# ---------------------------------------------------------------------------
@router.message(Command("autolist"))
async def cmd_autolist(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض قائمة المراجعة اليدوية (الأحدث أولاً)."""
    if not is_admin(message, settings):
        return

    items = await db.list_auto_review_items("pending", limit=20)
    if not items:
        await message.answer(tr("autolist_empty", lang))
        return

    lines = [tr("autolist_title", lang, count=len(items))]
    for item in items:
        lines.append(
            tr(
                "autolist_item",
                lang,
                id=item.get("id"),
                title=item.get("title_guess") or "—",
                year=item.get("year_guess") or "—",
                file=item.get("file_name") or "—",
            )
        )
    lines.append(tr("autolist_hint", lang))
    await message.answer("\n".join(lines))


@router.message(Command("autopublish"))
async def cmd_autopublish(
    message: Message,
    db: Database,
    settings: Any,
    tmdb: Any,
    lang: str,
) -> None:
    """
    نشر عنصر من قائمة المراجعة اليدوية.

        /autopublish <رقم>            — بالاسم المستنتج
        /autopublish <رقم> <اسم>      — باسم محدّد من الأدمن
    """
    if not is_admin(message, settings):
        return

    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 2:
        await message.answer(tr("auto_cmd_usage", lang))
        return

    try:
        item_id = int(parts[1])
    except ValueError:
        await message.answer(tr("auto_cmd_usage", lang))
        return

    item = await db.get_auto_review_item(item_id)
    if not item or item.get("status") != "pending":
        await message.answer(tr("auto_item_missing", lang))
        return

    title = parts[2].strip() if len(parts) > 2 else str(item.get("title_guess") or "")
    year = item.get("year_guess")

    if not title:
        await message.answer(tr("auto_cmd_usage", lang))
        return

    payload = {
        "file_id": item.get("file_id"),
        "file_unique_id": item.get("file_unique_id"),
        "name": item.get("file_name") or "",
        "size": float(item.get("size_mb") or 0) * (1024 * 1024),
        "duration": item.get("duration"),
    }

    result = await publish_work(
        message.bot,
        db,
        settings,
        tmdb,
        title=title,
        year=year,
        payload=payload,
        caption=str(item.get("caption") or ""),
        chat_id=item.get("chat_id"),
        message_id=item.get("message_id"),
    )

    status = result.get("status")
    if status == "published":
        await db.set_auto_review_status(item_id, "published")
        await message.answer(
            tr(
                "auto_publish_published",
                lang,
                title=result.get("title") or "—",
                year=result.get("year") or "—",
                link=result.get("link") or "—",
            )
        )
        return

    if status == "duplicate":
        await db.set_auto_review_status(item_id, "skipped", "عمل منشور مسبقاً")
        await message.answer(
            tr(
                "auto_publish_duplicate",
                lang,
                title=result.get("title") or "—",
                year=result.get("year") or "—",
                link=result.get("link") or "—",
            )
        )
        return

    if status == "failed":
        await message.answer(
            tr(
                "auto_publish_failed",
                lang,
                title=result.get("title") or "—",
                error=result.get("error") or "—",
            )
        )
        return

    await message.answer(tr("auto_cmd_usage", lang))