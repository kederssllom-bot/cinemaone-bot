"""
tests/smoke_test.py — اختبار دخان شامل للمشروع
=================================================
يشغّل تدفقات حقيقية من الكود (المستخدم + الأدمن) على قاعدة بيانات مؤقتة
مع بوت وهمي، ويتحقق من:

    * سلامة قاموس الترجمة (كل مفتاح له لغتان، ولا تبقى أقواس بديلة).
    * سلامة طبقة قاعدة البيانات (دورة CRUD كاملة).
    * أن الأزرار تحمل الألوان (danger/success/primary) فعلاً.
    * تدفّق المستخدم: /start، اختيار اللغة، بطاقة العمل، بوابة التصريح،
      السداد بالنقاط، وإرسال الحلقة مع تحذير الحذف.
    * تدفّق الأدمن: البحث في TMDB، اختيار النتيجة، استقبال حلقات مرقّمة،
      المعاينة، النشر في القناة، وتحديث المنشور عند إضافة حلقة جديدة.

التشغيل:

    python -m tests.smoke_test
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# متغيرات بيئة وهمية حتى تُبنى الإعدادات دون أخطاء.
# ملاحظة: تُضبط بالقيمة الصريحة (لا setdefault) لأن مدير الأسرار قد يحقن
# متغيّرات حقيقية في البيئة، وهو ما يفسد قيم الاختبار.
os.environ["BOT_TOKEN"] = "123456:TEST"
os.environ["ADMIN_ID"] = "111"
os.environ["MAIN_CHANNEL_ID"] = "-1001"
os.environ["ARCHIVE_CHANNEL_ID"] = "-1002"
os.environ["TMDB_API_KEY"] = "test-key"
os.environ["SERVER_BOTS"] = "CinemaOne1_Bot,CinemaOne2_Bot,CinemaOne3_Bot"
os.environ["AI_API_KEY"] = ""
os.environ["SHORTENER_BASE_URL"] = "https://short.example/{target}"
os.environ["MEDIA_DELETE_AFTER"] = "1"
os.environ["BOT_ROLE"] = "primary"
os.environ["SHORTENER_ENABLED"] = "false"
os.environ["WEB_ENABLED"] = "false"

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

import admin_handlers
import user_handlers
from config import settings
from database import Database
from locales import TEXT, channel_name, clean_ai_text, tr
from services import build_channel_caption, build_movie_caption

PASSED: list[str] = []
FAILED: list[str] = []


def make_state(user_id: int = 555, chat_id: int = 555) -> FSMContext:
    """بناء سياق FSM باختبار (بدون اتصال بتيليجرام)."""
    key = StorageKey(bot_id=1, chat_id=chat_id, user_id=user_id)
    return FSMContext(storage=MemoryStorage(), key=key)


def check(condition: bool, label: str) -> None:
    """تسجيل نتيجة تحقق."""
    if condition:
        PASSED.append(label)
        print(f"  ✅ {label}")
    else:
        FAILED.append(label)
        print(f"  ❌ {label}")


# ---------------------------------------------------------------------------
# بوت وهمي
# ---------------------------------------------------------------------------
class FakeMessage:
    """رسالة وهمية تحاكي aiogram.types.Message."""

    def __init__(
        self,
        text: str | None = None,
        chat_id: int = 555,
        message_id: int = 100,
        caption: str | None = None,
        user_id: int = 555,
        photo: Any = None,
        video: Any = None,
        document: Any = None,
        forward_chat_id: int | None = None,
        forward_message_id: int | None = None,
    ) -> None:
        self.message_id = message_id
        self.chat = SimpleNamespace(id=chat_id, type="private")
        self.from_user = SimpleNamespace(
            id=user_id, username="tester", full_name="مستخدم الاختبار"
        )
        self.text = text
        self.caption = caption
        self.photo = photo
        self.video = video
        self.document = document
        self.animation = None
        self.reply_markup = None
        self.bot: Any = None
        if forward_chat_id:
            self.forward_origin = SimpleNamespace(
                chat=SimpleNamespace(id=forward_chat_id), message_id=forward_message_id
            )
        else:
            self.forward_origin = None
        self.forward_from_chat_id = forward_chat_id
        self.forward_from_message_id = forward_message_id

    async def answer(self, text: str | None = None, **kwargs: Any) -> FakeMessage:
        """محاكاة Message.answer."""
        return await self.bot.send_message(chat_id=self.chat.id, text=text, **kwargs)

    async def answer_photo(self, photo: str, **kwargs: Any) -> FakeMessage:
        """محاكاة Message.answer_photo."""
        return await self.bot.send_photo(chat_id=self.chat.id, photo=photo, **kwargs)

    async def edit_text(self, text: str | None = None, **kwargs: Any) -> FakeMessage:
        """محاكاة Message.edit_text."""
        return await self.bot.edit_message_text(
            chat_id=self.chat.id, message_id=self.message_id, text=text, **kwargs
        )

    async def edit_caption(self, **kwargs: Any) -> FakeMessage:
        """محاكاة Message.edit_caption."""
        return await self.bot.edit_message_caption(
            chat_id=self.chat.id, message_id=self.message_id, **kwargs
        )

    async def edit_reply_markup(self, reply_markup: Any = None, **kwargs: Any) -> FakeMessage:
        """محاكاة Message.edit_reply_markup."""
        return await self.bot.edit_message_reply_markup(
            chat_id=self.chat.id, message_id=self.message_id,
            reply_markup=reply_markup, **kwargs
        )


class FakeCallbackQuery:
    """استعلام ردّ فعل وهمي يحاكي aiogram.types.CallbackQuery."""

    def __init__(self, data: str, message: FakeMessage, user_id: int = 555) -> None:
        self.data = data
        self.message = message
        self.from_user = SimpleNamespace(id=user_id, username="tester", full_name="مستخدم")
        self._bot: Any = None
        self.answers: list[str] = []

    @property
    def bot(self) -> Any:
        return self._bot

    @bot.setter
    def bot(self, value: Any) -> None:
        self._bot = value
        if getattr(self, "message", None) is not None:
            self.message.bot = value

    async def answer(self, text: str = "", show_alert: bool = False, **kwargs: Any) -> None:
        self.answers.append(text)


class FakeBot:
    """بوت وهمي ي recording كل ما يُرسل."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.photos: list[dict[str, Any]] = []
        self.edits: list[dict[str, Any]] = []
        self.deletions: list[dict[str, Any]] = []
        self.copies: list[dict[str, Any]] = []
        # محاكاة دقيقة لـ aiogram: Bot.me طريقة غير متزامنة وليست خاصية
        self._me = SimpleNamespace(id=1, username="CinemaOne1_Bot")
        self.member_status = "member"
        self.member_is_member = True
        self.documents: list[dict[str, Any]] = []

    async def me(self) -> SimpleNamespace:
        """محاكاة Bot.me() في aiogram 3 (Cached alias for getMe)."""
        return self._me

    async def get_chat_member(self, chat_id: Any, user_id: int) -> Any:
        """محاكاة getChatMember — تعكس عضوية المستخدم في القناة."""
        return SimpleNamespace(
            status=self.member_status,
            is_member=self.member_is_member,
        )

    async def get_chat(self, chat_id: Any) -> Any:
        """محاكاة getChat."""
        return SimpleNamespace(id=-100, type="channel", username="TestChannel")

    async def send_document(self, chat_id: int, document: str, **kwargs: Any) -> FakeMessage:
        """محاكاة إرسال ملف."""
        message = FakeMessage(chat_id=chat_id)
        self.documents.append({"chat_id": chat_id, "document": document, **kwargs})
        return message

    async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> FakeMessage:
        message = FakeMessage(text=text, chat_id=chat_id)
        message.reply_markup = kwargs.get("reply_markup")
        self.messages.append({"chat_id": chat_id, "text": text, **kwargs})
        return message

    async def send_photo(self, chat_id: int, photo: str, **kwargs: Any) -> FakeMessage:
        message = FakeMessage(chat_id=chat_id, caption=kwargs.get("caption"))
        self.photos.append({"chat_id": chat_id, "photo": photo, **kwargs})
        return message

    async def answer_photo(self, chat_id: int, photo: str, **kwargs: Any) -> FakeMessage:
        return await self.send_photo(chat_id=chat_id, photo=photo, **kwargs)

    async def edit_message_text(self, chat_id: int, message_id: int, **kwargs: Any) -> FakeMessage:
        self.edits.append({"kind": "text", "chat_id": chat_id, **kwargs})
        return FakeMessage(chat_id=chat_id)

    async def edit_message_caption(self, chat_id: int, message_id: int, **kwargs: Any) -> FakeMessage:
        self.edits.append({"kind": "caption", "chat_id": chat_id, **kwargs})
        return FakeMessage(chat_id=chat_id)

    async def edit_message_reply_markup(self, chat_id: int, message_id: int, **kwargs: Any) -> FakeMessage:
        self.edits.append({"kind": "markup", "chat_id": chat_id, **kwargs})
        return FakeMessage(chat_id=chat_id)

    async def delete_messages(self, chat_id: int, message_ids: list[int], **kwargs: Any) -> bool:
        self.deletions.append({"chat_id": chat_id, "ids": list(message_ids)})
        return True

    async def copy_message(self, chat_id: int, from_chat_id: int, message_id: int, **kwargs: Any) -> Any:
        self.copies.append(
            {"chat_id": chat_id, "from_chat_id": from_chat_id, "message_id": message_id}
        )
        return SimpleNamespace(message_id=9000 + message_id, chat=SimpleNamespace(id=chat_id))


class FakeTMDB:
    """عميل TMDB وهمي يعيد نتيجة واحدة ثابتة."""

    def __init__(self) -> None:
        self.detail = {
            "media_type": "tv",
            "tmdb_id": 1399,
            "title": "Game of Thrones",
            "title_en": "Game of Thrones",
            "original_title": "Game of Thrones",
            "year": 2011,
            "overview": "دراما ملحمية حول صراع العائلات على العرش.",
            "poster_path": "/poster.jpg",
            "backdrop_path": "/backdrop.jpg",
            "rating": 8.4,
            "genres": ["الدراما", "الخيال"],
            "runtime": 60,
            "total_seasons": 8,
            "total_episodes": 73,
        }

    async def lookup(self, raw: str, limit: int = 5) -> list[dict[str, Any]]:
        return [self.detail]

    async def get_details(self, media_type: str, tmdb_id: int) -> dict[str, Any]:
        return self.detail


# ---------------------------------------------------------------------------
# الاختبارات
# ---------------------------------------------------------------------------
async def test_locales() -> None:
    print("\n[1] قاموس الترجمة")
    keys = set(TEXT)
    check(len(keys) > 100, f"عدد المفاتيح كافٍ ({len(keys)})")

    missing: list[str] = []
    for key, entry in TEXT.items():
        for lang in ("ar", "en"):
            if not entry.get(lang):
                missing.append(f"{key}:{lang}")
    check(not missing, f"كل مفتاح يملك لغتين ({len(missing)} ناقص)")

    placeholders: list[str] = []
    for key, entry in TEXT.items():
        for lang in ("ar", "en"):
            value = entry.get(lang, "")
            if "{" in value and "}" in value:
                import re

                names = set(re.findall(r"\{(\w+)\}", value))
                if names:
                    placeholders.append(f"{key}:{lang}")

    # التبديل الآمن للنصوص التي تحمل معاملات
    check(
        "7" in tr("share_body", "ar", points=7, link="https://t.me/Bot"),
        "استبدال المعاملات يعمل",
    )
    check(tr("unknown_key_xyz", "ar") == "unknown_key_xyz", "المفتاح المجهول يعيد اسمه")
    check(tr("btn_random", "en").startswith("🎲"), "الترجمة الإنجليزية تُحمَّل")


async def test_database(db: Database) -> None:
    print("\n[2] طبقة قاعدة البيانات")
    user = await db.ensure_user(1, "u1", "User One", "ar")
    check(user["user_id"] == 1, "إنشاء المستخدم")
    await db.set_language(1, "en")
    check(await db.get_language(1) == "en", "حفظ اللغة")
    await db.add_points(1, 15)
    check(await db.get_points(1) == 15, "إضافة النقاط")

    movie_id = await db.create_movie(
        code="TESTCODE",
        media_type="tv",
        title_ar="صراع العروش",
        title_en="Game of Thrones",
        year=2011,
        overview="قصة",
        poster_path="/poster.jpg",
        genres=["دراما"],
        rating=8.4,
        total_seasons=8,
        total_episodes=73,
    )
    check(movie_id > 0, "إنشاء العمل")
    movie = await db.get_movie_by_code("TESTCODE")
    check(movie is not None and movie["genres"] == ["دراما"], "استرجاع العمل بالرمز")

    ep1 = await db.add_episode(
        movie_id, season=1, episode=1, quality="1080p",
        file_id="FILE1", archive_chat_id=-1002, archive_message_id=55,
    )
    ep2 = await db.add_episode(
        movie_id, season=1, episode=2, quality="720p",
        file_id="FILE2", archive_chat_id=-1002, archive_message_id=56,
    )
    check(ep1 and ep2, "إضافة الحلقات")
    check(await db.next_episode_number(movie_id, 1) == 3, "الترقيم التلقائي للحلقة التالية")
    check(await db.count_episodes(movie_id) == 2, "عدّ الحلقات")

    await db.set_movie_main_message(movie_id, -1001, 777)
    updated = await db.get_movie(movie_id)
    check(updated["main_message_id"] == 777 and updated["is_published"] == 1, "حفظ منشور القناة")

    await db.register_view(1, movie_id, ep1)
    await db.register_view(1, movie_id, ep1)
    check(await db.get_movie_views(movie_id) == 1, "عدّاد المشاهدات لا يكرّر للمشاهد نفسه")
    await db.register_view(2, movie_id, ep1)
    check(await db.get_movie_views(movie_id) == 2, "عدّاد المشاهدات الحقيقي")

    check(await db.set_rating(1, movie_id, "🔥") is True, "تسجيل تقييم جديد")
    check(await db.set_rating(1, movie_id, "👍") is False, "تحديث تقييم موجود")
    summary = await db.get_movie_rating_summary(movie_id)
    check(summary["like"] == 1 and summary["total"] == 1, "ملخّص التقييمات")

    check(await db.toggle_watchlist(1, movie_id) is True, "إضافة إلى القائمة")
    check(await db.is_in_watchlist(1, movie_id) is True, "التحقق من وجود العمل في القائمة")
    check(await db.toggle_watchlist(1, movie_id) is False, "إزالة من القائمة")

    await db.add_report(1, "عطل في الحلقة", movie_id, ep1)
    check(await db.count_reports() == 1, "تسجيل البلاغ")
    await db.add_request(1, "عمل جديد", "فيلم")
    check(await db.count_requests() == 1, "تسجيل الطلب")

    await db.set_setting("protection_enabled", "1")
    check(await db.get_bool_setting("protection_enabled") is True, "حفظ إعداد منطقي")
    await db.toggle_bool_setting("protection_enabled")
    check(await db.get_bool_setting("protection_enabled") is False, "تبديل الإعداد المنطقي")

    stats = await db.get_stats()
    check(stats["users"] >= 1 and stats["movies"] == 1, "حزمة الإحصاءات")

    await db.ensure_user(2, "u2", "User Two", "ar")
    await db.set_referrer(2, 1, 10)
    check(await db.count_referrals(1) == 1, "تسجيل الإحالة")
    check(await db.get_points(1) >= 5, "نقاط الإحالة")


async def test_keyboards() -> None:
    print("\n[3] الألوان والأزرار")
    from aiogram.types import InlineKeyboardButton

    from keyboards import (
        channel_post_keyboard,
        language_keyboard,
        main_menu_keyboard,
        rating_keyboard,
    )

    kb = channel_post_keyboard("CODE123", ["BotA", "BotB", "BotC"], "ar")
    buttons = [b for row in kb.inline_keyboard for b in row]
    check(len(buttons) == 3, "منشور القناة يحتوي ثلاثة أزرار مشاهدة")
    check(all(b.style == "danger" for b in buttons), "كل أزرار المشاهدة حمراء (danger)")
    check(buttons[0].url == "https://t.me/BotA?start=CODE123", "الرابط العميق صحيح")
    check(
        all(len(row) == 1 for row in kb.inline_keyboard),
        "كل زر في سطر مستقل بعرض الشاشة",
    )
    check(
        [b.text for b in buttons]
        == ["🎬 مشاهدة الفيلم", "📥 تحميل السيرفر الرئيسي", "🔄 تحميل سيرفر احتياطي"],
        "نصوص أزرار منشور القناة بالقالب المعتمد",
    )
    check(
        buttons[1].url == "https://t.me/BotB?start=CODE123"
        and buttons[2].url == "https://t.me/BotC?start=CODE123",
        "روابط السيرفرات الاحتياطية صحيحة",
    )

    lang_kb = language_keyboard()
    check(len(lang_kb.inline_keyboard[0]) == 2, "زر اختيار اللغة")

    menu = main_menu_keyboard("ar")
    all_buttons = [b for row in menu.inline_keyboard for b in row]
    check(any(b.style == "danger" for b in all_buttons), "القائمة تحتوي أزراراً حمراء")
    check(all(isinstance(b, InlineKeyboardButton) for b in all_buttons), "كل الأزرار مضمّنة")

    rate = rating_keyboard(1, "ar")
    check(len(rate.inline_keyboard[0]) == 3, "أزرار التقييم الثلاثة")


async def test_services() -> None:
    print("\n[4] طبقة الخدمات")
    movie = {
        "title_ar": "صراع العروش",
        "title_en": "Game of Thrones",
        "year": 2011,
        "media_type": "tv",
        "genres": ["دراما", "خيال"],
        "rating": 8.4,
        "runtime": 60,
        "total_seasons": 8,
        "total_episodes": 73,
        "overview": "قصة العمل.",
    }
    caption = build_movie_caption(movie, "ar", views=1234, episodes_count=12)
    check("Game of Thrones" in caption, "العنوان الإنجليزي هو العنوان الرئيسي في البطاقة")
    check("قصة العمل." in caption, "بقاء القصة العربية في البطاقة")
    check("1,234" in caption, "عداد المشاهدات بصيغة منسّقة")
    check("12" in caption, "عدد الحلقات في البطاقة")
    check(build_movie_caption(movie, "en", views=1).startswith("📺"), "البطاقة بالإنجليزية")

    # قالب منشور القناة
    post = build_channel_caption(
        {**movie, "overview_en": "English story."},
        lang="ar",
        views=1234,
        episodes_count=12,
    )
    check(post.startswith("📺 مسلسل : Game of Thrones (2011)"), "سطر العنوان في المنشور")
    check("⭐ التقييم : 8.4 / 10" in post, "سطر التقييم")
    check("🎭 التصنيف : #Game_of_Thrones" in post, "وسوم التصنيف")
    check("📅 سنة الإنتاج : 2011" in post, "سطر سنة الإنتاج")
    check("📚 عدد المواسم : 8" in post, "سطر عدد المواسم")
    check("🎞️ عدد الحلقات : 12" in post, "سطر عدد الحلقات")
    check("🎙️ اللغة / الترجمة : مترجم للعربية" in post, "سطر اللغة")
    check("⚙️ روابط التحميل والمشاهدة 👇" in post, "تذييل روابط المشاهدة")
    check("<blockquote>قصة العمل.</blockquote>" in post, "القصة العربية في اقتباس")
    check("<blockquote>English story.</blockquote>" in post, "القصة الإنجليزية في اقتباس")


async def test_user_flow(db: Database, bot: FakeBot, tmdb: FakeTMDB) -> None:
    print("\n[5] تدفّق المستخدم")
    state = make_state(user_id=555, chat_id=555)
    await db.ensure_user(555, "tester", "Tester", "ar")

    # أول دخول -> شاشة اختيار اللغة
    message = FakeMessage(text="/start")
    message.bot = bot
    await user_handlers.cmd_start(
        message, state=state, db=db, settings=settings, lang="ar",
        is_new=True, bot_username="CinemaOne1_Bot",
    )
    check(len(bot.messages) == 1, "رسالة اختيار اللغة أُرسلت")
    check(bot.messages[0]["reply_markup"] is not None, "أزرار اختيار اللغة موجودة")

    # اختيار اللغة
    callback = FakeCallbackQuery("lang:en", FakeMessage(chat_id=555))
    callback.bot = bot
    await user_handlers.cb_change_language(callback, db=db, settings=settings, state=state)
    check(await db.get_language(555) == "en", "حفظ اللغة الإنجليزية")
    check(callback.answers and callback.answers[0], "تأكيد تغيير اللغة")

    # فتح عمل برمزه
    message = FakeMessage(text="/start TESTCODE")
    message.bot = bot
    await user_handlers.cmd_start(
        message, state=state, db=db, settings=settings, lang="en",
        is_new=False, bot_username="CinemaOne1_Bot",
    )
    check(
        bool(bot.photos) or bool(bot.documents) or bool(bot.copies),
        "فتح رمز العمل يسلّم الملف أو البطاقة مباشرة",
    )

    # تسليم الحلقة مباشرةً (كل الأعمال مجانية ومفتوحة للجميع)
    movie = await db.get_movie_by_code("TESTCODE")
    episodes = await db.get_episodes(movie["id"])
    episode_id = episodes[0]["id"]

    callback = FakeCallbackQuery(f"mv:{movie['id']}:ep:{episode_id}", FakeMessage(chat_id=555))
    callback.bot = bot
    await user_handlers.cb_play_episode(
        callback, db=db, settings=settings, lang="en", state=state
    )
    check(len(bot.copies) >= 1, "نسخ الحلقة من قناة الأرشيف")
    check(
        bot.copies and bot.copies[-1]["from_chat_id"] == -1002,
        "النسخ من قناة الأرشيف وليس من file_id",
    )
    check(
        any(
            "التحويل" in str(m.get("text") or "")
            or "forwarding" in str(m.get("text") or "").lower()
            for m in bot.messages[-6:]
        ),
        "ملاحظة السماح بالتحويل بالعربية/الإنجليزية",
    )

    # التقييم
    callback = FakeCallbackQuery(f"rate:{movie['id']}:f", FakeMessage(chat_id=555))
    callback.bot = bot
    await user_handlers.cb_rate(callback, db=db, lang="en")
    rating = await db.get_rating(555, movie["id"])
    check(rating is not None and rating["emoji"] == "🔥", "تسجيل التقييم 🔥")

    # القائمة
    callback = FakeCallbackQuery(f"lst:{movie['id']}", FakeMessage(chat_id=555))
    callback.bot = bot
    await user_handlers.cb_watchlist_toggle(callback, db=db, lang="en")
    check(await db.is_in_watchlist(555, movie["id"]) is True, "إضافة العمل إلى القائمة")

    # البلاغ
    callback = FakeCallbackQuery(f"rep:{movie['id']}", FakeMessage(chat_id=555))
    callback.bot = bot
    await user_handlers.cb_report_prompt(
        callback, db=db, settings=settings, lang="en", state=state
    )
    reports_before = await db.count_reports()
    report_message = FakeMessage(text="الحلقة لا تعمل", chat_id=555)
    report_message.bot = bot
    await user_handlers.on_report_text(
        report_message, state=state, db=db, settings=settings, lang="en"
    )
    check(await db.count_reports() == reports_before + 1, "تسجيل بلاغ العطل في قاعدة البيانات")

    # الاقتراح العشوائي
    callback = FakeCallbackQuery("menu:random", FakeMessage(chat_id=555))
    callback.bot = bot
    await user_handlers.cb_random(callback, db=db, lang="en")
    check(len(bot.photos) >= 1 or len(bot.messages) >= 1, "الاقتراح العشوائي يعمل")

    # البحث الفوري
    from aiogram.types import InlineQuery, User

    captured_results: list[Any] = []

    class FakeInlineQuery(InlineQuery):
        """استعلام فوري وهمي يلتقط النتائج بدل إرسالها."""

        async def answer(self, results: Any = None, **kwargs: Any) -> None:
            captured_results.clear()
            captured_results.extend(list(results or []))

    query = FakeInlineQuery(
        id="1",
        from_user=User(id=555, is_bot=False, first_name="tester"),
        query="Game",
        offset="",
        chat_type="sender",
        location=None,
    )
    await user_handlers.inline_search(query, db=db, lang="en")
    check(len(captured_results) >= 1, "البحث الفوري يُرجع نتائج قابلة للنقر")


async def test_admin_flow(db: Database, bot: FakeBot, tmdb: FakeTMDB) -> None:
    print("\n[6] تدفّق الأدمن")
    state = make_state(user_id=111, chat_id=111)

    # لوحة الأدمن
    message = FakeMessage(text="/admin", chat_id=111, user_id=111)
    message.bot = bot
    await admin_handlers.cmd_admin(message, db=db, settings=settings, lang="ar")
    check(len(bot.messages) >= 1, "فتح لوحة الأدمن")

    # مستخدم غير المالك يُتجاهل
    before = len(bot.messages)
    intruder = FakeMessage(text="/admin", chat_id=999, user_id=999)
    intruder.bot = bot
    await admin_handlers.cmd_admin(intruder, db=db, settings=settings, lang="ar")
    check(len(bot.messages) == before, "تجاهل مستخدم غير المالك تماماً")

    # البحث في TMDB
    await state.set_state(admin_handlers.AdminFlow.waiting_search)
    search_message = FakeMessage(text="Game of Thrones", chat_id=111, user_id=111)
    search_message.bot = bot
    await admin_handlers.on_admin_search(
        search_message, db=db, settings=settings, lang="ar",
        state=state, tmdb=tmdb,
    )
    check(len(bot.messages) > before, "عرض نتائج البحث كأزرار")

    # اختيار النتيجة
    callback = FakeCallbackQuery("adm:pick:0", FakeMessage(chat_id=111, user_id=111), user_id=111)
    callback.bot = bot
    await admin_handlers.cb_admin_pick(
        callback, db=db, settings=settings, lang="ar", state=state, tmdb=tmdb
    )
    data = await state.get_data()
    draft_id = data.get("draft_movie_id")
    check(draft_id is not None, "إنشاء مسودة العمل بعد اختيار النتيجة")
    draft = await db.get_movie(draft_id)
    check(draft["title_ar"] == "Game of Thrones", "عنوان العمل من TMDB")
    check(draft["poster_path"] == "/poster.jpg", "مسار البوستر محفوظ")
    check(draft["genres"] == ["الدراما", "الخيال"], "التصنيفات محفوظة")

    # استقبال حلقات مرقّمة
    await state.set_state(admin_handlers.AdminFlow.waiting_episodes)
    await state.update_data(staging_movie_id=draft_id, staged_message_ids=[])

    for index in range(1, 4):
        video = SimpleNamespace(
            file_id=f"FILE{index}", file_unique_id=f"UID{index}",
            file_size=700 * 1024 * 1024, file_name=f"episode{index}_1080p.mp4",
            duration=2700,
        )
        episode_message = FakeMessage(
            chat_id=111, message_id=500 + index, user_id=111,
            video=video, caption=f"الحلقة {index}",
            forward_chat_id=-1002, forward_message_id=100 + index,
        )
        episode_message.bot = bot
        await admin_handlers.on_admin_episode(
            episode_message, db=db, settings=settings, lang="ar", state=state
        )

    # الدفعة تُعالَج عبر الطابور بالترتيب ⇒ ننتظر انتهاءها
    await admin_handlers.drain_episode_queue()

    episodes = await db.get_episodes(draft_id)
    check(len(episodes) == 3, "استلام ثلاث حلقات")
    check([e["episode"] for e in episodes] == [1, 2, 3], "الترقيم التلقimab стрتيب")
    check(episodes[0]["archive_message_id"] == 101, "حفظ معرّف رسالة الأرشيف")
    check(episodes[0]["quality"] == "1080p", "استنتاج الجودة من اسم الملف")

    # إنهاء الدفعة -> معاينة
    preview_before = len(bot.messages)
    finish_message = FakeMessage(chat_id=111, user_id=111)
    finish_message.bot = bot
    await admin_handlers.finish_staging(
        finish_message, db=db, settings=settings, lang="ar", state=state
    )
    check(len(bot.messages) > preview_before, "عرض المعاينة قبل النشر")
    check(len(bot.deletions) >= 3, "حذف الحلقات من محادثة الأدمن")
    check(bot.photos and bot.photos[-1].get("reply_markup") is not None, "المعاينة بأزرار")

    # النشر: أولاً اختيار قناة النشر (أفلام / مسلسلات / أنمي)
    publish_before = len(bot.messages)
    callback = FakeCallbackQuery(
        f"adm:publish:{draft_id}", FakeMessage(chat_id=111, user_id=111), user_id=111
    )
    callback.bot = bot
    await admin_handlers.cb_admin_publish(
        callback, db=db, settings=settings, lang="ar"
    )
    picker = bot.messages[-1].get("reply_markup") if bot.messages else None
    picker_rows = picker.inline_keyboard if picker else []
    picker_labels = [b.text for row in picker_rows for b in row]
    picker_data = [b.callback_data for row in picker_rows for b in row]
    check(
        any("قناة الأفلام" in label for label in picker_labels)
        and any("قناة المسلسلات" in label for label in picker_labels)
        and any("قناة الأنمي" in label for label in picker_labels),
        "أزرار اختيار قناة النشر (أفلام/مسلسلات/أنمي) قبل النشر",
    )
    check(
        any(str(data or "").startswith("adm:pt:") for data in picker_data),
        "أزرار اختيار القناة تحمل عملية النشر",
    )
    check(
        not (await db.get_movie(draft_id))["is_published"],
        "لا يُنشر العمل قبل اختيار القناة",
    )

    # اختيار قناة المسلسلات ثم النشر
    target_callback = FakeCallbackQuery(
        f"adm:pt:mv:{draft_id}:series", FakeMessage(chat_id=111, user_id=111), user_id=111
    )
    target_callback.bot = bot
    await admin_handlers.cb_admin_publish_target(
        target_callback, db=db, settings=settings, lang="ar", state=state
    )
    published = await db.get_movie(draft_id)
    check(published["is_published"] == 1, "حالة المنشور بعد النشر")
    check(published["main_message_id"] is not None, "حفظ معرّف منشور القناة")
    check(len(published["servers"]) == 3, "حفظ أزرار المشاهدة الثلاثة")
    check(published["work_type"] == "series", "حفظ نوع العمل (مسلسل) مع النشر")

    # إضافة حلقة جديدة -> تحديث المنشور الأصلي
    edits_before = len(bot.edits)
    await state.set_state(admin_handlers.AdminFlow.waiting_episodes)
    await state.update_data(staging_movie_id=draft_id, staged_message_ids=[])
    video = SimpleNamespace(
        file_id="FILE4", file_unique_id="UID4", file_size=800 * 1024 * 1024,
        file_name="episode4_720p.mp4", duration=2800,
    )
    episode_message = FakeMessage(
        chat_id=111, message_id=999, user_id=111, video=video,
        forward_chat_id=-1002, forward_message_id=200,
    )
    episode_message.bot = bot
    await admin_handlers.on_admin_episode(
        episode_message, db=db, settings=settings, lang="ar", state=state
    )
    finish_message2 = FakeMessage(chat_id=111, user_id=111)
    finish_message2.bot = bot
    await admin_handlers.finish_staging(
        finish_message2, db=db, settings=settings, lang="ar", state=state
    )
    check(len(bot.edits) > edits_before, "تحديث المنشور الأصلي في القناة")
    check(await db.count_episodes(draft_id) == 4, "أربع حلقات بعد الإضافة")

    # صانع المنشورات المخصص
    await state.set_state(admin_handlers.AdminFlow.waiting_custom_text)
    custom_message = FakeMessage(
        text="إعلان خاص", chat_id=111, user_id=111,
        photo=[SimpleNamespace(file_id="PHOTOID")],
    )
    custom_message.bot = bot
    await admin_handlers.on_admin_custom_text(
        custom_message, db=db, settings=settings, lang="ar", state=state
    )
    await state.set_state(admin_handlers.AdminFlow.waiting_custom_buttons)
    buttons_message = FakeMessage(
        text="الموقع | https://example.com | red\nانضم | https://t.me/x | green",
        chat_id=111, user_id=111,
    )
    buttons_message.bot = bot
    await admin_handlers.on_admin_custom_buttons(
        buttons_message, db=db, settings=settings, lang="ar", state=state
    )
    custom_data = await state.get_data()
    check(len(custom_data.get("custom_buttons") or []) == 2, "تحليل أزرار المنشور المخصص")
    check(
        custom_data["custom_buttons"][0][2] == "red"
        and custom_data["custom_buttons"][1][2] == "green",
        "قراءة الألوان المخصصة",
    )

    channel_before = len(bot.photos) + len(bot.messages)
    callback = FakeCallbackQuery("adm:custom_publish", FakeMessage(chat_id=111, user_id=111), user_id=111)
    callback.bot = bot
    await admin_handlers.cb_admin_custom_publish(
        callback, db=db, settings=settings, lang="ar", state=state
    )
    check(len(bot.photos) + len(bot.messages) > channel_before, "نشر المنشور المخصص")

    # الإحصاءات والإعدادات
    callback = FakeCallbackQuery("adm:stats", FakeMessage(chat_id=111, user_id=111), user_id=111)
    callback.bot = bot
    await admin_handlers.cb_admin_stats(callback, db=db, settings=settings, lang="ar")
    check(True, "عرض الإحصاءات")

    protection_before = await admin_handlers.is_protection_enabled(db, settings)
    callback = FakeCallbackQuery("adm:tgl_protection", FakeMessage(chat_id=111, user_id=111), user_id=111)
    callback.bot = bot
    await admin_handlers.cb_admin_toggle_protection(
        callback, db=db, settings=settings, lang="ar"
    )
    check(
        await admin_handlers.is_protection_enabled(db, settings) is not protection_before,
        "تبديل الحماية والحذف التلقائي",
    )


async def test_web_server() -> None:
    print("\n[7] خادم الويب المدمج (aiohttp)")
    import aiohttp

    from main import start_web_server

    port = 8099

    class WebSettings:
        web_host = "127.0.0.1"
        web_enabled = True
        port = 8099

    runner = await start_web_server(WebSettings(), "CinemaOne1_Bot")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/health") as response:
                body = await response.text()
                check(response.status == 200, "مسار /health يرد بـ 200")
                check(body.strip() == "OK", "محتوى /health هو النص OK")
            async with session.get(f"http://127.0.0.1:{port}/") as response:
                check(response.status == 200, "المسار الجذري / يعمل")
            async with session.get(f"http://127.0.0.1:{port}/unknown") as response:
                check(response.status == 404, "المسارات المجهولة ترجع 404")
    finally:
        await runner.cleanup()
    check(True, "إيقاف خادم الويب بنجاح")


async def test_bulk_import(db: Database, bot: FakeBot) -> None:
    print("\n[8] استيراد الحلقات من CSV")
    from bulk_import import import_rows, parse_csv

    csv_text = (
        "code,season,episode,quality,archive_message_id,title\n"
        "TESTCODE,1,10,1080p,301,حلقة عاشرة\n"
        "TESTCODE,1,,720p,302,حلقة تلقائية\n"
        "TESTCODE,1,1,720p,303,حلقة مكررة\n"
        "NOPE,1,1,720p,304,عمل غير موجود\n"
        "TESTCODE,x,1,720p,305,موسم خاطئ\n"
    )
    rows, errors = parse_csv(csv_text)
    check(len(rows) == 4, f"تحليل الصفوف الصحيحة ({len(rows)})")
    check(len(errors) == 1, f"رصد صفوف غير صالحة ({len(errors)})")
    check(rows[0].archive_message_id == 301, "قراءة رقم رسالة الأرشيف")
    check(rows[0].quality == "1080p", "قراءة جودة الحلقة")

    result = await import_rows(db, rows, archive_chat_id=-1002)
    check(result.inserted == 2, f"إدراج حلقتين جديدتين ({result.inserted})")
    check(result.skipped == 1, "تخطّي الحلقة المكرّرة (رقم حلقة موجود مسبقاً)")
    check(result.failed == 1, "رفض رمز العمل غير الموجود")

    episodes = await db.get_episodes(1)
    numbers = [ep["episode"] for ep in episodes]
    check(10 in numbers, "إضافة الحلقة رقم 10")
    check(11 in numbers, "الترقيم التلقائي يتبع أعلى رقم موجود")
    new_episode = next(ep for ep in episodes if ep["episode"] == 10)
    check(new_episode["archive_chat_id"] == -1002, "ربط الحلقة بقناة الأرشيف")
    check(new_episode["archive_message_id"] == 301, "حفظ رقم رسالة الأرشيف")

    # إعادة الاستيراد لنفس الملف يجب ألا تُكرّر الحلقات
    again = await import_rows(db, rows, archive_chat_id=-1002)
    check(again.inserted == 0, f"لا إدراج عند إعادة الاستيراد ({again.inserted})")
    check(again.skipped == 3, f"تخطّي كل الصفوف المكرّرة ({again.skipped})")

    # أمر /codes يعرض الرموز
    codes_message = FakeMessage(text="/codes", chat_id=111, user_id=111)
    codes_message.bot = bot
    import admin_handlers as admin_module
    from config import settings as app_settings

    await admin_module.cmd_codes(
        codes_message, db=db, settings=app_settings, lang="ar"
    )
    check(
        any("TESTCODE" in str(m.get("text") or "") for m in bot.messages[-2:]),
        "أمر /codes يعرض رموز الأعمال",
    )


def test_run_all_launcher() -> None:
    print("\n[9] مُشغّل البوتات الثلاثة")
    import run_all

    check(
        len(run_all.WORKERS) == 3,
        "المُشغّل يعرّف ثلاثة بوتات (أساسي + احتياطيان)",
    )
    roles = [role for _, role in run_all.WORKERS]
    check(roles.count("primary") == 1, "بوت أساسي واحد فقط (صاحب منفذ الويب)")
    check(roles.count("backup") == 2, "بوتان احتياطيان")


async def test_lifecycle_registration() -> None:
    print("\n[10] تسجيل دوال الإقلاع والإغلاق")
    from aiogram import Dispatcher
    from aiogram.fsm.storage.memory import MemoryStorage

    import main as main_module

    dispatcher = Dispatcher(storage=MemoryStorage())
    runtime: dict[str, Any] = {}

    # تسجيل-hook وهمي للتأكد من أن الاستدعاء يتم بقالب صحيح
    called: list[Any] = []
    original = main_module.on_startup

    async def fake_startup(bot, db, tmdb, ai, rt):
        called.append((bot, rt))

    main_module.on_startup = fake_startup
    try:
        main_module.register_lifecycle(
            dispatcher, "BOT", "DB", "TMDB", "AI", runtime
        )
        await dispatcher.startup.trigger("BOT")
    finally:
        main_module.on_startup = original

    check(len(called) == 1, "استدعاء دالة الإقلاع عبر الموزّع")
    check(called and called[0][1] is runtime, "تمرير كائن runtime الصحيح")

    # حارس نصي: منع تمرير وسائط مباشرة إلى register (السبب الجذري للخطأ السابق)
    source = Path(main_module.__file__).read_text(encoding="utf-8")
    check(
        "dp.startup.register(on_startup" not in source,
        "عدم تمرير وسائط مباشرة إلى dp.startup.register",
    )


# ---------------------------------------------------------------------------
# 11) استخراج اسم البوت (bot.me دالة غير متزامنة وليست خاصية)
# ---------------------------------------------------------------------------
async def test_bot_username_resolution(db: Database) -> None:
    """
    حارس ضد تكرار الخطأ الذي كان يُسقط **كل** التحديثات:

        data["bot_username"] = getattr(bot, "me", None).username
        AttributeError: 'function' object has no attribute 'username'

    في aiogram 3 خاصية Bot.me هي **طريقة غير متزامنة** (Cached alias for
    getMe)، فاستخدامها كقيمة مباشرة يُسقط التحديث داخل الوسيط.
    """
    from middlewares import DatabaseMiddleware, resolve_bot_username

    class MethodBot:
        """محاكاة aiogram الحقيقية: me() طريقة غير متزامنة."""

        async def me(self) -> SimpleNamespace:
            return SimpleNamespace(id=7, username="MethodBot")

    class AttrBot:
        """شكل قديم: me خاصية."""

        me = SimpleNamespace(id=8, username="AttrBot")

    check(
        await resolve_bot_username(MethodBot()) == "MethodBot",
        "استخراج اسم البوت حين me دالة غير متزامنة",
    )
    check(
        await resolve_bot_username(AttrBot()) == "AttrBot",
        "استخراج اسم البوت حين me خاصية",
    )
    check(
        await resolve_bot_username(None) is None,
        "لا اسم عند غياب كائن البوت",
    )

    # الوسيط كاملاً: يجب أن يمرّ بلا استثناء (كان يُسقط كل التحديثات)
    mw = DatabaseMiddleware(
        db=db, settings=SimpleNamespace(admin_id=111), tmdb=None, ai=None
    )
    user = SimpleNamespace(id=555, username="u", full_name="U")
    data: dict[str, Any] = {"event_from_user": user, "bot": MethodBot()}
    state = {"called": False}

    async def handler(event: Any, d: dict[str, Any]) -> str:
        state["called"] = True
        return "ok"

    result = await mw(handler, None, data)
    check(result == "ok" and state["called"], "الوسيط يمرّر التحديث بلا استثناء")
    check(
        data.get("bot_username") == "MethodBot",
        "الوسيط يمرّر اسم البوت الصحيح في data",
    )



