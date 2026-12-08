"""فحص قنوات النشر الثلاث ونوع العمل — لوحة الإعدادات + مسار النشر."""
import asyncio
import os
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from admin_handlers import (
    AdminFlow,
    cb_admin_channels,
    cb_admin_archive_draft_publish,
    cb_admin_archive_publish_all,
    cb_admin_archive_publish_all_confirm,
    cb_admin_publish_target,
    cb_admin_series_publish,
    cb_admin_set_channel,
    on_admin_publish_channel_input,
)
from database import Database

PASSED, FAILED = [], []


def check(cond, label):
    (PASSED if cond else FAILED).append(label)
    print(("  OK   " if cond else "  FAIL ") + "| " + label)


class FakeBot:
    def __init__(self):
        self.messages = []
        self.photos = []
        self.chats = {
            "@CinemaOne_Movies": -100111,
            "@CinemaOne_Series": -100222,
            "@CinemaOne_Anime": -100333,
        }

    async def me(self):
        return SimpleNamespace(id=1, username="CinemaOne1_Bot")

    async def get_chat(self, chat_id):
        if str(chat_id) not in self.chats:
            raise ValueError("chat not found")
        return SimpleNamespace(id=self.chats[str(chat_id)], type="channel")

    async def get_chat_member(self, chat_id, user_id):
        return SimpleNamespace(status="administrator", is_member=True)

    def _resolve(self, chat_id):
        # تيليجرام يُرجع chat.id رقمياً دائماً (حتى عند الإرسال بـ @username)
        return self.chats.get(str(chat_id), chat_id)

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append({"chat_id": chat_id, "text": text, **kwargs})
        return SimpleNamespace(
            message_id=500 + len(self.messages),
            chat=SimpleNamespace(id=self._resolve(chat_id)),
        )

    async def send_photo(self, chat_id, photo, **kwargs):
        self.photos.append({"chat_id": chat_id, "photo": photo, **kwargs})
        self.messages.append({"chat_id": chat_id, "text": kwargs.get("caption", ""), **kwargs})
        return SimpleNamespace(
            message_id=700 + len(self.photos),
            chat=SimpleNamespace(id=self._resolve(chat_id)),
        )

    async def edit_message_reply_markup(self, **kwargs):
        return SimpleNamespace(message_id=1)


class FakeMessage:
    def __init__(self, bot, text=None, chat_id=111, user_id=111):
        self.bot = bot
        self.text = text
        self.chat = SimpleNamespace(id=chat_id, type="private")
        self.from_user = SimpleNamespace(id=user_id, username="owner", full_name="Owner")
        self.message_id = 1

    async def answer(self, text=None, **kwargs):
        return await self.bot.send_message(chat_id=self.chat.id, text=text, **kwargs)

    async def edit_reply_markup(self, reply_markup=None, **kwargs):
        return await self.bot.edit_message_reply_markup(reply_markup=reply_markup)


class FakeCallback:
    def __init__(self, bot, data, user_id=111):
        self.bot = bot
        self.data = data
        self.message = FakeMessage(bot)
        self.from_user = SimpleNamespace(id=user_id, username="owner", full_name="Owner")
        self.answers = []

    async def answer(self, text="", show_alert=False, **kwargs):
        self.answers.append(text)


def make_state():
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=111, user_id=111))


SETTINGS = SimpleNamespace(
    admin_id=111,
    main_channel_id="@CinemaOne_AR",
    server_bots=("@A_Bot", "@B_Bot", "@C_Bot"),
    is_primary=True,
    allow_reports=True,
    backup_enabled=True,
    media_protection_enabled=False,
    media_delete_after=60,
    delete_warning_enabled=True,
    force_subscribe_enabled=False,
)


async def main():
    path = tempfile.mktemp(suffix=".db")
    db = Database(path)
    bot = FakeBot()
    state = make_state()
    try:
        await db.connect()
        await db.init()

        # ---------- 1) لوحة قنوات النشر ----------
        cb = FakeCallback(bot, "adm:channels")
        await cb_admin_channels(cb, db=db, settings=SETTINGS, lang="ar")
        markup = bot.messages[-1].get("reply_markup")
        labels = [b.text for row in markup.inline_keyboard for b in row]
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        check(any("قناة الأفلام" in lb for lb in labels), "لوحة القنوات تعرض قناة الأفلام")
        check(any("قناة المسلسلات" in lb for lb in labels), "لوحة القنوات تعرض قناة المسلسلات")
        check(any("قناة الأنمي" in lb for lb in labels), "لوحة القنوات تعرض قناة الأنمي")
        check("adm:ch:movie" in datas and "adm:ch:series" in datas and "adm:ch:anime" in datas,
              "أزرار تعديل القنوات الثلاث")
        check(any("غير مضبوطة" in lb for lb in labels), "القنوات غير المضبوطة تظهر بوضوح")

        # ---------- 2) حفظ معرّف القناة في قاعدة البيانات ----------
        cb = FakeCallback(bot, "adm:ch:series")
        await cb_admin_set_channel(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        check(await state.get_state() == AdminFlow.waiting_publish_channel, "انتظار معرّف القناة")
        msg = FakeMessage(bot, text="@CinemaOne_Series")
        await on_admin_publish_channel_input(msg, db=db, settings=SETTINGS, lang="ar", state=state, bot=bot)
        stored = await db.get_setting("publish_channel_series")
        check(stored == "@CinemaOne_Series", "حفظ معرّف قناة المسلسلات في قاعدة البيانات")

        # الإلغاء
        cb = FakeCallback(bot, "adm:ch:anime")
        await cb_admin_set_channel(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        msg = FakeMessage(bot, text="إلغاء")
        await on_admin_publish_channel_input(msg, db=db, settings=SETTINGS, lang="ar", state=state, bot=bot)
        check(await db.get_setting("publish_channel_anime") is None, "الإلغاء لا يحفظ القناة")

        # قناة غير موجودة
        cb = FakeCallback(bot, "adm:ch:anime")
        await cb_admin_set_channel(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        msg = FakeMessage(bot, text="@NoSuchChannel_X")
        await on_admin_publish_channel_input(msg, db=db, settings=SETTINGS, lang="ar", state=state, bot=bot)
        check(await db.get_setting("publish_channel_anime") is None, "القناة غير الصالحة لا تُحفظ")

        # ---------- 3) النشر في القناة المختارة + حفظ نوع العمل ----------
        mid = await db.create_movie(code="MOV1", media_type="movie", title_ar="فيلم")
        await db.add_episode(mid, season=1, episode=1, quality="720p")
        cb = FakeCallback(bot, "adm:pt:mv:%d:series" % mid)
        await cb_admin_publish_target(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        movie = await db.get_movie(mid)
        check(movie["is_published"] == 1, "تم النشر بعد اختيار القناة")
        check(movie["work_type"] == "series", "نوع العمل المحفوظ = مسلسل")
        check(movie["main_chat_id"] == -100222, "النشر في قناة المسلسلات المختارة")
        sent_to = [m.get("chat_id") for m in bot.messages] + [p.get("chat_id") for p in bot.photos]
        check("@CinemaOne_Series" in sent_to, "المنشور أُرسل للقناة المختارة")
        check("@CinemaOne_AR" not in sent_to, "لم يُنشر في القناة الرئيسية")

        # نوع أنمي (قناة غير مضبوطة => رجوع للقناة الرئيسية)
        mid2 = await db.create_movie(code="ANI1", media_type="tv", title_ar="أنمي")
        await db.add_episode(mid2, season=1, episode=1, quality="720p")
        cb = FakeCallback(bot, "adm:pt:mv:%d:anime" % mid2)
        await cb_admin_publish_target(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        movie2 = await db.get_movie(mid2)
        check(movie2["work_type"] == "anime", "نوع العمل المحفوظ = أنمي")
        check(movie2["main_chat_id"] == SETTINGS.main_channel_id, "الرجوع للقناة الرئيسية لقناة غير مضبوطة")

        # ---------- 4) تنبيه القناة غير المضبوطة ----------
        mid3 = await db.create_movie(code="MOV3", media_type="movie", title_ar="فيلم 3")
        await db.add_episode(mid3, season=1, episode=1, quality="720p")
        cb = FakeCallback(bot, "adm:pt:mv:%d:movie" % mid3)
        await cb_admin_publish_target(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        movie3 = await db.get_movie(mid3)
        check(movie3["work_type"] == "movie", "نوع العمل المحفوظ = فيلم")
        check(any("غير مضبوطة" in str(m.get("text") or "") for m in bot.messages[-3:]),
              "تنبيه القناة غير المضبوطة")

        # ---------- 4.5) النشر الجماعي ----------
        bulk_id = await db.create_archive_draft(
            archive_chat_id=-1002, archive_message_id=888, file_id="F2",
            media_type="movie", title="جماعي", title_ar="جماعي",
            tmdb_id=666, poster_path="/p2.jpg",
        )
        cb = FakeCallback(bot, "adm:adr:all")
        await cb_admin_archive_publish_all(cb, db=db, settings=SETTINGS, lang="ar")
        markup = bot.messages[-1].get("reply_markup")
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        check(any(str(d).startswith("adm:pt:all:") for d in datas), "النشر الجماعي يعرض قنوات النشر")
        cb = FakeCallback(bot, "adm:pt:all:0:series")
        await cb_admin_publish_target(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        markup = bot.messages[-1].get("reply_markup")
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        check("adm:adr:allyes:series" in datas, "زر التأكيد يحمل القناة المختارة")
        cb = FakeCallback(bot, "adm:adr:allyes:series")
        await cb_admin_archive_publish_all_confirm(cb, db=db, settings=SETTINGS, lang="ar")
        bulk = await db.get_archive_draft(bulk_id)
        check(bulk["status"] == "published", "نشر المسودة ضمن النشر الجماعي")
        bulk_movie = await db.get_movie(bulk["movie_id"])
        check(bulk_movie["main_chat_id"] == -100222, "النشر الجماعي تم في قناة المسلسلات المختارة")
        check(bulk_movie["work_type"] == "series", "نوع عمل النشر الجماعي = مسلسل")

        # ---------- 5) البيانات القديمة محفوظة ----------
        check(await db.get_movie_by_code("MOV1") is not None, "الأعمال محفوظة بعد النشر")

        # ---------- 6) مسار المسلسل ----------
        smid = await db.create_movie(code="SER1", media_type="tv", title_ar="مسلسل")
        await db.add_episode(smid, season=1, episode=1, quality="720p")
        await state.update_data(series_movie_id=smid)
        cb = FakeCallback(bot, "adm:spublish")
        await cb_admin_series_publish(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        markup = bot.messages[-1].get("reply_markup")
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        check(any(str(d).startswith("adm:pt:sr:") for d in datas), "مسار المسلسل يعرض قنوات النشر")
        cb = FakeCallback(bot, "adm:pt:sr:%d:series" % smid)
        await cb_admin_publish_target(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        smovie = await db.get_movie(smid)
        check(smovie["is_published"] == 1, "نشر المسلسل بعد اختيار القناة")
        check(smovie["work_type"] == "series", "نوع عمل المسلسل = مسلسل")
        check(smovie["main_chat_id"] == -100222, "المسلسل نُشر في قناة المسلسلات")

        # ---------- 7) مسار مسودة الأرشيف ----------
        draft_id = await db.create_archive_draft(
            archive_chat_id=-1002, archive_message_id=777, file_id="F1",
            media_type="movie", title="مسودة", title_ar="مسودة",
            tmdb_id=555, poster_path="/p.jpg",
        )
        cb = FakeCallback(bot, "adm:adr:pub:%d" % draft_id)
        await cb_admin_archive_draft_publish(cb, db=db, settings=SETTINGS, lang="ar")
        markup = bot.messages[-1].get("reply_markup")
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        check(any(str(d).startswith("adm:pt:ad:") for d in datas), "مسار المسودة يعرض قنوات النشر")
        cb = FakeCallback(bot, "adm:pt:ad:%d:anime" % draft_id)
        await cb_admin_publish_target(cb, db=db, settings=SETTINGS, lang="ar", state=state)
        draft = await db.get_archive_draft(draft_id)
        check(draft["status"] == "published", "نشر المسودة بعد اختيار القناة")
        draft_movie = await db.get_movie(draft["movie_id"])
        check(draft_movie["work_type"] == "anime", "نوع عمل المسودة = أنمي")
    finally:
        await db.close()
        if os.path.exists(path):
            os.remove(path)

    print("\nنجح: %d | فشل: %d" % (len(PASSED), len(FAILED)))
    if FAILED:
        print("الفاشلة:")
        for item in FAILED:
            print("  -", item)
        sys.exit(1)


asyncio.run(main())
