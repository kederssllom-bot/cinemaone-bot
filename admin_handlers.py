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
    * تبديل نظام اختصار الروابط، منح VIP، الإحصاءات، النسخ الاحتياطي.

الأمان: كل معالج هنا يتحقق من هوية المالك أولاً، وأي مستخدم آخر يُتجاهل
تماماً دون أي رد.
"""

from __future__ import annotations

import logging
import re
import secrets
import shutil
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
    Message,
)

from bulk_import import import_rows, parse_csv
from database import Database
from keyboards import (
    admin_custom_buttons_keyboard,
    admin_episodes_staging_keyboard,
    admin_menu_keyboard,
    admin_movie_actions_keyboard,
    admin_movies_picker_keyboard,
    admin_preview_full_keyboard,
    admin_publish_preview_keyboard,
    admin_reports_keyboard,
    admin_requests_keyboard,
    admin_search_results_keyboard,
    admin_force_sub_keyboard,
    admin_money_keyboard,
    admin_payments_keyboard,
    admin_settings_keyboard,
    build_keyboard,
    channel_post_keyboard,
    resolve_servers,
    styled_button,
)
from locales import channel_name, escape_html, tr
import premium
from middlewares import is_admin, resolve_bot_username
from services import (
    PROTECTION_SETTING_KEY,
    build_channel_caption,
    count_available_seasons,
    ensure_archive_reference,
    format_number,
    is_protection_enabled,
    notify_admin,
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
    waiting_vip = State()           # منح عضوية VIP
    waiting_import = State()        # انتظار ملف CSV للاستيراد
    waiting_force_sub = State()     # انتظار قناة اشتراك إجباري
    waiting_money_views = State()   # عدد المشاهدات المجانية
    waiting_money_renew = State()   # مدة تجديد المشاهدات
    waiting_money_weekly = State()  # سعر الباقة الأسبوعية
    waiting_money_monthly = State() # سعر الباقة الشهرية
    waiting_money_stars = State()   # أسعار النجوم
    waiting_money_shamcash = State()  # بيانات شام كاش
    waiting_money_usdt = State()    # بيانات USDT
    waiting_money_shortener = State()   # رابط الاختصار
    waiting_money_shortener_key = State()  # مفتاح API للمختصر
    waiting_money_price_usd = State()  # سعر الباقة بالدولار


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
    episodes = await db.get_episodes(movie["id"])
    views = await db.get_movie_views(movie["id"])
    is_series = movie.get("media_type") == "tv"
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
    photo = poster_path or movie.get("poster_path")

    if photo:
        try:
            return await bot.send_photo(
                chat_id=chat_id,
                photo=f"{TMDB_IMAGE_BASE}/w500{photo}",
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
) -> tuple[bool, str]:
    """
    نشر العمل في القناة الرئيسية مع أزرار المشاهدة الحمراء الثلاثة.

    تعيد (نجاح, رسالة الخطأ).
    """
    episodes = await db.get_episodes(movie["id"])
    views = await db.get_movie_views(movie["id"])
    is_series = movie.get("media_type") == "tv"
    caption = movie.get("custom_caption") or build_channel_caption(
        movie,
        lang=lang,
        views=views,
        episodes_count=len(episodes),
        seasons_count=count_available_seasons(episodes),
    )
    servers = resolve_servers(settings.server_bots, await resolve_bot_username(bot))
    keyboard = channel_post_keyboard(movie["code"], servers, lang, is_series)
    poster = movie.get("poster_path")

    try:
        if poster:
            try:
                message = await bot.send_photo(
                    chat_id=settings.main_channel_id,
                    photo=f"{TMDB_IMAGE_BASE}/w500{poster}",
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
            except TelegramAPIError:
                message = await bot.send_message(
                    chat_id=settings.main_channel_id,
                    text=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
        else:
            message = await bot.send_message(
                chat_id=settings.main_channel_id,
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
    await db.update_movie(movie["id"], servers=list(servers), is_published=1)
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
    """فتح لوحة الأدمن."""
    if not is_admin(message, settings):
        return
    await message.answer(
        text=tr("admin_menu_title", lang, channel=channel_name(lang)),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )


@router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(callback: CallbackQuery, db: Database, settings: Any, lang: str) -> None:
    """العودة إلى قائمة الأدمن."""
    if not is_admin(callback, settings):
        await callback.answer()
        return
    await callback.message.answer(
        text=tr("admin_menu_title", lang, channel=channel_name(lang)),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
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
    title_ar = details.get("title") or details.get("original_title") or "—"
    title_en = details.get("title_en") or details.get("original_title") or title_ar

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
        title=title_ar,
        year=details.get("year") or "—",
        type=kind,
        rating=details.get("rating") or 0,
        genres=genres,
        seasons=details.get("total_seasons") or 0,
        episodes=details.get("total_episodes") or 0,
    )
    text += "\n\n" + tr("admin_movie_code", lang, code=code)

    poster = details.get("poster_path")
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
        title = movie.get("title_ar") or movie.get("title_en") or "—"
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

    await callback.message.answer(
        text=tr("admin_episodes_prompt", lang),
        parse_mode="HTML",
        reply_markup=admin_episodes_staging_keyboard(0, lang),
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

    await callback.message.answer(
        text=tr("admin_episodes_prompt", lang),
        parse_mode="HTML",
        reply_markup=admin_episodes_staging_keyboard(0, lang),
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
    movie_id = data.get("staging_movie_id")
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
            reply_markup=admin_episodes_staging_keyboard(
                len(await db.get_episodes(movie_id)), lang
            ),
        )
        return

    season = 1
    episode_number = await db.next_episode_number(movie_id, season)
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

    episode_id = await db.add_episode(
        movie_id,
        season=season,
        episode=episode_number,
        title=episode_title(message),
        quality=quality,
        file_id=payload["file_id"],
        file_unique_id=payload["file_unique_id"],
        archive_chat_id=archive_chat,
        archive_message_id=archive_message,
        size_mb=round(payload["size"] / (1024 * 1024), 2) if payload["size"] else 0.0,
        duration=message.video.duration if message.video else None,
    )

    staged_ids = list(data.get("staged_message_ids") or [])
    staged_ids.append(message.message_id)
    await state.update_data(staged_message_ids=staged_ids)

    total = await db.count_episodes(movie_id)
    await message.answer(
        text=tr(
            "admin_episode_received",
            lang,
            episode=episode_number,
            quality=quality,
            count=total,
        ),
        reply_markup=admin_episodes_staging_keyboard(total, lang),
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

        1. حذف نسخ الحلقات من محادثة الأدمن لإبقائها نظيفة.
        2. تحديث المنشور الأصلي في القناة إن كان العمل منشوراً مسبقاً.
        3. عرض معاينة كاملة قبل النشر.
    """
    data = await state.get_data()
    movie_id = data.get("staging_movie_id")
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

    # تحديث المنشور الأصلي إن كان العمل منشوراً
    if movie.get("is_published"):
        updated = await refresh_channel_post(message.bot, settings, db, movie, lang)
        if updated:
            await message.answer(tr("admin_post_updated", lang))

    await message.answer(
        text=tr("admin_new_episode_notice", lang,
                count=await db.count_episodes(movie_id),
                title=movie.get("title_ar")),
        parse_mode="HTML",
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
    """تأكيد النشر في القناة الرئيسية."""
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

    ok, error = await publish_movie(callback.bot, settings, db, movie, lang)
    if not ok:
        await callback.message.answer(
            text=tr("admin_publish_failed", lang, error=error),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    try:
        await callback.message.edit_reply_markup(
            reply_markup=admin_publish_preview_keyboard(movie_id, lang)
        )
    except TelegramAPIError:
        pass

    await callback.message.answer(
        text=tr("admin_published", lang),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:pub:"))
async def cb_admin_publish_direct(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """نشر مباشر من شاشة تفاصيل العمل (بدون حلقات)."""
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

    ok, error = await publish_movie(callback.bot, settings, db, movie, lang)
    if not ok:
        await callback.message.answer(
            text=tr("admin_publish_failed", lang, error=error), parse_mode="HTML"
        )
    else:
        await callback.message.answer(
            text=tr("admin_published", lang),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(lang),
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
            await callback.bot.send_photo(
                chat_id=settings.main_channel_id,
                photo=photo_id,
                caption=text or None,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        else:
            await callback.bot.send_message(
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
        # أولوية الطلب: طلبات أعضاء VIP تُعلَّم بوسام واضح
        if item.get("is_vip"):
            line += " " + tr("admin_requests_vip_badge", lang)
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

    shortener = await db.get_bool_setting(
        "shortener_enabled", settings.shortener_enabled_default
    )
    protection = await is_protection_enabled(db, settings)

    lines = "\n".join(
        [
            tr("admin_settings_line_shortener", lang,
               state=tr("admin_state_on" if shortener else "admin_state_off", lang)),
            tr("admin_settings_line_reports", lang,
               state=tr("admin_state_on" if settings.allow_reports else "admin_state_off", lang)),
            tr("admin_settings_line_backup", lang,
               state=tr("admin_state_on" if settings.backup_enabled else "admin_state_off", lang)),
            tr("admin_settings_line_pass_hours", lang, hours=settings.watch_pass_hours),
            tr("admin_settings_line_points", lang, points=settings.points_to_unlock),
            tr("admin_protection_state", lang,
               state=tr("admin_state_on" if protection else "admin_state_off", lang)),
        ]
    )
    await callback.message.answer(
        text=tr("admin_settings_title", lang, lines=lines),
        parse_mode="HTML",
        reply_markup=admin_settings_keyboard(lang, shortener, protection),
    )
    await callback.answer()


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
    معطّل  : التحويل مسموح + بلا حذف تلقائي (الوضع الحالي).
    """
    if not is_admin(callback, settings):
        await callback.answer()
        return

    new_state = await db.toggle_bool_setting(
        PROTECTION_SETTING_KEY,
        bool(getattr(settings, "media_protection_enabled", False)),
    )

    shortener = await db.get_bool_setting(
        "shortener_enabled", settings.shortener_enabled_default
    )
    lines = "\n".join(
        [
            tr("admin_settings_line_shortener", lang,
               state=tr("admin_state_on" if shortener else "admin_state_off", lang)),
            tr("admin_settings_line_reports", lang,
               state=tr("admin_state_on" if settings.allow_reports else "admin_state_off", lang)),
            tr("admin_settings_line_backup", lang,
               state=tr("admin_state_on" if settings.backup_enabled else "admin_state_off", lang)),
            tr("admin_settings_line_pass_hours", lang, hours=settings.watch_pass_hours),
            tr("admin_settings_line_points", lang, points=settings.points_to_unlock),
            tr("admin_protection_state", lang,
               state=tr("admin_state_on" if new_state else "admin_state_off", lang)),
        ]
    )
    await callback.message.answer(
        text=tr("admin_settings_title", lang, lines=lines),
        parse_mode="HTML",
        reply_markup=admin_settings_keyboard(lang, shortener, new_state),
    )
    await callback.answer(
        tr("admin_state_on" if new_state else "admin_state_off", lang)
    )


@router.callback_query(F.data == "adm:tgl_shortener")
async def cb_admin_toggle_shortener(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """تفعيل/تعطيل نظام اختصار الروابط."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    new_state = await db.toggle_bool_setting(
        "shortener_enabled", settings.shortener_enabled_default
    )
    await callback.message.edit_reply_markup(
        reply_markup=admin_settings_keyboard(lang, new_state)
    )
    await callback.answer(
        tr("admin_state_on" if new_state else "admin_state_off", lang)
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
# 8) منح عضوية VIP
# ===========================================================================
@router.callback_query(F.data == "adm:vip")
async def cb_admin_vip(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """طلب بيانات منح VIP."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    await state.set_state(AdminFlow.waiting_vip)
    await callback.message.answer(
        text=tr("admin_vip_prompt", lang),
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:menu")]]
        ),
    )
    await callback.answer()


@router.message(AdminFlow.waiting_vip)
async def on_admin_vip(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """منح عضوية VIP للمستخدم المحدد."""
    if not is_admin(message, settings):
        return

    parts = (message.text or "").split()
    if not parts:
        return

    try:
        target_id = int(parts[0])
    except ValueError:
        await message.answer(tr("admin_vip_user_not_found", lang))
        return

    days = 30
    if len(parts) > 1:
        try:
            days = max(1, int(parts[1]))
        except ValueError:
            days = 30

    target = await db.get_user(target_id)
    if target is None:
        await message.answer(
            text=tr("admin_vip_user_not_found", lang),
            reply_markup=admin_menu_keyboard(lang),
        )
        return

    until = await db.grant_vip(target_id, days)
    await state.clear()

    await message.answer(
        text=tr("admin_vip_done", lang, user_id=target_id,
                date=until.strftime("%Y-%m-%d %H:%M")),
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(lang),
    )

    await notify_admin(
        bot=message.bot,
        settings=settings,
        text=tr(
            "vip_status_active",
            lang,
            date=until.strftime("%Y-%m-%d %H:%M"),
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
    نسخ ملف قاعدة البيانات إلى مجلد النسخ الاحتياطية وإرساله للأدمن.

    تُستدعى يدوياً من لوحة الأدمن، وتلقائياً كل 24 ساعة من main.py.
    """
    try:
        settings.ensure_dirs()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = Path(settings.backup_dir) / f"database-{stamp}.db"
        shutil.copy2(settings.database_path, target)

        document = FSInputFile(str(target), filename=target.name)
        await bot.send_document(
            chat_id=settings.admin_id,
            document=document,
            caption=(
                f"💾 نسخة احتياطية من قاعدة بيانات channel"
                f"\n🕒 {stamp}"
            ),
        )
        return True
    except Exception as exc:  # pragma: no cover - نظام الملفات / الشبكة
        logger.error("فشل إنشاء النسخة الاحتياطية: %s", exc)
        return False

# ===========================================================================
# 8) الاشتراكات والربح: الإعدادات وطلبات الدفع
# ===========================================================================
async def show_money_panel(
    bot: Any,
    chat_id: int,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض لوحة إعدادات الاشتراكات والربح."""
    system_on = await premium.is_enabled(db, settings)
    views = await premium.free_views_limit(db, settings)
    renew = await premium.quota_window_hours(db, settings)
    prices = await premium.get_prices(db, settings)
    stars = await premium.get_stars_prices(db, settings)
    methods = await premium.get_payment_methods(db, settings)
    shortener = await premium.get_shortener_config(db, settings)

    on = tr("admin_state_on", lang)
    off = tr("admin_state_off", lang)

    shamcash_state = off
    if methods["shamcash"]["enabled"] and methods["shamcash"]["account"]:
        shamcash_state = f"{on} — {escape_html(methods['shamcash']['account'])}"

    usdt_state = off
    if methods["usdt"]["enabled"] and methods["usdt"]["address"]:
        usdt_state = f"{on} — {escape_html(methods['usdt']['address'])}"

    shortener_state = off
    if shortener["enabled"] and shortener["base_url"]:
        shortener_state = f"{on} — {escape_html(shortener['base_url'])}"

    lines = [
        tr("admin_money_line_system", lang, state=on if system_on else off),
        tr("admin_money_line_views", lang, value=views),
        tr("admin_money_line_renew", lang, value=renew),
        tr(
            "admin_money_line_weekly",
            lang,
            value=tr('premium_price_usd', lang, amount=prices['weekly']['usd']),
        ),
        tr(
            "admin_money_line_monthly",
            lang,
            value=tr('premium_price_usd', lang, amount=prices['monthly']['usd']),
        ),
        tr(
            "admin_money_line_stars",
            lang,
            weekly=stars["weekly"],
            monthly=stars["monthly"],
        ),
        tr("admin_money_line_shamcash", lang, state=shamcash_state),
        tr("admin_money_line_usdt", lang, state=usdt_state),
        tr("admin_money_line_shortener", lang, state=shortener_state),
    ]

    await bot.send_message(
        chat_id=chat_id,
        text=tr("admin_money_title", lang, lines="\n".join(lines)),
        parse_mode="HTML",
        reply_markup=admin_money_keyboard(lang, system_on),
    )


@router.callback_query(F.data == "adm:money")
async def cb_admin_money(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """فتح لوحة الاشتراكات والربح."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    await show_money_panel(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )
    await callback.answer()


@router.callback_query(F.data == "adm:money_tgl_system")
async def cb_admin_money_tgl_system(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """تفعيل/تعطيل نظام المشاهدات المجانية وعضوية VIP."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    new_state = await db.toggle_bool_setting(
        premium.SETTING_PREMIUM_ENABLED,
        bool(getattr(settings, "premium_enabled", True)),
    )
    await show_money_panel(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )
    await callback.answer(
        tr("admin_state_on" if new_state else "admin_state_off", lang)
    )


@router.callback_query(F.data.startswith("adm:money_tgl:"))
async def cb_admin_money_toggle_method(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """تفعيل/تعطيل طريقة دفع أو رابط الاختصار."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    method = (callback.data or "").split(":")[-1]
    targets = {
        "stars": (
            premium.SETTING_STARS_ENABLED,
            bool(getattr(settings, "stars_enabled", True)),
        ),
        "shamcash": (
            premium.SETTING_SHAMCASH_ENABLED,
            bool(getattr(settings, "shamcash_enabled", False)),
        ),
        "usdt": (
            premium.SETTING_USDT_ENABLED,
            bool(getattr(settings, "usdt_enabled", False)),
        ),
        "shortener": (
            premium.SETTING_SHORTENER_ENABLED,
            bool(getattr(settings, "shortener_enabled_default", False)),
        ),
    }
    target = targets.get(method)
    if target is None:
        await callback.answer()
        return

    new_state = await db.toggle_bool_setting(target[0], target[1])
    await show_money_panel(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )
    await callback.answer(
        tr("admin_state_on" if new_state else "admin_state_off", lang)
    )


@router.callback_query(F.data.startswith("adm:money_set:"))
async def cb_admin_money_set(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """طلب قيمة جديدة لإحدى إعدادات الاشتراكات والربح."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    field = (callback.data or "").split(":")[-1]
    prompts: dict[str, tuple[Any, str]] = {
        "views": (
            AdminFlow.waiting_money_views,
            tr("admin_money_prompt_int", lang, hint="5"),
        ),
        "renew": (
            AdminFlow.waiting_money_renew,
            tr("admin_money_prompt_int", lang, hint="24"),
        ),
        "weekly_usd": (
            AdminFlow.waiting_money_price_usd,
            tr("admin_money_prompt_usd", lang),
        ),
        "monthly_usd": (
            AdminFlow.waiting_money_price_usd,
            tr("admin_money_prompt_usd", lang),
        ),
        "stars": (
            AdminFlow.waiting_money_stars,
            tr("admin_money_prompt_stars", lang),
        ),
        "shamcash": (
            AdminFlow.waiting_money_shamcash,
            tr("admin_money_prompt_shamcash", lang),
        ),
        "usdt": (
            AdminFlow.waiting_money_usdt,
            tr("admin_money_prompt_usdt", lang),
        ),
        "shortener": (
            AdminFlow.waiting_money_shortener,
            tr("admin_money_prompt_text", lang),
        ),
        "shortener_key": (
            AdminFlow.waiting_money_shortener_key,
            tr("admin_money_prompt_text", lang),
        ),
    }

    target = prompts.get(field)
    if target is None:
        await callback.answer()
        return

    await state.set_state(target[0])
    await state.update_data(
        usd_plan=(
            premium.PLAN_WEEKLY
            if field == "weekly_usd"
            else premium.PLAN_MONTHLY
        )
    )
    await callback.message.answer(
        text=target[1],
        parse_mode="HTML",
        reply_markup=build_keyboard(
            [[styled_button(tr("btn_cancel", lang), callback_data="adm:money")]]
        ),
    )
    await callback.answer()


async def _save_money_value(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    key: str,
    value: str,
    field_label: str,
) -> None:
    """حفظ قيمة إعداد وإعادة عرض اللوحة."""
    await db.set_setting(key, value)
    await state.clear()
    await message.answer(
        text=tr("admin_money_saved", lang, field=field_label),
        parse_mode="HTML",
    )
    await show_money_panel(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )


@router.message(AdminFlow.waiting_money_views)
async def on_admin_money_views(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """تحديد عدد المشاهدات المجانية اليومية."""
    if not is_admin(message, settings):
        return
    raw = (message.text or "").strip()
    try:
        value = max(0, int(raw))
    except ValueError:
        await message.answer(tr("admin_money_invalid", lang))
        return
    await _save_money_value(
        message, db, settings, lang, state,
        premium.SETTING_FREE_VIEWS, str(value),
        tr("admin_btn_set_views", lang),
    )


@router.message(AdminFlow.waiting_money_renew)
async def on_admin_money_renew(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """تحديد مدة تجديد المشاهدات المجانية (بالساعات)."""
    if not is_admin(message, settings):
        return
    raw = (message.text or "").strip()
    try:
        value = max(1, int(raw))
    except ValueError:
        await message.answer(tr("admin_money_invalid", lang))
        return
    await _save_money_value(
        message, db, settings, lang, state,
        premium.SETTING_QUOTA_HOURS, str(value),
        tr("admin_btn_set_renew", lang),
    )


async def _save_price_pair(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    old_key: str,
    new_key: str,
    field_label: str,
) -> None:
    """حفظ سعر باقة (الليرة القديمة والجديدة)."""
    raw = (message.text or "").strip().replace("،", ",")
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) < 2:
        await message.answer(tr("admin_money_invalid", lang))
        return
    try:
        old_value = max(0, int(parts[0]))
        new_value = max(0, int(parts[1]))
    except ValueError:
        await message.answer(tr("admin_money_invalid", lang))
        return

    await db.set_setting(old_key, str(old_value))
    await db.set_setting(new_key, str(new_value))
    await state.clear()
    await message.answer(
        text=tr("admin_money_saved", lang, field=field_label),
        parse_mode="HTML",
    )
    await show_money_panel(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )


@router.message(AdminFlow.waiting_money_weekly)
async def on_admin_money_weekly(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """تحديد سعر الباقة الأسبوعية."""
    if not is_admin(message, settings):
        return
    await _save_price_pair(
        message, db, settings, lang, state,
        premium.SETTING_PRICE_WEEKLY_OLD, premium.SETTING_PRICE_WEEKLY_NEW,
        tr("admin_btn_set_weekly", lang),
    )


@router.message(AdminFlow.waiting_money_monthly)
async def on_admin_money_monthly(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """تحديد سعر الباقة الشهرية."""
    if not is_admin(message, settings):
        return
    await _save_price_pair(
        message, db, settings, lang, state,
        premium.SETTING_PRICE_MONTHLY_OLD, premium.SETTING_PRICE_MONTHLY_NEW,
        tr("admin_btn_set_monthly", lang),
    )


@router.message(AdminFlow.waiting_money_stars)
async def on_admin_money_stars(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """تحديد سعرَي النجوم (أسبوعي، شهري)."""
    if not is_admin(message, settings):
        return
    raw = (message.text or "").strip().replace("،", ",")
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) < 2:
        await message.answer(tr("admin_money_invalid", lang))
        return
    try:
        weekly = max(1, int(parts[0]))
        monthly = max(1, int(parts[1]))
    except ValueError:
        await message.answer(tr("admin_money_invalid", lang))
        return

    await db.set_setting(premium.SETTING_STARS_WEEKLY, str(weekly))
    await db.set_setting(premium.SETTING_STARS_MONTHLY, str(monthly))
    await state.clear()
    await message.answer(
        text=tr("admin_money_saved", lang, field=tr("admin_btn_set_stars", lang)),
        parse_mode="HTML",
    )
    await show_money_panel(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )


@router.message(AdminFlow.waiting_money_shamcash)
async def on_admin_money_shamcash(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """حفظ بيانات التحويل عبر شام كاش."""
    if not is_admin(message, settings):
        return
    raw = (message.text or "").strip()
    parts = [part.strip() for part in raw.split(",")]
    account = parts[0] if parts else ""
    holder = parts[1] if len(parts) > 1 else ""
    note = parts[2] if len(parts) > 2 else ""

    if not account:
        await message.answer(tr("admin_money_invalid", lang))
        return

    await db.set_setting(premium.SETTING_SHAMCASH_ACCOUNT, account)
    await db.set_setting(premium.SETTING_SHAMCASH_HOLDER, holder)
    await db.set_setting(premium.SETTING_SHAMCASH_NOTE, note)
    await db.set_setting(premium.SETTING_SHAMCASH_ENABLED, "1")
    await state.clear()
    await message.answer(
        text=tr("admin_money_saved", lang, field=tr("admin_btn_set_shamcash", lang)),
        parse_mode="HTML",
    )
    await show_money_panel(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )


@router.message(AdminFlow.waiting_money_usdt)
async def on_admin_money_usdt(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """حفظ بيانات التحويل عبر USDT."""
    if not is_admin(message, settings):
        return
    raw = (message.text or "").strip()
    parts = [part.strip() for part in raw.split(",")]
    address = parts[0] if parts else ""
    network = parts[1] if len(parts) > 1 else ""

    if not address:
        await message.answer(tr("admin_money_invalid", lang))
        return

    await db.set_setting(premium.SETTING_USDT_ADDRESS, address)
    await db.set_setting(premium.SETTING_USDT_NETWORK, network)
    await db.set_setting(premium.SETTING_USDT_ENABLED, "1")
    await state.clear()
    await message.answer(
        text=tr("admin_money_saved", lang, field=tr("admin_btn_set_usdt", lang)),
        parse_mode="HTML",
    )
    await show_money_panel(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )


@router.message(AdminFlow.waiting_money_shortener)
async def on_admin_money_shortener(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """حفظ رابط الاختصار المربح."""
    if not is_admin(message, settings):
        return
    url = (message.text or "").strip()
    if not url:
        await message.answer(tr("admin_money_invalid", lang))
        return

    await db.set_setting(premium.SETTING_SHORTENER_URL, url)
    await db.set_setting(premium.SETTING_SHORTENER_ENABLED, "1")
    await state.clear()
    await message.answer(
        text=tr("admin_money_saved", lang, field=tr("admin_btn_set_shortener", lang)),
        parse_mode="HTML",
    )
    await show_money_panel(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )


@router.message(AdminFlow.waiting_money_shortener_key)
async def on_admin_money_shortener_key(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """حفظ مفتاح API لخدمة اختصار الروابط."""
    if not is_admin(message, settings):
        return
    key = (message.text or "").strip()
    await db.set_setting(premium.SETTING_SHORTENER_API_KEY, key)
    await state.clear()
    await message.answer(
        text=tr("admin_money_saved", lang, field=tr("admin_btn_set_shortener_key", lang)),
        parse_mode="HTML",
    )
    await show_money_panel(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )


@router.callback_query(F.data == "adm:payments")
async def cb_admin_payments(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض طلبات الدفع بانتظار المراجعة."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    requests = await db.list_payment_requests(premium.PAYMENT_PENDING, limit=20)
    if not requests:
        await callback.message.answer(
            text=tr("admin_payments_empty", lang),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(lang),
        )
        await callback.answer()
        return

    labels = {
        premium.METHOD_STARS: tr("premium_method_stars", lang),
        premium.METHOD_SHAMCASH: tr("premium_method_shamcash", lang),
        premium.METHOD_USDT: tr("premium_method_usdt", lang),
    }
    lines = [
        tr(
            "admin_payment_line",
            lang,
            id=item["id"],
            user=item["user_id"],
            method=labels.get(item["method"], item["method"]),
            amount=item["amount"],
        )
        for item in requests
    ]

    await callback.message.answer(
        text=tr("admin_payments_title", lang, lines="\n".join(lines)),
        parse_mode="HTML",
        reply_markup=admin_payments_keyboard(requests, lang),
    )
    await callback.answer()


async def _user_language(db: Database, user_id: int, fallback: str) -> str:
    """لغة المستخدم لرسائل الإشعار."""
    record = await db.get_user(user_id)
    if record and record.get("language"):
        return str(record["language"])
    return fallback


@router.callback_query(F.data.startswith("adm:pay_ok:"))
async def cb_admin_payment_ok(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """قبول طلب الدفع وتفعيل عضوية VIP تلقائياً."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    try:
        request_id = int((callback.data or "").split(":")[-1])
    except ValueError:
        await callback.answer()
        return

    request = await db.get_payment_request(request_id)
    if request is None:
        await callback.answer(tr("admin_money_invalid", lang), show_alert=True)
        return

    approved, reason = await premium.approve_payment_request(db, request_id)
    if not approved:
        await callback.answer(tr("admin_money_invalid", lang), show_alert=True)
        return

    user_id = int(request["user_id"])
    until = await db.get_vip_until(user_id)
    user_lang = await _user_language(db, user_id, lang)
    date_text = until.strftime("%Y-%m-%d %H:%M") if until else "-"

    try:
        await callback.bot.send_message(
            chat_id=user_id,
            text=tr("premium_approved", user_lang, date=date_text),
            parse_mode="HTML",
        )
    except TelegramAPIError as exc:
        logger.warning("تعذّر إشعار المستخدم %s بقبول الدفع: %s", user_id, exc)

    await callback.message.answer(
        text=tr("admin_payment_approved", lang, id=request_id, user=user_id),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:pay_no:"))
async def cb_admin_payment_no(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """رفض طلب الدفع."""
    if not is_admin(callback, settings):
        await callback.answer()
        return

    try:
        request_id = int((callback.data or "").split(":")[-1])
    except ValueError:
        await callback.answer()
        return

    request = await db.get_payment_request(request_id)
    if request is None:
        await callback.answer(tr("admin_money_invalid", lang), show_alert=True)
        return

    await premium.reject_payment_request(db, request_id)

    user_id = int(request["user_id"])
    user_lang = await _user_language(db, user_id, lang)
    try:
        await callback.bot.send_message(
            chat_id=user_id,
            text=tr("premium_rejected", user_lang),
            parse_mode="HTML",
        )
    except TelegramAPIError as exc:
        logger.warning("تعذّر إشعار المستخدم %s برفض الدفع: %s", user_id, exc)

    await callback.message.answer(
        text=tr("admin_payment_rejected", lang, id=request_id),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(AdminFlow.waiting_money_price_usd)
async def on_admin_money_price_usd(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """حفظ سعر الباقة بالدولار (رقم واحد)."""
    if not is_admin(message, settings):
        return

    raw = (message.text or "").strip().replace("$", "")
    try:
        value = float(raw)
    except ValueError:
        await message.answer(tr("admin_money_invalid", lang))
        return
    if value <= 0:
        await message.answer(tr("admin_money_invalid", lang))
        return

    if value.is_integer():
        value = int(value)

    data = await state.get_data()
    plan = str(data.get("usd_plan") or premium.PLAN_WEEKLY)
    key = (
        premium.SETTING_PRICE_WEEKLY_USD
        if plan == premium.PLAN_WEEKLY
        else premium.SETTING_PRICE_MONTHLY_USD
    )
    await db.set_setting(key, str(value))
    await state.clear()

    label = (
        tr("admin_btn_set_price_weekly_usd", lang)
        if plan == premium.PLAN_WEEKLY
        else tr("admin_btn_set_price_monthly_usd", lang)
    )
    await message.answer(
        text=tr("admin_money_saved", lang, field=label),
        parse_mode="HTML",
    )
    await show_money_panel(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )
