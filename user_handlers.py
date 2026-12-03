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

from aiogram import BaseFilter, F, Router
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
    LabeledPrice,
    Message,
    PreCheckoutQuery,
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
    ai_suggestions_keyboard,
    main_menu_keyboard,
    main_menu_reply_keyboard,
    movie_keyboard,
    pass_keyboard,
    admin_payments_keyboard,
    profile_keyboard,
    premium_exhausted_keyboard,
    premium_methods_keyboard,
    premium_plans_keyboard,
    qualities_keyboard,
    rating_keyboard,
    seasons_keyboard,
    styled_button,
    watchlist_keyboard,
)
from locales import (
    channel_name,
    clean_ai_text,
    rank_name,
    rank_next_threshold,
    reply_action,
    tr,
)
from ai_assistant import match_catalog_titles
import premium
from services import (
    build_file_caption,
    build_movie_caption,
    build_short_link,
    deliver_episode,
    deliver_movie_file,
    format_number,
    notify_admin,
    pick_best_episode,
    primary_title,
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
    waiting_payment_proof = State()  # انتظار صورة إثبات الدفع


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
    keyboard = main_menu_reply_keyboard(lang)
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


async def evaluate_content_access(
    db: Database,
    settings: Any,
    user_id: int,
) -> dict[str, Any]:
    """
    تقييم صلاحية المستخدم للوصول إلى المحتوى.

    يعتمد على وحدة premium التي تجمع:
        * عضوية VIP — تسري على البوتات الثلاثة معاً (جدول users).
        * تصريح المشاهدة الممنوح باستبدال النقاط.
        * المشاهدات المجانية اليومية — موحّدة عبر قاعدة البيانات المشتركة.
        * رابط الاختصار المربح.

    تُعيد قاموساً فيه:
        level      : direct | quota | exhausted
        needs_link : هل يجب المرور برابط الاختصار؟
        consume    : هل تُحتسب مشاهدة مجانية عند التسليم؟
    """
    return await premium.evaluate_access(db, settings, user_id)


async def show_quota_exhausted(
    bot: Any,
    chat_id: int,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """
    عرض خيارات ما بعد نفاد المشاهدات اليومية.

    ثلاثة مخارج: شراء VIP، أو استبدال النقاط، أو دعوة الأصدقاء.
    """
    quota = await premium.get_quota(db, settings, chat_id)
    hours = int(quota.get("window_hours") or 24)
    text = (
        f"{tr('premium_exhausted_title', lang)}\n\n"
        f"{tr('premium_exhausted_body', lang)}\n\n"
        f"{tr('premium_exhausted_renew', lang, hours=hours)}"
    )
    await bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        reply_markup=premium_exhausted_keyboard(lang),
    )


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
    عرض بوابة التصريح: إمّا رابط الاختصار (بلا مقابل) أو النقاط المدفوعة.
    """
    await state.update_data(
        pending_movie_id=movie_id,
        pending_episode_id=episode_id,
    )
    # الحفظ في قاعدة البيانات أيضاً: يضمن تسليم المحتوى حتى لو
    # أُعيد تشغيل البوت أو تغيّر الجهاز بين الطلب والعودة من الرابط.
    await db.set_pending_content(callback.from_user.id, movie_id, episode_id)

    points_needed = int(settings.points_to_unlock)
    shortener = await premium.get_shortener_config(db, settings)
    has_link = bool(shortener["enabled"] and shortener["base_url"])
    keyboard = pass_keyboard(lang, points_needed, has_link)

    quota = await premium.get_quota(db, settings, callback.from_user.id)
    lines = [
        tr("pass_title", lang),
        tr("pass_body", lang, hours=settings.watch_pass_hours, points=points_needed),
    ]
    if quota["limit"]:
        lines.append(
            tr(
                "premium_quota_line",
                lang,
                remaining=quota["remaining"],
                limit=quota["limit"],
            )
        )
    text = "\n\n".join(lines)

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
# المساعد الذكي بسياق كامل (أرشيف القناة + سجل الحوار)
# ===========================================================================
async def ask_assistant(
    bot: Any,
    db: Database,
    settings: Any,
    ai: Any,
    lang: str,
    user_id: int,
    question: str,
) -> tuple[str | None, list[dict[str, Any]]]:
    """
    سؤال المساعد الذكي مع سياق ذكي كامل.

    يجمع:
        * بحثاً مباشراً في أرشيف القناة عن تطابقات اسم العمل.
        * قائمة الأعمال المنشورة كاملة (ليقترح منها أعمالاً حقيقية).
        * آخر 6 رسائل من محادثة المستخدم (لفهم الحوار المتواصل).

    تُعيد (الإجابة أو None، قائمة الأعمال المطابقة لعرض أزرارها).
    """
    catalog: list[dict[str, Any]] = []
    direct: list[dict[str, Any]] = []
    try:
        catalog = await db.list_movies(limit=200, published_only=True)
    except Exception as exc:  # pragma: no cover - قاعدة البيانات
        logger.warning("تعذّر جلب أرشيف القناة للمساعد: %s", exc)
    try:
        direct = await db.search_movies(question, limit=8)
    except Exception as exc:  # pragma: no cover - قاعدة البيانات
        logger.warning("تعذّر البحث في أرشيف القناة: %s", exc)

    parts: list[str] = []
    if direct:
        parts.append(
            "نتائج بحث مباشرة في أرشيف القناة:\n"
            + ai.build_catalog_context(direct)
        )
    parts.append(ai.build_catalog_context(catalog))
    rules = settings.channel_rules or ""
    if rules:
        parts.append(rules)
    context = "\n\n".join(part for part in parts if part)

    history: list[dict[str, Any]] = []
    try:
        history = await db.get_chat_history(user_id, limit=6)
    except Exception as exc:  # pragma: no cover - قاعدة البيانات
        logger.warning("تعذّر جلب سجل المحادثة: %s", exc)

    try:
        answer = await ai.ask(
            question, language=lang, context=context, history=history
        )
    except Exception as exc:  # pragma: no cover - شبكة خارجية
        logger.warning("فشل استدعاء المساعد الذكي: %s", exc)
        answer = None

    if not answer:
        return None, []

    matched = match_catalog_titles(answer, catalog)
    known = {int(movie.get("id") or 0) for movie in matched}
    for movie in direct:
        movie_id = int(movie.get("id") or 0)
        if movie_id and movie_id not in known:
            matched.append(movie)
            known.add(movie_id)

    try:
        await db.add_chat_message(user_id, "user", question)
        await db.add_chat_message(user_id, "assistant", answer[:1500])
        await db.trim_chat_history(user_id, keep=30)
    except Exception as exc:  # pragma: no cover - قاعدة البيانات
        logger.warning("تعذّر حفظ سجل المحادثة: %s", exc)

    return answer, matched


async def send_ai_answer(
    message: Message,
    db: Database,
    settings: Any,
    ai: Any,
    lang: str,
    question: str,
    *,
    short: bool = False,
) -> None:
    """طلب إجابة من المساعد وعرضها مع أزرار الأعمال المقترحة."""
    user_id = message.from_user.id
    answer, matched = await ask_assistant(
        bot=message.bot,
        db=db,
        settings=settings,
        ai=ai,
        lang=lang,
        user_id=user_id,
        question=question,
    )

    if not answer:
        await message.answer(tr("ai_unavailable", lang))
        return

    key = "ai_answer_short" if short else "ai_answer"
    await message.answer(
        text=tr(key, lang, answer=clean_ai_text(answer)),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
        disable_web_page_preview=True,
    )

    if matched:
        await message.answer(
            text=tr("ai_suggest_header", lang),
            parse_mode="HTML",
            reply_markup=ai_suggestions_keyboard(matched, lang),
        )


# ===========================================================================
# 1) أوامر البداية واختيار اللغة
# ===========================================================================

# ---------------------------------------------------------------------------
# أزرار الكيبورد السفلي الدائم
# ---------------------------------------------------------------------------
class ReplyButtonFilter(BaseFilter):
    """
    فلتر يلتقط نصوص أزرار الكيبورد السفلي فقط.

    وجود فلتر مخصّص (بدل التقاط كل النصوص) يمنع ابتلاع المحادثة الحرّة
    مع المساعد الذكي.
    """

    async def __call__(self, message: Message, *args: Any, **kwargs: Any) -> bool:
        return bool(reply_action(message.text or ""))


class _ReplyCallback:
    """
    محاكاة ضغط زر (CallbackQuery) لاستدعاء معالجات الأزرار المضمّنة.

    تتيح إعادة استخدام منطق الأزرار (تصفح، بحث، طلب...) مع أزرار
    الكيبورد السفلي دون تكرار الشيفرة.
    """

    def __init__(self, message: Message) -> None:
        self.message = message
        self.from_user = message.from_user
        self.bot = message.bot
        self.data = ""

    async def answer(self, *args: Any, **kwargs: Any) -> bool:
        return True


async def show_series_catalog(
    bot: Any,
    chat_id: int,
    db: Database,
    lang: str,
) -> None:
    """عرض المسلسلات المنشورة فقط."""
    movies = await db.list_movies(
        limit=CATALOG_PAGE_SIZE, offset=0, media_type="tv"
    )
    if not movies:
        await bot.send_message(
            text=tr("no_movies_in_catalog", lang),
            reply_markup=home_only_keyboard(lang),
        )
        return

    total = await db.count_movies(published_only=True, media_type="tv")
    total_pages = max(1, (total + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)

    await bot.send_message(
        text=tr("catalog_header", lang, count=total),
        parse_mode="HTML",
        reply_markup=catalog_keyboard(movies, 0, total_pages, lang),
    )


@router.message(ReplyButtonFilter())
async def on_reply_button(
    message: Message,
    state: FSMContext,
    db: Database,
    settings: Any,
    lang: str,
    bot_username: str | None,
) -> None:
    """تنفيذ أزرار الكيبورد السفلي الدائم."""
    action = reply_action(message.text or "", lang)
    if not action:
        return

    fake = _ReplyCallback(message)

    if action == "catalog":
        await cb_catalog(fake, db=db, lang=lang)
    elif action == "series":
        await show_series_catalog(
            bot=message.bot, chat_id=message.from_user.id, db=db, lang=lang
        )
    elif action == "random":
        await cb_random(fake, db=db, lang=lang)
    elif action == "continue":
        await cb_continue(fake, db=db, lang=lang)
    elif action == "search":
        await cb_search_prompt(
            fake, db=db, settings=settings, lang=lang,
            state=state, bot_username=bot_username,
        )
    elif action == "vip":
        await show_vip_plans(
            bot=message.bot,
            chat_id=message.from_user.id,
            db=db,
            settings=settings,
            lang=lang,
        )
    elif action == "my_list":
        await cb_watchlist(fake, db=db, lang=lang)
    elif action == "request":
        await cb_request_prompt(
            fake, db=db, settings=settings, lang=lang, state=state
        )
    elif action == "invite":
        await cb_share(
            fake, db=db, settings=settings, lang=lang,
            bot_username=bot_username,
        )
    elif action == "profile":
        await cb_profile(fake, db=db, settings=settings, lang=lang)
    elif action == "home":
        await show_main_menu(
            bot=message.bot, chat_id=message.from_user.id, lang=lang
        )
    elif action == "help":
        await message.answer(
            text=tr("help_body", lang),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    elif action == "lang":
        await message.answer(
            text=tr("choose_language_title", lang),
            reply_markup=language_inline_keyboard(),
        )


# ===========================================================================
# 1) أوامر البداية واختيار اللغة
# ===========================================================================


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

    quota = await premium.get_quota(db, settings, user_id)
    if await premium.is_enabled(db, settings) and quota["limit"]:
        text += "\n" + tr(
            "profile_quota_line",
            lang,
            remaining=quota["remaining"],
            limit=quota["limit"],
        )

    await callback.message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=profile_keyboard(lang, bool(vip_until)),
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
    title = primary_title(movie)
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
        title=primary_title(movie),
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

    access = await evaluate_content_access(db, settings, user_id)
    if access["level"] == premium.ACCESS_EXHAUSTED:
        await show_quota_exhausted(
            bot=callback.bot,
            chat_id=user_id,
            db=db,
            settings=settings,
            lang=lang,
        )
        await callback.answer()
        return

    if access["needs_link"]:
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

    if access and access.get("consume"):
        await premium.consume_free_view(db, settings, user_id)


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

    access = await evaluate_content_access(db, settings, user_id)
    if access["level"] == premium.ACCESS_EXHAUSTED:
        await show_quota_exhausted(
            bot=callback.bot,
            chat_id=user_id,
            db=db,
            settings=settings,
            lang=lang,
        )
        await callback.answer()
        return

    if access["needs_link"]:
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
        access=access,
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

    access = await evaluate_content_access(db, settings, user_id)
    if access["level"] == premium.ACCESS_EXHAUSTED:
        await show_quota_exhausted(
            bot=callback.bot,
            chat_id=user_id,
            db=db,
            settings=settings,
            lang=lang,
        )
        await callback.answer()
        return

    if access["needs_link"]:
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
        access=access,
    )


async def send_episode_file(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    movie_id: int,
    episode: dict[str, Any],
    access: dict[str, Any] | None = None,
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

    if access and access.get("consume"):
        await premium.consume_free_view(db, settings, user_id)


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
    title = primary_title(movie)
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

    await send_ai_answer(
        message,
        db=db,
        settings=settings,
        ai=ai,
        lang=lang,
        question=question,
    )

    await state.clear()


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
            f"🎬 {primary_title(movie)} "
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
async def _deliver_pending(
    bot: Any,
    db: Database,
    settings: Any,
    lang: str,
    user_id: int,
    state: FSMContext,
    *,
    consume: bool,
) -> bool:
    """
    تسليم المحتوى المعلَّق بعد اجتياز البوابة.

    تُعيد True إذا سُلّم الملف بنجاح.
    """
    data = await state.get_data()
    movie_id = data.get("pending_movie_id")
    episode_id = data.get("pending_episode_id")

    if not (movie_id and episode_id):
        # استرجاع النية من قاعدة البيانات (لو أُعيد تشغيل البوت أو
        # كان الطلب من بوت آخر يشارك نفس القاعدة).
        stored_movie, stored_episode = await db.get_pending_content(user_id)
        movie_id = movie_id or stored_movie
        episode_id = episode_id or stored_episode

    if not (movie_id and episode_id):
        return False

    episode = await db.get_episode(int(episode_id))
    movie = await db.get_movie(int(movie_id))
    if not episode or not movie:
        return False

    delivered = await deliver_episode(
        bot=bot,
        settings=settings,
        episode=episode,
        user_id=user_id,
        lang=lang,
        caption=build_file_caption(movie, episode, lang),
        db=db,
    )
    if not delivered:
        return False

    await db.register_view(user_id, int(movie_id), int(episode_id))
    await db.increment_watch_count(user_id)
    await db.set_last_watched(user_id, int(movie_id), int(episode_id))

    if consume:
        await premium.consume_free_view(db, settings, user_id)

    await db.set_pending_content(user_id, None, None)
    return True


async def grant_pass_from_link(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    منح صلاحية المشاهدة عند عودة المستخدم من رابط الاختصار.

    المسار: المستخدم يفتح رابط الاختصار -> يعيد التوجيه إلى
    https://t.me/<bot>?start=pass.

    مع نظام الاشتراكات مفعّل: تُحتسب مشاهدة مجانية واحدة من رصيده
    اليومي. ومع تعطيل النظام: يُمنح تصريح مشاهدة لمدة 24 ساعة
    (السلوك القديم).
    """
    user_id = message.from_user.id
    await db.set_link_used(user_id)

    premium_mode = await premium.is_enabled(db, settings)
    if not premium_mode:
        await db.set_watch_pass(user_id, settings.watch_pass_hours)

    access = await evaluate_content_access(db, settings, user_id)
    if access["level"] == premium.ACCESS_EXHAUSTED:
        await message.answer(
            text=(
                f"{tr('premium_exhausted_title', lang)}\n\n"
                f"{tr('premium_exhausted_body', lang)}"
            ),
            parse_mode="HTML",
            reply_markup=premium_exhausted_keyboard(lang),
        )
        return

    quota = await premium.get_quota(db, settings, user_id)
    if premium_mode:
        await message.answer(
            text=tr(
                "premium_quota_used",
                lang,
                index=quota["used"] + 1,
                limit=quota["limit"],
            ),
            parse_mode="HTML",
        )
    else:
        await message.answer(
            text=tr("pass_granted", lang, hours=settings.watch_pass_hours),
            parse_mode="HTML",
        )

    await _deliver_pending(
        bot=message.bot,
        db=db,
        settings=settings,
        lang=lang,
        user_id=user_id,
        state=state,
        consume=bool(access.get("consume")),
    )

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
    عرض رابط الاختصار المربح الذي يمنح المستخدم مشاهدة مجانية.
    """
    username = bot_username or "CinemaOne1_Bot"
    target = f"https://t.me/{username.lstrip('@')}?start=pass"
    shortener = await premium.get_shortener_config(db, settings)
    link = build_short_link(shortener["base_url"], target)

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

    quota = await premium.get_quota(db, settings, callback.from_user.id)
    lines = [
        f"{tr('pass_title', lang)}\n",
        tr(
            "pass_body",
            lang,
            hours=settings.watch_pass_hours,
            points=settings.points_to_unlock,
        ),
    ]
    if quota["limit"]:
        lines.append(
            tr(
                "premium_quota_line",
                lang,
                remaining=quota["remaining"],
                limit=quota["limit"],
            )
        )
    lines.append(f"🔗 <code>{link}</code>")
    text = "\n\n".join(lines)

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

    premium_mode = await premium.is_enabled(db, settings)
    if not premium_mode:
        await db.set_watch_pass(user_id, settings.watch_pass_hours)

    access = await evaluate_content_access(db, settings, user_id)
    if access["level"] == premium.ACCESS_EXHAUSTED:
        await callback.message.answer(
            text=(
                f"{tr('premium_exhausted_title', lang)}\n\n"
                f"{tr('premium_exhausted_body', lang)}"
            ),
            parse_mode="HTML",
            reply_markup=premium_exhausted_keyboard(lang),
        )
        await callback.answer()
        return

    quota = await premium.get_quota(db, settings, user_id)
    if premium_mode:
        await callback.answer(
            tr("premium_quota_used", lang, index=quota["used"] + 1, limit=quota["limit"])
        )
    else:
        await callback.answer(
            tr("pass_granted", lang, hours=settings.watch_pass_hours), show_alert=True
        )

    try:
        await callback.message.edit_text(
            text=(
                tr("premium_quota_used", lang, index=quota["used"] + 1, limit=quota["limit"])
                if premium_mode
                else tr("pass_granted", lang, hours=settings.watch_pass_hours)
            ),
            parse_mode="HTML",
            reply_markup=home_only_keyboard(lang),
        )
    except TelegramAPIError:
        pass

    await _deliver_pending(
        bot=callback.bot,
        db=db,
        settings=settings,
        lang=lang,
        user_id=user_id,
        state=state,
        consume=bool(access.get("consume")),
    )


@router.callback_query(F.data == "pass:points")
async def cb_pass_points(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """استبدال نقاط المستخدم بتصريح مشاهدة (يعمل بلا تعارض مع VIP)."""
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
    await callback.answer(
        tr("pass_granted", lang, hours=settings.watch_pass_hours), show_alert=True
    )

    try:
        await callback.message.edit_text(
            text=tr("pass_granted", lang, hours=settings.watch_pass_hours),
            parse_mode="HTML",
            reply_markup=home_only_keyboard(lang),
        )
    except TelegramAPIError:
        pass

    # تصريح المشاهدة يمنح وصولاً بلا حدود، فلا تُحتسب مشاهدة مجانية.
    await _deliver_pending(
        bot=callback.bot,
        db=db,
        settings=settings,
        lang=lang,
        user_id=user_id,
        state=state,
        consume=False,
    )


# ===========================================================================
# 6.1) الاشتراكات والربح: باقات VIP وطرق الدفع
# ===========================================================================
async def show_vip_plans(
    bot: Any,
    chat_id: int,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض باقات VIP مع أسعارها الحالية."""
    prices = await premium.get_prices(db, settings)
    vip_until = await db.get_vip_until(chat_id)

    lines: list[str] = []
    if vip_until:
        lines.append(
            tr("premium_vip_active", lang, date=vip_until.strftime("%Y-%m-%d %H:%M"))
        )
    lines.append(tr("premium_vip_features", lang))
    lines.append("")
    for plan, key in (
        (premium.PLAN_WEEKLY, "premium_plan_weekly"),
        (premium.PLAN_MONTHLY, "premium_plan_monthly"),
    ):
        info = prices[plan]
        lines.append(
            f"• <b>{tr(key, lang, days=info['days'])}</b> — "
            f"{tr('premium_price_usd', lang, amount=info['usd'])}"
        )

    await bot.send_message(
        chat_id=chat_id,
        text=f"{tr('premium_plans_title', lang)}\n\n" + "\n".join(lines),
        parse_mode="HTML",
        reply_markup=premium_plans_keyboard(lang),
    )


@router.message(Command("vip"))
async def cmd_vip(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """فتح صفحة باقات VIP."""
    await show_vip_plans(
        bot=message.bot,
        chat_id=message.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )


@router.callback_query(F.data == "vip:plans")
async def cb_vip_plans(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض باقات VIP."""
    await show_vip_plans(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        db=db,
        settings=settings,
        lang=lang,
    )
    await callback.answer()


@router.callback_query(F.data == "vip:invite")
async def cb_vip_invite(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    bot_username: str | None,
) -> None:
    """عرض رابط الدعوة ورصيد النقاط."""
    username = bot_username or "CinemaOne1_Bot"
    user_id = callback.from_user.id
    link = f"https://t.me/{username.lstrip('@')}?start=ref_{user_id}"
    balance = await db.get_points(user_id)

    await callback.message.answer(
        text=tr(
            "premium_invite_body",
            lang,
            link=link,
            points=settings.points_per_referral,
            balance=balance,
        ),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^vip:plan:(weekly|monthly)$"))
async def cb_vip_plan(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """عرض طرق الدفع المتاحة لباقة معيّنة."""
    plan = (callback.data or "").split(":")[-1]
    if plan not in premium.PLAN_DAYS:
        await callback.answer()
        return

    prices = await premium.get_prices(db, settings)
    methods_cfg = await premium.get_payment_methods(db, settings)
    info = prices[plan]

    available: list[str] = []
    for method in premium.PAYMENT_METHODS:
        cfg = methods_cfg.get(method) or {}
        if not cfg.get("enabled"):
            continue
        if method == premium.METHOD_SHAMCASH and not cfg.get("account"):
            continue
        if method == premium.METHOD_USDT and not cfg.get("address"):
            continue
        available.append(method)

    if not available:
        await callback.answer(tr("premium_pay_failed", lang), show_alert=True)
        return

    plan_label = tr(
        "premium_plan_weekly" if plan == premium.PLAN_WEEKLY else "premium_plan_monthly",
        lang,
        days=info["days"],
    )
    labels = {
        premium.METHOD_STARS: "premium_method_stars",
        premium.METHOD_SHAMCASH: "premium_method_shamcash",
        premium.METHOD_USDT: "premium_method_usdt",
    }

    lines = [f"<b>{plan_label}</b>", ""]
    for method in available:
        if method == premium.METHOD_STARS:
            detail = tr(
                "premium_stars_line",
                lang,
                amount=methods_cfg[method].get(plan, 0),
            )
        else:
            detail = tr('premium_price_usd', lang, amount=info['usd'])
        lines.append(f"• {tr(labels[method], lang)} — {detail}")

    await callback.message.answer(
        text=f"{tr('premium_choose_method', lang)}\n\n" + "\n".join(lines),
        parse_mode="HTML",
        reply_markup=premium_methods_keyboard(lang, available, plan),
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^vip:pay:(weekly|monthly):(stars|shamcash|usdt)$"))
async def cb_vip_pay(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء الدفع بالباقة المختارة عبر الطريقة المختارة."""
    parts = (callback.data or "").split(":")
    plan, method = parts[2], parts[3]
    user_id = callback.from_user.id

    prices = await premium.get_prices(db, settings)
    methods_cfg = await premium.get_payment_methods(db, settings)
    info = prices[plan]
    cfg = methods_cfg.get(method) or {}

    if not cfg.get("enabled"):
        await callback.answer(tr("premium_pay_failed", lang), show_alert=True)
        return

    plan_label = tr(
        "premium_plan_weekly" if plan == premium.PLAN_WEEKLY else "premium_plan_monthly",
        lang,
        days=info["days"],
    )

    # ---------------- Telegram Stars (دفع تلقائي وفوري) ----------------
    if method == premium.METHOD_STARS:
        amount = int(cfg.get(plan) or 0)
        if amount <= 0:
            await callback.answer(tr("premium_pay_failed", lang), show_alert=True)
            return

        request_id = await db.create_payment_request(
            user_id=user_id,
            method=method,
            plan=plan,
            amount=amount,
            currency=premium.STARS_CURRENCY,
        )
        payload = premium.build_invoice_payload(user_id, plan, method, request_id)
        await db.set_payment_status(
            request_id, premium.PAYMENT_PENDING, payload=payload
        )

        try:
            await callback.bot.send_invoice(
                chat_id=user_id,
                title=tr("premium_invoice_title", lang, plan=plan_label)[:32],
                description=tr(
                    "premium_invoice_desc", lang, days=info["days"]
                )[:255],
                payload=payload,
                provider_token="",   # مطلوب لدفع Telegram Stars
                currency=premium.STARS_CURRENCY,
                prices=[LabeledPrice(label="VIP", amount=amount)],
            )
        except TelegramAPIError as exc:
            logger.error("تعذّر إرسال فاتورة النجوم: %s", exc)
            await callback.answer(tr("premium_pay_failed", lang), show_alert=True)
            return
        await callback.answer()
        return

    # ---------------- شام كاش / USDT (إثبات يدوي) ----------------
    amount_text = tr('premium_price_usd', lang, amount=info['usd'])

    if method == premium.METHOD_SHAMCASH:
        if not cfg.get("account"):
            await callback.answer(tr("premium_pay_failed", lang), show_alert=True)
            return
        text = tr(
            "premium_shamcash_instructions",
            lang,
            account=cfg["account"],
            holder=cfg.get("holder") or "—",
            amount=amount_text,
            note=cfg.get("note") or "",
        )
    else:
        if not cfg.get("address"):
            await callback.answer(tr("premium_pay_failed", lang), show_alert=True)
            return
        text = tr(
            "premium_usdt_instructions",
            lang,
            address=cfg["address"],
            network=cfg.get("network") or "—",
            amount=amount_text,
        )

    await state.set_state(UserFlow.waiting_payment_proof)
    await state.update_data(
        payment_method=method,
        payment_plan=plan,
        payment_amount=info["usd"],
    )

    await callback.message.answer(
        text=f"{text}\n\n{tr('premium_proof_prompt', lang)}",
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
    )
    await callback.answer()


@router.message(UserFlow.waiting_payment_proof)
async def on_payment_proof(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """استلام إثبات الدفع وإرساله إلى الأدمن للمراجعة."""
    data = await state.get_data()
    method = data.get("payment_method")
    plan = data.get("payment_plan")
    amount = int(data.get("payment_amount") or 0)

    if not method or not plan:
        await state.clear()
        return

    proof: str | None = None
    if message.photo:
        proof = message.photo[-1].file_id
    elif message.document:
        proof = message.document.file_id

    if not proof:
        await message.answer(text=tr("premium_proof_prompt", lang))
        return

    user_id = message.from_user.id
    request_id = await db.create_payment_request(
        user_id=user_id,
        method=method,
        plan=plan,
        amount=amount,
        proof=proof,
    )
    await state.clear()

    method_label = {
        premium.METHOD_SHAMCASH: tr("premium_method_shamcash", lang),
        premium.METHOD_USDT: tr("premium_method_usdt", lang),
    }.get(method, method)

    # --- إرسال صورة الإيصال الفعلية إلى الأدمن مع أزرار القبول والرفض ---
    plan_label = tr(
        "premium_plan_weekly"
        if plan == premium.PLAN_WEEKLY
        else "premium_plan_monthly",
        lang,
        days=premium.plan_days(plan),
    )
    caption = (
        f"💳 <b>طلب دفع جديد</b>\n"
        f"{tr('admin_payment_line', lang, id=request_id, user=user_id, method=method_label, amount=amount)}\n"
        f"👤 {getattr(message.from_user, 'full_name', None) or '—'} — "
        f"@{getattr(message.from_user, 'username', None) or user_id}\n"
        f"🧾 {plan_label} — {method_label}"
    )
    admin_markup = admin_payments_keyboard([{"id": request_id}], lang)

    proof_sent = False
    try:
        if message.photo:
            await message.bot.send_photo(
                chat_id=settings.admin_id,
                photo=message.photo[-1].file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=admin_markup,
            )
            proof_sent = True
        elif message.document:
            await message.bot.send_document(
                chat_id=settings.admin_id,
                document=message.document.file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=admin_markup,
            )
            proof_sent = True
    except TelegramAPIError as exc:
        logger.warning("تعذّر إرسال صورة الإيصال للأدمن: %s", exc)

    if not proof_sent:
        # بديل نصي إن تعذّر إرسال الصورة
        await notify_admin(
            bot=message.bot,
            settings=settings,
            text=f"{caption}\n\n{tr('premium_proof_prompt', lang)}",
            reply_markup=admin_markup,
        )

    await message.answer(
        text=(
            f"{tr('premium_proof_received', lang)}\n"
            f"{tr('premium_request_number', lang, request_id=request_id)}\n"
            f"{tr('premium_pay_pending', lang)}"
        ),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
    )


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery) -> None:
    """تأكيد الاستعداد للدفع (Telegram Stars)."""
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def on_successful_payment(
    message: Message,
    db: Database,
    settings: Any,
    lang: str,
) -> None:
    """تفعيل عضوية VIP فوراً بعد نجاح الدفع بالنجوم."""
    payment = message.successful_payment
    payload = getattr(payment, "invoice_payload", "") or ""
    parsed = premium.parse_invoice_payload(payload)
    request = await db.get_payment_request_by_payload(payload)

    if parsed is None or request is None:
        await message.answer(text=tr("premium_pay_failed", lang))
        return

    request_id = int(request["id"])
    approved, reason = await premium.approve_payment_request(db, request_id)

    if not approved:
        if reason == "already":
            until = await db.get_vip_until(parsed["user_id"])
            await message.answer(
                text=tr(
                    "premium_pay_success",
                    lang,
                    date=until.strftime("%Y-%m-%d %H:%M") if until else "—",
                ),
                parse_mode="HTML",
            )
        else:
            await message.answer(text=tr("premium_pay_failed", lang))
        return

    until = await db.get_vip_until(parsed["user_id"])
    await message.answer(
        text=tr(
            "premium_pay_success",
            lang,
            date=until.strftime("%Y-%m-%d %H:%M") if until else "—",
        ),
        parse_mode="HTML",
        reply_markup=home_only_keyboard(lang),
    )

    await notify_admin(
        bot=message.bot,
        settings=settings,
        text=tr(
            "admin_payment_approved",
            lang,
            id=request_id,
            user=parsed["user_id"],
        ),
    )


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
        title = primary_title(movie) or "—"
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
    quota = await premium.get_quota(db, settings, message.from_user.id)
    if await premium.is_enabled(db, settings) and quota["limit"]:
        text += "\n" + tr(
            "profile_quota_line",
            lang,
            remaining=quota["remaining"],
            limit=quota["limit"],
        )

    await message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=profile_keyboard(lang, bool(vip_until)),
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

    await send_ai_answer(
        message,
        db=db,
        settings=settings,
        ai=ai,
        lang=lang,
        question=question,
        short=True,
    )


def datetime_now():
    """وقت UTC الحالي (مغلَّف لتيسير الاختبار)."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