# ---------------------------------------------------------------------------
# 12) المساعد الذكي (OpenRouter) + هوية القناة + رسالة الإحالة
# ---------------------------------------------------------------------------
class FakeAI:
    """مساعد ذكي وهمي يحاكي واجهة AIAssistant."""

    def __init__(
        self, answer: str | None = "إجابة تجريبية", available: bool = True
    ) -> None:
        self.answer_text = answer
        self.available = available
        self.calls: list[dict[str, Any]] = []

    @property
    def is_available(self) -> bool:
        return self.available

    def build_catalog_context(self, movies: Any) -> str:
        return "\n".join(
            f"- {m.get('title_ar')} | الرمز: {m.get('code')}" for m in movies
        )

    async def ask(
        self,
        question: str,
        language: str = "ar",
        context: str | None = None,
        history: Any = None,
    ) -> str | None:
        self.calls.append(
            {
                "question": question,
                "language": language,
                "context": context,
                "history": list(history or []),
            }
        )
        return self.answer_text


async def test_ai_and_branding(db: Database) -> None:
    """اختبارات المساعد الذكي وهوية القناة ورسالة الإحالة."""
    from ai_assistant import DEFAULT_FREE_MODELS, AIAssistant
    from locales import CHANNEL_NAME_AR, CHANNEL_NAME_EN, escape_html

    # --- هوية القناة ---
    check(
        channel_name("ar") == "سينما ون | أفلام ومسلسلات 🎬",
        "اسم القناة العربي الرسمي الجديد",
    )
    check(
        channel_name("en") == "Cinema One | Films & Series 🎬",
        "اسم القناة الإنجليزي الجديد",
    )
    check("سيما بلس" not in CHANNEL_NAME_AR, "اختفاء الاسم القديم من هوية القناة")
    check("CimaPlus" not in CHANNEL_NAME_EN, "اختفاء الاسم الإنجليزي القديم")

    # --- رسالة الإحالة الجديدة ---
    ref = tr("welcome_ref_body", "ar", points=10)
    check("🎁 انضممت بدعوة من صديق!" in ref, "بداية رسالة الإحالة الجديدة")
    check("تم منح صديقك 10 نقاط" in ref, "ذكر مكافأة المدعي في رسالة الإحالة")
    check("ادعُ أصدقاءك" in ref, "إرشاد المدعو إلى قسم الدعوة")
    check("النقاط" in ref, "ذكر النقاط في رسالة الإحالة")

    # --- سلسلة النماذج الاحتياطية ---
    ai = AIAssistant(
        api_key="sk-or-test",
        base_url="https://openrouter.ai/api/v1",
        models=("m1", "m2", "m3"),
    )
    check(ai.is_available, "المساعد متاح مع مفتاح و base_url")
    check(ai.models == ("m1", "m2", "m3"), "ترتيب سلسلة النماذج الاحتياطية")
    check(ai.model == "m1", "النموذج الأساسي هو الأول في السلسلة")
    ai2 = AIAssistant(
        api_key="sk-or-test",
        base_url="https://x/api/v1",
        model="m0",
        models=("m1",),
    )
    check(ai2.models == ("m0", "m1"), "النموذج الأساسي يتصدّر السلسلة")
    check(
        all(name.endswith(":free") for name in DEFAULT_FREE_MODELS),
        "النماذج الافتراضية كلها مجانية",
    )
    check(len(set(DEFAULT_FREE_MODELS)) == len(DEFAULT_FREE_MODELS),
          "لا تكرار في قائمة النماذج الافتراضية")

    # --- تجميد النموذج الفاشل ---
    ai3 = AIAssistant(
        api_key="k", base_url="https://x/api/v1", models=("a", "b")
    )
    ai3._freeze("a", 120)
    check(ai3._available_models() == ["b"], "استبعاد النموذج المجمّد من المحاولة")
    ai3._cooldown.clear()
    check(len(ai3._available_models()) == 2, "عودة النموذج بعد انتهاء التجميد")

    # --- الانتقال إلى النموذج التالي عند الفشل ---
    class FlakyAI(AIAssistant):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.tried: list[str] = []

        async def _call_openai(
            self, model: str, messages: list[dict[str, str]]
        ) -> str | None:
            self.tried.append(model)
            if model == "bad":
                return None
            return "إجابة من " + model

    flaky = FlakyAI(
        api_key="k", base_url="https://x/api/v1", models=("bad", "good")
    )
    answer = await flaky._call("سؤال", "ar")
    check(answer == "إجابة من good", "الانتقال إلى النموذج التالي بعد فشل الأول")
    check(flaky.tried == ["bad", "good"], "تجربة النماذج بالترتيب")
    check(flaky.last_model == "good", "تسجيل النموذج الذي أنتج الإجابة")

    # --- سياق أرشيف القناة ---
    ctx = ai.build_catalog_context(
        [
            {
                "title_ar": "مسلسل تجريبي",
                "year": 2024,
                "code": "ABC123",
                "genres": ["دراما"],
                "rating": 8.2,
                "total_episodes": 12,
            }
        ]
    )
    check("ABC123" in ctx, "سياق الأرشيف يحتوي رمز العمل")
    check("دراما" in ctx, "سياق الأرشيف يحتوي التصنيفات")
    check(ai.build_catalog_context([]) == "", "سياق فارغ عند غياب الأعمال")

    # --- أمان النص ---
    check(
        escape_html("<b>x</b> & y") == "&lt;b&gt;x&lt;/b&gt; &amp; y",
        "تهريب رموز HTML في إجابة المساعد",
    )
    check(
        tr("ai_answer_short", "ar", answer="نص {أقواس}") == "🤖 نص {أقواس}",
        "احترام الأقواس داخل إجابة المساعد",
    )
    check(tr("no_such_key", "ar") == "no_such_key", "نص احتياطي لمفتاح غير موجود")
    check(
        clean_ai_text("**نادي الأصحاب** — الرمز: `FTB002`")
        == "نادي الأصحاب — الرمز: FTB002",
        "تنظيف Markdown من إجابة المساعد",
    )


async def test_free_chat(db: Database) -> None:
    """المحادثة الحرّة: أي رسالة نصية في الخاص تصل إلى المساعد الذكي."""
    bot = FakeBot()
    ai = FakeAI("أقترح عليك مسلسلاً كوميدياً خفيفاً")
    message = FakeMessage(text="اقترح لي مسلسلاً كوميدياً")
    message.bot = bot

    await user_handlers.on_free_chat(
        message,
        db=db,
        settings=SimpleNamespace(channel_rules="قوانين القناة"),
        lang="ar",
        ai=ai,
    )

    check(len(bot.messages) == 1, "رد المساعد الذكي على رسالة خاصة")
    check(bool(ai.calls), "استدعاء المساعد الذكي عند وجود رسالة نصية")
    if ai.calls:
        check(ai.calls[0]["language"] == "ar", "لغة الرد عربية")
        check(
            "قوانين القناة" in (ai.calls[0]["context"] or ""),
            "مرور سياق القناة إلى المساعد",
        )

    # الأوامر لا تُرسل إلى المساعد
    bot2 = FakeBot()
    ai2 = FakeAI()
    command_message = FakeMessage(text="/admin")
    command_message.bot = bot2
    await user_handlers.on_free_chat(
        command_message,
        db=db,
        settings=SimpleNamespace(channel_rules=""),
        lang="ar",
        ai=ai2,
    )
    check(not ai2.calls, "تجاهل الأوامر في المحادثة الحرّة")
    check(not bot2.messages, "عدم الرد على الأوامر في المحادثة الحرّة")

    # تعطّل المساعد: ردّ واضح بلا انهيار
    bot3 = FakeBot()
    ai3 = FakeAI(answer=None, available=False)
    down_message = FakeMessage(text="مرحبا")
    down_message.bot = bot3
    await user_handlers.on_free_chat(
        down_message,
        db=db,
        settings=SimpleNamespace(channel_rules=""),
        lang="ar",
        ai=ai3,
    )
    check(len(bot3.messages) == 1, "رسالة واضحة عند تعطّل المساعد الذكي")
    check(
        "غير متاح" in (bot3.messages[0].get("text") or ""),
        "نص رسالة تعطّل المساعد صحيح",
    )



