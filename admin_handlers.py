"""
admin_handlers.py — لوحة إدارة القناة (Admin Panel)
===================================================
كل عمليات المالك:

    * إضافة فيلم أو مسلسل عبر بحث TMDB الذكي (عربي/إنجليزي/IMDb/TMDB)
      مع اختيار النتيجة الصحيحة من أقرب 5 نتائج.
    * استقبال الحلقات بالجملة من قناة الأرشيف مع ترقيم تلقائي وحفظ
      file_id ومعرّف رسالة الأرشيف، ثم حذفها من محادثة الأدمن.
    * معاينة المنشور قبل النشر مع إمكانية تعديل النص يدوياً.
    * النشر في القناة مع ثلاثة أزرار حمراء (سيرفر أساسي + احتياطيان).
    * تحديث المنشور الأصلي تلقائياً عند إضافة حلقة جديدة.
    * صانع المنشورات المخصصة (نص + صورة + أزرار ملوّنة).
    * الإحصاءات، النسخ الاحتياطي، وإعدادات الحماية والحذف التلقائي.

الأمان: كل معالج هنا يتحقق من هوية المالك أولاً، وأي مستخدم آخر يُتجاهل
تماماً دون أي رد.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)

from archive_parser import parse_media_name
from archive_watcher import lookup_tmdb_media
from bulk_import import import_rows, parse_csv
from config import STYLE_DANGER
from database import (
    WORK_TYPE_ANIME,
    WORK_TYPE_MOVIE,
    WORK_TYPE_SERIES,
    Database,
    episode_number_of,
)
from db_backup import create_snapshot
from keyboards import (
    ADMIN_PUBLISHED_PAGE_SIZE,
    POSTER_CTX_MANAGE,
    POSTER_CTX_PREVIEW,
    admin_archive_draft_preview_keyboard,
    admin_archive_draft_search_keyboard,
    admin_archive_drafts_keyboard,
    admin_archive_publish_all_keyboard,
    admin_channels_keyboard,
    admin_custom_buttons_keyboard,
    admin_delete_after_keyboard,
    admin_delete_confirm_keyboard,
    admin_manage_delete_keyboard,
    admin_menu_keyboard,
    admin_movie_actions_keyboard,
    admin_movies_picker_keyboard,
    admin_preview_full_keyboard,
    admin_prep_episodes_keyboard,
    admin_prep_keyboard,
    admin_prep_published_keyboard,
    admin_prep_season_keyboard,
    admin_publish_target_keyboard,
    admin_publish_preview_keyboard,
    admin_published_works_keyboard,
    admin_reports_keyboard,
    admin_requests_keyboard,
    admin_search_results_keyboard,
    admin_series_results_keyboard,
    admin_force_sub_keyboard,
    admin_settings_keyboard,
    build_keyboard,
    channel_post_keyboard,
    extract_start_param,
    group_episodes_by_season,
    link_button,
    markup_from_json,
    markup_to_json,
    replace_deep_link,
    resolve_servers,
    styled_button,
)
from locales import channel_name, format_delete_duration, tr
from middlewares import is_admin, resolve_bot_username
from services import (
    DELETE_AFTER_SETTING_KEY,
    PROTECTION_SETTING_KEY,
    build_channel_caption,
    count_available_seasons,
    ensure_archive_reference,
    ensure_arabic_overview,
    format_number,
    get_delete_after,
    is_protection_enabled,
    primary_title,
    register_self_archive_post,
)
from subscription import (
    get_extra_channels,
    get_removable_channels,
    is_force_subscribe_enabled,
    normalize_channel,
    set_extra_channels,
)

logger = logging.getLogger(__name__)

router = Router(name="admin")

TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

QUALITY_PATTERNS: tuple[tuple[str, str], ...] = (
    ("2160p", "4K"),
    ("4k", "4K"),
    ("uhd", "4K"),
    ("1080p", "1080p"),
    ("fhd", "1080p"),
    ("1080", "1080p"),
    ("720p", "720p"),
    ("hd", "720p"),
    ("480p", "480p"),
    ("sd", "480p"),
    ("360p", "360p"),
)


class AdminFlow(StatesGroup):
    """حالات تدفّق لوحة الأدمن (FSM)."""

    waiting_search = State()        # انتظار اسم العمل للبحث
    waiting_episodes = State()      # استقبال الحلقات بالجملة
    waiting_edit_text = State()     # تعديل نص المنشور
    waiting_custom_text = State()   # نص المنشور المخصص
    waiting_custom_buttons = State()  # أزرار المنشور المخصص
    waiting_import = State()        # انتظار ملف CSV للاستيراد
    waiting_force_sub = State()     # انتظار قناة اشتراك إجباري
    waiting_publish_channel = State()  # انتظار معرّف قناة النشر (أفلام/مسلسلات/أنمي)
    waiting_archive_text = State()  # تعديل نص منشور مسودة الأرشيف
    waiting_archive_search = State()  # تغيير نتيجة TMDB لمسودة الأرشيف
    waiting_series_search = State()   # انتظار اسم المسلسل الجديد (بحث TMDB)
    waiting_series_episodes = State()  # رفع حلقات المسلسل بالترتيب
    waiting_prep_number = State()      # إدخال رقم حلقة جديد (تعديل رقم حلقة)
    waiting_poster = State()           # انتظار صورة البوستر من الأدمن


# ---------------------------------------------------------------------------
# أدوات مساعدة
# ---------------------------------------------------------------------------
def detect_quality(text: str | None) -> str:
    """استنتاج جودة الفيديو من اسم الملف أو التعليق."""
    lowered = (text or "").lower()
    for pattern, quality in QUALITY_PATTERNS:
        if pattern in lowered:
            return quality
    return "720p"


# ---------------------------------------------------------------------------
# استخراج رقم الموسم ورقم الحلقة من نص الحلقة
# ---------------------------------------------------------------------------
# الأنماط المدعومة: S01E03 / S1 E3 / s01.e03 / الحلقة 3 / حلقة 3 /
# Episode 3 / Ep 3 / E03 / الموسم 2 / Season 2.
SEASON_EPISODE_COMBINED_RE = re.compile(
    r"(?i)\bs\s*[.\-_]?\s*(?P<season>\d{1,2})\s*[.\-_]?\s*e\s*[.\-_]?\s*(?P<episode>\d{1,3})\b"
)
SEASON_ONLY_RE = re.compile(
    r"(?i)(?:\bseason\b|\bse\b|موسم)\s*[.\-_:]*\s*(?P<season>\d{1,2})\b"
)
SEASON_SHORT_RE = re.compile(r"(?i)\bs\s*[.\-_]?\s*(?P<season>\d{1,2})\b")
EPISODE_ONLY_RE = re.compile(
    r"(?i)(?:\bepisode\b|\bep\b|\be|حلقة)\s*[.\-_:]*\s*(?P<episode>\d{1,3})\b"
)


def valid_episode_number(value: int | None) -> int | None:
    """
    رقم ترقيم صالح — أكبر من صفر.

    الصفر ليس رقماً صالحاً لأي حلقة أو موسم، فيُعتبر «غير موجود» (None)
    حتى لا يُحفظ رقم بلا معنى.
    """
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def extract_season_episode(text: str | None) -> tuple[int | None, int | None]:
    """
    استخراج (رقم الموسم، رقم الحلقة) من نص — كابشن أو اسم ملف.

    أمثلة مدعومة:
        S01E03  ·  S1 E3  ·  s01.e03  ·  الحلقة 3  ·  Episode 3  ·  Ep 3  ·  E03

    تعيد (None, None) إن لم يُعثر على أي رقم في النص. ولا تُخترع أي
    قيمة افتراضية هنا (لا «1» ولا غيرها): فعند غياب الرقم يتولّى
    الترقيمَ في طبقة القاعدة — آخر حلقة محفوظة في نفس الموسم + واحد.
    """
    value = (text or "").strip()
    if not value:
        return None, None

    # 1) الصيغة المدمجة: الموسم والحلقة معاً (S01E03)
    combined = SEASON_EPISODE_COMBINED_RE.search(value)
    if combined:
        try:
            season = int(combined.group("season"))
            episode = int(combined.group("episode"))
        except (TypeError, ValueError):
            return None, None
        return valid_episode_number(season), valid_episode_number(episode)

    # 2) كل رقم على حدة: «الموسم 2» و«الحلقة 3»
    episode: int | None = None
    season: int | None = None

    episode_match = EPISODE_ONLY_RE.search(value)
    if episode_match:
        try:
            episode = int(episode_match.group("episode"))
        except (TypeError, ValueError):
            episode = None

    season_match = SEASON_ONLY_RE.search(value) or SEASON_SHORT_RE.search(value)
    if season_match:
        try:
            season = int(season_match.group("season"))
        except (TypeError, ValueError):
            season = None

    return valid_episode_number(season), valid_episode_number(episode)


def extract_forward_origin(message: Message) -> tuple[int | None, int | None]:
    """
    استخراج (معرّف القناة، معرّف الرسالة) لمصدر إعادة التوجيه.

    هذا هو ما يسمح لكل بوت من البوتات الثلاثة بنسخ الملف من قناة الأرشيف
    مباشرةً، لأن file_id صالح للبوت الناشر وحده.
    """
    origin = getattr(message, "forward_origin", None)
    if origin is not None:
        chat = getattr(origin, "chat", None)
        message_id = getattr(origin, "message_id", None)
        if chat is not None and message_id:
            return int(chat.id), int(message_id)

    legacy_chat = getattr(message, "forward_from_chat_id", None)
    legacy_message = getattr(message, "forward_from_message_id", None)
    if legacy_chat and legacy_message:
        return int(legacy_chat), int(legacy_message)
    return None, None


def media_payload(message: Message) -> dict[str, Any]:
    """استخراج (file_id, file_unique_id, الحجم, الاسم) من رسالة الوسائط."""
    file_id: str | None = None
    file_unique_id: str | None = None
    size: int = 0
    name: str = ""

    video = message.video
    document = message.document
    animation = message.animation

    if video is not None:
        file_id = video.file_id
        file_unique_id = video.file_unique_id
        size = video.file_size or 0
        name = video.file_name or ""
    elif document is not None:
        file_id = document.file_id
        file_unique_id = document.file_unique_id
        size = document.file_size or 0
        name = document.file_name or ""
    elif animation is not None:
        file_id = animation.file_id
        file_unique_id = animation.file_unique_id
        size = animation.file_size or 0
        name = animation.file_name or ""

    return {
        "file_id": file_id,
        "file_unique_id": file_unique_id,
        "size": size,
        "name": name,
    }


def episode_title(message: Message) -> str | None:
    """أول سطر من التعليق يُعتبر عنوان الحلقة."""
    caption = (message.caption or "").strip()
    if not caption:
        return None
    return caption.splitlines()[0][:120]


async def generate_code(db: Database) -> str:
    """توليد رمز فريد قصير يُستعمل في الروابط العميقة."""
    for _ in range(20):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        if await db.get_movie_by_code(code) is None:
            return code
    # احتياط: رمز أطول بإلحاق طابع زمني
    return f"{secrets.token_hex(4).upper()}"


# ===========================================================================
# 0.5) قنوات النشر (أفلام / مسلسلات / أنمي) ونوع العمل
# ===========================================================================
# معرّفات القنوات تُحفظ في جدول الإعدادات (settings) داخل قاعدة البيانات،
# فتنتقل مع البوتات الثلاثة وتُ backup مع بقية البيانات.
PUBLISH_CHANNEL_KEYS: dict[str, str] = {
    "movie": "publish_channel_movie",
    "series": "publish_channel_series",
    "anime": "publish_channel_anime",
}

# نوع العمل المحفوظ مع كل عمل — يُختار مع زر قناة النشر.
PUBLISH_WORK_TYPES: dict[str, str] = {
    "movie": WORK_TYPE_MOVIE,
    "series": WORK_TYPE_SERIES,
    "anime": WORK_TYPE_ANIME,
}


async def get_publish_channels(db: Database) -> dict[str, str]:
    """قنوات النشر الثلاث المحفوظة في قاعدة البيانات."""
    channels: dict[str, str] = {}
    for target, key in PUBLISH_CHANNEL_KEYS.items():
        try:
            raw = await db.get_setting(key)
        except Exception as exc:  # pragma: no cover - قاعدة البيانات
            logger.warning("تعذّرت قراءة قناة النشر %s: %s", target, exc)
            raw = None
        channels[target] = normalize_channel(str(raw or "")) if raw else ""
    return channels


async def resolve_publish_channel(
    db: Database,
    settings: Any,
    target: str,
) -> tuple[str, bool]:
    """
    قناة النشر المختارة بعد ضغط زرها.

    تُعيد (القناة، هل هي القناة الرئيسية كبديل). فإذا لم تكن القناة
    مضبوطة في قاعدة البيانات تُستعمل القناة الرئيسية مع تنبيه للأدمن.
    """
    channels = await get_publish_channels(db)
    channel = (channels.get(target) or "").strip()
    if channel:
        return channel, False
    main = str(getattr(settings, "main_channel_id", "") or "").strip()
    return main, bool(main)


def poster_source(movie: dict[str, Any]) -> str | None:
    """
    مصدر صورة البوستر كما تُمرَّر إلى تيليجرام.

    الأسبقية لصورة الأدمن المرفوعة (file_id في `poster_file_id`) ثم مسار
    TMDB (يُحوَّل إلى رابط كامل). تُعيد None إن لم يكن للعمل أي بوستر —
    فيُنبّه الأدمن في المعاينة ويضغط «🖼 تغيير البوستر».
    """
    file_id = str(movie.get("poster_file_id") or "").strip()
    if file_id:
        return file_id
    path = str(movie.get("poster_path") or "").strip()
    if not path:
        return None
    if path.startswith(("http://", "https://")):
        return path
    if not path.startswith("/"):
        path = "/" + path
    return f"{TMDB_IMAGE_BASE}/w500{path}"


def poster_file_id_of(message: Message) -> str | None:
    """file_id لأكبر نسخة من الصورة المرفقة في الرسالة (إن وُجدت)."""
    if not message.photo:
        return None
    return message.photo[-1].file_id


def poster_ctx_from_callback(callback_data: str) -> str:
    """
    سياق زر «🖼 تغيير البوستر» المستخرج من بيانات الزر.

    «pv» : الزر على بطاقة معاينة (فيلم/مسلسل أو مسودة أرشيف) — فتُحدَّث
            المعاينة نفسها في مكانها فوراً.
    «mg» : الزر على شاشة إدارة/تفاصيل — فلا تُمسّ تلك الشاشة، بل يُحدَّث
            منشور القناة إن كان العمل منشوراً.
    «»  : أزرار قديمة بلا لاحقة — تُعامل بأمان (بلا حذف أي رسالة).
    """
    parts = (callback_data or "").split(":")
    for index in (3, 4):
        if len(parts) > index and parts[index] in (
            POSTER_CTX_PREVIEW,
            POSTER_CTX_MANAGE,
        ):
            return parts[index]
    return ""


async def build_preview_parts(
    bot: Any,
    movie: dict[str, Any],
    settings: Any,
    db: Database,
    lang: str,
) -> tuple[str, InlineKeyboardMarkup, str | None]:
    """
    أجزاء معاينة العمل: (النص، الأزرار، مصدر الصورة).

    تُستخدم في إرسال المعاينة وفي تحديثها بعد تغيير البوستر، فتكون
    المعاينة واحدة في الحالتين. بلا بوستر يُضاف تنبيه ظاهر يذكّر الأدمن
    بزر «🖼 تغيير البوستر».
    """
    episodes = await db.get_episodes(movie["id"])
    views = await db.get_movie_views(movie["id"])
    is_series = movie.get("media_type") == "tv"
    await ensure_arabic_overview(movie)
    caption = movie.get("custom_caption") or build_channel_caption(
        movie,
        lang=lang,
        views=views,
        episodes_count=len(episodes),
        seasons_count=count_available_seasons(episodes),
    )
    servers = resolve_servers(settings.server_bots, await resolve_bot_username(bot))
    keyboard = admin_preview_full_keyboard(
        movie["id"], movie["code"], servers, lang, is_series
    )
    photo = poster_source(movie)
    if not photo:
        caption = f"{tr('admin_no_poster_warning', lang)}\n\n{caption}"
    return caption, keyboard, photo


async def send_preview(
    bot: Any,
    chat_id: int,
    movie: dict[str, Any],
    settings: Any,
    db: Database,
    lang: str,
    *,
    poster_path: str | None = None,
) -> Message:
    """إرسال معاينة كاملة للمنشور (بالبوستر وأزرار المشاهدة الحمراء)."""
    caption, keyboard, photo = await build_preview_parts(
        bot, movie, settings, db, lang
    )
    if poster_path:
        # يُبقى أفضلية صورة الأدمن (file_id) على مسار TMDB المعطى.
        photo = poster_source({**movie, "poster_path": poster_path})

    if photo:
        try:
            return await bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        except TelegramAPIError as exc:
            logger.warning("تعذّر إرسال بوستر المعاينة: %s", exc)

    return await bot.send_message(
        chat_id=chat_id,
        text=caption,
        parse_mode="HTML",
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )


async def publish_movie(
    bot: Any,
    settings: Any,
    db: Database,
    movie: dict[str, Any],
    lang: str,
    *,
    channel: str | None = None,
    work_type: str | None = None,
) -> tuple[bool, str]:
    """
    نشر العمل في القناة المطلوبة مع أزرار المشاهدة الحمراء الثلاثة.

    `channel` القناة المختارة من الأدمن (معرّف رقمي أو @username)،
    وتُستخدم القناة الرئيسية عند غيابها. و`work_type` نوع العمل
    المحفوظ (فيلم/مسلسل/أنمي).

    تعيد (نجاح, رسالة الخطأ).
    """
    episodes = await db.get_episodes(movie["id"])
    views = await db.get_movie_views(movie["id"])
    is_series = movie.get("media_type") == "tv"
    await ensure_arabic_overview(movie)
    caption = movie.get("custom_caption") or build_channel_caption(
        movie,
        lang=lang,
        views=views,
        episodes_count=len(episodes),
        seasons_count=count_available_seasons(episodes),
    )
    bot_username = await resolve_bot_username(bot)
    servers = resolve_servers(settings.server_bots, bot_username)
    keyboard = channel_post_keyboard(movie["code"], servers, lang, is_series)
    poster = poster_source(movie)
    chat_id = str(channel or getattr(settings, "main_channel_id", "") or "")
    if not chat_id:
        return False, "لا توجد قناة نشر."

    try:
        if poster:
            try:
                message = await bot.send_photo(
                    chat_id=chat_id,
                    photo=poster,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
            except TelegramAPIError:
                message = await bot.send_message(
                    chat_id=chat_id,
                    text=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
        else:
            message = await bot.send_message(
                chat_id=chat_id,
                text=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )
    except TelegramAPIError as exc:
        logger.error("فشل النشر: %s", exc)
        return False, str(exc)

    await db.set_movie_main_message(
        movie["id"], message.chat.id, message.message_id
    )

    # تسجيل المنشور (channel_id + message_id + نص الزر) في ملف النسخ
    # الاحتياطي — ليمكن تحديث روابطه لاحقاً بلا إعادة نشر.
    await record_published_post(
        db,
        chat_id=message.chat.id,
        message_id=message.message_id,
        start_param=movie.get("code"),
        markup=keyboard,
        bot_username=bot_username,
        movie_id=movie["id"],
        lang=lang,
    )

    updates: dict[str, Any] = {"servers": list(servers), "is_published": 1}
    if work_type:
        updates["work_type"] = work_type
    await db.update_movie(movie["id"], **updates)
    return True, ""


async def refresh_channel_post(
    bot: Any,
    settings: Any,
    db: Database,
    movie: dict[str, Any],
    lang: str,
) -> bool:
    """
    تحديث المنشور الأصلي في القناة بعد إضافة حلقات جديدة.

    تُحدَّث فقرة «الحلقات المتاحة» وعدد المشاهدات فقط، مع الحفاظ على
    الأزرار نفسها، فلا يُنشر منشور مكرر.
    """
    if not movie.get("main_chat_id") or not movie.get("main_message_id"):
        return False

    episodes = await db.get_episodes(movie["id"])
    views = await db.get_movie_views(movie["id"])
    await ensure_arabic_overview(movie)
    caption = movie.get("custom_caption") or build_channel_caption(
        movie,
        lang=lang,
        views=views,
        episodes_count=len(episodes),
        seasons_count=count_available_seasons(episodes),
    )
    try:
        await bot.edit_message_caption(
            chat_id=movie["main_chat_id"],
            message_id=movie["main_message_id"],
            caption=caption,
            parse_mode="HTML",
        )
        return True
    except TelegramAPIError:
        try:
            await bot.edit_message_text(
                chat_id=movie["main_chat_id"],
                message_id=movie["main_message_id"],
                text=caption,
                parse_mode="HTML",
            )
            return True
        except TelegramAPIError as exc:
            logger.warning("تعذّر تحديث المنشور: %s", exc)
            return False


def parse_custom_buttons(raw: str) -> list[tuple[str, str, str]]:
    """
    تحليل أزرار المنشور المخصص.

    كل سطر بالشكل:  النص | الرابط | اللون
    الألوان المدعومة: red / green / blue (وافتراضي: أزرق).
    """
    buttons: list[tuple[str, str, str]] = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 2:
            continue
        label = parts[0]
        url = parts[1]
        color = parts[2].lower() if len(parts) > 2 else "blue"
        if color not in {"red", "green", "blue"}:
            color = "blue"
        if not url.startswith(("http://", "https://", "tg://")):
            continue
        buttons.append((label, url, color))
    return buttons


# ===========================================================================
# 1) الأمر /admin والقائمة
# ===========================================================================
@router.message(Command("admin"))
async def cmd_admin(message: Message, db: Database, settings: Any, lang: str) -> None:
    """فتح لوحة الأدمن — على البوت الرسمي فقط."""
    if not is_admin(message, settings):
        if not getattr(settings, "is_primary", True):
            await message.answer(text=tr("admin_primary_only", lang))
        return
    await message.answer(
        text=tr("admin_menu_title", lang, channel=channel_name(lang)),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(
            lang, await db.count_archive_drafts(status="pending")
        ),
    )


@router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """العودة إلى قائمة الأدمن (وتصفير أي تدفّق جارٍ)."""
    if not is_admin(callback, settings):
        await callback.answer()
        return
    # تصفير التدفّق: يلغي الرفع المتتالي وأي بحث معلّق
    await state.clear()
    await callback.message.answer(
        text=tr("admin_menu_title", lang, channel=channel_name(lang)),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(
            lang, await db.count_archive_drafts(status="pending")
        ),
    )
    await callback.answer()


# ===========================================================================
# 2) إضافة عمل: بحث TMDB واختيار النتيجة
# ===========================================================================
@router.callback_query(F.data == "adm:add")
async def cb_admin_add(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء عملية إضافة فيلم أو مسلسل."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    await state.set_state(AdminFlow.waiting_search)
    await state.update_data(results=[])

    await callback.message.answer(
        text=tr("admin_search_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_search)
async def on_admin_search(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    tmdb: Any,
) -> None:
    """تنفيذ البحث في TMDB وعرض أقرب 5 نتائج."""
    if not is_admin(message, settings):
        return

    query = (message.text or "").strip()
    if not query:
        return

    try:
        results = await tmdb.lookup(query, limit=5)
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل البحث في TMDB: %s", exc)
        results = []

    if not results:
        await message.answer(
            text=tr("admin_search_empty", lang),
            parse_mode="HTML",
            reply_markup=build_keyboard(
                [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
            ),
        )
        return

    await state.update_data(results=results)
    await message.answer(
        text=tr("admin_search_results", lang, count=len(results)),
        parse_mode="HTML",
        reply_markup=admin_search_results_keyboard(results),
    )


@router.callback_query(F.data.startswith("adm:pick:"))
async def cb_admin_pick(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    tmdb: Any,
) -> None:
    """
    اختيار النتيجة الصحيحة من نتائج البحث، ثم جلب تفاصيلها الكاملة.

    تُنشأ مسودة (draft) للعمل في قاعدة البيانات بحالة «غير منشور»،
    ويمكن للأدمن إضافة الحلقات ثم النشر.
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        index = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    data = await state.get_data()
    results = data.get("results") or []
    if index < 0 or index >= len(results):
        await callback.answer(tr("error_not_found", lang))
        return

    chosen = results[index]
    try:
        details = await tmdb.get_details(
            chosen.get("media_type", "movie"), int(chosen.get("tmdb_id") or 0)
        )
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل جلب التفاصيل: %s", exc)
        details = None

    if details is None:
        details = chosen

    code = await generate_code(db)
    # الاسم الإنجليزي هو المعتمد دائماً: details["title"] يأتي من استجابة en-US
    title_en = (
        details.get("title_en")
        or details.get("title")
        or details.get("original_title")
        or "—"
    )
    title_ar = details.get("title_ar") or details.get("original_title") or title_en

    movie_id = await db.create_movie(
        code=code,
        media_type=details.get("media_type", "movie"),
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

    # note: set_state(None) يمسح بيانات الحالة، لذلك يُحفظ معرّف المسودة بعده
    await state.set_state(None)
    await state.update_data(draft_movie_id=movie_id, results=[])

    kind = tr(
        "movie_type_series" if details.get("media_type") == "tv" else "movie_type_movie", lang
    )
    genres = "، ".join(details.get("genres") or []) or "—"
    text = tr(
        "admin_movie_details",
        lang,
        title=title_en,
        year=details.get("year") or "—",
        type=kind,
        rating=details.get("rating") or 0,
        genres=genres,
        seasons=details.get("total_seasons") or 0,
        episodes=details.get("total_episodes") or 0,
    )
    text += "\n\n" + tr("admin_movie_code", lang, code=code)

    poster = details.get("poster_path")
    if not poster:
        text = f"{tr('admin_no_poster_warning', lang)}\n\n{text}"
    keyboard = admin_movie_actions_keyboard(movie_id, lang)

    if poster:
        try:
            await callback.message.answer_photo(
                photo=f"{TMDB_IMAGE_BASE}/w500{poster}",
                caption=text,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            await callback.answer()
            return
        except TelegramAPIError:
            pass

    await callback.message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    await callback.answer()


# ===========================================================================
# 2c) إضافة مسلسل جديد: بحث TMDB ثم رفع الحلقات بالترتيب
# ===========================================================================
@router.callback_query(F.data == "adm:add_series")
async def cb_admin_add_series(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء إضافة مسلسل جديد: يطلب من الأدمن كتابة اسم المسلسل."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    await state.set_state(AdminFlow.waiting_series_search)
    await state.update_data(series_results=[])

    await callback.message.answer(
        text=tr("admin_series_search_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_series_search)
async def on_admin_series_search(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    tmdb: Any,
) -> None:
    """البحث عن المسلسل في TMDB وعرض النتائج كأزرار للاختيار."""
    if not is_admin(message, settings):
        return

    query = (message.text or "").strip()
    if not query:
        return

    try:
        results = await tmdb.lookup(query, limit=8)
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل البحث عن المسلسل في TMDB: %s", exc)
        results = []

    # المسلسلات فقط (تُستبعد الأفلام من نتائج هذا المسار)
    series = [
        item for item in results
        if str(item.get("media_type") or "tv") == "tv"
    ]

    if not series:
        await message.answer(
            text=tr("admin_series_search_empty", lang),
            parse_mode="HTML",
            reply_markup=build_keyboard(
                [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
            ),
        )
        return

    await state.update_data(series_results=series)
    await message.answer(
        text=tr("admin_series_search_results", lang, count=len(series)),
        parse_mode="HTML",
        reply_markup=admin_series_results_keyboard(series, lang),
    )


@router.callback_query(F.data.startswith("adm:spick:"))
async def cb_admin_series_pick(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    tmdb: Any,
) -> None:
    """
    اختيار المسلسل الصحيح من نتائج TMDB.

    يُنشأ العمل في القاعدة بحالة «غير منشور» (نوع tv)، ثم ينتقل
    الأدمن إلى وضع «الرفع المتتالي» يبدأ من الموسم الأول.
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        index = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    data = await state.get_data()
    results = data.get("series_results") or []
    if index < 0 or index >= len(results):
        await callback.answer(tr("error_not_found", lang))
        return

    chosen = results[index]
    try:
        tmdb_id = int(chosen.get("tmdb_id") or 0)
    except (TypeError, ValueError):
        tmdb_id = 0
    if not tmdb_id:
        await callback.answer(tr("error_not_found", lang))
        return

    try:
        details = await tmdb.get_details("tv", tmdb_id)
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل جلب تفاصيل المسلسل: %s", exc)
        details = None

    if not isinstance(details, dict) or not details:
        details = chosen
    details["media_type"] = "tv"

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
        media_type="tv",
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

    # الدخول في وضع «تجهيز الحلقات» — معاينة واحدة تتحدّث مع كل حلقة
    await state.set_state(AdminFlow.waiting_series_episodes)
    await state.update_data(
        series_movie_id=movie_id,
        series_season=1,
        prep_movie_id=movie_id,
        prep_kind=PREP_KIND_SERIES,
        prep_season=1,
        prep_preview_chat_id=None,
        prep_preview_message_id=None,
        series_results=[],
    )

    await update_prep_preview(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=1,
        kind=PREP_KIND_SERIES,
    )
    await callback.answer()


async def ensure_series_archive_copy(
    bot: Any,
    settings: Any,
    message: Message,
) -> tuple[int | None, int | None]:
    """
    ضمان وجود نسخة من الحلقة داخل قناة الأرشيف ARCHIVE_CHANNEL_ID.

    لا بد من وضع كل حلقة في قناة الأرشيف لأن file_id مرتبط بالبوت
    الذي رفع الملف وحده، أما نسخ رسالة الأرشيف فيعمل مع البوتات
    الثلاثة جميعاً (الأساسي والاحتياطيين).

    إن كانت الرسالة معاد توجيهها من قناة الأرشيف نفسها فيُستعمل
    مرجعها مباشرةً تفادياً لتكرار النسخة.
    """
    archive_chat = int(getattr(settings, "archive_channel_id", 0) or 0)
    if not archive_chat:
        return None, None

    origin_chat, origin_message = extract_forward_origin(message)
    if origin_chat == archive_chat and origin_message:
        return origin_chat, origin_message

    try:
        copied = await bot.copy_message(
            chat_id=archive_chat,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )
    except TelegramAPIError as exc:
        logger.warning("تعذّر نسخ الحلقة إلى الأرشيف (%s): %s", archive_chat, exc)
        if origin_chat and origin_message:
            return origin_chat, origin_message
        return None, None

    # النسخة التي يضعها البوت لا تُفهرس تلقائياً (تفادياً للتكرار)
    register_self_archive_post(archive_chat, int(copied.message_id))
    return archive_chat, int(copied.message_id)


# ===========================================================================
# طابور استقبال الحلقات (الرفع بالدفعات)
# ===========================================================================
# يرفع الأدمن الحلقات دفعةً واحدة (ألبوم أو رسائل متتالية سريعة)، فيسلّمها
# aiogram معاً فتُعالَج بالتوازي. وحين يحسب كل معالج رقم الحلقة قبل أن
# يحفظ سابقه، تخرج كل الحلقات بالرقم نفسه («الحلقة 1» لكل الحلقات).
#
# الحل: طابور غير محدود وعامل خلفي واحد يختار الرسائل واحدة تلو الأخرى
# بالترتيب، فيُحفظ رقم كل حلقة بعد سابقتها: 1، 2، 3 …
# ---------------------------------------------------------------------------


@dataclass
class EpisodeJob:
    """طلب حفظ حلقة واحدة — ينتظر دوره في الطابور."""

    message: Message
    db: Database
    settings: Any
    state: FSMContext
    lang: str
    movie_id: int
    season: int
    kind: str  # "series" (رفع مسلسل متتالٍ) | "staging" (إضافة حلقات لعمل)


_episode_queue: "asyncio.Queue[EpisodeJob]" = asyncio.Queue()
_episode_worker_task: asyncio.Task | None = None


def episode_queue_size() -> int:
    """عدد الحلقات المنتظرة في الطابور (للتشخيص)."""
    return _episode_queue.qsize()


def _ensure_episode_worker() -> None:
    """تشغيل العامل الخلفي عند أول طلب (إن لم يكن يعمل)."""
    global _episode_worker_task
    if _episode_worker_task is not None and not _episode_worker_task.done():
        return
    _episode_worker_task = asyncio.create_task(
        _episode_worker(), name="episode-intake"
    )
    logger.info("بدأ عامل طابور الحلقات.")


async def _episode_worker() -> None:
    """
    العامل الخلفي: يحفظ الحلقات واحدة تلو الأخرى بالترتيب.

    أي خطأ في حلقة واحدة لا يوقف العامل ولا يُسقط بقية الحلقات.
    """
    while True:
        job = await _episode_queue.get()
        try:
            if job.kind == "series":
                await _process_series_episode(job)
            else:
                await _process_staging_episode(job)
        except asyncio.CancelledError:  # pragma: no cover - إيقاف
            raise
        except Exception as exc:  # pragma: no cover - حماية العامل
            logger.error(
                "خطأ أثناء حفظ الحلقة %s: %s",
                getattr(job.message, "message_id", "?"),
                exc,
            )
        finally:
            _episode_queue.task_done()


async def enqueue_episode(job: EpisodeJob) -> None:
    """وضع الحلقة في الطابور لتُعالَج بالترتيب مع بقية الدفعة."""
    _ensure_episode_worker()
    _episode_queue.put_nowait(job)
    logger.debug(
        "أُضيفت الحلقة %s إلى طابور الحلقات (%d منتظر).",
        getattr(job.message, "message_id", "?"),
        _episode_queue.qsize(),
    )


async def drain_episode_queue(timeout: float = 300.0) -> None:
    """
    انتظار انتهاء كل الحلقات المنتظرة في الطابور.

    تُستدعى قبل النشر أو قبل إنهاء الدفعة، حتى لا يُنشر عملٌ وحلقاته
    لم تُحفظ بعد. ولها مهلة قصوى حتى لا تتجمّد الواجهة لو توقّف
    العامل لأى سبب.
    """
    try:
        await asyncio.wait_for(_episode_queue.join(), timeout=timeout)
    except asyncio.TimeoutError:  # pragma: no cover - حماية
        logger.warning(
            "انتهت مهلة انتظار طابور الحلقات (%d حلقة متبقية).",
            _episode_queue.qsize(),
        )


async def stop_episode_worker() -> None:
    """إيقاف العامل الخلفي عند إغلاق البوت."""
    global _episode_worker_task
    if _episode_worker_task is None:
        return
    _episode_worker_task.cancel()
    try:
        await _episode_worker_task
    except (asyncio.CancelledError, Exception):  # pragma: no cover - إيقاف
        pass
    _episode_worker_task = None


async def resolve_episode_number(
    db: Database,
    movie_id: int,
    season: int,
    detected: int | None,
) -> int:
    """
    رقم الحلقة النهائي.

        * إن وُجد رقم في النص (كابشن أو اسم ملف) يُستخدم كما هو.
        * إن لم يوجد رقم ⇒ آخر حلقة محفوظة في نفس الموسم + واحد.
        * وإن كان الرقم مستخدماً في الموسم نفسه ⇒ ترقيم تلقائي متسلسل.

    لا يوجد هنا أي رقم ثابت — كل الأرقام مشتقّة من المحفوظ فعلاً.
    """
    if detected is not None and int(detected) > 0:
        existing = await db.get_episode_by_number(movie_id, season, int(detected))
        if existing is None:
            return int(detected)
    return await db.next_episode_number(movie_id, season)


# ===========================================================================
# وضع تجهيز الحلقات — معاينة واحدة تتحدّث + أزرار التحكّم
# ===========================================================================
# عند نشر مسلسل (أو أنمي) — أو عند إضافة حلقات إلى عمل منشور — يدخل البوت
# هذا الوضع:
#
#     * تُحفظ كل حلقة فور وصولها (بالترتيب عبر طابور الحلقات).
#     * تُحدَّث رسالة معاينة واحدة بعد كل حلقة (بدل رسالة جديدة لكل حلقة).
#     * أزرار التحكّم: تغيير الموسم، حذف آخر حلقة، تعديل رقم حلقة، وإنهاء.
#
# بيانات الجلسة في FSM:
#     prep_movie_id            — معرّف العمل
#     prep_kind                — "series" (عمل جديد) | "add" (عمل منشور)
#     prep_season              — الموسم الجاري (تُرقَّم فيه الحلقات بلا أرقام)
#     prep_preview_chat_id     — محادثة رسالة المعاينة
#     prep_preview_message_id  — معرّف رسالة المعاينة (تُحدَّث في كل مرة)

PREP_KIND_SERIES = "series"
PREP_KIND_ADD = "add"

# أقصى عدد مواسم يظهر في لوحة اختيار الموسم
PREP_SEASON_PICKER_MAX = 30


def prep_session(data: dict[str, Any]) -> dict[str, Any]:
    """قراءة جلسة تجهيز الحلقات من بيانات FSM."""
    movie_id = (
        data.get("prep_movie_id")
        or data.get("series_movie_id")
        or data.get("staging_movie_id")
    )
    kind = data.get("prep_kind")
    if not kind:
        kind = PREP_KIND_SERIES if data.get("series_movie_id") else PREP_KIND_ADD
    season = data.get("prep_season") or data.get("series_season") or 1
    return {
        "movie_id": int(movie_id) if movie_id else 0,
        "kind": str(kind),
        "season": int(season or 1),
        "preview_chat_id": data.get("prep_preview_chat_id"),
        "preview_message_id": data.get("prep_preview_message_id"),
    }


def prep_episode_label(episode: dict[str, Any], lang: str) -> str:
    """وسم الحلقة داخل المعاينة: ✅ حلقة محفوظة / ✏️ رقمها عدّله الأدمن."""
    number = episode_number_of(episode)
    key = (
        "admin_prep_episode_manual"
        if int(episode.get("manual_number") or 0)
        else "admin_prep_episode_auto"
    )
    return tr(key, lang, number=number)


async def build_prep_text(
    db: Database,
    movie_id: int,
    season: int,
    lang: str,
) -> str:
    """
    نص رسالة المعاينة الواحدة في وضع تجهيز الحلقات.

    يعرض الموسم الجاري ثم حلقات كل موسم مرقّمة:
    «🗂 الموسم 1: ✅ 1 • ✅ 2 • ✅ 3».
    """
    movie = await db.get_movie(movie_id) or {}
    title = primary_title(movie) if movie else "—"
    year = movie.get("year") or "—"
    episodes = await db.get_episodes(movie_id)
    grouped = group_episodes_by_season(episodes)

    lines = [tr("admin_prep_header", lang, title=f"{title} ({year})")]
    lines.append(tr("admin_prep_current_season_line", lang, season=int(season)))
    if episodes:
        for season_number in sorted(grouped):
            items = " • ".join(
                prep_episode_label(episode, lang) for episode in grouped[season_number]
            )
            lines.append(
                tr(
                    "admin_prep_season_line",
                    lang,
                    season=season_number,
                    episodes=items,
                )
            )
        lines.append(tr("admin_prep_total", lang, count=len(episodes)))
    else:
        lines.append(tr("admin_prep_empty", lang))
        lines.append(tr("admin_prep_hint", lang, season=int(season)))
    return "\n".join(lines)


async def update_prep_preview(
    bot: Any,
    chat_id: int,
    db: Database,
    state: FSMContext,
    lang: str,
    *,
    movie_id: int | None = None,
    season: int | None = None,
    kind: str | None = None,
    note: str = "",
    published: bool = False,
    preview_chat_id: int | None = None,
    preview_message_id: int | None = None,
    persist: bool = True,
) -> int | None:
    """
    تحديث رسالة المعاينة الواحدة (أو إرسالها إن لم تكن موجودة).

    تُستدعى بعد كل حلقة تُحفظ، فتتحدّث نفس الرسالة بدل إرسال رسالة
    جديدة لكل حلقة.

    `published` يبدّل اللوحة إلى لوحة ما بعد النشر (زر «➕ إضافة حلقات»
    فقط)، و`persist=False` تُستعمل بعد مسح حالة FSM (فيُحدَّث النص
    بلا إعادة فتح جلسة).
    """
    data = await state.get_data()
    session = prep_session(data)
    target = int(movie_id or session["movie_id"] or 0)
    if not target:
        return None

    current_season = int(season if season is not None else session["season"])
    current_kind = str(kind or session["kind"])

    if persist:
        await state.update_data(
            prep_movie_id=target,
            prep_kind=current_kind,
            prep_season=current_season,
        )

    text = await build_prep_text(db, target, current_season, lang)
    if note:
        text = f"{text}\n\n{note}"
    if published:
        markup = admin_prep_published_keyboard(target, lang)
    else:
        markup = admin_prep_keyboard(
            current_season, lang, can_publish=current_kind == PREP_KIND_SERIES
        )

    chat = int(preview_chat_id or chat_id or session["preview_chat_id"] or 0)
    message_id = preview_message_id or session["preview_message_id"]
    if chat and message_id:
        try:
            await bot.edit_message_text(
                chat_id=chat,
                message_id=int(message_id),
                text=text,
                parse_mode="HTML",
                reply_markup=markup,
            )
            return int(message_id)
        except TelegramAPIError as exc:
            logger.warning("تعذّر تحديث معاينة تجهيز الحلقات: %s", exc)

    sent = await bot.send_message(
        chat_id=chat,
        text=text,
        parse_mode="HTML",
        reply_markup=markup,
    )
    if persist:
        await state.update_data(
            prep_preview_chat_id=chat,
            prep_preview_message_id=int(sent.message_id),
        )
    return int(sent.message_id)


async def start_prep_session(
    callback: CallbackQuery,
    db: Database,
    state: FSMContext,
    lang: str,
    *,
    movie_id: int,
    movie: dict[str, Any] | None = None,
) -> int | None:
    """
    بدء وضع تجهيز الحلقات لمعمل معيّن.

        * عمل منشور ⇒ «add»: تُحفظ الحلقات ويُحدَّث المنشور الأصلي
          (بلا إعادة نشر البوستر).
        * عمل غير منشور ⇒ «series»: يُنشر البوستر مرة واحدة عند الانتهاء.
    """
    work = movie if movie is not None else (await db.get_movie(movie_id) or {})
    kind = PREP_KIND_ADD if work.get("is_published") else PREP_KIND_SERIES
    await state.update_data(
        prep_movie_id=int(movie_id),
        prep_kind=kind,
        prep_season=1,
        prep_preview_chat_id=None,
        prep_preview_message_id=None,
    )
    return await update_prep_preview(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=int(movie_id),
        season=1,
        kind=kind,
    )


async def send_publish_target(
    bot: Any,
    chat_id: int,
    db: Database,
    lang: str,
    state: FSMContext,
) -> bool:
    """
    إرسال أزرار اختيار قناة النشر (نفس منطق الاختيار القائم).

    لا تُنشر هنا ولا تُختار قناة هنا — الاختيار يتم بالضغط على الزر
    نفسه، تماماً كما في المسارات الأخرى.
    """
    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"] or data.get("series_movie_id")
    if not movie_id:
        return False

    movie = await db.get_movie(int(movie_id))
    if movie is None:
        return False

    await bot.send_message(
        chat_id=chat_id,
        text=tr("admin_publish_choose_channel", lang, title=primary_title(movie)),
        parse_mode="HTML",
        reply_markup=admin_publish_target_keyboard(lang, "sr", int(movie_id)),
    )
    return True


async def show_publish_target(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """عرض أزرار اختيار قناة النشر (نفس منطق الاختيار القائم)."""
    ok = await send_publish_target(
        callback.bot, callback.message.chat.id, db, lang, state
    )
    if not ok:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return
    await callback.answer()


# ---------------------------------------------------------------------------
# أزرار وضع تجهيز الحلقات
# ---------------------------------------------------------------------------
@router.callback_query(F.data == "adm:prep:season")
async def cb_admin_prep_season_menu(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """لوحة اختيار الموسم داخل وضع تجهيز الحلقات."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"]
    if not movie_id:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return

    movie = await db.get_movie(movie_id) or {}
    saved = await db.get_seasons(movie_id)
    limit = max(12, int(movie.get("total_seasons") or 0), max(saved or [1]) + 1)
    limit = min(limit, PREP_SEASON_PICKER_MAX)
    seasons = list(range(1, limit + 1))

    await callback.message.answer(
        text=tr("admin_prep_season_picker_title", lang),
        parse_mode="HTML",
        reply_markup=admin_prep_season_keyboard(seasons, session["season"], lang),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:prep:season:"))
async def cb_admin_prep_season_pick(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """اختيار الموسم الجاري — الحلقات الجديدة تُحفظ فيه."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        season = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer()
        return
    if season < 1:
        await callback.answer()
        return

    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"]
    if not movie_id:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return

    await state.update_data(prep_season=season, series_season=season)
    await update_prep_preview(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=season,
        kind=session["kind"],
    )
    await callback.answer(tr("admin_series_season_now", lang, season=season))


@router.callback_query(F.data == "adm:prep:del_last")
async def cb_admin_prep_delete_last(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """حذف آخر حلقة في الموسم الجاري."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"]
    if not movie_id:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return

    episode = await db.get_last_episode_of_season(movie_id, session["season"])
    if episode is None:
        episode = await db.get_last_episode(movie_id)
    if episode is None:
        await callback.answer(tr("admin_prep_delete_none", lang), show_alert=True)
        return

    number = episode_number_of(episode)
    label = tr("admin_prep_episode_btn", lang, number=number)
    await db.delete_episode(int(episode["id"]))

    await update_prep_preview(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=session["season"],
        kind=session["kind"],
    )
    await callback.answer(tr("admin_prep_deleted", lang, title=label))


@router.callback_query(F.data == "adm:prep:edit")
async def cb_admin_prep_edit_menu(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """قائمة حلقات الموسم الجاري — لاختيار الحلقة التي يُعدَّل رقمها."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"]
    if not movie_id:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return

    episodes = [
        episode
        for episode in await db.get_episodes(movie_id)
        if int(episode.get("season") or 1) == int(session["season"])
    ]
    if not episodes:
        await callback.answer(tr("admin_prep_empty", lang), show_alert=True)
        return

    await callback.message.answer(
        text=tr("admin_prep_pick_episode_title", lang),
        parse_mode="HTML",
        reply_markup=admin_prep_episodes_keyboard(episodes, lang),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:prep:pick:"))
async def cb_admin_prep_pick_episode(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """اختيار الحلقة التي سيُعدَّل رقمها — يطلب الرقم الجديد."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        episode_id = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer()
        return

    episode = await db.get_episode(episode_id)
    if episode is None:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return

    await state.set_state(AdminFlow.waiting_prep_number)
    await state.update_data(prep_edit_episode_id=episode_id)

    await callback.message.answer(
        text=tr("admin_prep_edit_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [
                [
                    styled_button(
                        tr("admin_prep_back_btn", lang),
                        callback_data="adm:prep:refresh",
                        style=STYLE_DANGER,
                    )
                ]
            ]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_prep_number)
async def on_admin_prep_number(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """تطبيق رقم الحلقة الجديد على الحلقة المختارة."""
    if not is_admin(message, settings):
        return

    data = await state.get_data()
    session = prep_session(data)
    episode_id = data.get("prep_edit_episode_id")
    if not episode_id:
        await state.set_state(None)
        return

    episode = await db.get_episode(int(episode_id))
    if episode is None:
        await state.set_state(None)
        await message.answer(tr("error_not_found", lang))
        return

    found = re.search(r"\d+", (message.text or "").strip())
    number = valid_episode_number(int(found.group(0)) if found else None)
    if number is None:
        await message.answer(tr("admin_prep_edit_invalid", lang))
        return

    season = int(episode.get("season") or session["season"] or 1)
    movie_id = int(episode.get("movie_id") or session["movie_id"] or 0)

    # لا يُقبل رقم مستخدَم في نفس الموسم (يبقى الرقمان مميّزين)
    existing = await db.get_episode_by_number(movie_id, season, number)
    if existing is not None and int(existing["id"]) != int(episode_id):
        await message.answer(tr("admin_prep_edit_conflict", lang, number=number))
        return

    await db.update_episode_number(int(episode_id), number, season=season, manual=True)

    # العودة إلى وضع تجهيز الحلقات ليستقبل بقية الحلقات
    await state.set_state(
        AdminFlow.waiting_series_episodes
        if session["kind"] == PREP_KIND_SERIES
        else AdminFlow.waiting_episodes
    )
    await state.update_data(prep_edit_episode_id=None)

    await update_prep_preview(
        bot=message.bot,
        chat_id=message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=session["season"],
        kind=session["kind"],
    )
    await message.answer(tr("admin_prep_edit_done", lang, number=number))


@router.callback_query(F.data == "adm:prep:refresh")
async def cb_admin_prep_refresh(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """إعادة رسم رسالة المعاينة (رجوع من القوائم الفرعية)."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    data = await state.get_data()
    session = prep_session(data)
    if not session["movie_id"]:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return

    await update_prep_preview(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=session["movie_id"],
        season=session["season"],
        kind=session["kind"],
    )
    await callback.answer()


@router.callback_query(F.data == "adm:prep:cancel")
async def cb_admin_prep_cancel(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """إلغاء وضع تجهيز الحلقات."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    await state.clear()
    await callback.message.answer(
        text=tr("admin_prep_cancel_btn", lang),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:prep:publish")
async def cb_admin_prep_publish(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """زر «✅ إنهاء ونشر» — يعرض قنوات النشر قبل النشر."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    if not settings.is_primary:
        await callback.message.answer(
            text=tr("admin_backup_role", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    await show_publish_target(callback, db, settings, lang, state)


@router.callback_query(F.data == "adm:prep:finish")
async def cb_admin_prep_finish(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    إنهاء وضع تجهيز الحلقات.

        * عمل جديد ⇒ يعرض قنوات النشر (النشر تتم بالضغط على القناة).
        * عمل منشور ⇒ تُحفظ الحلقات ويُحدَّث المنشور الأصلي فقط
          (بلا إعادة نشر البوستر).
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    data = await state.get_data()
    session = prep_session(data)
    if not session["movie_id"]:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return

    if session["kind"] == PREP_KIND_SERIES:
        if not settings.is_primary:
            await callback.message.answer(
                text=tr("admin_backup_role", lang),
                parse_mode="HTML",
            )
            await callback.answer()
            return
        await show_publish_target(callback, db, settings, lang, state)
        return

    # عمل منشور: حفظ الحلقات وتحديث المنشور الأصلي (بلا إعادة نشر)
    await finish_staging(callback.message, db, settings, lang, state)
    await callback.answer()


@router.message(AdminFlow.waiting_series_episodes)
async def on_admin_series_episode(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    استقبال حلقة ضمن الرفع المتتالي للمسلسل.

    كل فيديو (مرفوع مباشرةً أو معاد توجيهه) يُنسخ تلقائياً إلى قناة
    الأرشيف ARCHIVE_CHANNEL_ID حتى يعمل التسليم من البوتات الثلاثة،
    ثم يُحفظ كحلقة جديدة بالترتيب داخل الموسم الحالي.
    """
    if not is_admin(message, settings):
        return

    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"] or data.get("series_movie_id")
    if not movie_id:
        await state.clear()
        return

    movie_id = int(movie_id)
    season = int(session["season"] or 1)

    # كلمات إنهاء الرفع تُعادل ضغط زر «✅ إنهاء ونشر» —
    # فتعرض قنوات النشر نفسها (الاختيار يتم بالضغط على القناة).
    text = (message.text or "").strip().lower()
    if text in {"تم", "done", "finished", "تم الاستلام", "/done", "نشر"}:
        if not settings.is_primary:
            await message.answer(
                text=tr("admin_backup_role", lang),
                parse_mode="HTML",
            )
            return
        ok = await send_publish_target(
            message.bot, message.chat.id, db, lang, state
        )
        if not ok:
            await message.answer(tr("error_not_found", lang))
        return

    payload = media_payload(message)
    if not payload["file_id"]:
        await message.answer(
            text=tr("admin_series_media_only", lang),
        )
        return

    # الحلقات المرسلة دفعةً واحدة تُوضع في طابور يُعالَج بالترتيب،
    # فلا يسبق بعضها بعضاً في الترقيم (كانت كلها تخرج بالرقم نفسه).
    await enqueue_episode(
        EpisodeJob(
            message=message,
            db=db,
            settings=settings,
            state=state,
            lang=lang,
            movie_id=movie_id,
            season=season,
            kind="series",
        )
    )


async def _process_series_episode(job: EpisodeJob) -> None:
    """
    حفظ حلقة واحدة من طابور الرفع المتتالي (المسلسلات).

    تُستدعى من العامل الخلفي: رسائل الدفعة تُعالَج واحدة تلو الأخرى
    بالترتيب، فيُحسب رقم كل حلقة بعد حفظ سابقتها.
    """
    message = job.message
    db = job.db
    settings = job.settings
    lang = job.lang
    state = job.state
    movie_id = job.movie_id
    season = job.season

    payload = media_payload(message)
    if not payload["file_id"]:
        return

    # نسخة داخل قناة الأرشيف (تعمل مع البوتات الثلاثة)
    archive_chat, archive_message = await ensure_series_archive_copy(
        bot=message.bot,
        settings=settings,
        message=message,
    )

    # --- رقم الموسم والحلقة: من الكابشن أولاً ثم من اسم الملف ---
    detected_season, detected_episode = extract_season_episode(message.caption)
    if detected_episode is None:
        # الكابشن فارغ أو بلا أرقام ⇒ يُفحص اسم الملف
        detected_season, detected_episode = extract_season_episode(payload["name"])

    if detected_season:
        season = int(detected_season)

    # رقم موجود في النص ⇒ يُستخدم، وإلا ⇒ آخر حلقة محفوظة في نفس الموسم + 1
    episode_number = await resolve_episode_number(
        db, movie_id, season, detected_episode
    )

    quality = detect_quality(payload["name"] or message.caption or "")

    await db.add_episode(
        movie_id,
        season=season,
        episode=episode_number,
        episode_number=episode_number,
        title=episode_title(message),
        quality=quality,
        file_id=payload["file_id"],
        file_unique_id=payload["file_unique_id"],
        archive_chat_id=archive_chat,
        archive_message_id=archive_message,
        size_mb=round(payload["size"] / (1024 * 1024), 2) if payload["size"] else 0.0,
        duration=message.video.duration if message.video else None,
    )

    # إن كانت الرسالة مفهرسة مسبقاً فهي ليست جديدة (تُوسم «مرتبطة»)
    if archive_chat and archive_message:
        await db.link_archive_draft(archive_chat, archive_message)

    # لا يُرجَع الموسم إلى الخلف إن كان الأدمن قد انتقل لموسم أحدث
    current = await state.get_data()
    current_season = int(current.get("prep_season") or current.get("series_season") or season)
    session_season = max(current_season, int(season))

    # معاينة واحدة تتحدّث — بلا رسالة جديدة لكل حلقة
    await update_prep_preview(
        bot=message.bot,
        chat_id=message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=session_season,
        kind=PREP_KIND_SERIES,
    )


@router.callback_query(F.data == "adm:snext")
async def cb_admin_series_next_season(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    الانتقال إلى الموسم التالي أثناء رفع الحلقات.

    اختصار قديم — الزر الظاهر الآن هو «📂 الموسم الحالي: N (تغيير)»
    الذي يفتح لوحة اختيار الموسم كاملةً.
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"]
    if not movie_id:
        await callback.answer()
        return

    season = int(session["season"] or 1) + 1
    await state.update_data(series_season=season, prep_season=season)

    await update_prep_preview(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=season,
        kind=session["kind"],
    )
    await callback.answer(tr("admin_series_season_now", lang, season=season))


@router.callback_query(F.data == "adm:sprev")
async def cb_admin_series_prev_season(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    العودة إلى الموسم السابق أثناء رفع الحلقات.

    اختصار قديم — الزر الظاهر الآن هو «📂 الموسم الحالي: N (تغيير)»
    الذي يفتح لوحة اختيار الموسم كاملةً.
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"]
    if not movie_id:
        await callback.answer()
        return

    season = max(1, int(session["season"] or 1) - 1)
    await state.update_data(series_season=season, prep_season=season)

    await update_prep_preview(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=season,
        kind=session["kind"],
    )
    await callback.answer(tr("admin_series_season_now", lang, season=season))


async def publish_series(
    bot: Any,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    chat_id: int,
    *,
    channel: str | None = None,
    work_type: str | None = None,
    movie_id: int | None = None,
    channel_note: str = "",
) -> bool:
    """
    إنهاء الرفع ونشر بطاقة المسلسل في القناة العامة.

    تُنشر البطاقة بأزرار المشاهدة الثلاثة:
    «📺 مشاهدة المسلسل» و«📥 السيرفر الرئيسي» و«🔄 سيرفر احتياطي».

    تُنتظر أولاً الحلقات المحفوظة في الطابور (لو أُرسلت دفعةً واحدة)
    حتى لا يُنشر المسلسل وحلقاته ناقصة.

    `channel`/`work_type` coming من اختيار الأدمن لقناة النشر، و`movie_id`
    يُمرَّر صراحةً عند النشر من شاشة اختيار القناة (بلا اعتماد على FSM).
    """
    await drain_episode_queue()
    data = await state.get_data()
    session = prep_session(data)
    if movie_id is None:
        movie_id = session["movie_id"] or data.get("series_movie_id")

    if not movie_id:
        await state.clear()
        return False

    movie_id = int(movie_id)
    movie = await db.get_movie(movie_id)
    if movie is None:
        await state.clear()
        return False

    total = await db.count_episodes(movie_id)
    if total <= 0:
        # لا حلقات بعد ⇒ تبقى جلسة التجهيز مفتوحة ليستقبلها البوت
        await bot.send_message(
            chat_id=chat_id,
            text=tr("admin_series_no_episodes", lang),
            parse_mode="HTML",
            reply_markup=admin_prep_keyboard(session["season"], lang),
        )
        return False

    await state.clear()

    if not settings.is_primary:
        await bot.send_message(
            chat_id=chat_id,
            text=tr("admin_backup_role", lang),
            parse_mode="HTML",
        )
        return False

    # البوستر يُنشر مرة واحدة: إن كان العمل منشوراً من قبل فلا يُنشر
    # بوستر جديد، بل يُحدَّث المنشور الأصلي (وتبقى الحلقات مرتبطة به).
    if movie.get("is_published") and movie.get("main_message_id"):
        await refresh_channel_post(bot, settings, db, movie, lang)
        await bot.send_message(
            chat_id=chat_id,
            text=tr("admin_prep_already_published", lang),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(
                lang, await db.count_archive_drafts(status="pending")
            ),
        )
        await update_prep_preview(
            bot=bot,
            chat_id=chat_id,
            db=db,
            state=state,
            lang=lang,
            movie_id=movie_id,
            season=session["season"],
            kind=session["kind"],
            preview_chat_id=session["preview_chat_id"],
            preview_message_id=session["preview_message_id"],
            persist=False,
            published=True,
            note=tr("admin_prep_already_published", lang),
        )
        return True

    ok, error = await publish_movie(
        bot, settings, db, movie, lang,
        channel=channel,
        work_type=work_type,
    )
    if not ok:
        await bot.send_message(
            chat_id=chat_id,
            text=tr("admin_publish_failed", lang, error=error),
            parse_mode="HTML",
        )
        return False

    published_text = tr("admin_series_published", lang, title=primary_title(movie))
    if channel_note:
        published_text += "\n" + channel_note
    await bot.send_message(
        chat_id=chat_id,
        text=published_text,
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(
            lang, await db.count_archive_drafts(status="pending")
        ),
    )

    # المعاينة الواحدة تتحوّل إلى بطاقة ما بعد النشر
    await update_prep_preview(
        bot=bot,
        chat_id=chat_id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=session["season"],
        kind=session["kind"],
        preview_chat_id=session["preview_chat_id"],
        preview_message_id=session["preview_message_id"],
        persist=False,
        published=True,
        note=tr("admin_prep_published", lang),
    )
    return True


@router.callback_query(F.data == "adm:spublish")
async def cb_admin_series_publish(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """زر «✅ إنهاء ونشر المسلسل» — يعرض قنوات النشر أولاً."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    if not settings.is_primary:
        await callback.message.answer(
            text=tr("admin_backup_role", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    data = await state.get_data()
    movie_id = data.get("series_movie_id")
    if not movie_id:
        await callback.answer(tr("admin_series_no_episodes", lang), show_alert=True)
        return

    movie = await db.get_movie(int(movie_id))
    if movie is None:
        await callback.answer(tr("error_not_found", lang), show_alert=True)
        return

    await callback.message.answer(
        text=tr(
            "admin_publish_choose_channel",
            lang,
            title=primary_title(movie),
        ),
        parse_mode="HTML",
        reply_markup=admin_publish_target_keyboard(lang, "sr", int(movie_id)),
    )
    await callback.answer()


# ===========================================================================
# 2b) استيراد الحلقات من ملف CSV + عرض رموز الأعمال
# ===========================================================================
@router.message(Command("import"))
async def cmd_import_episodes(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء استيراد مكتبة كاملة من ملف CSV."""
    if not is_admin(message, settings):
        return

    await state.set_state(AdminFlow.waiting_import)
    await message.answer(
        text=tr("admin_import_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
        ),
    )


@router.message(AdminFlow.waiting_import)
async def on_import_file(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    bot: Any,
) -> None:
    """
    استقبال ملف CSV وإدراج الحلقات، ثم تحديث منشورات القناة المتأثرة.

    كل حلقة تُربط برقم رسالتها في قناة الأرشيف، فيقرأها البوت لاحقاً
    عبر copy_message — وهو ما يجعلها تعمل مع البوتات الثلاثة جميعاً.
    """
    if not is_admin(message, settings):
        return

    document = message.document
    if document is None:
        await message.answer(tr("admin_import_need_file", lang))
        return

    raw = await bot.download(document.file_id)
    content = raw.decode("utf-8-sig", errors="replace")

    rows, parse_errors = parse_csv(content)
    if not rows:
        await state.clear()
        lines = "\n".join(parse_errors[:10]) or tr("admin_import_need_file", lang)
        await message.answer(
            text=f"⚠️ {lines}",
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(lang),
        )
        return

    result = await import_rows(db, rows, settings.archive_channel_id)
    await state.clear()

    # تحديث منشورات القناة للأعمال المتأثرة
    for movie_id in result.touched_movies:
        movie = await db.get_movie(movie_id)
        if movie and movie.get("is_published"):
            await refresh_channel_post(bot, settings, db, movie, lang)

    movies_text = ", ".join(str(mid) for mid in result.touched_movies) or "—"
    text = tr(
        "admin_import_done",
        lang,
        inserted=result.inserted,
        skipped=result.skipped,
        failed=result.failed,
        movies=movies_text,
    )
    if result.errors:
        text += "\n\n" + "\n".join(f"• {message}" for message in result.errors[:10])

    await message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )


@router.message(Command("codes"))
async def cmd_codes(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض رموز الأعمال المنشورة (تُستخدم في ملف CSV)."""
    if not is_admin(message, settings):
        return

    movies = await db.list_movies(limit=100, published_only=True)
    if not movies:
        await message.answer(
            text=tr("admin_no_movies", lang),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(lang),
        )
        return

    lines = []
    for movie in movies:
        count = await db.count_episodes(movie["id"])
        title = movie.get("title_en") or movie.get("title_ar") or "—"
        lines.append(f"• <code>{movie['code']}</code> — {title} ({count} حلقة)")

    await message.answer(
        text=tr(
            "admin_codes_title",
            lang,
            count=len(movies),
            items="\n".join(lines),
        ),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )


# ===========================================================================
# 3) استقبال الحلقات بالجملة من قناة الأرشيف
# ===========================================================================
@router.callback_query(F.data.startswith("adm:eps:"))
async def cb_admin_start_episodes(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء استقبال الحلقات لعمل معيّن."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await state.set_state(AdminFlow.waiting_episodes)
    await state.update_data(staging_movie_id=movie_id, staged_message_ids=[])

    await start_prep_session(
        callback=callback,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        movie=movie,
    )
    await callback.answer()


@router.callback_query(F.data == "adm:episodes")
async def cb_admin_episodes_menu(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """اختيار عمل منشور لإضافة حلقات إليه."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    movies = await db.list_movies(limit=50, published_only=True)
    if not movies:
        await callback.message.answer(
            text=tr("admin_no_movies", lang),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(lang),
        )
        await callback.answer()
        return

    await callback.message.answer(
        text=tr("admin_select_movie", lang),
        parse_mode="HTML",
        reply_markup=admin_movies_picker_keyboard(movies, lang),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:selmovie:"))
async def cb_admin_select_movie(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء استقبال الحلقات للعمل المختار."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    await state.set_state(AdminFlow.waiting_episodes)
    await state.update_data(staging_movie_id=movie_id, staged_message_ids=[])

    movie = await db.get_movie(movie_id)
    await start_prep_session(
        callback=callback,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        movie=movie,
    )
    await callback.answer()


@router.message(AdminFlow.waiting_episodes)
async def on_admin_episode(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    استقبال حلقة واحدة ضمن الدفعة.

    تُرقَّم الحلقة تلقائياً بالترتيب، وتُحفظ معرّفات الملف والرسالة الأصلية
    في قناة الأرشيف، ثم تُحذف نسخة الدفعة من محادثة الأدمن عند الإنهاء.
    """
    if not is_admin(message, settings):
        return

    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"] or data.get("staging_movie_id")
    if not movie_id:
        await state.clear()
        return

    text = (message.text or "").strip()
    if text in {"تم", "done", "Done", "تم الاستلام", "/done"}:
        await finish_staging(message, db, settings, lang, state)
        return

    payload = media_payload(message)
    if not payload["file_id"]:
        await message.answer(
            text=tr("error_media_only", lang),
        )
        return

    # الدفعة الواحدة تُعالَج بالترتيب عبر الطابور (رقم كل حلقة بعد سابقتها)
    await enqueue_episode(
        EpisodeJob(
            message=message,
            db=db,
            settings=settings,
            state=state,
            lang=lang,
            movie_id=int(movie_id),
            season=int(session["season"] or 1),
            kind="staging",
        )
    )


async def _process_staging_episode(job: EpisodeJob) -> None:
    """حفظ حلقة واحدة من طابور إضافة الحلقات (عمل منشور سابقاً)."""
    message = job.message
    db = job.db
    settings = job.settings
    lang = job.lang
    state = job.state
    movie_id = job.movie_id
    season = job.season

    payload = media_payload(message)
    if not payload["file_id"]:
        return

    # --- رقم الموسم والحلقة: من الكابشن أولاً ثم من اسم الملف ---
    detected_season, detected_episode = extract_season_episode(message.caption)
    if detected_episode is None:
        detected_season, detected_episode = extract_season_episode(payload["name"])
    if detected_season:
        season = int(detected_season)

    # رقم موجود في النص ⇒ يُستخدم، وإلا ⇒ آخر حلقة محفوظة في نفس الموسم + 1
    episode_number = await resolve_episode_number(
        db, movie_id, season, detected_episode
    )

    quality = detect_quality(payload["name"] or message.caption or "")
    archive_chat, archive_message = extract_forward_origin(message)

    if not archive_chat or not archive_message:
        # الملف رُفع مباشرةً إلى محادثة البوت (لا من قناة الأرشيف):
        # تُنسخ نسخة إلى قناة الأرشيف حتى يتمكّن باقي البوتات من
        # تسليمه عبر copy_message (file_id مرتبط بالبوت الذي رفعه فقط).
        archive_chat, archive_message = await ensure_archive_reference(
            bot=message.bot,
            settings=settings,
            message=message,
        )

    await db.add_episode(
        movie_id,
        season=season,
        episode=episode_number,
        episode_number=episode_number,
        title=episode_title(message),
        quality=quality,
        file_id=payload["file_id"],
        file_unique_id=payload["file_unique_id"],
        archive_chat_id=archive_chat,
        archive_message_id=archive_message,
        size_mb=round(payload["size"] / (1024 * 1024), 2) if payload["size"] else 0.0,
        duration=message.video.duration if message.video else None,
    )

    # إن كان لهذه الرسالة مسودة مفهرسة مسبقاً فهي ليست جديدة:
    # تُوسم «مرتبطة» فتختفي من قائمة المسودات الجاهزة (تفادياً للتكرار).
    await db.link_archive_draft(archive_chat, archive_message)

    data = await state.get_data()
    staged_ids = list(data.get("staged_message_ids") or [])
    staged_ids.append(message.message_id)
    await state.update_data(staged_message_ids=staged_ids)

    # لا يُرجَع الموسم إلى الخلف إن كان الأدمن قد انتقل لموسم أحدث
    current = await state.get_data()
    current_season = int(current.get("prep_season") or season)
    session_season = max(current_season, int(season))

    # معاينة واحدة تتحدّث — بلا رسالة جديدة لكل حلقة
    await update_prep_preview(
        bot=message.bot,
        chat_id=message.chat.id,
        db=db,
        state=state,
        lang=lang,
        movie_id=movie_id,
        season=session_season,
        kind=PREP_KIND_ADD,
    )


@router.callback_query(F.data == "adm:finish_eps")
async def cb_admin_finish_episodes(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """إنهاء الدفعة وعرض معاينة المنشور."""
    if not is_admin(callback, settings):
        await callback.answer()
        return
    await finish_staging(callback.message, db, settings, lang, state)
    await callback.answer()


async def finish_staging(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    إنهاء استلام الحلقات:

        1. انتظار حفظ بقية الحلقات الموجودة في الطابور (لو دفعةً واحدة).
        2. حذف نسخ الحلقات من محادثة الأدمن لإبقائها نظيفة.
        3. تحديث المنشور الأصلي في القناة إن كان العمل منشوراً مسبقاً.
        4. عرض معاينة كاملة قبل النشر.
    """
    await drain_episode_queue()
    data = await state.get_data()
    session = prep_session(data)
    movie_id = session["movie_id"] or data.get("staging_movie_id")
    staged_ids = list(data.get("staged_message_ids") or [])
    await state.clear()

    if not movie_id:
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        return

    # حذف نسخ الحلقات من محادثة الأدمن
    for message_id in staged_ids:
        try:
            await message.bot.delete_messages(
                chat_id=message.chat.id, message_ids=[message_id]
            )
        except TelegramAPIError:
            continue
    if staged_ids:
        await message.answer(tr("admin_cleaned_chat", lang))

    # تحديث المنشور الأصلي إن كان العمل منشوراً (بلا إعادة نشر البوستر)
    if movie.get("is_published"):
        updated = await refresh_channel_post(message.bot, settings, db, movie, lang)
        if updated:
            await message.answer(tr("admin_post_updated", lang))

    await message.answer(
        text=tr("admin_new_episode_notice", lang,
                count=await db.count_episodes(movie_id),
                title=movie.get("title_en") or movie.get("title_ar")),
        parse_mode="HTML",
    )

    # المعاينة الواحدة تُحدَّث لتبيّن الحالة النهائية (بلا رسالة لكل حلقة)
    if session["preview_message_id"]:
        await update_prep_preview(
            bot=message.bot,
            chat_id=message.chat.id,
            db=db,
            state=state,
            lang=lang,
            movie_id=int(movie_id),
            season=session["season"],
            kind=session["kind"],
            preview_chat_id=session["preview_chat_id"],
            preview_message_id=session["preview_message_id"],
            persist=False,
            published=bool(movie.get("is_published")),
            note=tr("admin_prep_saved", lang, count=await db.count_episodes(movie_id)),
        )

    await send_preview(
        bot=message.bot,
        chat_id=message.chat.id,
        movie=movie,
        settings=settings,
        db=db,
        lang=lang,
    )


# ===========================================================================
# 4) تعديل النص يدوياً ثم النشر
# ===========================================================================
@router.callback_query(F.data.startswith("adm:edit:"))
async def cb_admin_edit_text(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """طلب النص الجديد للمنشور."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    await state.set_state(AdminFlow.waiting_edit_text)
    await state.update_data(edit_movie_id=movie_id)

    await callback.message.answer(
        text=tr("admin_edit_prompt", lang),
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_edit_text)
async def on_admin_edit_text(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """حفظ النص الجديد وعرض المعاينة المحدَّثة."""
    if not is_admin(message, settings):
        return

    text = (message.text or "").strip()
    if not text:
        return

    data = await state.get_data()
    movie_id = data.get("edit_movie_id")
    await state.clear()

    movie = await db.get_movie(movie_id) if movie_id else None
    if movie is None:
        await message.answer(tr("error_not_found", lang))
        return

    await db.update_movie(movie_id, custom_caption=text)
    await message.answer(tr("admin_text_updated", lang), parse_mode="HTML")

    await send_preview(
        bot=message.bot,
        chat_id=message.chat.id,
        movie={**movie, "custom_caption": text},
        settings=settings,
        db=db,
        lang=lang,
    )


@router.callback_query(F.data.startswith("adm:publish:"))
async def cb_admin_publish(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """اختيار قناة النشر قبل نشر العمل."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    if not settings.is_primary:
        await callback.message.answer(
            text=tr("admin_backup_role", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    # قبل النشر: اختيار القناة (أفلام / مسلسلات / أنمي) ونوع العمل معها
    await callback.message.answer(
        text=tr(
            "admin_publish_choose_channel",
            lang,
            title=primary_title(movie),
        ),
        parse_mode="HTML",
        reply_markup=admin_publish_target_keyboard(lang, "mv", movie_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:pub:"))
async def cb_admin_publish_direct(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """نشر مباشر من شاشة تفاصيل العمل (بدون حلقات) — مع اختيار القناة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    if not settings.is_primary:
        await callback.message.answer(tr("admin_backup_role", lang), parse_mode="HTML")
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await callback.message.answer(
        text=tr(
            "admin_publish_choose_channel",
            lang,
            title=primary_title(movie),
        ),
        parse_mode="HTML",
        reply_markup=admin_publish_target_keyboard(lang, "mv", movie_id),
    )
    await callback.answer()


# ===========================================================================
# 4.5) اختيار قناة النشر وتنفيذ النشر (فيلم / مسلسل / أنمي)
# ===========================================================================
@router.callback_query(F.data.startswith("adm:pt:"))
async def cb_admin_publish_target(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    نشر العمل في القناة التي اختارها الأدمن.

    الزر يحدّد قناة النشر ونوع العمل المحفوظ مع العمل:
        🎬 قناة الأفلام   -> فيلم
        📺 قناة المسلسلات -> مسلسل
        🎌 قناة الأنمي    -> أنمي

   _actions_: mv (عمل) / sr (مسلسل) / ad (مسودة أرشيف) / all (نشر جماعي).
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    if not settings.is_primary:
        await callback.message.answer(
            text=tr("admin_backup_role", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    if len(parts) < 5:
        await callback.answer()
        return
    action = parts[2]
    try:
        action_id = int(parts[3])
    except (TypeError, ValueError):
        await callback.answer()
        return
    target = parts[4]
    if target not in PUBLISH_CHANNEL_KEYS:
        await callback.answer()
        return

    channel, is_fallback = await resolve_publish_channel(db, settings, target)
    if not channel:
        await callback.message.answer(
            text=tr("admin_channel_missing", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    work_type = PUBLISH_WORK_TYPES[target]
    label = tr(f"admin_publish_target_{target}", lang)

    # --- النشر الجماعي: طلب التأكيد ثم نشر الكل في القناة المختارة ---
    if action == "all":
        drafts = await db.list_archive_drafts(status="pending", limit=50)
        if not drafts:
            await callback.message.answer(
                text=tr("admin_archive_drafts_empty", lang),
                parse_mode="HTML",
            )
            await callback.answer()
            return
        ready = [draft for draft in drafts if _draft_is_publishable(draft)]
        skipped = len(drafts) - len(ready)
        confirm_text = tr("admin_archive_publish_all_confirm", lang, count=len(ready))
        if skipped:
            confirm_text += "\n" + tr(
                "admin_archive_publish_all_confirm_skipped", lang, count=skipped
            )
        confirm_text += "\n" + tr(
            "admin_published_to", lang, title=label, channel=channel
        )
        await callback.message.answer(
            text=confirm_text,
            parse_mode="HTML",
            reply_markup=admin_archive_publish_all_keyboard(lang, target),
        )
        await callback.answer()
        return

    # --- نشر عمل واحد ---
    title = ""
    if action == "mv":
        movie = await db.get_movie(action_id)
        if movie is None:
            await callback.answer(tr("error_not_found", lang), show_alert=True)
            return
        ok, error = await publish_movie(
            callback.bot, settings, db, movie, lang,
            channel=channel,
            work_type=work_type,
        )
        if not ok:
            await callback.message.answer(
                text=tr("admin_publish_failed", lang, error=error),
                parse_mode="HTML",
            )
            await callback.answer()
            return
        title = primary_title(movie)
        try:
            await callback.message.edit_reply_markup(
                reply_markup=admin_publish_preview_keyboard(action_id, lang)
            )
        except TelegramAPIError:
            pass

    elif action == "sr":
        movie = await db.get_movie(action_id)
        if movie is None:
            await callback.answer(tr("error_not_found", lang), show_alert=True)
            return
        title = primary_title(movie)
        note = tr("admin_published_to", lang, title=title, channel=channel)
        if is_fallback:
            note += "\n\n" + tr("admin_publish_channel_fallback", lang, label=label)
        ok = await publish_series(
            bot=callback.bot,
            db=db,
            settings=settings,
            lang=lang,
            state=state,
            chat_id=callback.message.chat.id,
            channel=channel,
            work_type=work_type,
            movie_id=action_id,
            channel_note=note,
        )
        if not ok:
            await callback.answer()
            return
        await callback.answer()
        return

    elif action == "ad":
        draft = await db.get_archive_draft(action_id)
        if draft is None:
            await callback.answer(tr("error_not_found", lang), show_alert=True)
            return
        ok, error = await publish_archive_draft(
            callback.bot, settings, db, draft, lang,
            channel=channel,
            work_type=work_type,
        )
        if not ok:
            await callback.message.answer(
                text=tr("admin_publish_failed", lang, error=error),
                parse_mode="HTML",
            )
            await callback.answer()
            return
        title = draft.get("title_ar") or draft.get("title") or ""

    else:
        await callback.answer()
        return

    # رسالة النجاح مع اسم القناة ونوع العمل
    text = tr("admin_published_to", lang, title=title, channel=channel)
    if is_fallback:
        text += "\n\n" + tr("admin_publish_channel_fallback", lang, label=label)
    reply_markup = admin_menu_keyboard(lang)
    if action == "ad":
        reply_markup = admin_archive_drafts_keyboard(
            await db.list_archive_drafts(status="pending", limit=50), lang
        )
    await callback.message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=reply_markup,
    )
    await callback.answer()


# ===========================================================================
# 5) صانع المنشورات المخصصة
# ===========================================================================
@router.callback_query(F.data == "adm:custom")
async def cb_admin_custom(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء بناء منشور مخصص."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    await state.set_state(AdminFlow.waiting_custom_text)
    await state.update_data(custom_photo_id=None, custom_buttons=[])

    await callback.message.answer(
        text=tr("admin_custom_intro", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_custom_text)
async def on_admin_custom_text(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """استقبال نص المنشور المخصص (مع صورة اختيارية)."""
    if not is_admin(message, settings):
        return

    photo_id: str | None = None
    if message.photo:
        photo_id = message.photo[-1].file_id
    text = (message.caption or message.text or "").strip()
    if not text and not photo_id:
        return

    await state.update_data(custom_photo_id=photo_id, custom_text=text)
    await state.set_state(AdminFlow.waiting_custom_buttons)

    await message.answer(
        text=tr("admin_custom_buttons_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [
                [
                    styled_button(
                        tr("admin_custom_no_buttons", lang),
                        callback_data="adm:custom_publish",
                        style="success",
                    )
                ],
                [styled_button(tr("btn_cancel", lang), callback_data="adm:menu")],
            ]
        ),
    )


@router.message(AdminFlow.waiting_custom_buttons)
async def on_admin_custom_buttons(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """استقبال تعريف أزرار المنشور المخصص."""
    if not is_admin(message, settings):
        return

    raw = (message.text or "").strip()
    if raw in {"بدون", "none", "None", "لا", "-"}:
        buttons: list[tuple[str, str, str]] = []
    else:
        buttons = parse_custom_buttons(raw)

    data = await state.get_data()
    text = data.get("custom_text") or ""
    photo_id = data.get("custom_photo_id")
    await state.update_data(custom_buttons=buttons)

    await message.answer(
        text=tr("admin_custom_buttons_saved", lang, count=len(buttons)),
        parse_mode="HTML",
        reply_markup=admin_custom_buttons_keyboard(buttons, lang),
    )

    if photo_id:
        await message.bot.send_photo(
            chat_id=message.chat.id,
            photo=photo_id,
            caption=text or None,
            parse_mode="HTML",
        )


@router.callback_query(F.data == "adm:custom_publish")
async def cb_admin_custom_publish(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """نشر المنشور المخصص في القناة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    if not settings.is_primary:
        await callback.message.answer(tr("admin_backup_role", lang), parse_mode="HTML")
        await callback.answer()
        return

    data = await state.get_data()
    text = data.get("custom_text") or ""
    photo_id = data.get("custom_photo_id")
    buttons = data.get("custom_buttons") or []
    await state.clear()

    keyboard = admin_custom_buttons_keyboard(buttons, lang) if buttons else None

    try:
        if photo_id:
            sent = await callback.bot.send_photo(
                chat_id=settings.main_channel_id,
                photo=photo_id,
                caption=text or None,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        else:
            sent = await callback.bot.send_message(
                chat_id=settings.main_channel_id,
                text=text,
                parse_mode="HTML",
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )
    except TelegramAPIError as exc:
        logger.error("فشل نشر المنشور المخصص: %s", exc)
        await callback.message.answer(
            text=tr("admin_publish_failed", lang, error=exc), parse_mode="HTML"
        )
        await callback.answer()
        return

    # تسجيل المنشور المخصص أيضاً (إن كان فيه زر برابط عميق)
    await record_published_post(
        db,
        chat_id=sent.chat.id,
        message_id=sent.message_id,
        start_param=None,
        markup=keyboard,
        bot_username=await resolve_bot_username(callback.bot),
        lang=lang,
    )

    await callback.message.answer(
        text=tr("admin_custom_done", lang),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:custom_edit")
async def cb_admin_custom_edit(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """العودة لتعديل نص المنشور المخصص."""
    if not is_admin(callback, settings):
        await callback.answer()
        return
    await state.set_state(AdminFlow.waiting_custom_text)
    await callback.message.answer(
        text=tr("admin_custom_intro", lang),
        parse_mode="HTML",
    )
    await callback.answer()


# ===========================================================================
# 6) الطلبات والبلاغات والإحصاءات
# ===========================================================================
@router.callback_query(F.data == "adm:reqs")
async def cb_admin_requests(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض الطلبات الواردة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    requests = await db.get_requests(limit=20, only_open=True)
    if not requests:
        await callback.message.answer(
            text=tr("admin_requests_empty", lang),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(lang),
        )
        await callback.answer()
        return

    def _request_line(item: dict[str, Any]) -> str:
        line = (
            f"• <b>#{item['id']}</b> — {item.get('text', '')} "
            f"({item.get('category', '')})"
        )
        return line

    items = "\n".join(_request_line(item) for item in requests)
    await callback.message.answer(
        text=tr("admin_requests_list", lang, count=len(requests), items=items),
        parse_mode="HTML",
        reply_markup=admin_requests_keyboard(requests, lang),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:reqdone:"))
async def cb_admin_request_done(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """إغلاق طلب بعد معالجته."""
    if not is_admin(callback, settings):
        await callback.answer()
        return
    parts = (callback.data or "").split(":")
    try:
        request_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return
    await db.close_request(request_id)
    await callback.answer()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramAPIError:
        pass


@router.callback_query(F.data == "adm:reps")
async def cb_admin_reports(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض بلاغات الأعطال."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    reports = await db.get_reports(limit=20, only_open=True)
    if not reports:
        await callback.message.answer(
            text=tr("admin_reports_empty", lang),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(lang),
        )
        await callback.answer()
        return

    items = "\n".join(
        f"• <b>#{item['id']}</b> — {item.get('text', '')[:120]}"
        for item in reports
    )
    await callback.message.answer(
        text=tr("admin_reports_list", lang, count=len(reports), items=items),
        parse_mode="HTML",
        reply_markup=admin_reports_keyboard(reports, lang),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:repdone:"))
async def cb_admin_report_done(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """إغلاق بلاغ بعد معالجته."""
    if not is_admin(callback, settings):
        await callback.answer()
        return
    parts = (callback.data or "").split(":")
    try:
        report_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return
    await db.close_report(report_id)
    await callback.answer()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramAPIError:
        pass


@router.callback_query(F.data == "adm:stats")
async def cb_admin_stats(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض إحصاءات المنصة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    stats = await db.get_stats()
    await callback.message.answer(
        text=tr("admin_stats_body", lang, **stats),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )
    await callback.answer()


# ===========================================================================
# 7) الإعدادات ونظام التصاريح
# ===========================================================================
async def _settings_body(
    db: Database,
    settings: Any,
    lang: str,
    protection: bool | None = None,
) -> tuple[str, int]:
    """
    نص لوحة إعدادات النظام + مدة الحذف التلقائي الحالية (بالثواني).

    `protection` يُمرَّر عند معرفته مسبقاً (بعد التبديل) لتفادي قراءة
    إضافية من قاعدة البيانات.
    """
    if protection is None:
        protection = await is_protection_enabled(db, settings)
    delete_after = await get_delete_after(db, settings)
    channels = await get_publish_channels(db)
    channels_count = sum(1 for value in channels.values() if value)

    lines = "\n".join(
        [
            tr("admin_settings_line_reports", lang,
               state=tr("admin_state_on" if settings.allow_reports else "admin_state_off", lang)),
            tr("admin_settings_line_backup", lang,
               state=tr("admin_state_on" if settings.backup_enabled else "admin_state_off", lang)),
            tr("admin_protection_state", lang,
               state=tr("admin_state_on" if protection else "admin_state_off", lang)),
            tr("admin_delete_after_state", lang,
               duration=format_delete_duration(delete_after, lang)),
            tr("admin_settings_line_channels", lang, count=channels_count),
        ]
    )
    return lines, delete_after


@router.callback_query(F.data == "adm:settings")
async def cb_admin_settings(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض إعدادات النظام."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    lines, delete_after = await _settings_body(db, settings, lang)
    await callback.message.answer(
        text=tr("admin_settings_title", lang, lines=lines),
        parse_mode="HTML",
        reply_markup=admin_settings_keyboard(
            lang,
            await is_protection_enabled(db, settings),
            format_delete_duration(delete_after, lang),
        ),
    )
    await callback.answer()


# ---------------------------------------------------------------------------
# 7.0) قنوات النشر: الأفلام / المسلسلات / الأنمي (محفوظة في قاعدة البيانات)
# ---------------------------------------------------------------------------
@router.callback_query(F.data == "adm:channels")
async def cb_admin_channels(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """لوحة قنوات النشر الثلاث مع قيمها المحفوظة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    channels = await get_publish_channels(db)
    lines = "\n".join(
        tr(
            "admin_channel_line",
            lang,
            label=tr(f"admin_publish_target_{target}", lang),
            value=channels.get(target) or tr("admin_channel_not_set", lang),
        )
        for target in ("movie", "series", "anime")
    )

    await callback.message.answer(
        text=tr(
            "admin_channels_title",
            lang,
            lines=lines,
            note=tr("admin_channels_note", lang),
        ),
        parse_mode="HTML",
        reply_markup=admin_channels_keyboard(lang, channels),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:ch:"))
async def cb_admin_set_channel(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """طلب معرّف قناة النشر (أفلام / مسلسلات / أنمي)."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    target = (callback.data or "").split(":")[-1]
    if target not in PUBLISH_CHANNEL_KEYS:
        await callback.answer()
        return

    await state.set_state(AdminFlow.waiting_publish_channel)
    await state.update_data(publish_channel_target=target)
    await callback.message.answer(
        text=tr(
            "admin_channel_prompt",
            lang,
            label=tr(f"admin_publish_target_{target}", lang),
        ),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:channels")]]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_publish_channel)
async def on_admin_publish_channel_input(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    bot: Any,
) -> None:
    """حفظ معرّف قناة النشر بعد التحقق الفعلي من القناة."""
    if not is_admin(message, settings):
        return

    data = await state.get_data()
    target = str(data.get("publish_channel_target") or "")
    if target not in PUBLISH_CHANNEL_KEYS:
        await state.clear()
        return

    raw = (message.text or "").strip()
    if raw.lower() in {"إلغاء", "الغاء", "cancel", "/cancel"}:
        await state.clear()
        await message.answer(tr("btn_cancel", lang))
        return

    channel = normalize_channel(raw)
    if not channel:
        await message.answer(tr("admin_channel_invalid", lang))
        return

    # التحقق الفعلي: القناة موجودة (والتحقق من إدارة البوت لها أدناه)
    try:
        await bot.get_chat(channel)
    except Exception:
        await message.answer(tr("admin_channel_invalid", lang))
        return

    # تحذير غير قاطع: البوت ليس مشرفاً في القناة
    warning = ""
    try:
        me = await bot.me()
        member = await bot.get_chat_member(channel, me.id)
        if str(getattr(member, "status", "")) not in {"administrator", "creator"}:
            warning = "\n\n" + tr("admin_channel_not_admin", lang)
    except Exception:
        pass

    await db.set_setting(PUBLISH_CHANNEL_KEYS[target], channel)
    await state.clear()

    channels = await get_publish_channels(db)
    await message.answer(
        text=tr(
            "admin_channel_saved",
            lang,
            label=tr(f"admin_publish_target_{target}", lang),
            channel=channel,
        ) + warning,
        parse_mode="HTML",
        reply_markup=admin_channels_keyboard(lang, channels),
    )


@router.callback_query(F.data == "adm:tgl_protection")
async def cb_admin_toggle_protection(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """
    تشغيل/إيقاف «الحماية والحذف التلقائي».

    مفعّل  : منع التحويل (protect_content) + حذف الملف تلقائياً.
    معطّل  : التحويل مسموح + الحذف التلقائي بعد المدة المضبوطة.
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    new_state = await db.toggle_bool_setting(
        PROTECTION_SETTING_KEY,
        bool(getattr(settings, "media_protection_enabled", False)),
    )

    lines, delete_after = await _settings_body(db, settings, lang, protection=new_state)
    await callback.message.answer(
        text=tr("admin_settings_title", lang, lines=lines),
        parse_mode="HTML",
        reply_markup=admin_settings_keyboard(
            lang,
            new_state,
            format_delete_duration(delete_after, lang),
        ),
    )
    await callback.answer(
        tr("admin_state_on" if new_state else "admin_state_off", lang)
    )


# ---------------------------------------------------------------------------
# 7.0.1) مدة الحذف التلقائي للفيديو بعد الإرسال
# ---------------------------------------------------------------------------
@router.callback_query(F.data == "adm:delete_after")
async def cb_admin_delete_after(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """لوحة اختيار مدة الحذف التلقائي للفيديو (بالدقائق)."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    delete_after = await get_delete_after(db, settings)
    lines = "\n".join(
        [
            tr("admin_delete_after_current", lang,
               duration=format_delete_duration(delete_after, lang)),
            tr("admin_delete_after_note", lang),
        ]
    )
    await callback.message.answer(
        text=tr("admin_delete_after_title", lang, lines=lines),
        parse_mode="HTML",
        reply_markup=admin_delete_after_keyboard(lang, delete_after),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:set_delete_after:"))
async def cb_admin_set_delete_after(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """حفظ مدة الحذف التلقائي المختارة وإظهار لوحة الإعدادات."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    raw = (callback.data or "").rsplit(":", 1)[-1]
    try:
        seconds = int(raw)
    except (TypeError, ValueError):
        await callback.answer()
        return
    if seconds <= 0:
        await callback.answer()
        return

    await db.set_setting(DELETE_AFTER_SETTING_KEY, str(seconds))

    lines, delete_after = await _settings_body(db, settings, lang)
    await callback.message.answer(
        text=tr("admin_settings_title", lang, lines=lines),
        parse_mode="HTML",
        reply_markup=admin_settings_keyboard(
            lang,
            await is_protection_enabled(db, settings),
            format_delete_duration(delete_after, lang),
        ),
    )
    await callback.answer(
        tr("admin_delete_after_saved", lang,
           duration=format_delete_duration(delete_after, lang)),
        show_alert=True,
    )


# ===========================================================================
# 7.1) إدارة قنوات الاشتراك الإجباري
# ===========================================================================
@router.callback_query(F.data == "adm:force_sub")
async def cb_admin_force_sub(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض لوحة إدارة قنوات الاشتراك الإجباري."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    enabled = await is_force_subscribe_enabled(db, settings)
    extras = await get_removable_channels(db, settings)
    main = normalize_channel(str(settings.main_channel_id or ""))

    lines = [tr("admin_force_sub_channel_line", lang, channel=main or "—")]
    for channel in extras:
        lines.append(tr("admin_force_sub_channel_line", lang, channel=channel))

    await callback.message.answer(
        text=tr(
            "admin_force_sub_title",
            lang,
            state=tr("admin_state_on" if enabled else "admin_state_off", lang),
            channels="\n".join(lines),
            main_hint=tr("admin_force_sub_main_note", lang),
        ),
        parse_mode="HTML",
        reply_markup=admin_force_sub_keyboard(lang, extras, enabled),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:tgl_force_sub")
async def cb_admin_toggle_force_sub(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """تفعيل/تعطيل الاشتراك الإجباري."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    new_state = await db.toggle_bool_setting(
        "force_subscribe_enabled",
        bool(getattr(settings, "force_subscribe_enabled", True)),
    )
    extras = await get_removable_channels(db, settings)
    main = normalize_channel(str(settings.main_channel_id or ""))
    lines = [tr("admin_force_sub_channel_line", lang, channel=main or "—")]
    for channel in extras:
        lines.append(tr("admin_force_sub_channel_line", lang, channel=channel))

    await callback.message.answer(
        text=tr(
            "admin_force_sub_title",
            lang,
            state=tr("admin_state_on" if new_state else "admin_state_off", lang),
            channels="\n".join(lines),
            main_hint=tr("admin_force_sub_main_note", lang),
        ),
        parse_mode="HTML",
        reply_markup=admin_force_sub_keyboard(lang, extras, new_state),
    )
    await callback.answer(
        tr("admin_state_on" if new_state else "admin_state_off", lang)
    )


@router.callback_query(F.data.startswith("adm:force_sub_remove:"))
async def cb_admin_force_sub_remove(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """إزالة قناة إجبارية إضافية (القناة الرئيسية لا تُزال)."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        index = int(parts[-1])
    except (IndexError, ValueError):
        await callback.answer()
        return

    all_channels = await get_extra_channels(db)
    removable = await get_removable_channels(db, settings)
    if index < 0 or index >= len(removable):
        await callback.answer()
        return

    removed = removable[index]
    await set_extra_channels(db, [c for c in all_channels if c != removed])
    await callback.message.answer(
        text=tr("admin_force_sub_removed", lang, channel=removed),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "adm:force_sub_add")
async def cb_admin_force_sub_add(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """طلب اسم القناة الإجبارية الإضافية."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    await state.set_state(AdminFlow.waiting_force_sub)
    await callback.message.answer(
        text=tr("admin_force_sub_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_force_sub)
async def on_admin_force_sub_input(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    bot: Any,
) -> None:
    """استقبال القناة الإجبارية الإضافية والتحقق منها قبل الحفظ."""
    if not is_admin(message, settings):
        return

    raw = (message.text or "").strip()
    if raw.lower() in {"إلغاء", "الغاء", "cancel", "/cancel"}:
        await state.clear()
        await message.answer(tr("btn_cancel", lang))
        return

    channel = normalize_channel(raw)
    if not channel:
        await message.answer(tr("admin_force_sub_invalid", lang))
        return

    extras = await get_extra_channels(db)
    main = normalize_channel(str(settings.main_channel_id or ""))
    if channel == main or channel in extras:
        await message.answer(tr("admin_force_sub_duplicate", lang))
        return

    # التحقق الفعلي: القناة موجودة، والبوت مشرف فيها ويستطيع قراءة الأعضاء
    try:
        await bot.get_chat(channel)
        await bot.get_chat_member(channel, message.from_user.id)
    except Exception:
        await message.answer(tr("admin_force_sub_invalid", lang))
        return

    extras.append(channel)
    await set_extra_channels(db, extras)
    await state.clear()
    await message.answer(
        text=tr("admin_force_sub_added", lang, channel=channel),
        parse_mode="HTML",
        reply_markup=admin_force_sub_keyboard(
            lang, extras, await is_force_subscribe_enabled(db, settings)
        ),
    )

# ===========================================================================
# 9) النسخة الاحتياطية الفورية
# ===========================================================================
@router.callback_query(F.data == "adm:backup")
async def cb_admin_backup(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """إنشاء نسخة احتياطية من قاعدة البيانات وإرسالها إلى حساب الأدمن."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    ok = await run_backup(callback.bot, settings, db)
    await callback.message.answer(
        text=tr("admin_backup_done" if ok else "admin_backup_failed",
                lang, error="" if ok else ""),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )
    await callback.answer()


async def run_backup(bot: Any, settings: Any, db: Database) -> bool:
    """
    نسخ قاعدة البيانات إلى مجلد النسخ الاحتياطية وإرسالها للأدمن.

    تُنسخ قاعدة البيانات المحلية (cinemaone.db) نسخةً متسقة (تشمل بيانات
    WAL) عبر واجهة backup في sqlite3، وتُرسل نسخة نصية (JSON) كخطة بديلة
    إن تعذّر نسخ الملف.

    تُستدعى يدوياً من لوحة الأدمن، وتلقائياً كل 24 ساعة من main.py.
    """
    try:
        settings.ensure_dirs()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

        target = Path(settings.backup_dir) / f"cinemaone-{stamp}.db"
        created = await asyncio.to_thread(
            create_snapshot, Path(settings.database_path), target
        )

        if not created:
            # خطة بديلة: تصدير الجداول في ملف JSON
            dump = await db.export_dump()
            target = Path(settings.backup_dir) / f"cinemaone-{stamp}.json"
            target.write_text(
                json.dumps(dump, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )

        document = FSInputFile(str(target), filename=target.name)
        await bot.send_document(
            chat_id=settings.admin_id,
            document=document,
            caption=(
                f"💾 نسخة احتياطية من قاعدة بيانات سينما ون"
                f"\n🕒 {stamp}"
            ),
        )
        return True
    except Exception as exc:  # pragma: no cover - نظام الملفات / الشبكة
        logger.error("فشل إنشاء النسخة الاحتياطية: %s", exc)
        return False


# ===========================================================================
# 10) مسودات الأرشيف: الفهرسة التلقائية والنشر الجماعي
# ===========================================================================
def _draft_id_from_callback(callback: CallbackQuery) -> int | None:
    """استخراج رقم المسودة من بيانات الزر (adm:adr:xxx:{id})."""
    parts = (callback.data or "").split(":")
    try:
        return int(parts[3])
    except (IndexError, ValueError):
        return None


def draft_to_movie(draft: dict[str, Any]) -> dict[str, Any]:
    """تحويل مسودة الأرشيف إلى قالب عمل تُبنى منه بطاقة المنشور."""
    return {
        "id": 0,
        "code": "",
        "media_type": draft.get("media_type") or "movie",
        "title": draft.get("title") or "",
        "title_en": draft.get("title") or "",
        "title_ar": draft.get("title_ar"),
        "year": draft.get("year"),
        "overview": draft.get("overview") or "",
        "overview_en": draft.get("overview_en") or "",
        "poster_path": draft.get("poster_path"),
        "poster_file_id": draft.get("poster_file_id"),
        "rating": float(draft.get("rating") or 0),
        "genres": list(draft.get("genres") or []),
        "runtime": draft.get("runtime"),
        "total_seasons": int(draft.get("total_seasons") or 0),
        "total_episodes": int(draft.get("total_episodes") or 0),
        "custom_caption": draft.get("custom_caption"),
    }


def _draft_is_publishable(draft: dict[str, Any]) -> bool:
    """
    هل تستحق المسودة النشر في القناة؟

    لا تُنشر المسودة إلا إذا كانت:
        * مطابقة لـ TMDB (tmdb_id موجود).
        * لها صورة بوستر (poster_path).
    فالمسودة الفارغة (بلا TMDB أو بلا صورة) تُترك للأدمن لمراجعتها يدوياً
    بدل أن تُنشر في القناة نصاً فارغاً أو مكرراً.
    """
    if not (draft.get("tmdb_id") or 0):
        return False
    poster = str(draft.get("poster_path") or "").strip()
    custom = str(draft.get("poster_file_id") or "").strip()
    return bool(poster or custom)


async def build_draft_preview_parts(
    draft: dict[str, Any],
    lang: str,
) -> tuple[str, InlineKeyboardMarkup, str | None]:
    """
    أجزاء معاينة مسودة الأرشيف: (النص، الأزرار، مصدر الصورة).

    بلا بوستر (لا صورة TMDB ولا صورة رفعها الأدمن) يُضاف تنبيه ظاهر
    يذكّر الأدمن بزر «🖼 تغيير البوستر».
    """
    movie = draft_to_movie(draft)
    await ensure_arabic_overview(movie)
    caption = draft.get("custom_caption") or build_channel_caption(
        movie,
        lang=lang,
        views=0,
        episodes_count=1,
        seasons_count=1,
    )
    if not draft.get("tmdb_id"):
        caption = f"{tr('admin_archive_draft_unmatched', lang)}\n\n{caption}"

    keyboard = admin_archive_draft_preview_keyboard(int(draft["id"]), lang)
    photo = poster_source(draft)
    if not photo:
        caption = f"{tr('admin_no_poster_warning', lang)}\n\n{caption}"
    return caption, keyboard, photo


async def send_archive_draft_preview(
    bot: Any,
    chat_id: int,
    draft: dict[str, Any],
    lang: str,
) -> Message:
    """معاينة بطاقة مسودة الأرشيف كما ستظهر في القناة."""
    caption, keyboard, photo = await build_draft_preview_parts(draft, lang)

    if photo:
        try:
            return await bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        except TelegramAPIError as exc:
            logger.warning("تعذّر إرسال بوستر معاينة المسودة: %s", exc)

    return await bot.send_message(
        chat_id=chat_id,
        text=caption,
        parse_mode="HTML",
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )


async def publish_archive_draft(
    bot: Any,
    settings: Any,
    db: Database,
    draft: dict[str, Any],
    lang: str,
    *,
    channel: str | None = None,
    work_type: str | None = None,
) -> tuple[bool, str]:
    """
    نشر مسودة الأرشيف في القناة الرئيسية.

    تُنشأ نسخة العمل (movie) مع حلقة واحدة مرتبطة برسالة الأرشيف، ثم
    يُنشر المنشور بالطريقة المعتادة. عند النجاح تُوسم المسودة «منشورة».

    المسودات غير المطابقة لـ TMDB أو بلا صورة بوستر لا تُنشر إطلاقاً.
    """
    if not _draft_is_publishable(draft):
        return False, tr("admin_archive_draft_not_publishable", lang)

    code = await generate_code(db)
    movie_id = await db.create_movie(
        code=code,
        media_type=draft.get("media_type") or "movie",
        title_ar=draft.get("title_ar") or draft.get("title") or "—",
        title_en=draft.get("title") or "—",
        year=draft.get("year"),
        overview=draft.get("overview") or "",
        overview_en=draft.get("overview_en") or "",
        poster_path=draft.get("poster_path"),
        poster_file_id=draft.get("poster_file_id"),
        backdrop_path=draft.get("backdrop_path"),
        rating=float(draft.get("rating") or 0),
        genres=list(draft.get("genres") or []),
        runtime=draft.get("runtime"),
        total_seasons=int(draft.get("total_seasons") or 0),
        total_episodes=int(draft.get("total_episodes") or 0),
        tmdb_id=draft.get("tmdb_id"),
    )

    # رقم الحلقة: من المسودة إن وُجد رقم، وإلا ⇒ آخر حلقة محفوظة
    # في نفس الموسم + واحد (بلا أي رقم ثابت).
    season = int(draft.get("season") or 1)
    episode_number = await resolve_episode_number(
        db, movie_id, season, valid_episode_number(draft.get("episode"))
    )

    await db.add_episode(
        movie_id,
        season=season,
        episode=episode_number,
        episode_number=episode_number,
        title=None,
        quality=draft.get("quality") or "720p",
        file_id=draft.get("file_id"),
        file_unique_id=draft.get("file_unique_id"),
        archive_chat_id=int(draft.get("archive_chat_id") or 0),
        archive_message_id=int(draft.get("archive_message_id") or 0),
        size_mb=float(draft.get("size_mb") or 0),
        duration=draft.get("duration"),
    )

    if draft.get("custom_caption"):
        await db.update_movie(movie_id, custom_caption=draft["custom_caption"])

    movie = await db.get_movie(movie_id)
    if movie is None:
        return False, "تعذّر إنشاء سجل العمل."

    ok, error = await publish_movie(
        bot, settings, db, movie, lang,
        channel=channel,
        work_type=work_type,
    )
    if ok:
        await db.update_archive_draft(
            int(draft["id"]), status="published", movie_id=movie_id
        )
    return ok, error


@router.callback_query(F.data == "adm:adr:list")
async def cb_admin_archive_drafts(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض قائمة المسودات الجاهزة من قناة الأرشيف."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    drafts = await db.list_archive_drafts(status="pending", limit=50)
    if not drafts:
        await callback.message.answer(
            text=tr("admin_archive_drafts_empty", lang),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(lang),
        )
        await callback.answer()
        return

    await callback.message.answer(
        text=tr("admin_archive_drafts_title", lang, count=len(drafts)),
        parse_mode="HTML",
        reply_markup=admin_archive_drafts_keyboard(drafts, lang),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:adr:rescan")
async def cb_admin_archive_draft_rescan(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    tmdb: Any,
) -> None:
    """
    إعادة فحص المسودات التي لم يجد لها المحلل نتيجة سابقاً.

    يُعاد تحليل أسماء ملفات هذه المسودات بالمحلل الجديد (تنظيف أسماء
    المواقع ورموز الجودة وإزالة التكرار) ثم تُجرى مطابقة TMDB من جديد
    — دون الحاجة لإعادة توجيه الملفات إلى القناة من جديد.
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    drafts = await db.list_archive_drafts(status="pending", limit=100)
    unmatched = [
        draft for draft in drafts if not (draft.get("tmdb_id") or 0)
    ]
    if not unmatched:
        await callback.answer(
            tr("admin_archive_rescan_none", lang), show_alert=True
        )
        return

    await callback.answer(
        tr("admin_archive_rescan_started", lang), show_alert=True
    )

    matched = 0
    for draft in unmatched:
        draft_id = int(draft["id"])
        parsed = parse_media_name(draft.get("file_name"))
        details = (
            await lookup_tmdb_media(tmdb, parsed) if parsed.title else None
        )
        details = details or {}
        tmdb_id = int(details.get("tmdb_id") or 0)

        if tmdb_id:
            # تفادي التكرار: نفس العمل في مسودة أخرى أو منشور بالقناة
            other = await db.find_archive_draft_by_tmdb_id(tmdb_id)
            if other is not None and int(other.get("id") or 0) != draft_id:
                continue
            if await db.published_movie_by_tmdb_id(tmdb_id) is not None:
                continue

        fields: dict[str, Any] = {}
        if parsed.title:
            fields["title"] = parsed.title
            fields["quality"] = parsed.quality or draft.get("quality")
            if parsed.year is not None:
                fields["year"] = parsed.year
            if parsed.season is not None:
                fields["season"] = parsed.season
            if parsed.episode is not None:
                fields["episode"] = parsed.episode

        if tmdb_id:
            fields.update(
                {
                    "media_type": str(details.get("media_type") or "movie"),
                    "title": str(
                        details.get("title")
                        or details.get("original_title")
                        or parsed.title
                        or draft.get("title")
                        or ""
                    ),
                    "title_ar": details.get("title_ar"),
                    "year": details.get("year") or parsed.year,
                    "overview": str(details.get("overview") or ""),
                    "overview_en": str(details.get("overview_en") or ""),
                    "poster_path": details.get("poster_path"),
                    "backdrop_path": details.get("backdrop_path"),
                    "rating": float(details.get("rating") or 0),
                    "genres": list(details.get("genres") or []),
                    "runtime": details.get("runtime"),
                    "total_seasons": int(details.get("total_seasons") or 0),
                    "total_episodes": int(details.get("total_episodes") or 0),
                    "tmdb_id": tmdb_id,
                }
            )
            matched += 1

        if fields:
            await db.update_archive_draft(draft_id, **fields)

    await callback.message.answer(
        text=tr(
            "admin_archive_rescan_done",
            lang,
            matched=matched,
            total=len(unmatched),
        ),
        parse_mode="HTML",
        reply_markup=admin_archive_drafts_keyboard(
            await db.list_archive_drafts(status="pending", limit=50), lang
        ),
    )


@router.callback_query(F.data.startswith("adm:adr:view:"))
async def cb_admin_archive_draft_view(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """معاينة بطاقة المسودة كما ستظهر في القناة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    draft_id = _draft_id_from_callback(callback)
    draft = await db.get_archive_draft(draft_id) if draft_id else None
    if draft is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await send_archive_draft_preview(
        callback.message.bot, callback.message.chat.id, draft, lang
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:adr:pub:"))
async def cb_admin_archive_draft_publish(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """اختيار قناة النشر قبل نشر مسودة الأرشيف."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    if not settings.is_primary:
        await callback.message.answer(
            text=tr("admin_backup_role", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    draft_id = _draft_id_from_callback(callback)
    draft = await db.get_archive_draft(draft_id) if draft_id else None
    if draft is None:
        await callback.answer(tr("error_not_found", lang))
        return

    title = draft.get("title_ar") or draft.get("title") or ""
    await callback.message.answer(
        text=tr(
            "admin_publish_choose_channel",
            lang,
            title=title,
        ),
        parse_mode="HTML",
        reply_markup=admin_publish_target_keyboard(lang, "ad", int(draft_id)),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:adr:edit:"))
async def cb_admin_archive_draft_edit(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء تعديل نص منشور المسودة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    draft_id = _draft_id_from_callback(callback)
    if not draft_id or await db.get_archive_draft(draft_id) is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await state.set_state(AdminFlow.waiting_archive_text)
    await state.update_data(archive_draft_id=draft_id)
    await callback.message.answer(
        text=tr("admin_archive_edit_prompt", lang),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(AdminFlow.waiting_archive_text)
async def on_admin_archive_text(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """حفظ النص الجديد للمسودة ثم إعادة عرض المعاينة."""
    if not is_admin(message, settings):
        return

    data = await state.get_data()
    draft_id = data.get("archive_draft_id")
    text = (message.text or "").strip()
    await state.clear()

    if not draft_id or not text:
        await message.answer(
            text=tr("admin_archive_edit_prompt", lang),
            parse_mode="HTML",
        )
        return

    await db.update_archive_draft(int(draft_id), custom_caption=text)
    draft = await db.get_archive_draft(int(draft_id))

    await message.answer(
        text=tr("admin_archive_text_updated", lang),
        parse_mode="HTML",
    )
    if draft is not None:
        await send_archive_draft_preview(
            message.bot, message.chat.id, draft, lang
        )


@router.callback_query(F.data.startswith("adm:adr:tmdb:"))
async def cb_admin_archive_draft_tmdb(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء البحث عن نتيجة TMDB بديلة للمسودة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    draft_id = _draft_id_from_callback(callback)
    if not draft_id or await db.get_archive_draft(draft_id) is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await state.set_state(AdminFlow.waiting_archive_search)
    await state.update_data(archive_draft_id=draft_id)
    await callback.message.answer(
        text=tr("admin_archive_tmdb_prompt", lang),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(AdminFlow.waiting_archive_search)
async def on_admin_archive_search(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    tmdb: Any,
) -> None:
    """البحث في TMDB وعرض النتائج لاختيار نتيجة بديلة للمسودة."""
    if not is_admin(message, settings):
        return

    data = await state.get_data()
    draft_id = data.get("archive_draft_id")
    query = (message.text or "").strip()
    await state.clear()

    if not draft_id or not query:
        return

    try:
        results = await tmdb.search(query, limit=5)
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل البحث في TMDB: %s", exc)
        results = []

    if not results:
        await message.answer(
            text=tr("admin_archive_tmdb_empty", lang),
            parse_mode="HTML",
        )
        return

    await state.update_data(
        archive_draft_id=int(draft_id),
        archive_results=results,
    )
    await message.answer(
        text=tr("admin_search_results", lang, count=len(results)),
        parse_mode="HTML",
        reply_markup=admin_archive_draft_search_keyboard(
            int(draft_id), results, lang
        ),
    )


@router.callback_query(F.data.startswith("adm:adr:pick:"))
async def cb_admin_archive_draft_pick(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    tmdb: Any,
) -> None:
    """تطبيق نتيجة TMDB المختارة على المسودة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        draft_id = int(parts[3])
        index = int(parts[4])
    except (IndexError, ValueError):
        await callback.answer()
        return

    data = await state.get_data()
    results = data.get("archive_results") or []
    if index < 0 or index >= len(results):
        await callback.answer(tr("error_not_found", lang))
        return

    chosen = results[index]
    details = None
    try:
        details = await tmdb.get_details(
            str(chosen.get("media_type") or "movie"),
            int(chosen.get("tmdb_id") or 0),
        )
    except Exception as exc:  # pragma: no cover - خدمة خارجية
        logger.error("فشل جلب التفاصيل: %s", exc)
    details = details or chosen

    await db.update_archive_draft(
        draft_id,
        media_type=str(details.get("media_type") or "movie"),
        title=str(details.get("title") or details.get("original_title") or ""),
        title_ar=details.get("title_ar"),
        year=details.get("year"),
        overview=details.get("overview") or "",
        overview_en=details.get("overview_en") or "",
        poster_path=details.get("poster_path"),
        backdrop_path=details.get("backdrop_path"),
        rating=float(details.get("rating") or 0),
        genres=list(details.get("genres") or []),
        runtime=details.get("runtime"),
        total_seasons=int(details.get("total_seasons") or 0),
        total_episodes=int(details.get("total_episodes") or 0),
        tmdb_id=details.get("tmdb_id"),
    )
    await state.clear()

    draft = await db.get_archive_draft(draft_id)
    await callback.message.answer(
        text=tr("admin_archive_tmdb_updated", lang),
        parse_mode="HTML",
    )
    if draft is not None:
        await send_archive_draft_preview(
            callback.message.bot, callback.message.chat.id, draft, lang
        )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:adr:del:"))
async def cb_admin_archive_draft_delete(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """حذف مسودة الأرشيف دون نشرها."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    draft_id = _draft_id_from_callback(callback)
    if not draft_id:
        await callback.answer()
        return

    await db.delete_archive_draft(draft_id)
    await callback.message.answer(
        text=tr("admin_archive_draft_deleted", lang),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "adm:adr:all")
async def cb_admin_archive_publish_all(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """طلب تأكيد النشر الجماعي لكل المسودات الجاهزة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    drafts = await db.list_archive_drafts(status="pending", limit=50)
    if not drafts:
        await callback.message.answer(
            text=tr("admin_archive_drafts_empty", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    ready = [draft for draft in drafts if _draft_is_publishable(draft)]

    # قبل النشر الجماعي: اختيار القناة (ونوع العمل معها)
    await callback.message.answer(
        text=tr("admin_publish_choose_channel_all", lang, count=len(ready)),
        parse_mode="HTML",
        reply_markup=admin_publish_target_keyboard(lang, "all", 0),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:adr:allyes"))
async def cb_admin_archive_publish_all_confirm(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """
    نشر كل المسودات الجاهزة تباعاً في القناة المختارة.

    يُفصل 3 ثوانٍ بين كل منشور لتفادي حدود تيلجرام (FloodWait).
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    if not settings.is_primary:
        await callback.message.answer(
            text=tr("admin_backup_role", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    # القناة المختارة (movie/series/anime) في نهاية callback_data:
    # adm:adr:allyes:{target}
    parts = (callback.data or "").split(":")
    target = parts[3] if len(parts) > 3 else "movie"
    if target not in PUBLISH_CHANNEL_KEYS:
        target = "movie"
    channel, is_fallback = await resolve_publish_channel(db, settings, target)
    if not channel:
        await callback.message.answer(
            text=tr("admin_channel_missing", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return
    work_type = PUBLISH_WORK_TYPES[target]

    drafts = await db.list_archive_drafts(status="pending", limit=50)
    if not drafts:
        await callback.message.answer(
            text=tr("admin_archive_drafts_empty", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    # لا تُنشر المسودات الفارغة (بلا مطابقة TMDB أو بلا صورة بوستر)
    ready = [draft for draft in drafts if _draft_is_publishable(draft)]
    skipped = len(drafts) - len(ready)

    if not ready:
        await callback.message.answer(
            text=tr("admin_archive_publish_all_none_ready", lang, count=skipped),
            parse_mode="HTML",
            reply_markup=admin_archive_drafts_keyboard(drafts, lang),
        )
        await callback.answer()
        return

    status = await callback.message.answer(
        text=tr("admin_archive_publishing", lang, count=len(ready)),
        parse_mode="HTML",
    )

    published = 0
    failed = 0
    for index, draft in enumerate(ready):
        ok, _ = await publish_archive_draft(
            callback.message.bot, settings, db, draft, lang,
            channel=channel,
            work_type=work_type,
        )
        if ok:
            published += 1
        else:
            failed += 1
        if index < len(ready) - 1:
            await asyncio.sleep(3)

    try:
        await status.edit_text(
            text=tr(
                "admin_archive_publish_all_done",
                lang,
                published=published,
                failed=failed,
                skipped=skipped,
            ),
            parse_mode="HTML",
        )
    except Exception as exc:  # pragma: no cover - تحديث الرسالة اختياري
        logger.warning("تعذّر تحديث رسالة حالة النشر: %s", exc)

    if is_fallback:
        await callback.message.answer(
            text=tr(
                "admin_publish_channel_fallback",
                lang,
                label=tr(f"admin_publish_target_{target}", lang),
            ),
            parse_mode="HTML",
        )

    await callback.answer()


# ===========================================================================
# 10.5) تغيير بوستر العمل (صورة الأدمن بدل صورة TMDB)
# ===========================================================================
async def update_channel_poster(
    bot: Any,
    settings: Any,
    db: Database,
    movie: dict[str, Any],
    lang: str,
    file_id: str,
) -> bool:
    """
    تحديث صورة منشور العمل في القناة بعد تغيير البوستر.

    تُستبدل صورة المنشور (مع كابشنه وأزراره) في مكانه — فلا يُنشر منشور
    جديد وتبقى الحلقات مرتبطة بالرسالة نفسها. وإن كان المنشور نصياً
    (بلا صورة) حُذف ونُشر من جديد بالصورة الجديدة.

    تُعيد True عند نجاح التحديث.
    """
    chat_id = movie.get("main_chat_id")
    message_id = movie.get("main_message_id")
    if not chat_id or not message_id:
        return False

    episodes = await db.get_episodes(movie["id"])
    views = await db.get_movie_views(movie["id"])
    is_series = movie.get("media_type") == "tv"
    await ensure_arabic_overview(movie)
    caption = movie.get("custom_caption") or build_channel_caption(
        movie,
        lang=lang,
        views=views,
        episodes_count=len(episodes),
        seasons_count=count_available_seasons(episodes),
    )
    servers = resolve_servers(settings.server_bots, await resolve_bot_username(bot))
    keyboard = channel_post_keyboard(movie["code"], servers, lang, is_series)

    media = InputMediaPhoto(media=file_id, caption=caption, parse_mode="HTML")
    try:
        await bot.edit_message_media(
            chat_id=int(chat_id),
            message_id=int(message_id),
            media=media,
            reply_markup=keyboard,
        )
        await record_published_post(
            db,
            chat_id=int(chat_id),
            message_id=int(message_id),
            start_param=movie.get("code"),
            markup=keyboard,
            bot_username=await resolve_bot_username(bot),
            movie_id=movie.get("id"),
            lang=lang,
        )
        return True
    except TelegramAPIError as exc:
        # المنشور يحمل الصورة نفسها — لا تغيير لازم، ولا يُعاد النشر.
        if "not modified" in str(exc).lower():
            return True
        logger.warning("تعذّر استبدال صورة المنشور: %s", exc)

    # المنشور بلا صورة (رسالة نصية) ⇒ يُنشر من جديد بالصورة الجديدة.
    try:
        sent = await bot.send_photo(
            chat_id=int(chat_id),
            photo=file_id,
            caption=caption,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
    except TelegramAPIError as exc:
        logger.warning("تعذّر نشر صورة البوستر في القناة: %s", exc)
        return False

    try:
        await bot.delete_message(chat_id=int(chat_id), message_id=int(message_id))
    except TelegramAPIError as exc:
        logger.warning("تعذّر حذف المنشور النصي القديم: %s", exc)

    await db.set_movie_main_message(movie["id"], sent.chat.id, sent.message_id)

    # سجل المنشور: يُزال القديم ويُسجَّل الجديد (حتى يعمل أمر /update_links).
    try:
        await db.delete_published_post(int(chat_id), int(message_id))
    except Exception as exc:  # pragma: no cover - حماية
        logger.warning("تعذّر إزالة سجل المنشور القديم: %s", exc)
    await record_published_post(
        db,
        chat_id=sent.chat.id,
        message_id=sent.message_id,
        start_param=movie.get("code"),
        markup=keyboard,
        bot_username=await resolve_bot_username(bot),
        movie_id=movie.get("id"),
        lang=lang,
    )
    return True


async def _deliver_preview_card(
    bot: Any,
    chat_id: int,
    caption: str,
    keyboard: InlineKeyboardMarkup,
    photo: str | None,
) -> None:
    """إرسال معاينة (صورة أو نص) في رسالة جديدة."""
    if photo:
        try:
            await bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            return
        except TelegramAPIError as exc:
            logger.warning("تعذّر إرسال المعاينة: %s", exc)

    await bot.send_message(
        chat_id=chat_id,
        text=caption,
        parse_mode="HTML",
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )


async def _delete_message_quiet(bot: Any, chat_id: int, message_id: int) -> None:
    """حذف رسالة مع تجاهل الفشل (قد تكون محذوفة أصلاً)."""
    try:
        await bot.delete_message(chat_id=chat_id, message_id=int(message_id))
    except TelegramAPIError as exc:
        logger.warning("تعذّر حذف الرسالة القديمة: %s", exc)


async def refresh_movie_preview(
    bot: Any,
    chat_id: int,
    message_id: int | None,
    movie: dict[str, Any],
    settings: Any,
    db: Database,
    lang: str,
    *,
    replace_text: bool = False,
) -> None:
    """
    تحديث معاينة العمل فوراً بعد تغيير البوستر.

    تُعدَّل رسالة المعاينة نفسها (صورتها ونصها وأزرارها) إن كانت بطاقة
    صورة. وإن كانت رسالة نصية (العمل بلا بوستر قبل) حُذفت وأُرسلت بطاقة
    صورة مكانها — فيختفي تنبيه «⚠️ لا يوجد بوستر» مع ظهور الصورة الجديدة.
    """
    caption, keyboard, photo = await build_preview_parts(
        bot, movie, settings, db, lang
    )
    if photo and message_id:
        media = InputMediaPhoto(media=photo, caption=caption, parse_mode="HTML")
        try:
            await bot.edit_message_media(
                chat_id=chat_id,
                message_id=int(message_id),
                media=media,
                reply_markup=keyboard,
            )
            return
        except TelegramAPIError as exc:
            logger.warning("تعذّر تحديث صورة المعاينة: %s", exc)
            if not replace_text:
                await _deliver_preview_card(bot, chat_id, caption, keyboard, photo)
                return
            # المعاينة كانت نصاً (بلا بوستر) ⇒ تُحذف وتُرسل بطاقة صورة مكانها.
            await _delete_message_quiet(bot, chat_id, int(message_id))

    await _deliver_preview_card(bot, chat_id, caption, keyboard, photo)


async def refresh_draft_preview(
    bot: Any,
    chat_id: int,
    message_id: int | None,
    draft: dict[str, Any],
    lang: str,
    *,
    replace_text: bool = False,
) -> None:
    """
    تحديث معاينة مسودة الأرشيف فوراً بعد تغيير البوستر.

    إن كانت المعاينة نصية (مسودة بلا بوستر) حُذفت وأُرسلت بطاقة صورة
    مكانها — فيختفي تنبيه «⚠️ لا يوجد بوستر» مع ظهور الصورة الجديدة.
    """
    caption, keyboard, photo = await build_draft_preview_parts(draft, lang)
    if photo and message_id:
        media = InputMediaPhoto(media=photo, caption=caption, parse_mode="HTML")
        try:
            await bot.edit_message_media(
                chat_id=chat_id,
                message_id=int(message_id),
                media=media,
                reply_markup=keyboard,
            )
            return
        except TelegramAPIError as exc:
            logger.warning("تعذّر تحديث صورة معاينة المسودة: %s", exc)
            if not replace_text:
                await _deliver_preview_card(bot, chat_id, caption, keyboard, photo)
                return
            await _delete_message_quiet(bot, chat_id, int(message_id))

    await _deliver_preview_card(bot, chat_id, caption, keyboard, photo)


async def _send_poster_confirm(message: Message, file_id: str, lang: str) -> None:
    """تأكيد رفع صورة البوستر مع عرض الصورة نفسها (شاشة الإدارة)."""
    try:
        await message.answer_photo(
            photo=file_id,
            caption=tr("admin_poster_updated", lang),
            parse_mode="HTML",
        )
    except TelegramAPIError as exc:
        logger.warning("تعذّر إرسال صورة البوستر تأكيداً: %s", exc)
        await message.answer(
            text=tr("admin_poster_updated", lang),
            parse_mode="HTML",
        )


@router.callback_query(F.data.startswith("adm:poster:"))
async def cb_admin_change_poster(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """طلب صورة بوستر جديدة لعمل (فيلم أو مسلسل) — قبل النشر أو بعده."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")

    # إلغاء الطلب
    if len(parts) > 2 and parts[2] == "cancel":
        await state.clear()
        await callback.message.answer(
            text=tr("admin_change_poster_cancelled", lang),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    try:
        movie_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await state.set_state(AdminFlow.waiting_poster)
    await state.update_data(
        poster_target="movie",
        poster_movie_id=movie_id,
        poster_ctx=poster_ctx_from_callback(callback.data or ""),
        poster_preview_chat_id=callback.message.chat.id,
        poster_preview_message_id=callback.message.message_id,
        poster_preview_has_photo=bool(getattr(callback.message, "photo", None)),
    )
    await callback.message.answer(
        text=tr("admin_change_poster_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [
                [
                    styled_button(
                        tr("btn_cancel", lang),
                        callback_data="adm:poster:cancel",
                    )
                ]
            ]
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:adr:poster:"))
async def cb_admin_archive_draft_poster(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """طلب صورة بوستر جديدة لمسودة أرشيف."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    draft_id = _draft_id_from_callback(callback)
    draft = await db.get_archive_draft(draft_id) if draft_id else None
    if draft is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await state.set_state(AdminFlow.waiting_poster)
    await state.update_data(
        poster_target="draft",
        poster_draft_id=int(draft_id),
        poster_ctx=poster_ctx_from_callback(callback.data or ""),
        poster_preview_chat_id=callback.message.chat.id,
        poster_preview_message_id=callback.message.message_id,
        poster_preview_has_photo=bool(getattr(callback.message, "photo", None)),
    )
    await callback.message.answer(
        text=tr("admin_change_poster_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [
                [
                    styled_button(
                        tr("btn_cancel", lang),
                        callback_data="adm:poster:cancel",
                    )
                ]
            ]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_poster)
async def on_admin_change_poster(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    استقبال صورة البوستر من الأدمن وحفظها وتحديث المعاينة فوراً.

    تُحفظ الصورة كـ file_id في poster_file_id فتأخذ الأسبقية على بوستر
    TMDB، وتُحدَّث معاينة الأدمن، ويُحدَّث منشور القناة إن كان العمل
    منشوراً مسبقاً.
    """
    if not is_admin(message, settings):
        return

    data = await state.get_data()
    file_id = poster_file_id_of(message)
    if not file_id:
        # بلا صورة صالحة: يبقى الطلب مفتوحاً ليُعاد الإرسال
        await message.answer(
            text=tr("admin_poster_need_photo", lang),
            parse_mode="HTML",
        )
        return

    await state.clear()
    target = str(data.get("poster_target") or "")
    ctx = str(data.get("poster_ctx") or "")
    preview_chat = int(data.get("poster_preview_chat_id") or message.chat.id)
    preview_message_id = data.get("poster_preview_message_id")
    # معاينة بلا صورة (رسالة نصية) ⇒ تُستبدل بالكامل ببطاقة صورة بعد الرفع.
    replace_text = (
        ctx == POSTER_CTX_PREVIEW and not data.get("poster_preview_has_photo")
    )

    if target == "draft":
        draft_id = int(data.get("poster_draft_id") or 0)
        if not draft_id:
            await message.answer(text=tr("error_not_found", lang))
            return
        await db.update_archive_draft(draft_id, poster_file_id=file_id)
        draft = await db.get_archive_draft(draft_id)
        if ctx == POSTER_CTX_MANAGE:
            # شاشة إدارة: لا تُمسّ الشاشة نفسها — تُرسل صورة البوستر تأكيداً.
            await _send_poster_confirm(message, file_id, lang)
            return
        await message.answer(
            text=tr("admin_poster_updated", lang),
            parse_mode="HTML",
        )
        if draft is not None:
            await refresh_draft_preview(
                message.bot,
                preview_chat,
                preview_message_id,
                draft,
                lang,
                replace_text=replace_text,
            )
        return

    movie_id = int(data.get("poster_movie_id") or 0)
    if not movie_id:
        await message.answer(text=tr("error_not_found", lang))
        return

    await db.update_movie(movie_id, poster_file_id=file_id)
    movie = await db.get_movie(movie_id)
    if movie is None:
        await message.answer(text=tr("error_not_found", lang))
        return

    if ctx == POSTER_CTX_MANAGE:
        # شاشة إدارة: لا تُمسّ الشاشة نفسها — تُرسل صورة البوستر تأكيداً.
        await _send_poster_confirm(message, file_id, lang)
    else:
        await message.answer(
            text=tr("admin_poster_updated", lang),
            parse_mode="HTML",
        )
        await refresh_movie_preview(
            message.bot,
            preview_chat,
            preview_message_id,
            movie,
            settings,
            db,
            lang,
            replace_text=replace_text,
        )

    # منشور القناة — إن كان العمل منشوراً مسبقاً
    if movie.get("main_chat_id") and movie.get("main_message_id"):
        ok = await update_channel_poster(
            message.bot, settings, db, movie, lang, file_id
        )
        await message.answer(
            text=tr(
                "admin_poster_channel_updated"
                if ok
                else "admin_poster_channel_failed",
                lang,
            ),
            parse_mode="HTML",
        )


# ===========================================================================
# 11) إدارة وحذف الأعمال المنشورة
# ===========================================================================
@router.callback_query(F.data == "adm:manage_delete")
async def cb_admin_manage_delete(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """
    شاشة إدارة وحذف الأعمال.

    خياران للمشرف: «📺 المسلسلات المنشورة» أو «🎬 الأفلام المنشورة».
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    await callback.message.answer(
        text=(
            "🗑️ <b>إدارة وحذف الأعمال</b>\n"
            "اختر نوع الأعمال التي تريد إدارتها — سيظهر لكل عمل زر حذف."
        ),
        parse_mode="HTML",
        reply_markup=admin_manage_delete_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:del:list:"))
async def cb_admin_published_works(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """
    قائمة الأعمال المنشورة (10 أعمال في كل صفحة) مع زر حذف لكل عمل.
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    media_type = parts[3] if len(parts) > 3 else "tv"
    if media_type not in ("tv", "movie"):
        media_type = "tv"
    try:
        page = max(0, int(parts[4])) if len(parts) > 4 else 0
    except (TypeError, ValueError):
        page = 0

    total = await db.count_movies(published_only=True, media_type=media_type)
    total_pages = max(
        1, (total + ADMIN_PUBLISHED_PAGE_SIZE - 1) // ADMIN_PUBLISHED_PAGE_SIZE
    )
    page = min(page, total_pages - 1)

    movies = await db.list_movies(
        limit=ADMIN_PUBLISHED_PAGE_SIZE,
        offset=page * ADMIN_PUBLISHED_PAGE_SIZE,
        published_only=True,
        media_type=media_type,
    )

    label = "📺 المسلسلات المنشورة" if media_type == "tv" else "🎬 الأفلام المنشورة"

    if not movies:
        await callback.message.answer(
            text=f"{label}\n\nلا توجد أعمال منشورة من هذا النوع.",
            parse_mode="HTML",
            reply_markup=admin_manage_delete_keyboard(),
        )
        await callback.answer()
        return

    header = (
        f"{label} — <b>{total}</b> عمل\n"
        f"🗑️ اختر العمل المراد حذفه (صفحة {page + 1} من {total_pages})"
    )
    await callback.message.answer(
        text=header,
        parse_mode="HTML",
        reply_markup=admin_published_works_keyboard(
            movies, media_type, page, total_pages, lang
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:del:confirm:"))
async def cb_admin_delete_confirm(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """
    عرض تفاصيل العمل قبل الحذف مع زر «🗑️ تأكيد حذف العمل نهائياً».
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer("⚠️ العمل غير موجود.", show_alert=True)
        return

    episodes = await db.get_episodes(movie_id)
    title = movie.get("title_en") or movie.get("title_ar") or "—"
    year = movie.get("year") or "—"
    kind = "📺 مسلسل" if movie.get("media_type") == "tv" else "🎬 فيلم"

    text = (
        f"{kind} <b>{title}</b> ({year})\n"
        f"🗂 عدد الحلقات: {len(episodes)}\n\n"
        "⚠️ <b>تحذير:</b> سيُحذف العمل وجميع حلقاته نهائياً من قاعدة "
        "البيانات، وتُحذف رسالة منشوره من القناة العامة. "
        "لا يمكن التراجع عن هذه العملية."
    )

    await callback.message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=admin_delete_confirm_keyboard(movie_id, lang),
    )
    await callback.answer()


async def snapshot_database_now(settings: Any) -> bool:
    """
    نسخة احتياطية محلية فورية بعد حذف عمل.

    تُنسخ قاعدة البيانات (مع بيانات WAL) إلى مجلد النسخ الاحتياطية فوراً،
    فتتوفّر نسخة تعكس الحذف قبل أن يعمل المجدول التلقائي (كل 10 ثوانٍ بعد
    آخر تعديل).
    """
    try:
        settings.ensure_dirs()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = Path(settings.backup_dir) / f"cinemaone-{stamp}.db"
        created = await asyncio.to_thread(
            create_snapshot, Path(settings.database_path), target
        )
        if created:
            logger.info("نسخة احتياطية فورية بعد الحذف: %s", target)
        return bool(created)
    except Exception as exc:  # pragma: no cover - نظام الملفات
        logger.warning("تعذّر إنشاء نسخة احتياطية فورية: %s", exc)
        return False


@router.callback_query(F.data.startswith("adm:del:do:"))
async def cb_admin_delete_execute(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """
    الحذف النهائي للعمل:

        1. حذف العمل وحلقاته وما يتعلق به من قاعدة البيانات.
        2. محاولة حذف منشور العمل من القناة العامة (داخل try/except).
        3. تحديث النسخة الاحتياطية فوراً.

    لا يُمسّ بأي عمل آخر في قاعدة البيانات.
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer("⚠️ العمل غير موجود.", show_alert=True)
        return

    title = movie.get("title_en") or movie.get("title_ar") or "—"

    # 1) الحذف من قاعدة البيانات (العمل + حلقاته + تقييماته + قائمته)
    result = await db.delete_movie_with_episodes(movie_id)

    # 2) حذف منشور العمل من القناة العامة (إن كان رقم الرسالة محفوظاً)
    channel_deleted = False
    chat_id = result.get("chat_id") or settings.main_channel_id
    message_id = result.get("message_id")
    if message_id:
        target_chat: Any = chat_id
        if str(chat_id).lstrip("-").isdigit():
            target_chat = int(chat_id)
        try:
            await callback.bot.delete_message(
                chat_id=target_chat,
                message_id=int(message_id),
            )
            channel_deleted = True
            # حذف المنشور من سجل المنشورات (لم يعد له رابط يُحدَّث)
            await db.delete_published_post(int(chat_id), int(message_id))
        except Exception as exc:  # pragma: no cover - شبكة / صلاحية
            logger.warning(
                "تعذّر حذف منشور القناة (%s/%s): %s", chat_id, message_id, exc
            )

    # 3) تحديث النسخة الاحتياطية فوراً
    db.notify_mutation("movie")
    snapshot_ok = await snapshot_database_now(settings)

    lines = [
        f"✅ تم حذف «{title}» نهائياً.",
        f"🗂 حلقات محذوفة: {int(result.get('episodes') or 0)}",
        "🗑️ منشور القناة: "
        + ("حُذف" if channel_deleted else "تعذّر حذفه (أُبقي كما هو)"),
        "💾 النسخة الاحتياطية: "
        + ("حُدّثت فوراً" if snapshot_ok else "سيتم تحديثها تلقائياً"),
    ]

    await callback.message.answer(
        text="\n".join(lines),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(
            lang, await db.count_archive_drafts(status="pending")
        ),
    )
    await callback.answer()


# ===========================================================================
# 12) تسجيل المنشورات وتحديث روابط أزرارها (/update_links)
# ===========================================================================
# فاصل زمني بين كل تعديل وآخر (بالثواني) — تفادي حدود تيليجرام (FloodWait)
LINKS_UPDATE_DELAY = 0.7


async def record_published_post(
    db: Database,
    *,
    chat_id: int,
    message_id: int,
    start_param: str | None = None,
    markup: InlineKeyboardMarkup | None = None,
    bot_username: str | None = None,
    movie_id: int | None = None,
    lang: str | None = None,
) -> None:
    """
    حفظ بيانات المنشور في سجل المنشورات (داخل ملف النسخ الاحتياطي).

    يُحفظ لكل منشور: معرّف القناة (channel_id) ورقم الرسالة (message_id)
    ونص الزر الأصلي ورمز التشغيل (start param) ولوحة الأزرار كاملة — فيمكن
    تحديث رابط الزر لاحقاً بلا إعادة نشر (الأمر /update_links).
    """
    button = link_button(markup, start_param, bot_username)
    param = str(start_param or "")
    if button is not None:
        param = param or (extract_start_param(button.url) or "")
    try:
        await db.save_published_post(
            chat_id,
            message_id,
            start_param=param or None,
            button_text=button.text if button is not None else None,
            lang=lang,
            markup_json=markup_to_json(markup),
            movie_id=movie_id,
        )
    except Exception as exc:  # pragma: no cover - حماية
        logger.warning(
            "تعذّر حفظ سجل المنشور (%s/%s): %s", chat_id, message_id, exc
        )


async def backfill_published_posts(db: Database, lang: str) -> int:
    """
    تسجيل المنشورات القديمة في سجل المنشورات.

    الأعمال المنشورة قبل هذه الميزة تحفظ channel_id وmessage_id ورمز
    التشغيل في جدول movies، فتُسجَّل هنا من جديد (بلا لوحة أزرار، فتُقرأ
    من تيليجرام عند التحديث) — فتُحدَّث روابطها مثل المنشورات الجديدة.
    """
    known = {
        (int(post["chat_id"]), int(post["message_id"]))
        for post in await db.list_published_posts()
    }
    added = 0
    offset = 0
    while True:
        movies = await db.list_movies(
            limit=200, offset=offset, published_only=True
        )
        if not movies:
            break
        for movie in movies:
            chat_id = movie.get("main_chat_id")
            message_id = movie.get("main_message_id")
            code = movie.get("code")
            if not chat_id or not message_id or not code:
                continue
            if (int(chat_id), int(message_id)) in known:
                continue
            await record_published_post(
                db,
                chat_id=int(chat_id),
                message_id=int(message_id),
                start_param=str(code),
                markup=None,
                bot_username=None,
                movie_id=movie.get("id"),
                lang=lang,
            )
            known.add((int(chat_id), int(message_id)))
            added += 1
        offset += len(movies)
        if len(movies) < 200:
            break
    return added


async def rebuild_post_markup(
    db: Database,
    post: dict[str, Any],
    settings: Any,
    lang: str,
) -> InlineKeyboardMarkup | None:
    """
    إعادة بناء لوحة أزرار منشور قديم من قالب المنشور المعتمد.

    تُستعمل لمنشور نُشر قبل حفظ لوحاته (لا لوحة محفوظة له): البنية
    الصحيحة (الأزرار الثلاثة نفسها) والنصوص من القالب — والرابط يُستبدل
    بالأساس. وتُستخدم لغة المنشور الأصلية ونص الزر المحفوظ، فتبقى الأزرار
    كما نُشرت بلا تغيير.

    ملاحظة: لا تُقرأ الأزرار من تيليجرام عمداً — فالطريقة المعروفة
    (editMessageReplyMarkup بلا reply_markup) تحذف الأزرار من الرسالة بدل
    قراءتها، فتمحو أزرار المنشور قبل تحديثه.
    """
    movie_id = post.get("movie_id")
    movie = await db.get_movie(int(movie_id)) if movie_id else None
    if movie is None:
        return None
    code = movie.get("code")
    if not code:
        return None
    servers = movie.get("servers") or resolve_servers(
        getattr(settings, "server_bots", ()), None
    )
    if not servers:
        return None
    is_series = movie.get("media_type") == "tv"
    # لغة المنشور الأصلية إن حُفظت، وإلا لغة الأدمن الحالية.
    post_lang = str(post.get("lang") or "").strip() or lang
    markup = channel_post_keyboard(str(code), servers, post_lang, is_series)

    # نص الزر الأصلي (كما نُشر) يبقى كما هو على زر المشاهدة.
    original = str(post.get("button_text") or "").strip()
    if original and markup.inline_keyboard and markup.inline_keyboard[0]:
        first = markup.inline_keyboard[0][0]
        rows: list[list[InlineKeyboardButton]] = [
            [
                styled_button(
                    original,
                    url=first.url,
                    style=getattr(first, "style", None),
                )
            ]
        ]
        rows.extend(list(row) for row in markup.inline_keyboard[1:])
        markup = InlineKeyboardMarkup(inline_keyboard=rows)
    return markup


@router.message(Command("update_links"))
async def cmd_update_links(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """
    تحديث روابط الأزرار في كل المنشورات القديمة بعد تغيير توكن البوت.

    يعمل للأدمن فقط. يقرأ سجل المنشورات المحفوظ (داخل ملف النسخ
    الاحتياطي) — ويضيف إليه المنشورات القديمة غير المسجّلة — ثم يمرّ
    عليها واحداً تلو الآخر، فيعدّل زر كل منشور ليشير إلى اسم البوت
    الجديد (getMe) مع الإبقاء على نص الزر وبقية الأزرار.

    بين كل تعديل وآخر فاصل زمني (0.7 ثانية) تفادياً لحدود تيليجرام،
    وأي منشور حُذف أو فشل يُتجاهل ولا يوقف العملية.
    """
    if not is_admin(message, settings):
        return

    # البوت الأساسي هو الناشر (وزر المشاهدة يشير إليه) — فمنه يُحدَّث الرابط
    if not getattr(settings, "is_primary", True):
        await message.answer(
            text=tr("admin_update_links_primary_only", lang),
            parse_mode="HTML",
        )
        return

    await backfill_published_posts(db, lang)
    posts = await db.list_published_posts()
    if not posts:
        await message.answer(
            text=tr("admin_update_links_empty", lang),
            parse_mode="HTML",
        )
        return

    try:
        me = await message.bot.me()
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("تعذّر جلب بيانات البوت عبر getMe: %s", exc)
        await message.answer(
            text=tr("admin_update_links_no_username", lang),
            parse_mode="HTML",
        )
        return

    new_username = str(getattr(me, "username", "") or "").lstrip("@")
    if not new_username:
        await message.answer(
            text=tr("admin_update_links_no_username", lang),
            parse_mode="HTML",
        )
        return

    await message.answer(
        text=tr(
            "admin_update_links_started",
            lang,
            count=len(posts),
            username=new_username,
        ),
        parse_mode="HTML",
    )

    succeeded = failed = skipped = 0
    old_usernames: set[str] = set()

    for index, post in enumerate(posts):
        chat_id = int(post.get("chat_id") or 0)
        message_id = int(post.get("message_id") or 0)
        start_param = str(post.get("start_param") or "")
        if not chat_id or not message_id or not start_param:
            skipped += 1
            continue

        # لوحة الأزرار: المحفوظة أولاً، ثم إعادة بنائها من القالب المعتمد.
        # لا تُقرأ من تيليجرام: editMessageReplyMarkup بلا reply_markup يحذف
        # الأزرار من الرسالة (لا يقرؤها) — فكان يمحو أزرار المنشور القديم
        # قبل تحديثه. المنشور الذي لا تُعاد بناء أزراره يُترك كما هو.
        markup = markup_from_json(post.get("markup_json"))
        if markup is None:
            markup = await rebuild_post_markup(db, post, settings, lang)
        if markup is None:
            failed += 1
            continue

        new_markup, old_username = replace_deep_link(
            markup,
            start_param,
            new_username,
            post.get("button_text"),
        )
        if new_markup is None:
            skipped += 1
            continue

        try:
            await message.bot.edit_message_reply_markup(
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=new_markup,
            )
            succeeded += 1
            if old_username:
                old_usernames.add(old_username)
        except TelegramAPIError as exc:
            # منشور حُذف أو تعذّر تعديله ⇒ يُتجاهل وتُستمر العملية
            failed += 1
            logger.warning(
                "تعذّر تحديث أزرار المنشور (%s/%s): %s", chat_id, message_id, exc
            )
            retry_after = getattr(exc, "retry_after", None)
            if retry_after:
                await asyncio.sleep(float(retry_after) + 1.0)

        # فاصل زمني بين كل تعديل وآخر (تفادي FloodWait)
        if index < len(posts) - 1:
            await asyncio.sleep(LINKS_UPDATE_DELAY)

    report = tr(
        "admin_update_links_report",
        lang,
        ok=succeeded,
        failed=failed,
        skipped=skipped,
        total=len(posts),
        username=new_username,
    )
    if old_usernames:
        report += "\n\n" + tr(
            "admin_update_links_old_bot", lang, old=sorted(old_usernames)[0]
        )

    await message.answer(text=report, parse_mode="HTML")
