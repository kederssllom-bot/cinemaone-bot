"""
user_handlers.py — معالجات المستخدمين (User Interface Layer)
=============================================================
كل ما يراه المتابع: الترحيب، اختيار اللغة، بطاقة العمل، التقييم، القائمة
الشخصية، الاقتراح العشوائي، متابعة المشاهدة، الطلب، البلاغ، نظام
التصاريح والنقاط، والبحث الفوري.

قاعدة التصميم: لا يحتوي هذا الملف على استعلامات SQL مباشرة؛ كلها تمرّ
عبر طبقة قاعدة البيانات (database.py)، ومنطق العرض عبر services.py
وkeyboards.py.
"""

from __future__ import annotations

import logging
from typing import Any

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
    Message,
)

from database import Database
from keyboards import (
    build_keyboard,
    catalog_keyboard,
    channel_post_keyboard,
    collect_qualities,
    episodes_keyboard,
    home_only_keyboard,
    language_inline_keyboard,
    language_keyboard,
    main_menu_keyboard,
    movie_keyboard,
    pass_keyboard,
    qualities_keyboard,
    rating_keyboard,
    seasons_keyboard,
    styled_button,
    watchlist_keyboard,
)
from locales import channel_name, clean_ai_text, rank_name, rank_next_threshold, tr
from services import (
    build_file_caption,
    build_movie_caption,
    build_short_link,
    deliver_episode,
    deliver_movie_file,
    format_number,
    notify_admin,
    pick_best_episode,
    send_movie_card,
)
from subscription import (
    check_subscription,
    enforce_subscription,
    subscribe_keyboard,
)

logger = logging.getLogger(__name__)

router = Router(name="user")

# رموز التقييمات: f = 🔥 ، l = 👍 ، d = 👎
RATE_EMOJI: dict[str, str] = {"f": "🔥", "l": "👍", "d": "👎"}
RATE_LABEL_KEY: dict[str, str] = {
    "f": "rate_fire_text",
    "l": "rate_like_text",
    "d": "rate_dislike_text",
}

CATALOG_PAGE_SIZE = 10
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"


class UserFlow(StatesGroup):
    """حالات تدفّق المستخدم (FSM)."""

    waiting_report = State()    # انتظار وصف العطل
    waiting_request = State()   # انتظار اسم العمل المطلوب
    waiting_search = State()    # انتظار كلمة البحث
    waiting_ai = State()        # انتظار سؤال المساعد الذكي


# ---------------------------------------------------------------------------
# أدوات مساعدة
# ---------------------------------------------------------------------------
def extract_payload(message: Message) -> str:
    """استخراج المُعامل المرفق بأمر /start (إن وُجد)."""
    text = (message.text or "").strip()
    parts = text.split(maxsplit=1)
    if len(parts) > 1:
        return parts[1].strip()
    return ""


def poster_thumb(movie: dict[str, Any]) -> str | None:
    """رابط مصغّرة البوستر للاستخدام في نتائج البحث الفوري."""
    path = movie.get("poster_path")
    if not path:
        return None
    return f"{TMDB_IMAGE_BASE}/w300{path}"


async def show_main_menu(
    bot: Any,
    chat_id: int,
    lang: str,
    *,
    welcome: bool = False,
    db: Database | None = None,
    user_id: int | None = None,
) -> Message:
    """إرسال القائمة الرئيسية (مع ترحيب اختياري)."""
    keyboard = main_menu_keyboard(lang)
    if welcome:
        text = (
            f"{tr('welcome_title', lang, channel=channel_name(lang))}\n\n"
            f"{tr('welcome_body', lang, channel=channel_name(lang))}"
        )
    else:
        text = f"{tr('welcome_back', lang, channel=channel_name(lang))}"
    return await bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )


async def render_movie(
    bot: Any,
    movie: dict[str, Any],
    lang: str,
    db: Database,
    user_id: int,
    *,
    target: Message | None = None,
    extra_keyboard: InlineKeyboardButton | None = None,
) -> Message | None:
    """
    عرض بطاقة العمل.

    إن مُرِّرت رسالة كـ target Attempts تعديلها، وإلا فأُرسلت رسالة جديدة.
    """
    episodes = await db.get_episodes(movie["id"])
    views = await db.get_movie_views(movie["id"])
    summary = await db.get_movie_rating_summary(movie["id"])
    in_list = await db.is_in_watchlist(user_id, movie["id"])

    keyboard = movie_keyboard(
        movie["id"],
        lang,
        in_watchlist=in_list,
        has_episodes=bool(episodes),
        is_series=movie.get("media_type") == "tv",
    )

    caption = build_movie_caption(
        movie,
        lang,
        views=views,
        episodes_count=len(episodes),
        rating_summary=summary,
    )

    if target is not None:
        try:
            if target.photo:
                await bot.edit_message_caption(
                    chat_id=target.chat.id,
                    message_id=target.message_id,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
                return target
        except TelegramAPIError as exc:
            logger.info("تعذّر تعديل الرسالة، ستُرسل بطاقة جديدة: %s", exc)

        # الرسالة نصية بلا بوستر: تُرسل بطاقة بصورة البوستر مكانها
        sent = await send_movie_card(
            bot=bot,
            chat_id=target.chat.id,
            movie=movie,
            lang=lang,
            keyboard=keyboard,
            views=views,
            episodes_count=len(episodes),
            rating_summary=summary,
        )
        try:
            await bot.delete_messages(
                chat_id=target.chat.id, message_ids=[target.message_id]
            )
        except TelegramAPIError:
            pass
        return sent

    return await send_movie_card(
        bot=bot,
        chat_id=user_id,
        movie=movie,
        lang=lang,
        keyboard=keyboard,
        views=views,
        episodes_count=len(episodes),
        rating_summary=summary,
    )


async def needs_watch_pass(db: Database, settings: Any, user_id: int) -> bool:
    """
    هل يحتاج المستخدم إلى تصريح مشاهدة قبل التشغيل؟

    تُعتمد البوابة التالية:
        * نظام اختصار الروابط مفعّل.
        * المستخدم ليس عضو VIP.
        * لا يوجد تصريح مشاهدة سارٍ.
    """
    enabled = await db.get_bool_setting(
        "shortener_enabled", settings.shortener_enabled_default
    )
    if not enabled:
        return False
    if await db.is_vip(user_id):
        return False
    if await db.get_watch_pass(user_id):
        return False
    return True


async def show_pass_gate(
    bot: Any,
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    movie_id: int,
    episode_id: int,
    state: FSMContext,
) -> None:
    """
    عرض بوابة التصريح: إمّا رابط الاختصار (بلا مقابل) أو.points المدفوعة.
    """
    await state.update_data(
        pending_movie_id=movie_id,
        pending_episode_id=episode_id,
    )
    points_needed = int(settings.points_to_unlock)
    has_link = bool(settings.shortener_base_url)
    keyboard = pass_keyboard(lang, points_needed, has_link)

    text = (
        f"{tr('pass_title', lang)}\n\n"
        f"{tr('pass_body', lang, hours=settings.watch_pass_hours, points=points_needed)}"
    )
    try:
        await callback.message.edit_text(
            text=text,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
    except TelegramAPIError:
        await bot.send_message(
            chat_id=callback.from_user.id,
            text=text,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
    await callback.answer()


# ===========================================================================
# 1) أوامر البداية واختيار اللغة
# ===========================================================================
@router.message(CommandStart())
async def cmd_start(
    message: Message,
    state: FSMContext,
    db: Database,
    settings: Any,
    lang: str,
    is_new: bool,
    bot_username: str | None,
) -> None:
    """
    نقطة الدخول: /start، /start CODE، /start ref_USER_ID.

    * بدون مُعامل且مستخدم جديد  -> شاشة اختيار اللغة.
    * بدون مُعامل ومستخدم قديم  -> القائمة الرئيسية.
    * مع مُعامل referral        -> تسجيل الإحالة ثم القائمة الرئيسية.
    * مع مُعامل رمز عمل         -> بطاقة العمل مباشرةً.
    """
    await state.clear()
    payload = extract_payload(message)
    user_id = message.from_user.id

    # --- إحالة صديق ---
    if payload.startswith("ref_"):
        raw = payload[4:].split("_")[0]
        try:
            referrer_id = int(raw)
        except (TypeError, ValueError):
            referrer_id = 0
        awarded = await db.set_referrer(
            user_id, referrer_id, settings.points_per_referral
        )
        if awarded:
            await message.answer(
                tr("welcome_ref_body", lang, points=settings.points_per_referral)
            )
        # الاشتراك الإجباري يُفحص قبل فتح القائمة الرئيسية
        if await enforce_subscription(
            bot=message.bot,
            db=db,
            settings=settings,
            user_id=user_id,
            lang=lang,
        ):
            await show_main_menu(bot=message.bot, chat_id=user_id, lang=lang)
        return

    # --- فتح التصريح عبر رابط الاختصار ---
    if payload.startswith("pass"):
        await grant_pass_from_link(message, db, settings, lang, state)
        return

    # --- رمز عمل: تسليم الملف الفعلي من قناة الأرشيف ---
    if payload:
        # الاشتراك الإجباري: لا يُسلَّم أي ملف قبل التحقق من الاشتراك
        if not await enforce_subscription(
            bot=message.bot,
            db=db,
            settings=settings,
            user_id=user_id,
            lang=lang,
        ):
            # تُحفظ النية حتى يُسلَّم الملف فور تأكيد الاشتراك
            await state.update_data(pending_movie_code=payload)
            await db.set_pending_movie_code(user_id, payload)
            return
        movie = await db.get_movie_by_code(payload)
        if movie is None:
            await message.answer(tr("error_not_found", lang))
            await show_main_menu(bot=message.bot, chat_id=user_id, lang=lang)
            return
        await db.register_view(user_id, movie["id"], None)
        await db.set_pending_movie_code(user_id, None)
        delivered = await deliver_movie_file(
            bot=message.bot,
            settings=settings,
            movie=movie,
            user_id=user_id,
            lang=lang,
            db=db,
        )
        if delivered is None:
            return
        if not delivered:
            # لا يوجد ملف جاهز: تُعرض بطاقة العمل مع صورة البوستر
            await render_movie(
                bot=message.bot,
                movie=movie,
                lang=lang,
                db=db,
                user_id=user_id,
            )
        elif is_new:
            await message.answer(
                tr("choose_language_title", "ar"),
                reply_markup=language_keyboard(),
            )
        return

    # --- أول دخول: اختيار اللغة ---
    if is_new:
        await message.answer(
            tr("choose_language_title", "ar"),
            reply_markup=language_keyboard(),
        )
        return

    # الاشتراك الإجباري: لا تُفتح القائمة قبل التحقق من الاشتراك
    if not await enforce_subscription(
        bot=message.bot,
        db=db,
        settings=settings,
        user_id=user_id,
        lang=lang,
    ):
        return

    await show_main_menu(bot=message.bot, chat_id=user_id, lang=lang)


@router.callback_query(F.data.startswith("lang:"))
async def cb_change_language(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    state: FSMContext,
) -> None:
    """حفظ اللغة المختارة ثم عرض القائمة الرئيسية."""
    code = (callback.data or "").split(":", 1)[-1]
    if code not in ("ar", "en"):
        await callback.answer()
        return

    await db.set_language(callback.from_user.id, code)
    await state.clear()
    await state.update_data(lang=code)

    # الاشتراك الإجباري قبل فتح القائمة الرئيسية
    if not await enforce_subscription(
        bot=callback.bot,
        db=db,
        settings=settings,
        user_id=callback.from_user.id,
        lang=code,
    ):
        try:
            await callback.message.edit_text(text=tr("lang_changed", code))
        except TelegramAPIError:
            pass
        await callback.answer(tr("subscribe_alert", code))
        return

    text = (
        f"{tr('choose_language_title', code)}\n\n"
        f"{tr('welcome_title', code, channel=channel_name(code))}\n\n"
        f"{tr('welcome_body', code, channel=channel_name(code))}"
    )
    try:
        await callback.message.edit_text(
            text=text,
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(code),
        )
    except TelegramAPIError:
        await callback.message.answer(
            text=text,
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(code),
        )
    await callback.answer(tr("lang_changed", code))


# ===========================================================================
# 2) القائمة الرئيسية
# ===========================================================================
async def take_pending_movie_code(
    callback: CallbackQuery,
    db: Database,
    state: FSMContext,
) -> str | None:
    """
    أخذ رمز العمل المعلَّق — من ذاكرة الحالة أو من قاعدة البيانات.

    يُمسح بعد أخذه حتى لا يُسلَّم الملف مرتين.
    """
    data = await state.get_data()
    code = data.get("pending_movie_code")
    if not code:
        code = await db.get_pending_movie_code(callback.from_user.id)
    if code:
        await state.update_data(pending_movie_code=None)
        await db.set_pending_movie_code(callback.from_user.id, None)
    return str(code) if code else None


@router.callback_query(F.data == "sub:check")
async def cb_check_subscription(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    التحقق الفعلي من اشتراك المستخدم (زر «تحققت من الاشتراك»).

    يُعاد الفحص من تيليجرام دون الاعتماد على الذاكرة المؤقتة، وعند النجاح
    يُسلَّم الملف المطلوب فوراً (إن وُجد) ثم تُفتح القائمة الرئيسية.
    """
    await callback.answer(tr("subscribe_checking", lang))

    ok, missing = await check_subscription(
        callback.bot, db, settings, callback.from_user.id, force=True
    )

    if ok:
        try:
            await callback.message.edit_text(
                text=tr("subscribe_success", lang),
                parse_mode="HTML",
            )
        except TelegramAPIError:
            await callback.message.answer(
                text=tr("subscribe_success", lang), parse_mode="HTML"
            )

        # الملف المطلوب (من رابط القناة أو زر «مشاهدة الآن») يُسلَّم الآن
        pending_code = await take_pending_movie_code(callback, db, state)
        if pending_code:
            movie = await db.get_movie_by_code(pending_code)
            if movie is not None:
                await db.register_view(callback.from_user.id, movie["id"], None)
                delivered = await deliver_movie_file(
                    bot=callback.bot,
                    settings=settings,
                    movie=movie,
                    user_id=callback.from_user.id,
                    lang=lang,
                    db=db,
                )
                if delivered is None:
                    return
                if delivered:
                    return
                await render_movie(
                    bot=callback.bot,
                    movie=movie,
                    lang=lang,
                    db=db,
                    user_id=callback.from_user.id,
                )
                return

        await show_main_menu(bot=callback.bot, chat_id=callback.from_user.id, lang=lang)
        return

    try:
        await callback.message.edit_text(
            text=tr("subscribe_failed", lang),
            parse_mode="HTML",
            reply_markup=subscribe_keyboard(lang, missing),
        )
    except TelegramAPIError:
        await callback.message.answer(
            text=tr("subscribe_failed", lang),
            parse_mode="HTML",
            reply_markup=subscribe_keyboard(lang, missing),
        )


@router.callback_query(F.data == "menu:home")
async def cb_home(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """العودة للقائمة الرئيسية — بعد التأكد من الاشتراك."""
    if not await enforce_subscription(
        bot=callback.bot,
        db=db,
        settings=settings,
        user_id=callback.from_user.id,
        lang=lang,
    ):
        await callback.answer(tr("subscribe_alert", lang))
        return
    await show_main_menu(bot=callback.bot, chat_id=callback.from_user.id, lang=lang)
    await callback.answer()


@router.callback_query(F.data == "menu:lang")
async def cb_language_menu(callback: CallbackQuery, db: Database, lang: str) -> None:
    try:
        await callback.message.edit_text(
            text=tr("choose_language_title", lang),
            reply_markup=language_inline_keyboard(),
        )
    except TelegramAPIError:
        pass
    await callback.answer()


@router.callback_query(F.data == "menu:help")
async def cb_help(callback: CallbackQuery, lang: str) -> None:
    await callback.message.answer(
        text=tr("help_body", lang),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
        disable_web_page_preview=True,
    )
    await callback.answer()


@router.callback_query(F.data == "menu:profile")
async def cb_profile(callback: CallbackQuery, db: Database, settings: Any, lang: str) -> None:
    user_id = callback.from_user.id
    record = await db.get_user(user_id) or {}
    watches = int(record.get("watch_count") or 0)
    points = await db.get_points(user_id)
    referrals = await db.count_referrals(user_id)
    pass_until = await db.get_watch_pass(user_id)
    vip_until = await db.get_vip_until(user_id)

    pass_status = (
        tr("pass_status_active", lang, date=pass_until.strftime("%Y-%m-%d %H:%M"))
        if pass_until
        else tr("pass_status_none", lang)
    )
    vip_status = (
        tr("vip_status_active", lang, date=vip_until.strftime("%Y-%m-%d %H:%M"))
        if vip_until
        else tr("vip_status_none", lang)
    )
    language_name = "العربية" if (record.get("language") or "ar") == "ar" else "English"

    text = tr(
        "profile_body",
        lang,
        channel=channel_name(lang),
        user_id=user_id,
        language=language_name,
        points=points,
        watches=watches,
        rank=rank_name(watches, lang),
        referrals=referrals,
        pass_status=pass_status,
        vip_status=vip_status,
    )
    await callback.message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
    )
    await callback.answer()


@router.callback_query(F.data == "menu:share")
async def cb_share(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    bot_username: str | None,
) -> None:
    """مشاركة رابط الإحالة الخاص بالمستخدم لكسب النقاط."""
    user_id = callback.from_user.id
    username = bot_username or "CinemaOne1_Bot"
    link = f"https://t.me/{username.lstrip('@')}?start=ref_{user_id}"
    await callback.message.answer(
        text=tr("share_body", lang, points=settings.points_per_referral, link=link),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
    )
    await callback.answer()


@router.callback_query(F.data == "menu:random")
async def cb_random(callback: CallbackQuery, db: Database, lang: str) -> None:
    """اقتراح عشوائي: «ماذا أشاهد اليوم؟»."""
    movie = await db.random_movie()
    if movie is None:
        await callback.message.answer(tr("no_movies_in_catalog", lang))
        await callback.answer()
        return

    await db.register_view(callback.from_user.id, movie["id"], None)
    title = movie.get("title_ar") or movie.get("title_en")
    year = movie.get("year") or "—"
    rating = movie.get("rating") or 0
    overview = movie.get("overview") or tr("movie_no_overview", lang)
    text = (
        f"{tr('random_title', lang)}\n\n"
        f"{tr('random_body', lang, title=title, year=year, rating=rating, overview=overview)}"
    )
    keyboard = build_keyboard(
        [
            [
                styled_button(
                    tr("btn_play", lang),
                    callback_data=f"mv:{movie['id']}",
                    style="primary",
                )
            ],
            [styled_button(tr("btn_home", lang), callback_data="menu:home")],
        ]
    )
    poster = poster_thumb(movie)
    if poster:
        try:
            await callback.message.answer_photo(
                photo=poster,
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
        disable_web_page_preview=True,
    )
    await callback.answer()


@router.callback_query(F.data == "menu:continue")
async def cb_continue(callback: CallbackQuery, db: Database, lang: str) -> None:
    """متابعة آخر حلقة شاهدها المستخدم."""
    last = await db.get_last_watched(callback.from_user.id)
    if not last or not last.get("last_movie_id"):
        await callback.message.answer(
            tr("continue_none", lang),
            reply_markup=home_only_keyboard(lang),
        )
        await callback.answer()
        return

    movie = await db.get_movie(last["last_movie_id"])
    if movie is None:
        await callback.message.answer(
            tr("continue_none", lang),
            reply_markup=home_only_keyboard(lang),
        )
        await callback.answer()
        return

    episode_id = last.get("last_episode_id")
    episode_number = last.get("episode") or 1
    season = last.get("season") or 1

    keyboard = build_keyboard(
        [
            [
                styled_button(
                    f"▶️ {tr('season_title', lang, season=season)} · "
                    f"{tr('episode_button', lang, episode=episode_number)}",
                    callback_data=f"mv:{movie['id']}:ep:{episode_id}",
                    style="success",
                )
            ],
            [
                styled_button(
                    tr("btn_home", lang),
                    callback_data="menu:home",
                )
            ],
        ]
    )
    text = tr(
        "continue_body",
        lang,
        title=movie.get("title_ar") or movie.get("title_en"),
        episode=f"{season}.{episode_number}",
    )
    await callback.message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    await callback.answer()


@router.callback_query(F.data == "menu:catalog")
async def cb_catalog(callback: CallbackQuery, db: Database, lang: str) -> None:
    """تصفح الأعمال المنشورة."""
    movies = await db.list_movies(limit=CATALOG_PAGE_SIZE, offset=0)
    if not movies:
        await callback.message.answer(
            tr("no_movies_in_catalog", lang),
            reply_markup=home_only_keyboard(lang),
        )
        await callback.answer()
        return

    total = await db.count_movies(published_only=True)
    total_pages = max(1, (total + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)

    await callback.message.answer(
        text=tr("catalog_header", lang, count=total),
        parse_mode="HTML",
        reply_markup=catalog_keyboard(movies, 0, total_pages, lang),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cat:"))
async def cb_catalog_page(callback: CallbackQuery, db: Database, lang: str) -> None:
    """التنقل بين صفحات التصفح."""
    page = int((callback.data or "cat:0").split(":")[-1])
    total = await db.count_movies(published_only=True)
    total_pages = max(1, (total + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))

    movies = await db.list_movies(
        limit=CATALOG_PAGE_SIZE, offset=page * CATALOG_PAGE_SIZE
    )
    await callback.message.edit_reply_markup(
        reply_markup=catalog_keyboard(movies, page, total_pages, lang)
    )
    await callback.answer()


@router.callback_query(F.data == "menu:list")
async def cb_watchlist(callback: CallbackQuery, db: Database, lang: str) -> None:
    """عرض قائمة المستخدم."""
    movies = await db.get_watchlist(callback.from_user.id)
    if not movies:
        await callback.message.answer(
            tr("list_empty", lang),
            reply_markup=home_only_keyboard(lang),
        )
        await callback.answer()
        return

    await callback.message.answer(
        text=tr("list_header", lang, count=len(movies)),
        parse_mode="HTML",
        reply_markup=watchlist_keyboard(movies, lang),
    )
    await callback.answer()


# ===========================================================================
# 3) بطاقة العمل
# ===========================================================================
@router.callback_query(F.data.regexp(r"^mv:\d+$"))
async def cb_movie_root(callback: CallbackQuery, db: Database, lang: str) -> None:
    """فتح بطاقة العمل."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await db.register_view(callback.from_user.id, movie_id, None)
    await render_movie(
        bot=callback.bot,
        movie=movie,
        lang=lang,
        db=db,
        user_id=callback.from_user.id,
        target=callback.message,
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^mv:\d+:seasons$"))
async def cb_movie_seasons(callback: CallbackQuery, db: Database, lang: str) -> None:
    """عرض قائمة المواسم."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
    except (IndexError, ValueError):
        await callback.answer()
        return

    seasons = await db.get_seasons(movie_id)
    if not seasons:
        await callback.answer(tr("no_episodes_yet", lang))
        return

    await callback.message.edit_reply_markup(
        reply_markup=seasons_keyboard(movie_id, seasons, lang)
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^mv:\d+:season:\d+$"))
async def cb_movie_season(callback: CallbackQuery, db: Database, lang: str) -> None:
    """عرض حلقات موسم معيّن."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
        season = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer()
        return

    episodes = await db.get_episodes(movie_id)
    filtered = [ep for ep in episodes if int(ep.get("season") or 1) == season]
    if not filtered:
        await callback.answer(tr("no_episodes_yet", lang))
        return

    await callback.message.edit_reply_markup(
        reply_markup=episodes_keyboard(movie_id, season, filtered, lang)
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^mv:\d+:episodes$"))
async def cb_movie_episodes(callback: CallbackQuery, db: Database, lang: str) -> None:
    """عرض كل الحلقات (أو الموسم الأول إن كان متاحاً)."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
    except (IndexError, ValueError):
        await callback.answer()
        return

    episodes = await db.get_episodes(movie_id)
    if not episodes:
        await callback.answer(tr("no_episodes_yet", lang))
        return

    seasons = sorted({int(ep.get("season") or 1) for ep in episodes})
    season = seasons[0]
    filtered = [ep for ep in episodes if int(ep.get("season") or 1) == season]

    await callback.message.edit_reply_markup(
        reply_markup=episodes_keyboard(movie_id, season, filtered, lang)
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^mv:\d+:play$"))
async def cb_play_movie(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    تشغيل الفيلم مباشرةً من بطاقة العمل داخل البوت.

    يُسلَّم الملف الفعلي من قناة الأرشيف فور التحقق من الاشتراك
    الإجباري — دون فتح قائمة حلقات.
    """
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    user_id = callback.from_user.id

    # الاشتراك الإجباري: لا يُسلَّم أي ملف قبل أن يؤكد تيليجرام الاشتراك
    if not await enforce_subscription(
        bot=callback.bot,
        db=db,
        settings=settings,
        user_id=user_id,
        lang=lang,
    ):
        # تُحفظ النية حتى يُسلَّم الملف فور تأكيد الاشتراك
        code = movie.get("code")
        await state.update_data(pending_movie_code=code)
        await db.set_pending_movie_code(user_id, code)
        await callback.answer(tr("subscribe_alert", lang), show_alert=True)
        return

    episodes = await db.get_episodes(movie_id)
    episode = pick_best_episode(episodes)
    if episode is None:
        await callback.answer(tr("movie_no_file", lang), show_alert=True)
        return

    if await needs_watch_pass(db, settings, user_id):
        await show_pass_gate(
            bot=callback.bot,
            callback=callback,
            db=db,
            settings=settings,
            lang=lang,
            movie_id=movie_id,
            episode_id=int(episode["id"]),
            state=state,
        )
        return

    await callback.answer(tr("sending_file", lang))

    delivered = await deliver_episode(
        bot=callback.bot,
        settings=settings,
        episode=episode,
        user_id=user_id,
        lang=lang,
        caption=build_file_caption(movie, episode, lang),
        db=db,
    )
    if delivered is None:
        # تم الحجب بسبب عدم الاشتراك — أُرسلت رسالة الطلب مسبقاً
        return
    if not delivered:
        await callback.message.answer(
            tr("send_failed", lang),
            reply_markup=home_only_keyboard(lang),
        )
        return

    await db.register_view(user_id, movie_id, int(episode["id"]))
    await db.increment_watch_count(user_id)
    await db.set_last_watched(user_id, movie_id, int(episode["id"]))


@router.callback_query(F.data.regexp(r"^mv:\d+:ep:\d+$"))
async def cb_play_episode(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    تشغيل حلقة.

    تُفحص بوابة التصريح أولاً؛ وإن كانت مغلقة تُعرض خيارات الحصول عليها.
    """
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
        episode_id = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer()
        return

    episode = await db.get_episode(episode_id)
    if episode is None:
        await callback.answer(tr("episode_unavailable", lang))
        return

    user_id = callback.from_user.id

    if await needs_watch_pass(db, settings, user_id):
        await show_pass_gate(
            bot=callback.bot,
            callback=callback,
            db=db,
            settings=settings,
            lang=lang,
            movie_id=movie_id,
            episode_id=episode_id,
            state=state,
        )
        return

    await send_episode_file(
        callback=callback,
        db=db,
        settings=settings,
        lang=lang,
        movie_id=movie_id,
        episode=episode,
    )


@router.callback_query(F.data.regexp(r"^mv:\d+:q:\d+:\d+$"))
async def cb_play_quality(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """تشغيل حلقة بجودة محدّدة من قائمة الجودات."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
        episode_id = int(parts[3])
        index = int(parts[4])
    except (IndexError, ValueError):
        await callback.answer()
        return

    episode = await db.get_episode(episode_id)
    if episode is None:
        await callback.answer(tr("episode_unavailable", lang))
        return

    variants = await db.get_episode_variants(
        movie_id, int(episode.get("season") or 1), int(episode.get("episode") or 0)
    )
    if index < 0 or index >= len(variants):
        await callback.answer(tr("episode_unavailable", lang))
        return

    chosen = variants[index]
    user_id = callback.from_user.id

    if await needs_watch_pass(db, settings, user_id):
        await show_pass_gate(
            bot=callback.bot,
            callback=callback,
            db=db,
            settings=settings,
            lang=lang,
            movie_id=movie_id,
            episode_id=int(chosen["id"]),
            state=state,
        )
        return

    await send_episode_file(
        callback=callback,
        db=db,
        settings=settings,
        lang=lang,
        movie_id=movie_id,
        episode=chosen,
    )


async def send_episode_file(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    movie_id: int,
    episode: dict[str, Any],
) -> None:
    """إرسال ملف الحلقة مع تسجيل المشاهدة وتحديث «آخر حلقة»."""
    user_id = callback.from_user.id
    movie = await db.get_movie(movie_id)

    # تعليق موحّد: الأفلام بلا ذكر للمواسم/الحلقات
    caption = build_file_caption(movie or {}, episode, lang)

    await callback.answer(tr("sending_file", lang))

    delivered = await deliver_episode(
        bot=callback.bot,
        settings=settings,
        episode=episode,
        user_id=user_id,
        lang=lang,
        caption=caption,
        db=db,
    )
    if delivered is None:
        # تم الحجب بسبب عدم الاشتراك — أُرسلت رسالة الطلب مسبقاً
        return
    if not delivered:
        await callback.message.answer(
            tr("send_failed", lang),
            reply_markup=home_only_keyboard(lang),
        )
        return

    await db.register_view(user_id, movie_id, int(episode["id"]))
    await db.increment_watch_count(user_id)
    await db.set_last_watched(user_id, movie_id, int(episode["id"]))


# ===========================================================================
# 4) التقييم والقائمة والبلاغ
# ===========================================================================
@router.callback_query(F.data.regexp(r"^mv:\d+:rate$"))
async def cb_rate_prompt(callback: CallbackQuery, db: Database, lang: str) -> None:
    """عرض أزرار التقييم."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
    except (IndexError, ValueError):
        await callback.answer()
        return

    await callback.message.edit_reply_markup(reply_markup=rating_keyboard(movie_id, lang))
    await callback.answer()


@router.callback_query(F.data.startswith("rate:"))
async def cb_rate(callback: CallbackQuery, db: Database, lang: str) -> None:
    """تسجيل تقييم المستخدم."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
        symbol = parts[2]
    except (IndexError, ValueError):
        await callback.answer()
        return

    emoji = RATE_EMOJI.get(symbol)
    if emoji is None:
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    is_new = await db.set_rating(callback.from_user.id, movie_id, emoji)
    key = "rate_thanks" if is_new else "rate_changed"
    await callback.answer(tr(key, lang, emoji=emoji), show_alert=False)

    try:
        await callback.message.answer(
            text=tr(RATE_LABEL_KEY[symbol], lang),
            parse_mode="HTML",
            reply_markup=home_only_keyboard(lang),
        )
    except TelegramAPIError:
        pass


@router.callback_query(F.data.startswith("lst:"))
async def cb_watchlist_toggle(callback: CallbackQuery, db: Database, lang: str) -> None:
    """إضافة العمل إلى القائمة أو إزالته منها."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    added = await db.toggle_watchlist(callback.from_user.id, movie_id)
    title = movie.get("title_ar") or movie.get("title_en") or ""
    key = "list_added" if added else "list_removed"
    await callback.answer(tr(key, lang, title=title), show_alert=False)

    # تحديث زر القائمة في الرسالة الحالية
    try:
        await render_movie(
            bot=callback.bot,
            movie=movie,
            lang=lang,
            db=db,
            user_id=callback.from_user.id,
            target=callback.message,
        )
    except TelegramAPIError:
        pass


@router.callback_query(F.data.startswith("rep:"))
async def cb_report_prompt(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء بلاغ عطل: يطلب من المستخدم وصف المشكلة."""
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
    except (IndexError, ValueError):
        await callback.answer()
        return

    if not settings.allow_reports:
        await callback.answer(tr("error_generic", lang))
        return

    await state.set_state(UserFlow.waiting_report)
    await state.update_data(report_movie_id=movie_id)
    await callback.message.answer(
        text=tr("report_prompt", lang),
        reply_markup=build_keyboard([[styled_button(tr("btn_cancel", lang), callback_data="menu:home")]]),
    )
    await callback.answer()


@router.message(UserFlow.waiting_report)
async def on_report_text(
    message: Message,
    state: FSMContext,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """استقبال وصف العطل وإرسال البلاغ إلى الأدمن فوراً."""
    text = (message.text or "").strip()
    if not text:
        return

    data = await state.get_data()
    movie_id = data.get("report_movie_id")
    movie = await db.get_movie(movie_id) if movie_id else None

    await db.add_report(
        user_id=message.from_user.id,
        text=text,
        movie_id=movie_id,
        episode_id=data.get("report_episode_id"),
    )

    await notify_admin(
        bot=message.bot,
        settings=settings,
        text=tr(
            "report_admin_alert",
            lang,
            user=message.from_user.full_name,
            user_id=message.from_user.id,
            title=(movie or {}).get("title_ar") or "—",
            episode=data.get("report_episode_id") or "—",
            text=text,
        ),
    )

    await state.clear()
    await message.answer(tr("report_sent", lang))
    await show_main_menu(bot=message.bot, chat_id=message.from_user.id, lang=lang)


# ===========================================================================
# 5) الطلبات والمساعد الذكي والبحث
# ===========================================================================
@router.callback_query(F.data == "menu:request")
async def cb_request_prompt(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء إرسال طلب عمل إلى الإدارة."""
    await state.set_state(UserFlow.waiting_request)
    await callback.message.answer(
        text=tr("request_prompt", lang),
        reply_markup=build_keyboard([[styled_button(tr("btn_cancel", lang), callback_data="menu:home")]]),
    )
    await callback.answer()


@router.message(UserFlow.waiting_request)
async def on_request_text(
    message: Message,
    state: FSMContext,
    db: Database,
    settings: Any,
    lang: str,
    ai: Any,
) -> None:
    """تحويل الطلب إلى صيغة منظّمة (بالمساعد الذكي) وإرساله إلى الأدمن."""
    text = (message.text or "").strip()
    if not text:
        return

    analysis = {"title": text, "category": "عام"}
    if getattr(ai, "is_available", False):
        try:
            analysis = await ai.classify_request(text)
        except Exception as exc:  # pragma: no cover - شبكة خارجية
            logger.warning("فشل تحليل الطلب: %s", exc)

    await db.add_request(
        user_id=message.from_user.id,
        text=analysis.get("title") or text,
        category=analysis.get("category") or "عام",
    )

    await notify_admin(
        bot=message.bot,
        settings=settings,
        text=tr(
            "request_admin_alert",
            lang,
            user=message.from_user.full_name,
            user_id=message.from_user.id,
            text=analysis.get("title") or text,
            category=analysis.get("category") or "عام",
        ),
    )

    await state.clear()
    await message.answer(tr("request_sent", lang))
    await show_main_menu(bot=message.bot, chat_id=message.from_user.id, lang=lang)


@router.callback_query(F.data == "menu:ask_ai")
async def cb_ai_prompt(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء محادثة مع المساعد الذكي."""
    if not getattr(settings.ai_enabled, True):
        await callback.answer()
        return
    await state.set_state(UserFlow.waiting_ai)
    await callback.message.answer(
        text=tr("ai_prompt", lang),
        reply_markup=build_keyboard([[styled_button(tr("btn_cancel", lang), callback_data="menu:home")]]),
    )
    await callback.answer()


@router.message(UserFlow.waiting_ai)
async def on_ai_question(
    message: Message,
    state: FSMContext,
    db: Database,
    settings: Any,
    lang: str,
    ai: Any,
) -> None:
    """تمرير سؤال المتابع إلى Gemini ثم عرض الإجابة."""
    question = (message.text or "").strip()
    if not question:
        return

    if not getattr(ai, "is_available", False):
        await state.clear()
        await message.answer(tr("ai_unavailable", lang))
        return

    await message.answer(tr("ai_thinking", lang))

    context = settings.channel_rules or ""
    try:
        answer = await ai.ask(question, language=lang, context=context)
    except Exception as exc:  # pragma: no cover - شبكة خارجية
        logger.warning("فشل استدعاء المساعد الذكي: %s", exc)
        answer = None

    await state.clear()
    if not answer:
        await message.answer(tr("ai_unavailable", lang))
        return

    await message.answer(
        text=tr("ai_answer", lang, answer=clean_ai_text(answer)),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
        disable_web_page_preview=True,
    )


@router.callback_query(F.data == "menu:search")
async def cb_search_prompt(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
    bot_username: str | None,
) -> None:
    """بدء البحث في قاعدة بيانات الأعمال المنشورة."""
    await state.set_state(UserFlow.waiting_search)
    hint = (
        f"{tr('inline_choose', lang)}\n"
        f"@{bot_username or 'CinemaOne1_Bot'}"
    )
    await callback.message.answer(
        text=hint,
        reply_markup=build_keyboard([[styled_button(tr("btn_cancel", lang), callback_data="menu:home")]]),
    )
    await callback.answer()


@router.message(UserFlow.waiting_search)
async def on_search_text(
    message: Message,
    state: FSMContext,
    db: Database,
    lang: str,
) -> None:
    """تنفيذ البحث وعرض النتائج."""
    query = (message.text or "").strip()
    if not query:
        return

    results = await db.search_movies(query, limit=10)
    await state.clear()

    if not results:
        await message.answer(
            tr("inline_no_results", lang),
            reply_markup=home_only_keyboard(lang),
        )
        return

    buttons = [
        styled_button(
            f"🎬 {movie.get('title_ar') or movie.get('title_en')} "
            f"({movie.get('year') or '—'})",
            callback_data=f"mv:{movie['id']}",
            style="primary",
        )
        for movie in results
    ]
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    rows.append([styled_button(tr("btn_home", lang), callback_data="menu:home")])
    await message.answer(
        text=tr("search_results_header", lang, count=len(results)),
        parse_mode="HTML",
        reply_markup=build_keyboard(rows),
    )


# ===========================================================================
# 6) نظام التصاريح والنقاط
# ===========================================================================
async def grant_pass_from_link(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    منح تصريح المشاهدة عند عودة المستخدم من رابط الاختصار.

    المسار: المستخدم يفتح رابط الاختصار -> يعيد التوجيه إلى
    https://t.me/<bot>?start=pass -> يُمنح التصريح لمدة 24 ساعة.
    """
    user_id = message.from_user.id
    await db.set_link_used(user_id)
    until = await db.set_watch_pass(user_id, settings.watch_pass_hours)

    await message.answer(
        text=tr("pass_granted", lang, hours=settings.watch_pass_hours),
        parse_mode="HTML",
    )

    data = await state.get_data()
    movie_id = data.get("pending_movie_id")
    episode_id = data.get("pending_episode_id")
    if movie_id and episode_id:
        episode = await db.get_episode(int(episode_id))
        movie = await db.get_movie(int(movie_id))
        if episode and movie:
            delivered = await deliver_episode(
                bot=message.bot,
                settings=settings,
                episode=episode,
                user_id=user_id,
                lang=lang,
                caption=(
                    f"🎬 <b>{movie.get('title_ar') or movie.get('title_en')}</b>\n"
                    f"🎥 {episode.get('quality') or '720p'}"
                ),
                db=db,
            )
            if delivered is None:
                return
            await db.register_view(user_id, int(movie_id), int(episode_id))
            await db.increment_watch_count(user_id)
            await db.set_last_watched(user_id, int(movie_id), int(episode_id))

    await show_main_menu(bot=message.bot, chat_id=user_id, lang=lang)


@router.callback_query(F.data == "pass:link")
async def cb_pass_link(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    bot_username: str | None,
) -> None:
    """
    عرض رابط الاختصار الذي يمنح المستخدم تصريح مشاهدة.
    """
    username = bot_username or "CinemaOne1_Bot"
    target = f"https://t.me/{username.lstrip('@')}?start=pass"
    link = build_short_link(settings.shortener_base_url, target)

    if not link:
        await callback.answer(tr("link_missing", lang), show_alert=True)
        return

    keyboard = build_keyboard(
        [
            [
                styled_button(
                    tr("pass_option_link", lang),
                    url=link,
                    style="success",
                )
            ],
            [
                styled_button(
                    tr("btn_continue_watch", lang),
                    callback_data="pass:verify",
                    style="primary",
                )
            ],
            [styled_button(tr("btn_cancel", lang), callback_data="menu:home")],
        ]
    )

    text = (
        f"{tr('pass_title', lang)}\n\n"
        f"{tr('pass_body', lang, hours=settings.watch_pass_hours, points=settings.points_to_unlock)}\n\n"
        f"🔗 <code>{link}</code>"
    )
    try:
        await callback.message.edit_text(
            text=text,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
    except TelegramAPIError:
        await callback.message.answer(
            text=text,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
    await callback.answer()


@router.callback_query(F.data == "pass:verify")
async def cb_pass_verify(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    التحقق من فتح المستخدم للرابط.

    يعتمد على سجل link_used_at الذي يُضبط عند عودة المستخدم من
    إعادة توجيه رابط الاختصار.
    """
    user_id = callback.from_user.id
    used_at = await db.get_link_used(user_id)

    if used_at is None:
        await callback.answer(tr("link_missing", lang), show_alert=True)
        return

    elapsed = (datetime_now() - used_at).total_seconds()
    if elapsed > 3600:
        await callback.answer(tr("link_missing", lang), show_alert=True)
        return

    await db.set_watch_pass(user_id, settings.watch_pass_hours)
    await callback.answer(tr("pass_granted", lang, hours=settings.watch_pass_hours), show_alert=True)

    data = await state.get_data()
    movie_id = data.get("pending_movie_id")
    episode_id = data.get("pending_episode_id")

    try:
        await callback.message.edit_text(
            text=tr("pass_granted", lang, hours=settings.watch_pass_hours),
            parse_mode="HTML",
            reply_markup=home_only_keyboard(lang),
        )
    except TelegramAPIError:
        pass

    if movie_id and episode_id:
        episode = await db.get_episode(int(episode_id))
        movie = await db.get_movie(int(movie_id))
        if episode and movie:
            delivered = await deliver_episode(
                bot=callback.bot,
                settings=settings,
                episode=episode,
                user_id=user_id,
                lang=lang,
                caption=(
                    f"🎬 <b>{movie.get('title_ar') or movie.get('title_en')}</b>\n"
                    f"🎥 {episode.get('quality') or '720p'}"
                ),
                db=db,
            )
            if delivered is None:
                return
            await db.register_view(user_id, int(movie_id), int(episode_id))
            await db.increment_watch_count(user_id)
            await db.set_last_watched(user_id, int(movie_id), int(episode_id))


@router.callback_query(F.data == "pass:points")
async def cb_pass_points(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """استبدال نقاط المستخدم بتصريح مشاهدة."""
    user_id = callback.from_user.id
    needed = int(settings.points_to_unlock)
    balance = await db.get_points(user_id)

    if balance < needed:
        await callback.answer(
            tr("not_enough_points", lang, balance=balance, needed=needed),
            show_alert=True,
        )
        return

    if not await db.spend_points(user_id, needed):
        await callback.answer(
            tr("not_enough_points", lang, balance=balance, needed=needed),
            show_alert=True,
        )
        return

    await db.set_watch_pass(user_id, settings.watch_pass_hours)
    await callback.answer(tr("pass_granted", lang, hours=settings.watch_pass_hours), show_alert=True)

    data = await state.get_data()
    movie_id = data.get("pending_movie_id")
    episode_id = data.get("pending_episode_id")

    try:
        await callback.message.edit_text(
            text=tr("pass_granted", lang, hours=settings.watch_pass_hours),
            parse_mode="HTML",
            reply_markup=home_only_keyboard(lang),
        )
    except TelegramAPIError:
        pass

    if movie_id and episode_id:
        episode = await db.get_episode(int(episode_id))
        movie = await db.get_movie(int(movie_id))
        if episode and movie:
            delivered = await deliver_episode(
                bot=callback.bot,
                settings=settings,
                episode=episode,
                user_id=user_id,
                lang=lang,
                caption=(
                    f"🎬 <b>{movie.get('title_ar') or movie.get('title_en')}</b>\n"
                    f"🎥 {episode.get('quality') or '720p'}"
                ),
                db=db,
            )
            if delivered is None:
                return
            await db.register_view(user_id, int(movie_id), int(episode_id))
            await db.increment_watch_count(user_id)
            await db.set_last_watched(user_id, int(movie_id), int(episode_id))


# ===========================================================================
# 7) البحث الفوري (Inline Mode)
# ===========================================================================
@router.inline_query()
async def inline_search(
    query: InlineQuery,
    db: Database,
    lang: str,
) -> None:
    """
    البحث الفوري: اكتب @اسم_البوت ثم اسم العمل.

    تُبنى النتائج من قاعدة البيانات المحلية (الأعمال المنشورة فقط).
    """
    text = (query.query or "").strip()
    results = await db.search_movies(text, limit=10) if text else []

    articles: list[InlineQueryResultArticle] = []
    for movie in results:
        title = movie.get("title_ar") or movie.get("title_en") or "—"
        year = movie.get("year") or "—"
        kind = tr(
            "inline_result_series" if movie.get("media_type") == "tv" else "inline_result_movie",
            lang,
        )
        genres = "، ".join(movie.get("genres") or [])
        description = f"{kind} · {year} · ⭐ {movie.get('rating') or 0}/10"
        if genres:
            description += f" · {genres}"

        body = (
            f"🎬 <b>{title}</b> ({year})\n"
            f"⭐ {movie.get('rating') or 0}/10\n"
            f"{movie.get('overview') or tr('movie_no_overview', lang)}"
        )
        articles.append(
            InlineQueryResultArticle(
                id=str(movie["id"]),
                title=f"{title} ({year})",
                description=description[:100],
                thumb_url=poster_thumb(movie),
                input_message_content=InputTextMessageContent(
                    message_text=body,
                    parse_mode="HTML",
                ),
            )
        )

    if not articles:
        articles.append(
            InlineQueryResultArticle(
                id="empty",
                title=tr("inline_no_results", lang),
                description=tr("inline_choose", lang),
                input_message_content=InputTextMessageContent(
                    message_text=tr("inline_no_results", lang),
                ),
            )
        )

    await query.answer(articles, cache_time=10, is_personal=True)


# ===========================================================================
# 8) أوامر مساعدة إضافية
# ===========================================================================
@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    """إظهار معرّف المستخدم."""
    await message.answer(f"🆔 <code>{message.from_user.id}</code>", parse_mode="HTML")


@router.message(Command("help"))
async def cmd_help(message: Message, lang: str) -> None:
    """عرض دليل الاستخدام."""
    await message.answer(
        text=tr("help_body", lang),
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(lang),
        disable_web_page_preview=True,
    )


@router.message(Command("profile"))
async def cmd_profile(message: Message, db: Database, settings: Any, lang: str) -> None:
    """عرض بطاقة الحساب (نفس زر حسابي)."""
    record = await db.get_user(message.from_user.id) or {}
    watches = int(record.get("watch_count") or 0)
    points = await db.get_points(message.from_user.id)
    referrals = await db.count_referrals(message.from_user.id)
    pass_until = await db.get_watch_pass(message.from_user.id)
    vip_until = await db.get_vip_until(message.from_user.id)

    text = tr(
        "profile_body",
        lang,
        channel=channel_name(lang),
        user_id=message.from_user.id,
        language="العربية" if (record.get("language") or "ar") == "ar" else "English",
        points=points,
        watches=watches,
        rank=rank_name(watches, lang),
        referrals=referrals,
        pass_status=(
            tr("pass_status_active", lang, date=pass_until.strftime("%Y-%m-%d %H:%M"))
            if pass_until
            else tr("pass_status_none", lang)
        ),
        vip_status=(
            tr("vip_status_active", lang, date=vip_until.strftime("%Y-%m-%d %H:%M"))
            if vip_until
            else tr("vip_status_none", lang)
        ),
    )
    await message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
    )


@router.message(Command("ask"))
async def cmd_ask(
    message: Message,
    state: FSMContext,
    db: Database,
    settings: Any,
    lang: str,
    ai: Any,
) -> None:
    """/ask <سؤال> — طرح سؤال مباشر على المساعد الذكي."""
    question = extract_payload(message)
    if not question:
        await message.answer(tr("ai_prompt", lang))
        await state.set_state(UserFlow.waiting_ai)
        return

    if not getattr(ai, "is_available", False):
        await message.answer(tr("ai_unavailable", lang))
        return

    await message.answer(tr("ai_thinking", lang))
    answer = await ai.ask(question, language=lang, context=settings.channel_rules or "")
    if not answer:
        await message.answer(tr("ai_unavailable", lang))
        return
    await message.answer(
        text=tr("ai_answer", lang, answer=clean_ai_text(answer)),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
        disable_web_page_preview=True,
    )


# ===========================================================================
# المحادثة الحرّة مع المساعد الذكي (أي رسالة نصية في الخاص)
# ===========================================================================
chat_router = Router(name="ai_chat")


@chat_router.message(F.text, F.chat.type == "private", StateFilter(None))
async def on_free_chat(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    ai: Any,
) -> None:
    """
    ردّ ودود على أي رسالة نصية يرسلها المتابع في الخاص.

    يمرّر الرسالة إلى المساعد الذكي (OpenRouter) مع سياق أرشيف القناة،
    فيقترح الأعمال المناسبة ويبحث ضمن الأعمال المنشورة فعلياً.

    قواعد важة:
        * يُدرج هذا الراوتر **بعد** راوتر الأدمن، فلا يبتلع أوامر الإدارة.
        * يُشترط عدم وجود حالة نشطة (StateFilter(None)) حتى لا يعترض على
          تدفّقات الإدخال (استقبال الحلقات، البحث، الطلب، المحادثة).
        * الأوامر (النص الذي يبدأ بـ /) تُتجاهل هنا فهي تُعالج في
          الراوترات الأخرى.
    """
    question = (message.text or "").strip()
    if not question or question.startswith("/"):
        return

    if not getattr(ai, "is_available", False):
        await message.answer(tr("ai_unavailable", lang))
        return

    try:
        await message.bot.send_chat_action("typing")
    except Exception:  # pragma: no cover - غير حرج
        pass

    # سياق أرشيف القناة: الأعمال المنشورة فعلياً (ليبحث المساعد فيها)
    context = ""
    try:
        movies = await db.list_movies(limit=150, published_only=True)
        context = ai.build_catalog_context(movies)
    except Exception as exc:  # pragma: no cover - قاعدة البيانات
        logger.warning("تعذّر بناء سياق أرشيف القناة للمساعد: %s", exc)

    rules = settings.channel_rules or ""
    if rules:
        context = f"{context}\n\n{rules}".strip()

    try:
        answer = await ai.ask(question, language=lang, context=context)
    except Exception as exc:  # pragma: no cover - شبكة خارجية
        logger.warning("فشل استدعاء المساعد الذكي: %s", exc)
        answer = None

    if not answer:
        await message.answer(tr("ai_unavailable", lang))
        return

    await message.answer(
        text=tr("ai_answer_short", lang, answer=clean_ai_text(answer)),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
        disable_web_page_preview=True,
    )


def datetime_now():
    """وقت UTC الحالي (مغلَّف لتيسير الاختبار)."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