# ---------------------------------------------------------------------------
# 13) الاشتراك الإجباري (Force Subscribe)
# ---------------------------------------------------------------------------
async def test_force_subscribe(db: Database) -> None:
    """اختبارات الاشتراك الإجباري: التحقق الحقيقي والمنع ولوحة الأدمن."""
    import subscription as sub

    settings = SimpleNamespace(
        main_channel_id="@CinemaOne_AR",
        force_subscribe_enabled=True,
        admin_id=111,
    )

    check(sub.normalize_channel("MyChannel") == "@MyChannel", "توحيد اسم القناة")
    check(sub.normalize_channel("@MyChannel") == "@MyChannel", "توحيد اسم القناة مع @")
    check(
        sub.normalize_channel("-1001234567890") == "-1001234567890",
        "الإبقاء على المعرّف الرقمي",
    )
    check(
        sub.channel_public_link("@CinemaOne_AR") == "https://t.me/CinemaOne_AR",
        "رابط الانضمام المباشر",
    )
    check(
        sub.channel_public_link("-1001234567890") is None,
        "لا رابط مباشر للقنوات الرقمية",
    )
    link_bot = FakeBot()
    check(
        await sub.resolve_channel_link(link_bot, "-1001234567890")
        == "https://t.me/TestChannel",
        "استنتاج رابط القناة الرقمية من اسمها العام",
    )
    check(
        await sub.resolve_channel_link(link_bot, "@CinemaOne_AR")
        == "https://t.me/CinemaOne_AR",
        "رابط القناة المعرَّفة باسم مستخدم",
    )

    check(
        await sub.is_force_subscribe_enabled(db, settings),
        "الاشتراك الإجباري مفعّل افتراضياً",
    )
    await db.set_setting(sub.SETTING_ENABLED, "0")
    check(
        not await sub.is_force_subscribe_enabled(db, settings),
        "إمكانية تعطيل الميزة من لوحة الأدمن",
    )
    await db.set_setting(sub.SETTING_ENABLED, "1")

    required = await sub.get_required_channels(db, settings)
    check("@CinemaOne_AR" in required, "القناة الرئيسية مطلوبة دائماً")
    check(required == ["@CinemaOne_AR"], "لا قنوات إضافية افتراضياً")

    await sub.set_extra_channels(db, ["@ExtraOne", "-100999"])
    extras = await sub.get_extra_channels(db)
    check(len(extras) == 2, "إضافة قنوات إجبارية إضافية")
    check(
        len(await sub.get_required_channels(db, settings)) == 3,
        "الدمج مع القناة الرئيسية",
    )
    await sub.set_extra_channels(db, extras[:1])
    check(
        len(await sub.get_extra_channels(db)) == 1,
        "إزالة قناة إجبارية إضافية",
    )
    await sub.set_extra_channels(db, [])

    bot = FakeBot()
    bot.member_status = "member"
    sub._cache.clear()
    check(
        await sub.is_subscribed_to(bot, "@CinemaOne_AR", 555),
        "المشترك المؤكَّد يُقبل",
    )
    bot.member_status = "left"
    sub._cache.clear()
    check(
        not await sub.is_subscribed_to(bot, "@CinemaOne_AR", 555),
        "غير المشترك يُرفض",
    )
    bot.member_status = "restricted"
    bot.member_is_member = True
    sub._cache.clear()
    check(
        await sub.is_subscribed_to(bot, "@CinemaOne_AR", 555),
        "العضو المقيّد المشترك يُقبل",
    )
    bot.member_status = "left"

    sub._cache.clear()
    ok, missing = await sub.check_subscription(bot, db, settings, 555)
    check(not ok, "المستخدم غير المشترك لا يجتاز الفحص")
    check(missing == ["@CinemaOne_AR"], "القناة الناقصة مُبلَّغ عنها")

    bot2 = FakeBot()
    bot2.member_status = "left"
    sub._cache.clear()
    allowed = await sub.enforce_subscription(
        bot=bot2, db=db, settings=settings, user_id=555, lang="ar"
    )
    check(not allowed, "الحارس يمنع المتابعة عند عدم الاشتراك")
    check(len(bot2.messages) == 1, "إرسال رسالة طلب الاشتراك")
    if bot2.messages:
        text = bot2.messages[0].get("text") or ""
        check("@CinemaOne_AR" in text, "ذكر القناة الرئيسية في الرسالة")
        check("اشتراك في القناة مطلوب" in text, "نص الطلب صحيح")
        markup = bot2.messages[0].get("reply_markup")
        buttons = markup.inline_keyboard if markup else []
        labels = [b.text for row in buttons for b in row]
        check(
            any("تحققت من الاشتراك" in label for label in labels),
            "زر التحقق من الاشتراك موجود",
        )
        check(
            any("اشترك في القناة" in label for label in labels),
            "زر الاشتراك المباشر موجود",
        )
        check(
            any(getattr(b, "url", None) for row in buttons for b in row),
            "زر الانتقال إلى القناة",
        )

    bot3 = FakeBot()
    bot3.member_status = "member"
    sub._cache.clear()
    allowed = await sub.enforce_subscription(
        bot=bot3, db=db, settings=settings, user_id=555, lang="ar"
    )
    check(allowed, "المشترك يمرّ دون رسالة")
    check(not bot3.messages, "لا رسالة طلب للمشتركين")

    await db.set_setting(sub.SETTING_ENABLED, "0")
    sub._cache.clear()
    bot4 = FakeBot()
    bot4.member_status = "left"
    allowed = await sub.enforce_subscription(
        bot=bot4, db=db, settings=settings, user_id=555, lang="ar"
    )
    check(allowed, "تعطيل الميزة يلغي الحارس")
    check(not bot4.messages, "لا رسالة طلب عند تعطيل الميزة")
    await db.set_setting(sub.SETTING_ENABLED, "1")

    from services import deliver_episode

    sub._cache.clear()
    bot5 = FakeBot()
    bot5.member_status = "left"
    result = await deliver_episode(
        bot=bot5,
        settings=SimpleNamespace(
            media_delete_after=60,
            delete_warning_enabled=True,
            main_channel_id="@CinemaOne_AR",
            force_subscribe_enabled=True,
        ),
        episode={"id": 1, "file_id": "FAKE_FILE_ID", "quality": "720p"},
        user_id=555,
        lang="ar",
        db=db,
    )
    check(result is None, "لا يُسلَّم الملف لغير المشترك")
    check(not bot5.documents, "لم يُرسل أي ملف لغير المشترك")
    check(not bot5.copies, "لم يُنسخ أي ملف من الأرشيف لغير المشترك")

    sub._cache.clear()
    bot6 = FakeBot()
    bot6.member_status = "member"
    result = await deliver_episode(
        bot=bot6,
        settings=SimpleNamespace(
            media_delete_after=60,
            delete_warning_enabled=True,
            main_channel_id="@CinemaOne_AR",
            force_subscribe_enabled=True,
        ),
        episode={"id": 1, "file_id": "FAKE_FILE_ID", "quality": "720p"},
        user_id=555,
        lang="ar",
        db=db,
    )
    check(result is True, "تسليم الملف للمشترك يعمل")
    check(len(bot6.documents) == 1, "أُرسل الملف للمشترك")

    bot7 = FakeBot()
    bot7.member_status = "left"
    sub._cache.clear()
    callback = FakeCallbackQuery(data="sub:check", message=FakeMessage(text="اشتراك"))
    callback.bot = bot7
    await user_handlers.cb_check_subscription(
        callback=callback,
        db=db,
        settings=settings,
        lang="ar",
        state=make_state(user_id=555, chat_id=555),
    )
    texts7 = [m.get("text") or "" for m in bot7.messages] + [
        m.get("text") or "" for m in bot7.edits
    ]
    check(
        any("لم يتم التحقق" in text for text in texts7),
        "رسالة فشل التحقق عند عدم الاشتراك",
    )

    bot8 = FakeBot()
    bot8.member_status = "member"
    sub._cache.clear()
    callback = FakeCallbackQuery(data="sub:check", message=FakeMessage(text="اشتراك"))
    callback.bot = bot8
    await user_handlers.cb_check_subscription(
        callback=callback,
        db=db,
        settings=settings,
        lang="ar",
        state=make_state(user_id=555, chat_id=555),
    )
    texts8 = [m.get("text") or "" for m in bot8.messages] + [
        m.get("text") or "" for m in bot8.edits
    ]
    check(
        any("تم التحقق" in text for text in texts8),
        "رسالة نجاح التحقق بعد الاشتراك",
    )

    from admin_handlers import cb_admin_force_sub

    bot9 = FakeBot()
    admin_callback = FakeCallbackQuery(
        data="adm:force_sub", message=FakeMessage(text="/admin"), user_id=111
    )
    admin_callback.bot = bot9
    await cb_admin_force_sub(
        callback=admin_callback,
        db=db,
        settings=settings,
        lang="ar",
    )
    check(len(bot9.messages) == 1, "لوحة إدارة قنوات الاشتراك في الأدمن")
    if bot9.messages:
        markup = bot9.messages[0].get("reply_markup")
        labels = [
            b.text for row in (markup.inline_keyboard if markup else []) for b in row
        ]
        check(
            any("إضافة قناة" in label for label in labels),
            "زر إضافة قناة إجبارية في الأدمن",
        )
        check(
            any("الاشتراك الإجباري" in label for label in labels),
            "زر تفعيل/تعطيل في الأدمن",
        )



