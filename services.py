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
from typing import Any, Sequence
from urllib.parse import quote

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    FSInputFile,
    InlineKeyboardMarkup,
    Message,
)

from config import Settings
from locales import tr

logger = logging.getLogger(__name__)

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


def build_movie_caption(
    movie: dict[str, Any],
    lang: str,
    *,
    views: int | None = None,
    episodes_count: int | None = None,
    rating_summary: dict[str, int] | None = None,
) -> str:
    """
    بناء نص بطاقة العمل (caption) الذي يظهر في القناة وفي المحادثة.

    تُستخدم الدالة نفسها في المعاينة قبل النشر وفي بطاقة المستخدم، وحينها
    تُستبدل بعض الحقول بنسخة مختصرة أو موسّعة.
    """
    title = movie.get("title_ar") or movie.get("title_en") or "—"
    year = movie.get("year") or "—"
    is_series = movie.get("media_type") == "tv"
    kind = tr("movie_type_series" if is_series else "movie_type_movie", lang)

    genres = "، ".join(movie.get("genres") or []) or "—"
    rating = float(movie.get("rating") or 0)

    lines: list[str] = [f"🎬 <b>{title}</b> ({year})", f"{kind}  •  ⭐ {rating}/10"]
    lines.append(f"🎭 {genres}")

    runtime = movie.get("runtime")
    if runtime:
        lines.append(f"⏱ {format_runtime(runtime, lang)}")

    if is_series:
        seasons = int(movie.get("total_seasons") or 0)
        episodes = int(movie.get("total_episodes") or 0)
        lines.append(f"🗂 {tr('movie_seasons', lang)}: {seasons}  •  🎞 {tr('movie_episodes', lang)}: {episodes}")

    if views is not None:
        lines.append(f"👁 {tr('movie_views', lang)}: {format_number(views)}")

    if episodes_count is not None:
        lines.append(f"🎞 {tr('episodes_available', lang, count=format_number(episodes_count))}")

    if rating_summary and rating_summary.get("total"):
        lines.append(
            f"⭐ {tr('movie_rating', lang)}: "
            f"🔥 {rating_summary.get('fire', 0)} • "
            f"👍 {rating_summary.get('like', 0)} • "
            f"👎 {rating_summary.get('dislike', 0)}"
        )

    overview = (movie.get("overview") or "").strip()
    if not overview:
        overview = tr("movie_no_overview", lang)

    lines.append("")
    lines.append(overview)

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
    rating_summary: dict[str, int] | None = None,
) -> Message:
    """
    إرسال بطاقة العمل مع البوستر إن توفّر.

    يرسل الصورة مع النص كتعليق، وإن تعذّر إرسال الصورة (حجم أو نوع غير
    مدعوم) يُرسل النص وحده — فلا يفشل العرض أبداً.
    """
    caption = build_movie_caption(
        movie,
        lang,
        views=views,
        episodes_count=episodes_count,
        rating_summary=rating_summary,
    )
    poster = movie.get("poster_url") or movie.get("poster_path")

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
async def delete_messages_later(
    bot: Bot,
    chat_id: int,
    message_ids: Sequence[int],
    delay: int,
) -> None:
    """
    حذف الرسائل بعد المدة المحدَّدة (المهمة تعمل في الخلفية).

    تُستدعى عبر asyncio.create_task عند إرسال الملف.
    """
    if delay <= 0:
        return
    try:
        await asyncio.sleep(delay)
    except asyncio.CancelledError:
        raise
    for message_id in message_ids:
        if not message_id:
            continue
        try:
            await bot.delete_messages(chat_id=chat_id, message_ids=[message_id])
        except TelegramAPIError as exc:
            logger.info("تعذّر حذف الرسالة %s: %s", message_id, exc)


async def deliver_episode(
    bot: Bot,
    settings: Settings,
    episode: dict[str, Any],
    user_id: int,
    lang: str,
    *,
    caption: str | None = None,
    db: Any | None = None,
) -> bool | None:
    """
    إرسال حلقة إلى المستخدم مع التحذير والحذف التلقائي.

    تسلسل العمل:
        0. **حارس الاشتراك الإجباري**: لا يُسلَّم أي ملف قبل أن يؤكد
           تيليجرام أن المستخدم مشترك في القناة الرئيسية (وأي قنوات
           إجبارية إضافية).
        1. نسخ الرسالة من قناة الأرشيف (copy_message) — وهذا ما يجعل
           الملف متاحاً للبوتات الاحتياطية كلها.
        2. إن تعذّر النسخ، يُرسل file_id مباشرةً (يعمل للبوت الناشر فقط).
        3. إرسال رسالة تحذير فصحى تذكر مهلة الحذف.
        4. جدولة حذف الملف والتحذير معاً عبر asyncio.create_task.

    تعيد True عند النجاح، False عند الفشل، وNone عند الحجب بسبب
    عدم الاشتراك (وفي هذه الحالة أُرسلت رسالة الطلب مسبقاً).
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

    sent_id: int | None = None

    archive_chat_id = episode.get("archive_chat_id")
    archive_message_id = episode.get("archive_message_id")

    if archive_chat_id and archive_message_id:
        try:
            copied = await bot.copy_message(
                chat_id=user_id,
                from_chat_id=archive_chat_id,
                message_id=int(archive_message_id),
                caption=caption,
                parse_mode="HTML",
            )
            sent_id = copied.message_id
        except TelegramAPIError as exc:
            logger.warning(
                "تعذّر نسخ الحلقة من الأرشيف (%s / %s): %s",
                archive_chat_id, archive_message_id, exc,
            )

    if sent_id is None:
        file_id = episode.get("file_id")
        if not file_id:
            logger.error("لا يوجد ملف ولا مرجع أرشيف للحلقة %s", episode.get("id"))
            return False
        try:
            sent = await bot.send_document(
                chat_id=user_id,
                document=file_id,
                caption=caption,
                parse_mode="HTML",
            )
            sent_id = sent.message_id
        except TelegramAPIError as exc:
            logger.error("تعذّر إرسال الملف للمستخدم %s: %s", user_id, exc)
            return False

    warning_id: int | None = None
    if settings.delete_warning_enabled:
        try:
            warning = await bot.send_message(
                chat_id=user_id,
                text=tr("delete_warning", lang, seconds=settings.media_delete_after),
                parse_mode="HTML",
            )
            warning_id = warning.message_id
        except TelegramAPIError as exc:
            logger.warning("تعذّر إرسال رسالة التحذير: %s", exc)

    to_delete = [mid for mid in (sent_id, warning_id) if mid]
    if to_delete:
        asyncio.create_task(
            delete_messages_later(
                bot=bot,
                chat_id=user_id,
                message_ids=to_delete,
                delay=settings.media_delete_after,
            )
        )

    return True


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
def build_short_link(base_url: str, target: str) -> str:
    """
    بناء رابط الاختصار الذي يفتحه المستخدم مقابل تصريح مشاهدة.

    يدعم ثلاثة صيغ لعنوان الخدمة:
        * قالب فيه {target}       : https://short.io/{target}
        * رابط فيه ?               : https://short.io/?url={target}
        * رابط بسيط                : https://short.io (يُضاف ?url=)
    """
    base = (base_url or "").strip()
    if not base:
        return ""
    encoded = quote(target, safe="")
    if "{target}" in base:
        return base.replace("{target}", encoded)
    if "?" in base:
        return f"{base}&url={encoded}"
    return f"{base}?url={encoded}"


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
