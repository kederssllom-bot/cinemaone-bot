"""
tests/episode_prep_check.py — فحص وضع «تجهيز الحلقات»
=================================================================
يتحقق من:
    * أن معاينة واحدة تتحدّث بعد كل حلقة (بلا رسالة جديدة لكل حلقة).
    * أن زر «📂 الموسم الحالي: N (تغيير)» موجود ويغيّر الموسم الجاري.
    * أن الحلقات بلا أرقام تُرقَّم تلقائياً حسب ترتيب الإرسال.
    * أن زر «🗑️ حذف آخر حلقة» يحذف آخر حلقة فعلاً.
    * أن زر «✏️ تعديل رقم حلقة» يغيّر الرقم المحفوظ.
    * أن البوستر يُنشر مرة واحدة فقط (لا منشور مكرر).
    * أن «➕ إضافة حلقات لعمل منشور» تضيف حلقات بلا إعادة نشر البوستر.

التشغيل:

    python -m tests.episode_prep_check
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

# يُستورد smoke_test أولاً لأنه يضبط متغيرات البيئة الوهمية
# (BOT_TOKEN / ADMIN_ID / ARCHIVE_CHANNEL_ID …) قبل بناء الإعدادات.
from tests.smoke_test import FakeBot, FakeCallbackQuery, FakeMessage, FakeTMDB

import admin_handlers
from config import settings
from database import Database

PASSED: list[str] = []
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    if condition:
        PASSED.append(label)
        print(f"  ✅ {label}")
    else:
        FAILED.append(label)
        print(f"  ❌ {label}")


def make_state() -> FSMContext:
    return FSMContext(
        storage=MemoryStorage(),
        key=StorageKey(bot_id=1, chat_id=111, user_id=111),
    )


def make_message(
    bot: FakeBot,
    message_id: int,
    *,
    caption: str | None = None,
    file_name: str = "clip_1080p.mp4",
) -> FakeMessage:
    """رسالة فيديو وهمية معاد توجيهها من قناة الأرشيف."""
    video = SimpleNamespace(
        file_id=f"FILE{message_id}",
        file_unique_id=f"UID{message_id}",
        file_size=700 * 1024 * 1024,
        file_name=file_name,
        duration=2700,
    )
    message = FakeMessage(
        chat_id=111,
        message_id=message_id,
        user_id=111,
        video=video,
        caption=caption,
        forward_chat_id=-1002,
        forward_message_id=message_id + 1000,
    )
    message.bot = bot
    return message


def make_callback(bot: FakeBot, data: str) -> FakeCallbackQuery:
    callback = FakeCallbackQuery(data, FakeMessage(chat_id=111, user_id=111), user_id=111)
    callback.bot = bot
    return callback


def keyboard_texts(markup: Any) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


def keyboard_data(markup: Any) -> list[str]:
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def channel_photos(bot: FakeBot) -> list[dict[str, Any]]:
    """الصور المرسلة إلى القناة (لا معاينات محادثة الأدمن)."""
    return [photo for photo in bot.photos if int(photo.get("chat_id") or 0) != 111]


async def check_migration_safety() -> None:
    """
    ترقية آمنة: قاعدة بيانات قديمة (بلا manual_number) تُرقَّى بلا حذف.

    تُبنى قاعدة بيانات بالمخطط القديم، ثم تُفتح بـ Database.init()
    فيُضاف العمود الناقص فقط — وتبقى كل الحلقات وأرقامها كما هي.
    """
    old_schema = """
    CREATE TABLE movies (
        id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE,
        tmdb_id INTEGER, media_type TEXT NOT NULL DEFAULT 'movie',
        title_ar TEXT NOT NULL, title_en TEXT, year INTEGER,
        overview TEXT NOT NULL DEFAULT '', poster_path TEXT, backdrop_path TEXT,
        rating REAL NOT NULL DEFAULT 0, genres TEXT NOT NULL DEFAULT '[]',
        runtime INTEGER, total_seasons INTEGER NOT NULL DEFAULT 0,
        total_episodes INTEGER NOT NULL DEFAULT 0, view_count INTEGER NOT NULL DEFAULT 0,
        servers TEXT NOT NULL DEFAULT '[]', custom_caption TEXT, main_chat_id INTEGER,
        main_message_id INTEGER, is_published INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE episodes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, movie_id INTEGER NOT NULL,
        season INTEGER NOT NULL DEFAULT 1, episode INTEGER NOT NULL DEFAULT 0,
        title TEXT, quality TEXT NOT NULL DEFAULT '720p', file_id TEXT,
        file_unique_id TEXT, archive_chat_id INTEGER, archive_message_id INTEGER,
        size_mb REAL NOT NULL DEFAULT 0, duration INTEGER,
        views INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "old.db"
        connection = sqlite3.connect(path)
        connection.executescript(old_schema)
        connection.execute(
            "INSERT INTO movies (id, code, title_ar, created_at, updated_at) "
            "VALUES (1, 'OLD1', 'عمل قديم', '2020', '2020')"
        )
        connection.execute(
            "INSERT INTO episodes (movie_id, season, episode, title, file_id, created_at) "
            "VALUES (1, 1, 5, 'حلقة قديمة', 'FILE_OLD', '2020')"
        )
        connection.execute(
            "INSERT INTO episodes (movie_id, season, episode, title, file_id, created_at) "
            "VALUES (1, 2, 1, 'حلقة أخرى', 'FILE_OLD2', '2020')"
        )
        connection.commit()
        connection.close()

        db = Database(path)
        await db.connect()
        await db.init()
        try:
            episodes = await db.get_episodes(1)
            check(len(episodes) == 2, "الترقية لا تحذف أي حلقة قائمة")
            check(
                episodes[0]["title"] == "حلقة قديمة",
                "بيانات الحلقات القديمة تبقى كما هي",
            )
            check(
                int(episodes[0]["episode_number"]) == 5,
                "أرقام الحلقات القديمة لا تتغيّر (تُقرأ من العمود التاريخي)",
            )
            check(
                int(episodes[0].get("manual_number") or 0) == 0,
                "العمود الجديد يأخذ قيمته الافتراضية (0 = ترقيم تلقائي)",
            )
            async with db.conn.execute("PRAGMA table_info(episodes)") as cursor:
                columns = [row[1] for row in await cursor.fetchall()]
            check("manual_number" in columns, "عمود manual_number مُضاف بأمان")
        finally:
            await db.close()


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "prep.db")
        await db.connect()
        await db.init()
        bot = FakeBot()
        state = make_state()
        try:
            # --- 0) ترقية آمنة لقاعدة بيانات قديمة ---------------------------
            await check_migration_safety()

            movie_id = await db.create_movie(
                code="PREP01",
                media_type="tv",
                title_ar="مسلسل الاختبار",
                title_en="Prep Series",
                year=2024,
                total_seasons=3,
                poster_path="/poster.jpg",
            )

            # --- 1) بدء وضع تجهيز الحلقات -------------------------------------
            callback = make_callback(bot, f"adm:eps:{movie_id}")
            await admin_handlers.cb_admin_start_episodes(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            check(len(bot.messages) == 1, "إرسال رسالة المعاينة الواحدة")
            markup = bot.messages[-1].get("reply_markup")
            labels = keyboard_texts(markup)
            data = keyboard_data(markup)
            check(
                any("الموسم الحالي: 1" in label for label in labels),
                "زر «الموسم الحالي: 1 (تغيير)» موجود",
            )
            check(
                any("حذف آخر حلقة" in label for label in labels),
                "زر «حذف آخر حلقة» موجود",
            )
            check(
                any("تعديل رقم حلقة" in label for label in labels),
                "زر «تعديل رقم حلقة» موجود",
            )
            check(
                any("إنهاء ونشر" in label for label in labels),
                "زر «إنهاء ونشر» موجود",
            )

            # --- 2) ثلاث حلقات ⇒ معاينة واحدة تتحدّث ----------------------------
            messages_before = len(bot.messages)
            edits_before = len(bot.edits)
            for index in range(3):
                message = make_message(bot, 700 + index)
                await admin_handlers.on_admin_episode(
                    message, db=db, settings=settings, lang="ar", state=state
                )
            await admin_handlers.drain_episode_queue()

            check(
                len(bot.messages) == messages_before,
                "لا رسالة جديدة لكل حلقة (المعاينة نفسها تتحدّث)",
            )
            check(
                len(bot.edits) >= edits_before + 3,
                "المعاينة تتحدّث بعد كل حلقة",
            )
            episodes = await db.get_episodes(movie_id)
            numbers = [int(ep["episode_number"]) for ep in episodes]
            check(numbers == [1, 2, 3], "الترقيم التلقائي حسب ترتيب الإرسال")
            preview_text = bot.edits[-1].get("text", "")
            check(
                "الموسم 1" in preview_text and "✅ 1" in preview_text,
                "نص المعاينة يعرض الحلقات المرقّمة",
            )
            check(
                bot.edits[-1].get("reply_markup") is not None,
                "أزرار المعاينة تتحدّث مع كل حلقة",
            )

            # --- 3) تغيير الموسم ----------------------------------------------
            callback = make_callback(bot, "adm:prep:season")
            await admin_handlers.cb_admin_prep_season_menu(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            picker = bot.messages[-1].get("reply_markup")
            check(
                any("adm:prep:season:2" == item for item in keyboard_data(picker)),
                "لوحة اختيار الموسم تعرض المواسم",
            )
            callback = make_callback(bot, "adm:prep:season:2")
            await admin_handlers.cb_admin_prep_season_pick(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            data_state = await state.get_data()
            check(
                int(data_state.get("prep_season") or 0) == 2,
                "الموسم الجاري صار 2",
            )
            message = make_message(bot, 750)
            await admin_handlers.on_admin_episode(
                message, db=db, settings=settings, lang="ar", state=state
            )
            await admin_handlers.drain_episode_queue()
            episodes = await db.get_episodes(movie_id)
            season_two = [ep for ep in episodes if int(ep["season"]) == 2]
            check(
                len(season_two) == 1 and int(season_two[0]["episode_number"]) == 1,
                "الحلقة الجديدة تُحفظ في الموسم الجديد وتُرقَّم من 1",
            )

            # --- 4) حذف آخر حلقة ----------------------------------------------
            callback = make_callback(bot, "adm:prep:del_last")
            await admin_handlers.cb_admin_prep_delete_last(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            episodes = await db.get_episodes(movie_id)
            check(
                len([ep for ep in episodes if int(ep["season"]) == 2]) == 0,
                "زر «حذف آخر حلقة» يحذف الحلقة فعلاً",
            )

            # --- 5) تعديل رقم حلقة -------------------------------------------
            episodes = await db.get_episodes(movie_id)
            target = episodes[0]
            callback = make_callback(bot, f"adm:prep:pick:{int(target['id'])}")
            await admin_handlers.cb_admin_prep_pick_episode(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            new_number = FakeMessage(text="7", chat_id=111, user_id=111)
            new_number.bot = bot
            await admin_handlers.on_admin_prep_number(
                new_number, db=db, settings=settings, lang="ar", state=state
            )
            updated = await db.get_episode(int(target["id"]))
            check(
                updated is not None
                and int(updated["episode_number"]) == 7
                and int(updated["episode"]) == 7,
                "زر «تعديل رقم حلقة» يغيّر الرقم المحفوظ",
            )
            check(
                int(updated.get("manual_number") or 0) == 1,
                "الرقم المعدَّل يُوسم كرقم يدوي",
            )

            # --- 6) النشر مرة واحدة -------------------------------------------
            callback = make_callback(bot, "adm:prep:publish")
            await admin_handlers.cb_admin_prep_publish(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            picker = bot.messages[-1].get("reply_markup")
            check(
                any(str(item).startswith("adm:pt:sr:") for item in keyboard_data(picker)),
                "زر «إنهاء ونشر» يعرض قنوات النشر",
            )
            callback = make_callback(bot, f"adm:pt:sr:{movie_id}:series")
            await admin_handlers.cb_admin_publish_target(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            published = await db.get_movie(movie_id)
            check(int(published["is_published"]) == 1, "نشر البوستر في القناة")
            check(len(channel_photos(bot)) == 1, "نشر البوستر مرة واحدة")
            check(
                published["main_message_id"] is not None,
                "ربط الحلقات بالمنشور (حفظ معرّف الرسالة)",
            )

            # --- 7) إعادة النشر ⇒ لا بوستر جديد -------------------------------
            await state.update_data(
                series_movie_id=movie_id,
                prep_movie_id=movie_id,
                prep_kind=admin_handlers.PREP_KIND_SERIES,
                prep_season=1,
            )
            callback = make_callback(bot, f"adm:pt:sr:{movie_id}:series")
            await admin_handlers.cb_admin_publish_target(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            check(len(channel_photos(bot)) == 1, "لا بوستر مكرر عند إعادة النشر")

            # --- 8) إضافة حلقات لعمل منشور (بلا إعادة نشر) ---------------------
            callback = make_callback(bot, f"adm:selmovie:{movie_id}")
            await admin_handlers.cb_admin_select_movie(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            data_state = await state.get_data()
            check(
                data_state.get("prep_kind") == admin_handlers.PREP_KIND_ADD,
                "العمل المنشور يدخل وضع «إضافة حلقات»",
            )
            message = make_message(bot, 800)
            await admin_handlers.on_admin_episode(
                message, db=db, settings=settings, lang="ar", state=state
            )
            await admin_handlers.drain_episode_queue()
            photos_before = len(channel_photos(bot))
            edits_before = len(bot.edits)
            callback = make_callback(bot, "adm:prep:finish")
            await admin_handlers.cb_admin_prep_finish(
                callback, db=db, settings=settings, lang="ar", state=state
            )
            check(
                len(channel_photos(bot)) == photos_before,
                "لا إعادة نشر البوستر",
            )
            check(
                len(bot.edits) > edits_before,
                "تحديث المنشور الأصلي في القناة",
            )
            episodes = await db.get_episodes(movie_id)
            check(len(episodes) == 4, "الحلقات الجديدة أُضيفت إلى العمل المنشور")

            # --- 9) مسار المسلسل الجديد كاملاً ----------------------------------
            series_state = make_state()
            series_bot = FakeBot()
            await series_state.set_state(admin_handlers.AdminFlow.waiting_series_search)
            await series_state.update_data(series_results=[FakeTMDB().detail])
            callback = make_callback(series_bot, "adm:spick:0")
            await admin_handlers.cb_admin_series_pick(
                callback,
                db=db,
                settings=settings,
                lang="ar",
                state=series_state,
                tmdb=FakeTMDB(),
            )
            check(
                len(series_bot.messages) == 1,
                "بدء المسلسل الجديد برسالة معاينة واحدة",
            )
            series_labels = keyboard_texts(series_bot.messages[-1].get("reply_markup"))
            check(
                any("إنهاء ونشر" in label for label in series_labels),
                "المسلسل الجديد يحمل زر «إنهاء ونشر»",
            )
            for index in range(3):
                message = make_message(series_bot, 900 + index, caption=f"S01E0{index + 1}")
                await admin_handlers.on_admin_series_episode(
                    message, db=db, settings=settings, lang="ar", state=series_state
                )
            await admin_handlers.drain_episode_queue()
            series_data = await series_state.get_data()
            series_id = int(series_data.get("series_movie_id") or 0)
            series_episodes = await db.get_episodes(series_id)
            check(
                [int(ep["episode_number"]) for ep in series_episodes] == [1, 2, 3],
                "أرقام الحلقات مقروءة من نص الحلقة (S01E01 …)",
            )
            check(
                len(series_bot.messages) == 1 and len(series_bot.edits) >= 3,
                "معاينة واحدة تتحدّث مع كل حلقة في مسار المسلسل",
            )
            # كلمة «تم» تفتح اختيار القناة ولا تنشر مباشرةً
            done_message = FakeMessage(text="تم", chat_id=111, user_id=111)
            done_message.bot = series_bot
            await admin_handlers.on_admin_series_episode(
                done_message, db=db, settings=settings, lang="ar", state=series_state
            )
            picker_data = keyboard_data(series_bot.messages[-1].get("reply_markup"))
            check(
                any(str(item).startswith("adm:pt:sr:") for item in picker_data),
                "كلمة «تم» تعرض قنوات النشر (لا نشر بلا اختيار قناة)",
            )
            check(
                not [p for p in series_bot.photos if int(p.get("chat_id") or 0) != 111],
                "لا نشر قبل اختيار القناة",
            )
            callback = make_callback(series_bot, f"adm:pt:sr:{series_id}:series")
            await admin_handlers.cb_admin_publish_target(
                callback, db=db, settings=settings, lang="ar", state=series_state
            )
            series_movie = await db.get_movie(series_id)
            check(
                int(series_movie["is_published"]) == 1
                and series_movie["main_message_id"] is not None,
                "نشر مسلسل جديد وربط الحلقات بالمنشور",
            )
            check(
                len([p for p in series_bot.photos if int(p.get("chat_id") or 0) != 111]) == 1,
                "بوستر واحد فقط في مسار المسلسل",
            )
        finally:
            await admin_handlers.stop_episode_worker()
            await db.close()

    print("")
    print("=" * 60)
    print(f"نجح: {len(PASSED)}  | فشل: {len(FAILED)}")
    if FAILED:
        print("الاختبارات الفاشلة:")
        for label in FAILED:
            print(f"  - {label}")
    print("=" * 60)
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