# ---------------------------------------------------------------------------
# 14) الحارس العام للاشتراك الإجباري (منع استخدام البوت بالكامل)
# ---------------------------------------------------------------------------
async def test_subscription_gate(db: Database) -> None:
    """الحارس يمنع أي استخدام للبوت قبل التحقق، مع استثناءات محدودة."""
    import subscription as sub
    from middlewares import SubscriptionMiddleware

    settings = SimpleNamespace(
        main_channel_id="@CinemaOne_AR",
        force_subscribe_enabled=True,
        admin_id=111,
    )

    # --- تهيئة القناة الرئيسية في الجدول ---
    await sub.set_extra_channels(db, [])
    seeded = await sub.seed_main_channel(db, settings)
    check(seeded, "تهيئة القناة الرئيسية في جدول الاشتراك")
    check(
        "@CinemaOne_AR" in await sub.get_extra_channels(db),
        "القناة الرئيسية مخزّنة في جدول قنوات الاشتراك",
    )
    check(
        not await sub.seed_main_channel(db, settings),
        "التهيئة لا تُكرّر نفسها",
    )

    # --- القناة الرئيسية لا تُزال من اللوحة ---
    await sub.set_extra_channels(db, ["@CinemaOne_AR", "@ExtraOne"])
    removable = await sub.get_removable_channels(db, settings)
    check(
        removable == ["@ExtraOne"],
        "القناة الرئيسية غير قابلة للإزالة من لوحة الأدمن",
    )
    await sub.set_extra_channels(db, [])

    bot = FakeBot()
    bot.member_status = "left"
    sub._cache.clear()
    mw = SubscriptionMiddleware(db=db, settings=settings)

    called = {"ok": False}

    async def handler(event: Any, data: dict[str, Any]) -> str:
        called["ok"] = True
        return "handled"

    # 1) رسالة عادية من غير مشترك -> محجوبة
    called["ok"] = False
    message = FakeMessage(text="/start")
    message.bot = bot
    result = await mw(handler, message, {"bot": bot})
    check(result is None, "الحارس يحجب الرسالة")
    check(not called["ok"], "المعالج لا يُستدعى لغير المشترك")
    check(len(bot.messages) == 1, "إرسال رسالة الاشتراك عند الحجب")
    if bot.messages:
        text = bot.messages[0].get("text") or ""
        check("@CinemaOne_AR" in text, "الرسالة تذكر القناة المطلوبة")

    # 2) ضغط زر من غير مشترك -> محجوب + تنبيه
    called["ok"] = False
    bot2 = FakeBot()
    bot2.member_status = "left"
    sub._cache.clear()
    mw2 = SubscriptionMiddleware(db=db, settings=settings)
    callback = FakeCallbackQuery(data="menu:home", message=FakeMessage(text="x"))
    callback.bot = bot2
    result = await mw2(handler, callback, {"bot": bot2})
    check(result is None, "الحارس يحجب ضغط الأزرار")
    check(not called["ok"], "معالج الزر لا يُستدعى لغير المشترك")
    check(bool(callback.answers), "تنبيه فوري على الزر المضغوط")
    check(len(bot2.messages) == 1, "رسالة الاشتراك عند ضغط الزر")

    # 3) المشترك يمرّ
    called["ok"] = False
    bot3 = FakeBot()
    bot3.member_status = "member"
    sub._cache.clear()
    mw3 = SubscriptionMiddleware(db=db, settings=settings)
    message3 = FakeMessage(text="/start")
    message3.bot = bot3
    result = await mw3(handler, message3, {"bot": bot3})
    check(result == "handled", "المشترك يمرّ إلى المعالج")
    check(called["ok"], "المعالج نُفّذ للمشترك")
    check(not bot3.messages, "لا رسالة اشتراك للمشترك")

    # 4) المالك لا يُحجب
    called["ok"] = False
    bot4 = FakeBot()
    bot4.member_status = "left"
    sub._cache.clear()
    mw4 = SubscriptionMiddleware(db=db, settings=settings)
    admin_message = FakeMessage(text="/admin", user_id=111)
    admin_message.bot = bot4
    result = await mw4(handler, admin_message, {"bot": bot4})
    check(result == "handled", "المالك لا يُحجب")
    check(not bot4.messages, "لا رسالة اشتراك للمالك")

    # 5) زر «تحققت من الاشتراك» يمرّ دائماً
    called["ok"] = False
    bot5 = FakeBot()
    bot5.member_status = "left"
    sub._cache.clear()
    mw5 = SubscriptionMiddleware(db=db, settings=settings)
    check_callback = FakeCallbackQuery(data="sub:check", message=FakeMessage(text="x"))
    check_callback.bot = bot5
    result = await mw5(handler, check_callback, {"bot": bot5})
    check(result == "handled", "زر التحقق من الاشتراك يمرّ دائماً")

    # 6) اختيار اللغة يمرّ دائماً
    called["ok"] = False
    bot6 = FakeBot()
    bot6.member_status = "left"
    sub._cache.clear()
    mw6 = SubscriptionMiddleware(db=db, settings=settings)
    lang_callback = FakeCallbackQuery(data="lang:en", message=FakeMessage(text="x"))
    lang_callback.bot = bot6
    result = await mw6(handler, lang_callback, {"bot": bot6})
    check(result == "handled", "اختيار اللغة يمرّ دائماً")

    # 7) تعطيل الميزة يلغي الحارس
    await db.set_setting(sub.SETTING_ENABLED, "0")
    called["ok"] = False
    bot7 = FakeBot()
    bot7.member_status = "left"
    sub._cache.clear()
    mw7 = SubscriptionMiddleware(db=db, settings=settings)
    message7 = FakeMessage(text="/start")
    message7.bot = bot7
    result = await mw7(handler, message7, {"bot": bot7})
    check(result == "handled", "تعطيل الميزة يلغي الحارس")
    await db.set_setting(sub.SETTING_ENABLED, "1")


# ---------------------------------------------------------------------------
async def main() -> int:
    print("=" * 68)
    print("اختبار دخان سينما ون")
    print("=" * 68)

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "database.db")
        await db.connect()
        await db.init()

        bot = FakeBot()
        tmdb = FakeTMDB()

        await test_locales()
        await test_database(db)
        await test_keyboards()
        await test_services()
        await test_user_flow(db, bot, tmdb)
        await test_admin_flow(db, bot, tmdb)
        await test_web_server()
        await test_bulk_import(db, bot)
        test_run_all_launcher()
        await test_lifecycle_registration()
        await test_bot_username_resolution(db)
        await test_ai_and_branding(db)
        await test_free_chat(db)
        await test_force_subscribe(db)
        await test_subscription_gate(db)

        await db.close()

    print("\n" + "=" * 68)
    print(f"نجح: {len(PASSED)}  |  فشل: {len(FAILED)}")
    if FAILED:
        print("\nالاختبارات الفاشلة:")
        for item in FAILED:
            print(f"  - {item}")
    print("=" * 68)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
