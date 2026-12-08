"""
user_handlers.py — معالجات المستخدمين (User Interface Layer)
=============================================================
كل ما يراه المتابع: الترحيب، اختيار اللغة، بطاقة العمل، التقييم، القائمة
الشخصية، الاقتراح العشوائي، متابعة المشاهدة، الطلب، البلاغ، والبحث
الفوري. كل الأعمال مجانية ومفتوحة للجميع بعد التحقق من الاشتراك الإجباري.

قاعدة التصميم: لا يحتوي هذا الملف على استعلامات SQL مباشرة؛ كلها تمرّ
عبر طبقة قاعدة البيانات (database.py)، ومنطق العرض عبر services.py
وkeyboards.py.

تسليم الملفات: كل مسارات التسليم في هذا الملف تمرّ عبر
services.deliver_episode، التي:
    * تُبقي `protect_content=False` (فالتحويل متاح للمستخدم)،
    * تُرسل رسالة التنبيه، ثم
    * تحذف رسالة الفيديو ورسالة التنبيه من محادثة المستخدم بعد
      المدة المضبوطة (دقيقة واحدة افتراضياً) لحماية القناة من الحظر.
      وتضبط المدة الأدمن من /admin ← ⚙️ إعدادات النظام.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Sequence

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command, CommandStart, StateFilter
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

from database import Database, episode_number_of
from keyboards import (
    build_keyboard,
    catalog_keyboard,
    channel_post_keyboard,
    collect_qualities,
    episodes_keyboard,
    episodes_reply_keyboard,
    episode_nav_keyboard,
    home_only_keyboard,
    language_inline_keyboard,
    language_keyboard,
    ai_suggestions_keyboard,
    main_menu_reply_keyboard,
    movie_keyboard,
    profile_keyboard,
    qualities_keyboard,
    rating_keyboard,
    seasons_keyboard,
    seasons_reply_keyboard,
    series_seasons_card_keyboard,
    styled_button,
    watchlist_keyboard,
)
from locales import (
    channel_name,
    clean_ai_text,
    rank_name,
    rank_next_threshold,
    reply_action,
    season_reply_number,
    tr,
)
from ai_assistant import match_catalog_titles
from services import (
    build_movie_caption,
    deliver_episode,
    deliver_movie_file,
    ensure_arabic_overview,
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


# -------------------------------------------------------------------
# الروابط العميقة: movie_ID / series_ID / ep_ID / رمز العمل
# -------------------------------------------------------------------
# البادئات المدعومة في روابط منشور القناة:
#     movie_ID / series_ID / tv_ID -> عمل بمعرّفه في القاعدة المشتركة
#     ep_ID / episode_ID            -> حلقة بمعرّفها
#     رقم مجرّد (12345)             -> عمل بمعرّفه، أو حلقة إن لم يوجد عمل
#     رمز العمل (8 خانات)           -> يُبحث عنه في عمود code
DEEP_LINK_KINDS: dict[str, str] = {
    "movie": "movie",
    "m": "movie",
    "film": "movie",
    "work": "movie",
    "series": "movie",
    "tv": "movie",
    "show": "movie",
    "s": "movie",
    "ep": "episode",
    "episode": "episode",
    "e": "episode",
    "file": "episode",
}

DEEP_LINK_RE = re.compile(r"^(?P<prefix>[a-z]+)[_-]?(?P<id>\d+)$", re.IGNORECASE)


async def resolve_deep_link(
    db: Database,
    payload: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """
    تحويل رمز الرابط العميق إلى (العمل، الحلقة) من القاعدة المشتركة.

    تُعالج كل صيغ الروابط بالطريقة نفسها في البوتات الثلاثة جميعاً
    (الأساسي والاحتياطيين) لأن كلها تقرأ الملف نفسه cinemaone.db:

        * movie_ID / series_ID / tv_ID -> العمل بمعرّفه.
        * ep_ID / episode_ID            -> الحلقة بمعرّفها (وعملها).
        * 12345                        -> عمل بمعرّفه، أو حلقة.
        * ABCD2345 (رمز العمل)          -> البحث في عمود code.

    إن لم يُعثر على العمل بأي شكل، تُعيد (None, None) ليُبلَّغ المستخدم
    برسالة «لم يُعثر على العنصر المطلوب».
    """
    raw = str(payload or "").strip()
    if not raw:
        return None, None
    token = raw.split()[0]

    kind: str | None = None
    numeric_id: int | None = None
    match = DEEP_LINK_RE.match(token)
    if match:
        kind = DEEP_LINK_KINDS.get(match.group("prefix").lower())
        numeric_id = int(match.group("id"))

    # --- 1) حلقة بمعرّفها (ep_ID / episode_ID) ---
    if kind == "episode" and numeric_id:
        episode = await db.get_episode(numeric_id)
        if episode:
            movie = await db.get_movie(int(episode.get("movie_id") or 0))
            if movie:
                return movie, episode
        # قد يكون رمز عمل يبدأ ببادئة مشابهة — نتابع البحث بالرمز

    # --- 2) عمل بمعرّفه (movie_ID / series_ID / tv_ID) ---
    elif kind == "movie" and numeric_id:
        movie = await db.get_movie(numeric_id)
        if movie:
            return movie, None
        episode = await db.get_episode(numeric_id)
        if episode:
            movie = await db.get_movie(int(episode.get("movie_id") or 0))
            if movie:
                return movie, episode
        # نتابع البحث بالرمز

    # --- 3) رقم مجرّد بلا بادئة ---
    elif token.isdigit():
        movie = await db.get_movie(int(token))
        if movie:
            return movie, None
        episode = await db.get_episode(int(token))
        if episode:
            movie = await db.get_movie(int(episode.get("movie_id") or 0))
            if movie:
                return movie, episode

    # --- 4) رمز العمل: البحث في القاعدة المشتركة (عمود code) ---
    for candidate in (token, token.upper(), token.lower()):
        if not candidate:
            continue
        movie = await db.get_movie_by_code(candidate)
        if movie:
            return movie, None

    return None, None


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

    await ensure_arabic_overview(movie)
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


# ===========================================================================
# تصفّح المسلسلات: شاشة المواسم + التنقل الذكي بين الحلقات
# ===========================================================================
def season_episodes(
    episodes: Sequence[dict[str, Any]],
    season: int,
) -> list[dict[str, Any]]:
    """حلقات موسم معيّن مرتّبة بأرقامها الحقيقية."""
    selected = [
        episode for episode in episodes
        if int(episode.get("season") or 1) == int(season)
    ]
    # الترتيب بالرقم الحقيقي المحفوظ (عمود episode_number)
    return sorted(selected, key=lambda ep: episode_number_of(ep))


def episode_nav_targets(
    episodes: Sequence[dict[str, Any]],
    season: int,
    episode_id: int,
) -> tuple[int | None, int | None]:
    """
    حساب الحلقة السابقة والتالية لأزرار التنقل تحت الفيديو.

    * السابقة: الحلقة السابقة في نفس الموسم — وتُخفى عند أول حلقة
      في الموسم (فلا يظهر زر «السابقة» عند الحلقة الأولى).
    * التالية: الحلقة التالية في نفس الموسم، فإن كانت الحالية آخر حلقة
      في الموسم وكان هناك موسم بعده فتنتقل إلى أول حلقة فيه.

    كل ذلك اعتماداً على الأرقام الحقيقية للحلقات (عمود episode_number).
    """
    selected = season_episodes(episodes, season)
    index = next(
        (
            position
            for position, item in enumerate(selected)
            if int(item.get("id") or 0) == int(episode_id)
        ),
        -1,
    )
    if index < 0:
        return None, None

    prev_episode_id = int(selected[index - 1]["id"]) if index > 0 else None

    next_episode_id: int | None = None
    if index + 1 < len(selected):
        next_episode_id = int(selected[index + 1]["id"])
    else:
        # آخر حلقة في الموسم → أول حلقة في الموسم التالي (إن وُجد)
        later_seasons = sorted(
            {
                int(item.get("season") or 1)
                for item in episodes
                if int(item.get("season") or 1) > int(season)
            }
        )
        if later_seasons:
            next_season_episodes = season_episodes(episodes, later_seasons[0])
            if next_season_episodes:
                next_episode_id = int(next_season_episodes[0]["id"])

    return prev_episode_id, next_episode_id


async def open_series_seasons(
    bot: Any,
    db: Database,
    settings: Any,
    movie: dict[str, Any],
    user_id: int,
    lang: str,
    state: FSMContext,
    *,
    card_message: Message | None = None,
) -> None:
    """
    فتح شاشة مواسم المسلسل.

    بعد التحقق من الاشتراك الإجباري يتبدّل الكيبورد السفلي إلى أزرار
    المواسم («🗂 الموسم 1» …) وفوقها في الأسفل زرّا «🔙 رجوع»
    و«🏠 القائمة الرئيسية».

    card_message: إن مُرّرت رسالة بطاقة العمل فتُعدَّل أزرارها بدل
    إرسال بطاقة ثانية (تفادياً لتكرار البطاقات في المحادثة).
    """
    if not await enforce_subscription(
        bot=bot, db=db, settings=settings, user_id=user_id, lang=lang
    ):
        return

    episodes = await db.get_episodes(movie["id"])
    seasons = sorted({int(ep.get("season") or 1) for ep in episodes})

    # حفظ سياق المسلسل (لزر «🔙 رجوع للمواسم»)
    await state.update_data(series_movie_id=int(movie["id"]))

    if not seasons:
        await bot.send_message(
            chat_id=user_id,
            text=tr("series_seasons_empty", lang),
            reply_markup=main_menu_reply_keyboard(lang),
        )
        return

    views = await db.get_movie_views(movie["id"])
    summary = await db.get_movie_rating_summary(movie["id"])
    keyboard = series_seasons_card_keyboard(movie["id"], seasons, lang)

    if card_message is not None:
        try:
            await bot.edit_message_reply_markup(
                chat_id=card_message.chat.id,
                message_id=card_message.message_id,
                reply_markup=keyboard,
            )
        except TelegramAPIError:
            pass
    else:
        await send_movie_card(
            bot=bot,
            chat_id=user_id,
            movie=movie,
            lang=lang,
            keyboard=keyboard,
            views=views,
            episodes_count=len(episodes),
            rating_summary=summary,
        )

    # شريط المواسم: الكيبورد السفلي الديناميكي
    await bot.send_message(
        chat_id=user_id,
        text=tr("series_seasons_header", lang, title=primary_title(movie)),
        parse_mode="HTML",
        reply_markup=seasons_reply_keyboard(seasons, lang),
    )


async def play_series_episode(
    bot: Any,
    db: Database,
    settings: Any,
    lang: str,
    user_id: int,
    movie: dict[str, Any],
    episode: dict[str, Any],
    *,
    prev_episode_id: int | None = None,
    next_episode_id: int | None = None,
) -> bool:
    """
    تسليم حلقة مع أزرار التنقل الذكية وتحديث الكيبورد السفلي.

    الفيديو يُنسخ من قناة الأرشيف (فتعمل البوتات الثلاثة)، ومعه تنبيه
    الحذف والحذف التلقائي بعد دقيقة. وتحت الفيديو يظهر زرّا التنقل
    حسب موقع الحلقة داخل الموسم:

        * أول حلقة  -> «الحلقة التالية ➡️» فقط.
        * حلقة وسطى -> «⬅️ الحلقة السابقة» و«الحلقة التالية ➡️».
        * آخر حلقة  -> «⬅️ الحلقة السابقة» فقط.
    """
    delivered = await deliver_episode(
        bot=bot,
        settings=settings,
        episode=episode,
        user_id=user_id,
        lang=lang,
        db=db,
        movie=movie,
        # أزرار التنقل المضمّنة تحت الفيديو…
        reply_markup=episode_nav_keyboard(
            movie["id"], prev_episode_id, next_episode_id, lang
        ),
        # …والكيبورد السفلي الذي يتبدّل أثناء المشاهدة
        reply_keyboard=episodes_reply_keyboard(lang),
    )
    if delivered is None:
        # تم الحجب بسبب عدم الاشتراك (أُرسلت رسالة الطلب مسبقاً)
        return False
    if not delivered:
        await bot.send_message(
            chat_id=user_id,
            text=tr("send_failed", lang),
            reply_markup=home_only_keyboard(lang),
        )
        return False

    await db.register_view(user_id, movie["id"], int(episode["id"]))
    await db.increment_watch_count(user_id)
    await db.set_last_watched(user_id, movie["id"], int(episode["id"]))

    # لا رسالة صغيرة مكرّرة ولا رسالة تنبيه منفصلة: كل شيء في كابشن
    # الفيديو الواحد (العنوان + الموسم + الحلقة + الجودة + التنبيه).
    return True


async def play_season_first_episode(
    bot: Any,
    db: Database,
    settings: Any,
    lang: str,
    user_id: int,
    movie: dict[str, Any],
    season: int,
    state: FSMContext,
) -> bool:
    """
    بدء موسم معيّن: تُرسل أول حلقة فيه فوراً مع أزرار التنقل.

    تُستدعى عند الضغط على زر «🗂 الموسم N» في الكيبورد السفلي الديناميكي
    أو على زر الموسم المضمّن في بطاقة المسلسل.
    """
    episodes = await db.get_episodes(movie["id"])
    selected = season_episodes(episodes, season)
    if not selected:
        await bot.send_message(
            chat_id=user_id,
            text=tr("no_episodes_yet", lang),
            reply_markup=episodes_reply_keyboard(lang),
        )
        return False

    await state.update_data(
        series_movie_id=int(movie["id"]), series_season=int(season)
    )

    first = selected[0]
    prev_episode_id, next_episode_id = episode_nav_targets(
        episodes, season, int(first.get("id") or 0)
    )

    return await play_series_episode(
        bot=bot,
        db=db,
        settings=settings,
        lang=lang,
        user_id=user_id,
        movie=movie,
        episode=first,
        prev_episode_id=None,
        next_episode_id=next_episode_id,
    )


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

    يشمل أزرار المواسم الديناميكية («🗂 الموسم 1») لأن نصها متغيّر
    ولا يمكن حصره في قائمة ثابتة.
    """

    async def __call__(self, message: Message, *args: Any, **kwargs: Any) -> bool:
        text = message.text or ""
        if reply_action(text):
            return True
        return season_reply_number(text) is not None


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
            chat_id=chat_id,
            text=tr("no_movies_in_catalog", lang),
            reply_markup=home_only_keyboard(lang),
        )
        return

    total = await db.count_movies(published_only=True, media_type="tv")
    total_pages = max(1, (total + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)

    await bot.send_message(
        chat_id=chat_id,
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
    text = message.text or ""

    # --- أزرار المواسم الديناميكية (نصها متغيّر حسب المسلسل) ---
    season = season_reply_number(text)
    if season is not None:
        data = await state.get_data()
        movie_id = data.get("series_movie_id")
        movie = await db.get_movie(int(movie_id)) if movie_id else None
        if movie is None:
            await message.answer(
                text=tr("error_not_found", lang),
                reply_markup=main_menu_reply_keyboard(lang),
            )
            return
        await play_season_first_episode(
            bot=message.bot,
            db=db,
            settings=settings,
            lang=lang,
            user_id=message.from_user.id,
            movie=movie,
            season=season,
            state=state,
        )
        return

    action = reply_action(text, lang)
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
    elif action == "back_seasons":
        # «🔙 رجوع للمواسم»: العودة إلى قائمة مواسم نفس المسلسل
        data = await state.get_data()
        movie_id = data.get("series_movie_id")
        movie = await db.get_movie(int(movie_id)) if movie_id else None
        if movie is None:
            await show_main_menu(
                bot=message.bot, chat_id=message.from_user.id, lang=lang
            )
            return
        await open_series_seasons(
            bot=message.bot, db=db, settings=settings, movie=movie,
            user_id=message.from_user.id, lang=lang, state=state,
        )
    elif action in {"back", "home_full"}:
        # «🔙 رجوع» من شاشة المواسم أو «🏠 القائمة الرئيسية» من أي مكان:
        # العودة إلى القائمة الرئيسية الكاملة.
        await show_main_menu(
            bot=message.bot, chat_id=message.from_user.id, lang=lang
        )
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
        # البحث عن العمل في القاعدة المشتركة cinemaone.db — بنفس
        # الطريقة تماماً في البوت الأساسي والاحتياطيين (روابط
        # movie_ID / series_ID / ep_ID / رمز العمل).
        movie, episode = await resolve_deep_link(db, payload)
        if movie is None:
            logger.warning(
                "تعذّر العثور على العمل من الرمز «%s» في القاعدة المشتركة.",
                payload,
            )
            await message.answer(tr("error_not_found", lang))
            await show_main_menu(bot=message.bot, chat_id=user_id, lang=lang)
            return

        # مسلسل: تُفتح شاشة المواسم (كيبورد سفلي ديناميكي) بدل تسليم
        # ملف مباشرةً — فيختار المشاهد الموسم والحلقة بنفسه.
        if movie.get("media_type") == "tv" and episode is None:
            await db.register_view(user_id, movie["id"], None)
            await db.set_pending_movie_code(user_id, None)
            await open_series_seasons(
                bot=message.bot,
                db=db,
                settings=settings,
                movie=movie,
                user_id=user_id,
                lang=lang,
                state=state,
            )
            return

        await db.register_view(
            user_id, movie["id"], int(episode["id"]) if episode else None
        )
        await db.set_pending_movie_code(user_id, None)
        delivered = await deliver_movie_file(
            bot=message.bot,
            settings=settings,
            movie=movie,
            user_id=user_id,
            lang=lang,
            db=db,
            episode=episode,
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
            reply_markup=main_menu_reply_keyboard(code),
        )
    except TelegramAPIError:
        await callback.message.answer(
            text=text,
            parse_mode="HTML",
            reply_markup=main_menu_reply_keyboard(code),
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
            # نفس محلّل الروابط العميقة المستخدم في /start — لضمان
            # تسليم الملف من أي بوت بعد تأكيد الاشتراك.
            movie, episode = await resolve_deep_link(db, pending_code)
            if movie is not None:
                await db.register_view(
                    callback.from_user.id,
                    movie["id"],
                    int(episode["id"]) if episode else None,
                )
                delivered = await deliver_movie_file(
                    bot=callback.bot,
                    settings=settings,
                    movie=movie,
                    user_id=callback.from_user.id,
                    lang=lang,
                    db=db,
                    episode=episode,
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
    )

    await callback.message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=profile_keyboard(lang),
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
    season = int(last.get("season") or 1)
    # الرقم الحقيقي للحلقة من عمود episode_number (وليس رقماً ثابتاً)
    episode_number = episode_number_of(last)
    if episode_number <= 0:
        # الصف بلا رقم ⇒ نأخذ آخر حلقة محفوظة في نفس الموسم
        episode_number = await db.last_episode_number(int(movie["id"]), season)

    episode_label = (
        f"{tr('season_title', lang, season=season)} · "
        f"{tr('episode_button', lang, episode=episode_number)}"
        if episode_number > 0
        else tr("season_title", lang, season=season)
    )

    keyboard = build_keyboard(
        [
            [
                styled_button(
                    f"▶️ {episode_label}",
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
        # «الموسم.الحلقة» — بلا رقم مُختلق إن لم يوجد رقم محفوظ
        episode=f"{season}.{episode_number}" if episode_number > 0 else "—",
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
async def cb_movie_seasons(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    فتح شاشة مواسم المسلسل.

    بعد التحقق من الاشتراك الإجباري يتحوّل الكيبورد السفلي إلى أزرار
    المواسم («🗂 الموسم 1» …) مع زري «🔙 رجوع» و«🏠 القائمة الرئيسية».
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

    seasons = await db.get_seasons(movie_id)
    if not seasons:
        await callback.answer(tr("no_episodes_yet", lang), show_alert=True)
        return

    await callback.answer()
    await open_series_seasons(
        bot=callback.bot,
        db=db,
        settings=settings,
        movie=movie,
        user_id=callback.from_user.id,
        lang=lang,
        state=state,
        card_message=callback.message,
    )


@router.callback_query(F.data.regexp(r"^mv:\d+:season:\d+$"))
async def cb_movie_season(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    بدء موسم معيّن: تُرسل أول حلقة فيه فوراً مع أزرار التنقل الذكي.
    """
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
        season = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer()
        return

    movie = await db.get_movie(movie_id)
    if movie is None:
        await callback.answer(tr("error_not_found", lang))
        return

    await callback.answer(tr("sending_file", lang))
    await play_season_first_episode(
        bot=callback.bot,
        db=db,
        settings=settings,
        lang=lang,
        user_id=callback.from_user.id,
        movie=movie,
        season=season,
        state=state,
    )


@router.callback_query(F.data.regexp(r"^snav:\d+:\d+$"))
async def cb_series_nav(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """
    التنقل الذكي بين الحلقات (السابقة / التالية).

    تُرسل الحلقة المطلوبة فوراً مع أزرار تنقل محدَّثة حسب موقعها
    داخل الموسم (أول حلقة: التالي فقط، وسطى: الاثنان، أخيرة: السابق فقط).
    """
    parts = (callback.data or "").split(":")
    try:
        movie_id = int(parts[1])
        episode_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return

    episode = await db.get_episode(episode_id)
    movie = await db.get_movie(movie_id)
    if episode is None or movie is None:
        await callback.answer(tr("episode_unavailable", lang), show_alert=True)
        return

    season = int(episode.get("season") or 1)
    episodes = await db.get_episodes(movie_id)
    prev_episode_id, next_episode_id = episode_nav_targets(
        episodes, season, episode_id
    )
    if prev_episode_id is None and next_episode_id is None and not season_episodes(
        episodes, season
    ):
        await callback.answer(tr("episode_unavailable", lang), show_alert=True)
        return

    await state.update_data(series_movie_id=int(movie_id), series_season=season)

    await callback.answer(tr("sending_file", lang))
    await play_series_episode(
        bot=callback.bot,
        db=db,
        settings=settings,
        lang=lang,
        user_id=callback.from_user.id,
        movie=movie,
        episode=episode,
        prev_episode_id=prev_episode_id,
        next_episode_id=next_episode_id,
    )


@router.callback_query(F.data.regexp(r"^mv:\d+:episodes$"))
async def cb_movie_episodes(
    callback: CallbackQuery,
    db: Database,
    settings: Any,
    lang: str,
    state: FSMContext,
) -> None:
    """بدء أول موسم متاح: تُرسل أول حلقة فيه فوراً."""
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

    episodes = await db.get_episodes(movie_id)
    if not episodes:
        await callback.answer(tr("no_episodes_yet", lang), show_alert=True)
        return

    seasons = sorted({int(ep.get("season") or 1) for ep in episodes})

    await callback.answer(tr("sending_file", lang))
    await play_season_first_episode(
        bot=callback.bot,
        db=db,
        settings=settings,
        lang=lang,
        user_id=callback.from_user.id,
        movie=movie,
        season=seasons[0],
        state=state,
    )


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

    await callback.answer(tr("sending_file", lang))

    delivered = await deliver_episode(
        bot=callback.bot,
        settings=settings,
        episode=episode,
        user_id=user_id,
        lang=lang,
        db=db,
        movie=movie,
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
        # البحث بالجودات يتم بالرقم الحقيقي للحلقة (عمود episode_number)
        movie_id, int(episode.get("season") or 1), episode_number_of(episode)
    )
    if index < 0 or index >= len(variants):
        await callback.answer(tr("episode_unavailable", lang))
        return

    chosen = variants[index]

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

    await callback.answer(tr("sending_file", lang))

    # أزرار التنقل تحت كل حلقة يشاهدها المستخدم:
    # «⬅️ الحلقة السابقة» و«الحلقة التالية ➡️» حسب موقع الحلقة الحقيقي.
    episodes = await db.get_episodes(movie_id)
    season = int(episode.get("season") or 1)
    prev_episode_id, next_episode_id = episode_nav_targets(
        episodes, season, int(episode.get("id") or 0)
    )
    nav_markup = None
    if prev_episode_id or next_episode_id:
        nav_markup = episode_nav_keyboard(
            movie_id, prev_episode_id, next_episode_id, lang
        )

    delivered = await deliver_episode(
        bot=callback.bot,
        settings=settings,
        episode=episode,
        user_id=user_id,
        lang=lang,
        db=db,
        movie=movie,
        reply_markup=nav_markup,
        reply_keyboard=episodes_reply_keyboard(lang) if nav_markup else None,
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
# 6) البحث الفوري (Inline Mode)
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
        reply_markup=main_menu_reply_keyboard(lang),
        disable_web_page_preview=True,
    )


@router.message(Command("profile"))
async def cmd_profile(message: Message, db: Database, settings: Any, lang: str) -> None:
    """عرض بطاقة الحساب (نفس زر حسابي)."""
    record = await db.get_user(message.from_user.id) or {}
    watches = int(record.get("watch_count") or 0)
    points = await db.get_points(message.from_user.id)
    referrals = await db.count_referrals(message.from_user.id)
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
    )

    await message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=profile_keyboard(lang),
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
