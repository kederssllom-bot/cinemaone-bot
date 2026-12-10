"""
services.py — طبقة الخدمات المشتركة (Shared Application Services)
===================================================================
تحتوي المنطق الذي يستخدمه أكثر من معالج:

    * بناء نص بطاقة العمل (بمقاس واحد لكل اللغات).
    * إرسال الملف من قناة الأرشيف عبر copy_message مع حذف مؤقت.
    * إشعار الأدمن فوراً (بلاغات وطلبات).
    * بناء رابط الاختصار الذي يمنح تصريح المشاهدة.

القاعدة الذهبية هنا: الملف يُنسخ من قناة الأرشيف وليس من file_id، لأن
file_id صالح للبوت الذي رفعه فقط، بينما نسخة الأرشيف تعمل مع البوتات
الثلاثة جميعاً.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Sequence

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    FSInputFile,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardMarkup,
)

from config import Settings
from database import episode_number_of
from locales import escape_html, format_delete_duration, tr
from tmdb_api import OverviewTranslator, overview_needs_translation

logger = logging.getLogger(__name__)

# قاعدة صور TMDB (المسار المخزَّن في قاعدة البيانات نسبي دائماً)
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"

# ترتيب الجودات: الرقم الأكبر يعني جودة أفضل
QUALITY_RANKS: dict[str, int] = {
    "4k": 4, "2160p": 4, "uhd": 4,
    "1440p": 3, "2k": 3, "qhd": 3,
    "1080p": 2, "fhd": 2, "fullhd": 2, "full hd": 2,
    "720p": 1, "hd": 1,
    "480p": 0, "sd": 0,
}


# ---------------------------------------------------------------------------
# القصة العربية: ترجمة تلقائية عند غيابها من TMDB
# ---------------------------------------------------------------------------
# مترجم القصة المشترك (يُضبط عند بدء التشغيل من main.py)
_TRANSLATOR: OverviewTranslator | None = None


def set_translator(translator: OverviewTranslator | None) -> None:
    """
    ضبط مترجم القصة المشترك.

    يُستدعى عند بدء التشغيل كي تستعمل طبقة TMDB وطبقة الخدمات
    مترجماً واحداً (مع تخزين مؤقت مشترك للنصوص المترجمة).
    """
    global _TRANSLATOR
    if translator is not None:
        _TRANSLATOR = translator


def get_translator() -> OverviewTranslator:
    """
    الحصول على مترجم القصة (ينشئه من إعدادات الذكاء الاصطناعي عند الحاجة).

    المسار الأساسي: Google Translate المجاني.
    المسار الاحتياطي: OpenRouter بالمفتاح الموجود في الإعدادات.
    """
    global _TRANSLATOR
    if _TRANSLATOR is None:
        from config import settings as app_settings

        _TRANSLATOR = OverviewTranslator(
            ai_api_key=getattr(app_settings, "ai_api_key", None),
            ai_base_url=getattr(app_settings, "ai_base_url", ""),
            ai_model=getattr(app_settings, "ai_model", ""),
            ai_models=getattr(app_settings, "ai_models", ()),
        )
    return _TRANSLATOR


async def ensure_arabic_overview(
    movie: dict[str, Any],
    *,
    translator: OverviewTranslator | None = None,
) -> dict[str, Any]:
    """
    ضمان وجود قصة عربية سليمة قبل بناء نص المنشور.

    الحالات التي تُترجم فيها القصة تلقائياً:
        * القصة العربية فارغة (أفلام 2026 الحديثة مثلاً).
        * القصة العربية مطابقة للقصة الإنجليزية.
        * القصة العربية إنجليزية أصلاً (لا تحوي أحرفاً عربية).

    تُرجع نفس القاموس بعد تحديث حقل «overview» (المُعدَّل في مكانه).
    """
    if not isinstance(movie, dict):
        return movie

    arabic = (movie.get("overview") or "").strip()
    english = (movie.get("overview_en") or "").strip()
    if not overview_needs_translation(arabic, english):
        return movie

    translator = translator or get_translator()
    try:
        translated = await translator.translate_to_arabic(english)
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.warning("تعذّرت ترجمة القصة إلى العربية: %s", exc)
        return movie

    if translated:
        movie["overview"] = translated
    return movie


def story_blocks(movie: dict[str, Any]) -> tuple[str, str]:
    """
    قصّتا القصة المعروضة: (العربية، الإنجليزية).

    القاعدة: الاقتباس الأول عربي والاقتباس الثاني إنجليزي دائماً.
    وإن تعذّرت القصة العربية تُعرض القصة الإنجليزية مرة واحدة فقط
    (لا تُكرَّر مرتين).
    """
    arabic = (movie.get("overview") or "").strip()
    english = (movie.get("overview_en") or "").strip()

    if arabic and english:
        # القصة العربية تطابق الإنجليزية (الترجمة لم تُنفَّذ) ← تُعرض مرة واحدة
        if _same_text(arabic, english):
            arabic = ""

    return arabic, english


def _same_text(first: str, second: str) -> bool:
    """مقارنة نصين بعد تجاهل المسافات وعلامات الترقيم."""
    def normalize(text: str) -> str:
        return re.sub(r"[\s.,،؛;:!?\"'«»()\[\]—-]+", "", text).lower()

    return normalize(first) == normalize(second)



# ---------------------------------------------------------------------------
# العنوان الرئيسي للعمل + إعداد الحماية
# ---------------------------------------------------------------------------
# مفتاح إعداد «الحماية والحذف التلقائي» في جدول settings
PROTECTION_SETTING_KEY = "media_protection_enabled"


def primary_title(movie: dict[str, Any]) -> str:
    """
    العنوان الرئيسي للعمل — الاسم الإنجليزي/الأصلي (اللاتيني).

    الاسم المعتمد في كل مكان هو الاسم الإنجليزي (title_en / title القادم من
    استجابة en-US في TMDB)، ولا يُلجأ للترجمة العربية إلا عند غيابه، مع
    بقاء القصة بالعربية والإنجليزية والتصنيفات كما هي.
    """
    for key in ("title_en", "title", "title_ar", "original_title"):
        value = str(movie.get(key) or "").strip()
        if value:
            return value
    return "—"


async def is_protection_enabled(db: Any | None, settings: Settings) -> bool:
    """
    هل «الحماية والحذف التلقائي» مفعّل؟

    معطّل افتراضياً: يُسمح بالتحويل ولا يُحذف الملف تلقائياً.
    يمكن تفعيله/إيقافه بضغطة زر من لوحة الأدمن (/admin).
    """
    default = bool(getattr(settings, "media_protection_enabled", False))
    if db is None:
        return default
    try:
        return await db.get_bool_setting(PROTECTION_SETTING_KEY, default)
    except Exception as exc:  # pragma: no cover - قاعدة البيانات
        logger.warning("تعذّر قراءة إعداد الحماية: %s", exc)
        return default


# ---------------------------------------------------------------------------
# مدة الحذف التلقائي بعد التسليم
# ---------------------------------------------------------------------------
# القيمة الافتراضية: دقيقة واحدة (60 ثانية). يمكن للأدمن تعديلها من
# /admin ← ⚙️ إعدادات النظام ← ⏱ مدة حذف الفيديو.
DELETE_AFTER_SETTING_KEY = "media_delete_after"
DEFAULT_DELETE_AFTER_SECONDS = 60


async def get_delete_after(db: Any | None, settings: Settings) -> int:
    """
    مدة حذف الفيديو ورسالة التنبيه بعد التسليم (بالثواني).

    تُقرأ من جدول الإعدادات (ما يضبطه الأدمن من اللوحة)، فإن لم توجد
    تُؤخذ من متغير البيئة MEDIA_DELETE_AFTER (افتراضياً دقيقة واحدة).
    """
    default = int(getattr(settings, "media_delete_after", DEFAULT_DELETE_AFTER_SECONDS) or DEFAULT_DELETE_AFTER_SECONDS)
    if db is None:
        return default
    try:
        raw = await db.get_setting(DELETE_AFTER_SETTING_KEY)
    except Exception as exc:  # pragma: no cover - قاعدة البيانات
        logger.warning("تعذّر قراءة مدة الحذف التلقائي: %s", exc)
        return default
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


# -------------------------------------------------------------------
# تنسيقات
# -------------------------------------------------------------------
def format_runtime(minutes: int | None, lang: str) -> str:
    """تحويل الدقائق إلى صيغة نصية مقروءة."""
    if not minutes:
        return "—"
    hours, mins = divmod(int(minutes), 60)
    if lang == "ar":
        if hours and mins:
            return f"{hours} ساعة و{mins} دقيقة"
        if hours:
            return f"{hours} ساعة"
        return f"{mins} دقيقة"
    if hours and mins:
        return f"{hours}h {mins}m"
    if hours:
        return f"{hours}h"
    return f"{mins}m"


def format_number(value: int) -> str:
    """تنسيق الأعداد الكبيرة بفواصل الآلاف."""
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def build_hashtag(text: str) -> str:
    """
    تحويل النص إلى وسم تيليجرام صالح.

    الوسم لا يقبل المسافات، لذا تُستبدل بالشرطة السفلية — تماماً كما
    يفعل تيليجرام تلقائياً مع الوسوم المكتوبة بالإنجليزية.
    """
    cleaned = re.sub(r"\s+", "_", (text or "").strip()).replace("#", "")
    return f"#{cleaned}" if cleaned else ""


def build_genre_tags(movie: dict[str, Any]) -> list[str]:
    """
    وسوم سطر «التصنيف»: وسم اسم العمل + أول تصنيفين.

    مثال: #Dune • #Action • #Adventure
    """
    tags: list[str] = []
    title_tag = build_hashtag(primary_title(movie))
    if title_tag:
        tags.append(title_tag)
    for genre in list(movie.get("genres") or [])[:2]:
        tag = build_hashtag(str(genre))
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def build_poster_url(movie: dict[str, Any], size: str = "w500") -> str | None:
    """
    مصدر صورة البوستر كما تُمرَّر إلى تيليجرام.

    أفضلية صورة الأدمن المرفوعة (file_id في poster_file_id) ثم مسار TMDB
    (يُحوَّل إلى رابط كامل). تُعيد None إن لم يكن للعمل أي بوستر.
    """
    file_id = str(movie.get("poster_file_id") or "").strip()
    if file_id:
        return file_id
    direct = movie.get("poster_url")
    if direct and str(direct).startswith("http"):
        return str(direct)
    path = movie.get("poster_path")
    if not path:
        return None
    text = str(path)
    if text.startswith("http"):
        return text
    if not text.startswith("/"):
        text = "/" + text
    return f"{TMDB_IMAGE_BASE}/{size}{text}"


def count_available_seasons(episodes: Sequence[dict[str, Any]]) -> int:
    """عدد المواسم المتوفّرة فعلياً في الأرشيف."""
    return len({int(ep.get("season") or 1) for ep in episodes})


def build_movie_caption(
    movie: dict[str, Any],
    lang: str,
    *,
    views: int | None = None,
    episodes_count: int | None = None,
    rating_summary: dict[str, int] | None = None,
    seasons_count: int | None = None,
) -> str:
    """
    بناء نص بطاقة العمل داخل البوت (تُعرض فوق صورة البوستر).

    قواعد العرض:
        * الأفلام: لا تُذكر فيها الحلقات ولا المواسم إطلاقاً.
        * المسلسلات: تُذكر فيها أعداد المواسم والحلقات فقط.
    """
    title = primary_title(movie)
    year = movie.get("year") or "—"
    is_series = movie.get("media_type") == "tv"
    rating = float(movie.get("rating") or 0)

    lines: list[str] = []

    if is_series:
        lines.append(f"{tr('post_label_series', lang)} <b>{title}</b> ({year})")
    else:
        lines.append(f"{tr('post_label_movie', lang)} <b>{title}</b> ({year})")

    lines.append(tr("post_rating_line", lang, rating=rating))
    lines.append(tr("post_genres_line", lang, genres=" • ".join(build_genre_tags(movie))))
    lines.append(tr("post_year_line", lang, year=year))

    if is_series:
        seasons = int(seasons_count or movie.get("total_seasons") or 0)
        episodes = int(episodes_count or movie.get("total_episodes") or 0)
        lines.append(tr("post_seasons_line", lang, count=seasons))
        lines.append(tr("post_episodes_line", lang, count=episodes))
    else:
        lines.append(
            tr("post_runtime_line", lang, runtime=format_runtime(movie.get("runtime"), lang))
        )

    lines.append(tr("post_language_line", lang))
    lines.append(tr("post_views_line", lang, count=format_number(views or 0)))

    if rating_summary and rating_summary.get("total"):
        lines.append(
            f"{tr('movie_rating', lang)}: "
            f"🔥 {rating_summary.get('fire', 0)} • "
            f"👍 {rating_summary.get('like', 0)} • "
            f"👎 {rating_summary.get('dislike', 0)}"
        )

    lines.append("")
    lines.append(tr("post_story_series" if is_series else "post_story_movie", lang))

    overview_ar, overview_en = story_blocks(movie)
    if overview_ar:
        lines.append(f"<blockquote>{overview_ar}</blockquote>")
    if overview_en:
        lines.append(f"<blockquote>{overview_en}</blockquote>")
    if not overview_ar and not overview_en:
        lines.append(tr("movie_no_overview", lang))

    return "\n".join(lines)


def build_channel_caption(
    movie: dict[str, Any],
    *,
    lang: str = "ar",
    views: int | None = None,
    episodes_count: int | None = None,
    seasons_count: int | None = None,
) -> str:
    """
    بناء نص منشور القناة بالقالب المعتمد:

        🎬 فيلم : {الاسم} ({السنة})
        ⭐ التقييم : {التقييم} / 10
        🎭 التصنيف : #{اسم_الفيلم} • #{تصنيف1} • #{تصنيف2}
        📅 سنة الإنتاج : {السنة}
        ⏱️ مدة العرض : {المدة}
        🎙️ اللغة / الترجمة : مترجم للعربية
        👁️ المشاهدات : {العدد}
        -------
        📝 قصة الفيلم :
        <blockquote>القصة بالعربية</blockquote>
        <blockquote>القصة بالإنجليزية</blockquote>
        -------
        ⚙️ روابط التحميل والمشاهدة 👇

    المسلسلات تأخذ العنوان «📺 مسلسل :» وتحلّ محل «مدة العرض» سطرَي
    «عدد المواسم» و«عدد الحلقات».
    """
    title = primary_title(movie)
    year = movie.get("year") or "—"
    is_series = movie.get("media_type") == "tv"
    rating = float(movie.get("rating") or 0)

    lines: list[str] = []

    if is_series:
        lines.append(tr("post_series_title", lang, title=title, year=year))
    else:
        lines.append(tr("post_movie_title", lang, title=title, year=year))

    lines.append(tr("post_rating_line", lang, rating=rating))
    lines.append(tr("post_genres_line", lang, genres=" • ".join(build_genre_tags(movie))))
    lines.append(tr("post_year_line", lang, year=year))

    if is_series:
        seasons = int(seasons_count or movie.get("total_seasons") or 0)
        episodes = int(episodes_count or movie.get("total_episodes") or 0)
        lines.append(tr("post_seasons_line", lang, count=seasons))
        lines.append(tr("post_episodes_line", lang, count=episodes))
    else:
        lines.append(
            tr("post_runtime_line", lang, runtime=format_runtime(movie.get("runtime"), lang))
        )

    lines.append(tr("post_language_line", lang))
    lines.append(tr("post_views_line", lang, count=format_number(views or 0)))

    lines.append(tr("post_separator", lang))
    lines.append(tr("post_story_series" if is_series else "post_story_movie", lang))

    overview_ar, overview_en = story_blocks(movie)
    if overview_ar:
        lines.append(f"<blockquote>{overview_ar}</blockquote>")
    if overview_en:
        lines.append(f"<blockquote>{overview_en}</blockquote>")

    lines.append(tr("post_separator", lang))
    lines.append(tr("post_links_header", lang))

    return "\n".join(lines)


# -------------------------------------------------------------------
# بطاقات الأعمال
# -------------------------------------------------------------------
async def send_movie_card(
    bot: Bot,
    chat_id: int,
    movie: dict[str, Any],
    lang: str,
    keyboard: InlineKeyboardMarkup,
    *,
    views: int | None = None,
    episodes_count: int | None = None,
    seasons_count: int | None = None,
    rating_summary: dict[str, int] | None = None,
) -> Message:
    """
    إرسال بطاقة العمل مع البوستر إن توفّر.

    يرسل الصورة مع النص كتعليق، وإن تعذّر إرسال الصورة (حجم أو نوع غير
    مدعوم) يُرسل النص وحده — فلا يفشل العرض أبداً.

    seasons_count هو عدد المواسم المتاحة فعلاً (يظهر في بطاقة المسلسل).
    """
    await ensure_arabic_overview(movie)
    caption = build_movie_caption(
        movie,
        lang,
        views=views,
        episodes_count=episodes_count,
        seasons_count=seasons_count,
        rating_summary=rating_summary,
    )
    poster = build_poster_url(movie, "w500")

    if poster:
        try:
            return await bot.send_photo(
                chat_id=chat_id,
                photo=poster,
                caption=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        except TelegramAPIError as exc:
            logger.warning("تعذّر إرسال البوستر (%s)، جارٍ إرسال النص فقط.", exc)

    return await bot.send_message(
        chat_id=chat_id,
        text=caption,
        parse_mode="HTML",
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )


# -------------------------------------------------------------------
# إرسال الملفات مع الحماية والحذف المؤقت
# -------------------------------------------------------------------
# مهام الخلفية: نحتفظ بمرجع للمهمة حتى لا يجمّعها Python قبل انتهائها
# (وإلا أُلغيت مهمة حذف الفيديو وبقي الملف في محادثة المستخدم).
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def _spawn_background(coro: Any) -> asyncio.Task[Any]:
    """تشغيل مهمة في الخلفية مع الاحتفاظ بمرجع لها حتى تُنجز."""
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


async def delete_messages_later(
    bot: Bot,
    chat_id: int,
    message_ids: Sequence[int],
    delay: int,
) -> None:
    """
    حذف الرسائل بعد المدة المحدَّدة (المهمة تعمل في الخلفية).

    تُستدعى عبر asyncio.create_task عند إرسال الملف. تُحذف كل الرسائل
    باستدعاء واحد إلى تيليجرام (بلا ضغط إضافي على الطابور).
    """
    if delay <= 0:
        return
    try:
        await asyncio.sleep(delay)
    except asyncio.CancelledError:
        raise
    ids = [int(message_id) for message_id in message_ids if message_id]
    if not ids:
        return
    try:
        await bot.delete_messages(chat_id=chat_id, message_ids=ids)
    except TelegramAPIError as exc:
        logger.info("تعذّر حذف الرسائل %s: %s", ids, exc)


async def _try_copy(
    bot: Bot,
    user_id: int,
    from_chat_id: int,
    message_id: int,
    caption: str | None,
    protect_content: bool = False,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> int | None:
    """
    محاولة نسخ رسالة واحدة من قناة الأرشيف إلى المستخدم.

    تعيد رقم الرسالة المُرسلة، أو None عند الفشل (مع تسجيل السبب).

    reply_markup يسمح بإلحاق أزرار مضمّنة بالنسخة المُرسلة — يُستعمل
    لأزرار التنقل بين الحلقات تحت فيديو الحلقة.
    """
    try:
        copied = await bot.copy_message(
            chat_id=user_id,
            from_chat_id=from_chat_id,
            message_id=int(message_id),
            caption=caption,
            parse_mode="HTML",
            protect_content=protect_content,
            reply_markup=reply_markup,
        )
        return int(copied.message_id)
    except TelegramAPIError as exc:
        logger.warning(
            "تعذّر نسخ الملف من الأرشيف (%s / %s): %s",
            from_chat_id, message_id, exc,
        )
        return None


# -------------------------------------------------------------------
# مصدر الملف: قناة الأرشيف (تعمل مع البوتات الثلاثة)
# -------------------------------------------------------------------
def archive_source(
    settings: Settings,
    episode: dict[str, Any],
) -> tuple[int, int] | None:
    """
    تحديد (معرّف القناة، رقم الرسالة) لنسخة الملف داخل قناة الأرشيف.

    الأولوية لقناة الأرشيف العامة (ARCHIVE_CHANNEL_ID) دائماً، لأن:
        * البوتات الثلاثة (الأساسي والاحتياطيان) مشرفة فيها.
        * رقم الرسالة (archive_message_id) محفوظ في قاعدة البيانات المشتركة
          cinemaone.db، فيصلح للنسخ من أي بوت.
        * أما file_id فيرتبط بالبوت الذي رفع الملف وحده، فلا يصلح لغيره.

    تُعيد None إن لم يتوفّر مرجع صالح في الأرشيف.
    """
    try:
        message_id = int(episode.get("archive_message_id") or 0)
    except (TypeError, ValueError):
        return None
    if not message_id:
        return None

    archive_chat = int(getattr(settings, "archive_channel_id", 0) or 0)
    if archive_chat:
        return archive_chat, message_id

    chat_id = episode.get("archive_chat_id")
    if chat_id:
        try:
            return int(chat_id), message_id
        except (TypeError, ValueError):
            return None
    return None


async def copy_from_archive(
    bot: Bot,
    settings: Settings,
    episode: dict[str, Any],
    user_id: int,
    caption: str | None = None,
    protect_content: bool = False,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> int | None:
    """
    تسليم الملف إلى المستخدم عبر نسخه من قناة الأرشيف (copy_message).

    لماذا copy_message وليس send_video(file_id)؟
        لأن file_id مرتبط بوت واحد فقط (الذي رفع الملف)، فيرفض تيليجرام
        استخدامه في البوتات الأخرى. أما نسخ رسالة الأرشيف فيعمل مع
        البوتات الثلاثة جميعاً لأن الثلاثة مشرفة في القناة نفسها.

    تُجرَّب المراجع بالترتيب:
        1) قناة الأرشيف العامة ARCHIVE_CHANNEL_ID مع رقم الرسالة المحفوظ
           (archive_message_id) — هذا هو المسار الذي يعمل من البوتات الثلاثة.
        2) مرجع الأرشيف المحفوظ مع الحلقة (archive_chat_id + archive_message_id).
        3) البحث داخل قناة الأرشيف عبر file_unique_id أو file_id.

    تعيد رقم الرسالة المُرسلة أو None عند تعذّر النسخ.
    """
    archive_chat_id = episode.get("archive_chat_id")
    archive_message_id = episode.get("archive_message_id")

    # المرجع الأول: قناة الأرشيف العامة (ARCHIVE_CHANNEL_ID) مع رقم
    # الرسالة المحفوظ — يعمل من البوت الأساسي والاحتياطيين جميعاً.
    candidates: list[tuple[int, int]] = []
    source = archive_source(settings, episode)
    if source is not None:
        candidates.append(source)

    # المرجع الثاني: القناة المحفوظة مع الحلقة (إن اختلفت عن الأرشيف).
    if archive_chat_id and archive_message_id:
        pair = (int(archive_chat_id), int(archive_message_id))
        if pair not in candidates:
            candidates.append(pair)

    for chat_id, message_id in candidates:
        sent = await _try_copy(
            bot, user_id, chat_id, message_id, caption, protect_content, reply_markup
        )
        if sent is not None:
            return sent

    # لا مرجع صالح: يُبحث عن الرسالة داخل قناة الأرشيف
    located = await find_archive_message(bot, settings, episode)
    if located is not None:
        return await _try_copy(
            bot, user_id, located[0], located[1], caption, protect_content, reply_markup
        )

    return None


async def deliver_episode(
    bot: Bot,
    settings: Settings,
    episode: dict[str, Any],
    user_id: int,
    lang: str,
    *,
    caption: str | None = None,
    db: Any | None = None,
    movie: dict[str, Any] | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
    reply_keyboard: ReplyKeyboardMarkup | None = None,
) -> bool | None:
    """
    إرسال حلقة إلى المستخدم — رسالة واحدة فقط.

    تسلسل العمل:
        0. **حارس الاشتراك الإجباري**: لا يُسلَّم أي ملف قبل أن يؤكد
           تيليجرام أن المستخدم مشترك في القناة الرئيسية (وأي قنوات
           إجبارية إضافية).
        1. نسخ الرسالة من قناة الأرشيف (copy_message) — وهذا ما يجعل
           الملف متاحاً للبوتات الاحتياطية كلها. المصدر الأول هو قناة
           الأرشيف العامة ARCHIVE_CHANNEL_ID مع رقم الرسالة المحفوظ
           (archive_message_id)، فهو صالح لكل البوتات المشرفة فيها.
        2. إن تعذّر النسخ، يُرسل file_id مباشرةً (يعمل للبوت الناشر فقط).
        3. **رسالة واحدة أنيقة**: الكابشن يجمع العنوان والموسم والحلقة
           والجودة وتنبيه الحذف في نص واحد تحت الفيديو — بلا رسالة
           تنبيه منفصلة وبلا رسالة صغيرة مكرّرة. وتُحذف رسالة الفيديو
           تلقائياً بعد المدة المضبوطة (دقيقة واحدة افتراضياً).

    تعيد True عند النجاح، False عند الفشل، وNone عند الحجب بسبب
    عدم الاشتراك (وفي هذه الحالة أُرسلت رسالة الطلب سابقاً).

    reply_markup : أزرار مضمّنة تُلحق تحت الفيديو (التنقل بين الحلقات).
    reply_keyboard: الكيبورد السفلي المُرسَل مع النسخة (ليتبدّل عند
                    المشاهد)، ثم تُستبدل أزرار الرسالة بأزرار التنقل.
    """
    if db is not None:
        from subscription import enforce_subscription

        allowed = await enforce_subscription(
            bot=bot, db=db, settings=settings, user_id=user_id, lang=lang
        )
        if not allowed:
            logger.info(
                "تم منع تسليم الحلقة %s للمستخدم %s (غير مشترك).",
                episode.get("id"), user_id,
            )
            return None

    protection = await is_protection_enabled(db, settings)

    # مدة الحذف التلقائي — من إعدادات الأدمن (دقيقة واحدة افتراضياً)
    delete_after = await get_delete_after(db, settings)

    # --- كابشن نظيف: العنوان + الموسم/الحلقة + الجودة (بلا تنبيه) ---
    # ملاحظة «السماح بالتحويل» تُرسل كرسالة مستقلة أسفل الفيديو.
    if not caption:
        caption = build_file_caption(
            movie or {},
            episode,
            lang,
            delete_after=delete_after,
            include_warning=False,
        )

    # --- التسليم عبر نسخة قناة الأرشيف (يعمل مع البوتات الثلاثة) ---
    # ملاحظة مهمة: copy_message لا يقبل كيبورداً سفلياً، بل أزراراً
    # مضمّنة فقط. لذلك تُمرَّر أزرار التنقل (InlineKeyboardMarkup) مع
    # النسخة، ويُرسَل الكيبورد السفلي مع رسالة الملاحظة المستقلة.
    # (كان الكيبورد السفلي يُمرَّر للنسخة، فيرفضها تيليجرام ويفشل النسخ
    #  على البوتات الاحتياطية التي لا يصلح فيها file_id.)
    sent_id: int | None = await copy_from_archive(
        bot=bot,
        settings=settings,
        episode=episode,
        user_id=user_id,
        caption=caption,
        protect_content=protection,
        reply_markup=reply_markup,
    )

    if sent_id is None:
        # ملاذ أخير فقط: file_id صالح للبوت الذي رفع الملف (الناشر غالباً).
        # البوتات الاحتياطية لا تصلح له — ولهذا copy_message هو المسار الأساسي.
        file_id = episode.get("file_id")
        if not file_id:
            logger.error(
                "تعذّر تسليم الحلقة %s: لا يوجد مرجع في قناة الأرشيف ولا ملف احتياطي.",
                episode.get("id"),
            )
            return False
        try:
            sent = await bot.send_document(
                chat_id=user_id,
                document=file_id,
                caption=caption,
                parse_mode="HTML",
                protect_content=protection,
                reply_markup=reply_markup,
            )
            sent_id = sent.message_id
        except TelegramAPIError as exc:
            logger.error(
                "تعذّر إرسال الملف للمستخدم %s (ملاذ أخير بـ file_id): %s",
                user_id, exc,
            )
            return False

    # --- أزرار التنقل المضمّنة تحت الفيديو (⬅️ السابقة / ➡️ التالية) ---
    if sent_id is not None and reply_markup is not None:
        try:
            await bot.edit_message_reply_markup(
                chat_id=user_id,
                message_id=sent_id,
                reply_markup=reply_markup,
            )
        except TelegramAPIError as exc:
            logger.warning("تعذّر إرفاق أزرار التنقل بالفيديو: %s", exc)

    # --- رسالة مستقلة: ملاحظة السماح بالتحويل (وتنبيه الحذف) ---
    # لم تعد هذه الملاحظة جزءاً من كابشن النسخة المنسوخة، بل رسالة
    # منفصلة أسفل الفيديو، فتصل للمستخدم ولو نسخ الملف بلا كابشن.
    note_id: int | None = None
    note_text = build_media_note(
        lang,
        delete_after=delete_after,
        protection=protection,
        warning_enabled=bool(getattr(settings, "delete_warning_enabled", True)),
    )
    if note_text:
        try:
            sent_note = await bot.send_message(
                chat_id=user_id,
                text=note_text,
                parse_mode="HTML",
                # الكيبورد السفلي يتبدّل مع رسالة الملاحظة (نسخ الرسالة
                # لا يقبل كيبورداً سفلياً).
                reply_markup=reply_keyboard,
            )
            note_id = int(sent_note.message_id)
        except TelegramAPIError as exc:
            logger.warning("تعذّر إرسال ملاحظة السماح بالتحويل: %s", exc)

    # --- الحذف التلقائي: رسالة الفيديو ورسالة الملاحظة بعد المدة ---
    # (يحذف الملف من محادثة المستخدم بعد دقيقة افتراضياً، فتبقى القناة
    #  محمية من الحظر ويبقى المستخدم حراً في التحويل قبل انتهاء المهلة)
    if sent_id and delete_after > 0:
        message_ids = [sent_id]
        if note_id:
            message_ids.append(note_id)
        _spawn_background(
            delete_messages_later(
                bot=bot,
                chat_id=user_id,
                message_ids=message_ids,
                delay=delete_after,
            )
        )

    return True


async def find_archive_message(
    bot: Bot,
    settings: Settings,
    episode: dict[str, Any],
    *,
    limit: int = 200,
) -> tuple[int, int] | None:
    """
    البحث عن رسالة الملف داخل قناة الأرشيف عبر file_unique_id.

    تُستخدم هذه الطريقة حين لا يكون للعمل مرجع أرشيف محفوظ — وهي شائعة
    حين يرفع الأدمن الملف مباشرةً بدل إعادة توجيهه من قناة الأرشيف.
    الـ file_unique_id ثابت لكل ملف ولا يعتمد على البوت، فيصلح لجميع
    البوتات الثلاثة.
    """
    unique_id = episode.get("file_unique_id")
    file_id = episode.get("file_id")
    if not unique_id and not file_id:
        return None

    archive_chat = int(getattr(settings, "archive_channel_id", 0) or 0)
    episode_chat = episode.get("archive_chat_id")

    chats: list[int] = []
    if episode_chat:
        chats.append(int(episode_chat))
    if archive_chat and archive_chat not in chats:
        chats.append(archive_chat)

    for chat in chats:
        try:
            messages = await bot.get_chat_history(chat, limit=limit)
        except TelegramAPIError as exc:
            logger.warning("تعذّر قراءة قناة الأرشيف (%s): %s", chat, exc)
            continue
        except Exception as exc:  # pragma: no cover - شبكة
            logger.warning("خطأ غير متوقع أثناء قراءة الأرشيف: %s", exc)
            continue

        for message in messages:
            for media in (message.document, message.video, message.animation):
                if media is None:
                    continue
                if unique_id and getattr(media, "file_unique_id", None) == unique_id:
                    return int(chat), int(message.message_id)
                if file_id and getattr(media, "file_id", None) == file_id:
                    return int(chat), int(message.message_id)
    return None


# ---------------------------------------------------------------------------
# سجلّ رسائل الأرشيف التي نسخها البوت بنفسه
# ---------------------------------------------------------------------------
# حين يرفع الأدمن ملفاً إلى محادثة البوت، ينسخه البوت إلى قناة الأرشيف، فيصل
# إشعار channel_post جديد عن هذه الرسالة. ولئلا تُفهرس تلقائياً وتتعارض مع
# الإضافة اليدوية، تُسجَّل أرقام الرسائل التي نسخها البوت هنا وتُتجاهل.
_SELF_ARCHIVE_POSTS: dict[tuple[int, int], float] = {}
_SELF_ARCHIVE_LIMIT = 500


def register_self_archive_post(chat_id: int, message_id: int) -> None:
    """تسجيل رسالة في الأرشيف نسخها البوت بنفسه (لتفادي الفهرسة التلقائية)."""
    now = time.monotonic()
    _SELF_ARCHIVE_POSTS[(int(chat_id), int(message_id))] = now
    if len(_SELF_ARCHIVE_POSTS) > _SELF_ARCHIVE_LIMIT:
        cutoff = now - 3600
        for key in [
            item for item, stamp in _SELF_ARCHIVE_POSTS.items() if stamp < cutoff
        ]:
            _SELF_ARCHIVE_POSTS.pop(key, None)


def is_self_archive_post(chat_id: int, message_id: int) -> bool:
    """هل هذه الرسالة نسخة وضعها البوت بنفسه في قناة الأرشيف؟"""
    return (int(chat_id), int(message_id)) in _SELF_ARCHIVE_POSTS


async def ensure_archive_reference(
    bot: Bot,
    settings: Settings,
    message: Message,
) -> tuple[int | None, int | None]:
    """
    ضمان وجود نسخة من الملف داخل قناة الأرشيف.

    حين يرفع الأدمن الملف مباشرةً إلى محادثة البوت (بدل إعادة توجيهه
    من قناة الأرشيف) لا يوجد مرجع صالح لبقية البوتات، لأن file_id
    مرتبط بالبوت الذي رفعه وحده. لذلك تُنسخ الرسالة إلى قناة الأرشيف
    ويُحفظ رقمها، فيصبح الملف قابلاً للتسليم من البوتات الثلاثة جميعاً.

    تعيد (معرّف القناة، رقم الرسالة) أو (None, None) عند الفشل.
    """
    archive_chat = int(getattr(settings, "archive_channel_id", 0) or 0)
    if not archive_chat or message is None:
        return None, None
    try:
        copied = await bot.copy_message(
            chat_id=archive_chat,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )
        # النسخة التي يضعها البوت لا تُفهرس تلقائياً (تفادياً للتكرار)
        register_self_archive_post(archive_chat, int(copied.message_id))
        return archive_chat, int(copied.message_id)
    except TelegramAPIError as exc:
        logger.warning("تعذّر حفظ الملف في قناة الأرشيف (%s): %s", archive_chat, exc)
        return None, None
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("خطأ غير متوقع أثناء حفظ الملف في الأرشيف: %s", exc)
        return None, None


def episode_quality_rank(quality: str) -> int:
    """ترتيب الجودة — الرقم الأكبر يعني جودة أفضل."""
    key = (quality or "").strip().lower()
    if key in QUALITY_RANKS:
        return QUALITY_RANKS[key]
    digits = re.findall(r"\d+", key)
    if digits:
        value = int(digits[0])
        if value >= 2000:
            return 4
        if value >= 1000:
            return 3
        if value >= 700:
            return 2
        if value >= 400:
            return 1
    return 1


def pick_best_episode(episodes: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """
    اختيار أفضل نسخة من قائمة الملفات.

    تُفضَّل الجودة الأعلى، ثم الموسم الأقدم والحلقة الأولى.
    """
    if not episodes:
        return None
    return sorted(
        episodes,
        key=lambda ep: (
            -episode_quality_rank(str(ep.get("quality") or "")),
            int(ep.get("season") or 1),
            # الرقم الحقيقي للحلقة (عمود episode_number) لا رقم ثابت
            episode_number_of(ep),
            int(ep.get("id") or 0),
        ),
    )[0]


# ---------------------------------------------------------------------------
# كابشن الملف الموحّد
# ---------------------------------------------------------------------------
# ملاحظة «السماح بالتحويل» لم تعد جزءاً من الكابشن: تُرسل الآن كرسالة
# مستقلة أسفل الفيديو (انظر build_media_note).


def build_file_caption(
    movie: dict[str, Any],
    episode: dict[str, Any],
    lang: str,
    *,
    delete_after: int | None = None,
    include_warning: bool = True,
) -> str:
    """
    كابشن الملف المُسلَّم إلى المستخدم — رسالة واحدة أنيقة تحت الفيديو.

    form المسلسلات:
        📺 <b>{title}</b>
        📂 الموسم {season} | 🎬 الحلقة {episode}
        🎞️ الجودة: {quality}

        ⏳ <i>تنبيه الحذف…</i>

    والأفلام بنفس الشكل بلا سطر الموسم والحلقة.

    include_warning يضيف فقرة تنبيه الحذف داخل الكابشن نفسه (بلا رسالة
    منفصلة). وهو معطّل افتراضياً الآن، لأن ملاحظة السماح بالتحويل
    تُرسل كرسالة مستقلة أسفل الفيديو (build_media_note).
    """
    # تُهرَّب رموز HTML حتى لا يفشل نسخ الرسالة (copy_message) بسبب عنوان غريب
    title = escape_html(primary_title(movie))
    quality = escape_html(episode.get("quality") or "720p")
    season = int(episode.get("season") or 1)
    # الرقم الحقيقي للحلقة من عمود episode_number (وليس رقماً ثابتاً)
    number = episode_number_of(episode)
    is_series = movie.get("media_type") == "tv"

    if is_series:
        lines = [
            f"📺 <b>{title}</b>",
        ]
        if number > 0:
            lines.append(f"📂 الموسم {season} | 🎬 الحلقة {number}")
        else:
            # لا رقم محفوظ ⇒ لا نخترع رقماً (الرقم يظهر بعد حفظ الحلقات)
            lines.append(f"📂 الموسم {season}")
        lines.append(f"🎞️ الجودة: {quality}")
    else:
        lines = [
            f"🎬 <b>{title}</b>",
            f"🎞️ الجودة: {quality}",
        ]

    if include_warning:
        if delete_after is None:
            delete_after = 60
        duration = format_delete_duration(int(delete_after), lang)
        lines.append("")
        lines.append(tr("media_delete_warning", lang, duration=duration))

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# ملاحظة السماح بالتحويل — رسالة مستقلة أسفل الفيديو
# ---------------------------------------------------------------------------
def build_media_note(
    lang: str,
    *,
    delete_after: int,
    protection: bool = False,
    warning_enabled: bool = True,
) -> str:
    """
    نص الملاحظة المستقلة التي تُرسل للمستخدم أسفل الفيديو.

    كانت هذه الملاحظة جزءاً من كابشن النسخة المنسوخة، فصارت رسالة
    مستقلة:
        * الحماية مفعّلة (prevent_content) -> رسالة محميّة + تنبيه الحذف.
        * الحماية معطّلة -> ملاحظة السماح بالتحويل + تنبيه الحذف.
        * بلا حذف تلقائي -> ملاحظة السماح بالتحويل وحدها.

    تُعيد نصاً فارغاً إن لم يكن هناك ما يُرسل.
    """
    parts: list[str] = []
    if protection:
        parts.append(tr("media_protection_note", lang))
    else:
        parts.append(tr("media_forward_note", lang))

    if warning_enabled and int(delete_after or 0) > 0:
        parts.append(
            tr(
                "media_delete_warning",
                lang,
                duration=format_delete_duration(int(delete_after), lang),
            )
        )

    return "\n\n".join(part.strip() for part in parts if part).strip()


async def deliver_movie_file(
    bot: Bot,
    settings: Settings,
    movie: dict[str, Any],
    user_id: int,
    lang: str,
    *,
    db: Any | None = None,
    episode: dict[str, Any] | None = None,
) -> bool | None:
    """
    تسليم الملف الفعلي (فيلم أو حلقة) إلى المستخدم.

    تختار أفضل نسخة متاحة في الأرشيف ثم تسلّمها عبر deliver_episode
    التي تتحقق من الاشتراك الإجباري وتنسخ الملف من قناة الأرشيف.

    إن مُرِّرت حلقة محددة (episode) — كما في روابط ep_ID — فتسليمها هي
    بدل اختيار أفضل نسخة.

    تعيد:
        True  — تم التسليم بنجاح.
        False — لا يوجد ملف متاح أو فشل الإرسال.
        None  — حُجب التسليم بسبب عدم الاشتراك (أُرسلت رسالة الطلب).
    """
    if db is None:
        return False

    if episode is None:
        episodes = await db.get_episodes(movie["id"])
        if not episodes:
            logger.info("لا يوجد ملف متاح للعمل %s", movie.get("id"))
            return False
        episode = pick_best_episode(episodes)
    if episode is None:
        return False

    return await deliver_episode(
        bot=bot,
        settings=settings,
        episode=episode,
        user_id=user_id,
        lang=lang,
        db=db,
        movie=movie,
    )


# -------------------------------------------------------------------
# إشعارات الأدمن
# -------------------------------------------------------------------
async def notify_admin(
    bot: Bot,
    settings: Settings,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    """إرسال إشعار فوري إلى حساب المالك. تعيد True عند النجاح."""
    try:
        await bot.send_message(
            chat_id=settings.admin_id,
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
        return True
    except TelegramAPIError as exc:
        logger.error("تعذّر إشعار الأدمن: %s", exc)
        return False


# -------------------------------------------------------------------
# رابط الاختصار
# -------------------------------------------------------------------
async def send_backup_file(bot: Bot, settings: Settings, file_path: str, caption: str) -> bool:
    """إرسال ملف نسخة احتياطية إلى حساب الأدمن."""
    try:
        document = FSInputFile(file_path, filename=file_path.split("/")[-1])
        await bot.send_document(
            chat_id=settings.admin_id,
            document=document,
            caption=caption,
        )
        return True
    except TelegramAPIError as exc:
        logger.error("تعذّر إرسال النسخة الاحتياطية: %s", exc)
        return False
