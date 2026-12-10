"""
tests/auto_publish_test.py — اختبار خط النشر التلقائي (اليوزربوت)
==================================================================
يتحقق من:
    * استخراج اسم العمل وسنة الإنتاج من الوصف ومن اسم الملف.
    * تنظيف أسماء ملفات الأفلام (حذف علامات الإصدار والجودة).
    * البحث في TMDB واختيار النتيجة المطابقة للسنة.
    * منع تكرار النشر عبر سجل المنشورات (published_posts).
    * النشر الكامل: إنشاء العمل + إرفاق الملف + المنشور + الأزرار
      ورابط start + تسجيل المنشور.
    * حفظ الملف في قائمة المراجعة اليدوية عند عدم وجود تطابق.

التشغيل:
    python -m tests.auto_publish_test
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import Database
import auto_publisher as ap

PASSED: list[str] = []
FAILED: list[str] = []

USERBOT_ID = 7935190658

SETTINGS = SimpleNamespace(
    admin_id=111,
    userbot_id=USERBOT_ID,
    main_channel_id="-1001",
    archive_channel_id=-1002,
    server_bots=("CinemaOne1_Bot", "CinemaOne2_Bot", "CinemaOne3_Bot"),
    is_primary=True,
    bot_role="primary",
)

INTERSTELLAR: dict[str, Any] = {
    "media_type": "movie",
    "tmdb_id": 157336,
    "title": "Interstellar",
    "title_en": "Interstellar",
    "title_ar": "بين النجوم",
    "original_title": "Interstellar",
    "year": 2014,
    "overview": "فريق من المستكشفين يعبر نفقاً في الفضاء بحثاً عن م settlements جديد.",
    "overview_en": "A team of explorers travel through a wormhole in space.",
    "poster_path": "/poster.jpg",
    "backdrop_path": "/backdrop.jpg",
    "rating": 8.4,
    "genres": ["الدراما", "المغامرة"],
    "runtime": 169,
    "total_seasons": 0,
    "total_episodes": 0,
}


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
    else:
        FAILED.append(f"{name} — {detail}")


class FakeBot:
    """بوت وهمي يسجّل كل ما يُرسل."""

    def __init__(self) -> None:
        self.photos: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = []
        self.copies: list[dict[str, Any]] = []
        self.edits: list[dict[str, Any]] = []
        self._me = SimpleNamespace(id=1, username="CinemaOne1_Bot")

    async def me(self) -> Any:
        return self._me

    @staticmethod
    def _chat(chat_id: Any) -> Any:
        try:
            return SimpleNamespace(id=int(chat_id))
        except (TypeError, ValueError):
            return SimpleNamespace(id=chat_id)

    async def send_photo(self, chat_id: Any, photo: Any, **kwargs: Any) -> Any:
        message = SimpleNamespace(
            chat=self._chat(chat_id), message_id=500 + len(self.photos)
        )
        self.photos.append({"chat_id": chat_id, "photo": photo, **kwargs})
        return message

    async def send_message(self, chat_id: Any, text: str, **kwargs: Any) -> Any:
        message = SimpleNamespace(
            chat=self._chat(chat_id), message_id=900 + len(self.messages)
        )
        self.messages.append({"chat_id": chat_id, "text": text, **kwargs})
        return message

    async def copy_message(
        self, chat_id: Any, from_chat_id: Any, message_id: Any, **kwargs: Any
    ) -> Any:
        self.copies.append(
            {"chat_id": chat_id, "from_chat_id": from_chat_id, "message_id": message_id}
        )
        return SimpleNamespace(
            message_id=700 + len(self.copies), chat=self._chat(chat_id)
        )

    async def edit_message_caption(self, chat_id: Any, message_id: Any, **kwargs: Any) -> Any:
        self.edits.append({"kind": "caption", "chat_id": chat_id, **kwargs})
        return SimpleNamespace(chat=self._chat(chat_id), message_id=message_id)

    async def edit_message_text(self, chat_id: Any, message_id: Any, **kwargs: Any) -> Any:
        self.edits.append({"kind": "text", "chat_id": chat_id, **kwargs})
        return SimpleNamespace(chat=self._chat(chat_id), message_id=message_id)


class FakeTMDB:
    """عميل TMDB وهمي."""

    def __init__(self, results: list[dict[str, Any]] | None = None, details: dict[str, Any] | None = None) -> None:
        self._results = results if results is not None else []
        self._details = details if details is not None else dict(INTERSTELLAR)
        self.lookups: list[str] = []

    async def lookup(self, raw: str, limit: int = 5) -> list[dict[str, Any]]:
        self.lookups.append(raw)
        return [dict(item) for item in self._results]

    async def get_details(self, media_type: str, tmdb_id: int) -> dict[str, Any]:
        return dict(self._details)


def make_message(
    bot: Any,
    user_id: int,
    *,
    caption: str = "",
    file_name: str = "Interstellar.2014.1080p.BluRay.x264.mkv",
    file_id: str = "FILE_1",
    message_id: int = 55,
) -> Any:
    """رسالة فيديو وهمية كما يستقبلها البوت."""
    video = SimpleNamespace(
        file_id=file_id,
        file_unique_id=f"{file_id}_u",
        file_size=700 * 1024 * 1024,
        file_name=file_name,
        duration=120,
    )
    return SimpleNamespace(
        message_id=message_id,
        caption=caption,
        text=None,
        video=video,
        document=None,
        animation=None,
        photo=None,
        from_user=SimpleNamespace(id=user_id),
        chat=SimpleNamespace(id=123456),
        bot=bot,
    )


def fake_state(state: str | None = None) -> Any:
    """حالة FSM وهمية."""

    async def get_state() -> str | None:
        return state

    return SimpleNamespace(get_state=get_state)


async def run_tests() -> int:
    # ------------------------------------------------------------------
    # 1) استخراج اسم العمل وسنة الإنتاج
    # ------------------------------------------------------------------
    title, year = ap.extract_identity("فيلم Interstellar 2014 بجودة 1080p", None)
    check("الاسم والسنة من الوصف", (title, year) == ("Interstellar", 2014), f"{title} / {year}")

    title, year = ap.extract_identity(None, "Interstellar.2014.1080p.BluRay.x264.mkv")
    check("الاسم والسنة من اسم الملف", (title, year) == ("Interstellar", 2014), f"{title} / {year}")

    title, year = ap.extract_identity("مسلسل Breaking Bad", None)
    check("اسم بلا سنة", (title, year) == ("Breaking Bad", None), f"{title} / {year}")

    title, year = ap.extract_identity("", "")
    check("نص فارغ", (title, year) == ("", None), f"{title} / {year}")

    title, year = ap.extract_identity("The Matrix 1999 720p HD", None)
    check("اسم إنجليزي مع سنة", (title, year) == ("The Matrix", 1999), f"{title} / {year}")

    check(
        "تنظيف اسم الملف",
        ap.clean_file_name("The.Dark.Knight.2008.1080p.BluRay.x264.mkv") == "The Dark Knight 2008",
        ap.clean_file_name("The.Dark.Knight.2008.1080p.BluRay.x264.mkv"),
    )

    # وصف قنوات المصدر: نص إضافي بعد اسم الفيلم يجب أن يُقصّ
    title, year = ap.extract_identity(
        "**You Can See Everything 2026 | النسخة الخاصة: أعلى دقة وترجمة حصرية...**",
        None,
    )
    check(
        "قصّ تفاصيل النسخة بعد |",
        (title, year) == ("You Can See Everything", 2026),
        f"{title} / {year}",
    )

    title, year = ap.extract_identity(
        "Interstellar 2014 - النسخة الخاصة بترجمة حصرية بجودة 4K",
        None,
    )
    check(
        "قصّ التفاصيل بعد الشرطة",
        (title, year) == ("Interstellar", 2014),
        f"{title} / {year}",
    )

    title, year = ap.extract_identity("Dune_2021 مترجم بجودة 1080p", None)
    check(
        "تنظيف الرموز (* و _) وكلمة الجودة",
        (title, year) == ("Dune", 2021),
        f"{title} / {year}",
    )

    title, year = ap.extract_identity("Spider-Man 2023 - 2023", None)
    check(
        "الاحتفاظ بالسنة بعد الشرطة",
        (title, year) == ("Spider-Man", 2023),
        f"{title} / {year}",
    )

    # ------------------------------------------------------------------
    # 2) قاعدة البيانات + قائمة المراجعة اليدوية
    # ------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "test.db")
        await db.connect()
        await db.init()

        item_id = await db.add_auto_review_item(
            user_id=USERBOT_ID,
            chat_id=123456,
            message_id=55,
            file_id="FILE_1",
            file_unique_id="FILE_1_u",
            file_name="Unknown.2020.mkv",
            caption="فيلم مجهول",
            title_guess="Unknown",
            year_guess=2020,
            size_mb=700.0,
            duration=120,
            note="لا يوجد تطابق",
        )
        items = await db.list_auto_review_items("pending")
        check("حفظ عنصر في قائمة المراجعة", len(items) == 1 and items[0]["id"] == item_id, str(items))
        check("عنوان العنصر محفوظ", items[0]["title_guess"] == "Unknown", str(items[0]))
        check("عدّ عناصر المراجعة", await db.count_auto_review_items("pending") == 1)

        await db.set_auto_review_status(item_id, "published")
        check("تحديث حالة العنصر", await db.count_auto_review_items("pending") == 0)

        # ------------------------------------------------------------------
        # 3) النشر التلقائي الكامل
        # ------------------------------------------------------------------
        bot = FakeBot()
        tmdb = FakeTMDB(results=[{"media_type": "movie", "tmdb_id": 157336, "title": "Interstellar", "year": 2014}])

        result = await ap.publish_work(
            bot,
            db,
            SETTINGS,
            tmdb,
            title="Interstellar",
            year=2014,
            payload={
                "file_id": "FILE_1",
                "file_unique_id": "FILE_1_u",
                "name": "Interstellar.2014.1080p.mkv",
                "size": 700 * 1024 * 1024,
                "duration": 120,
            },
            caption="فيلم Interstellar 2014",
            chat_id=123456,
            message_id=55,
        )
        check("حالة النشر = منشور", result["status"] == "published", str(result.get("error")))
        check("تم إرسال منشور واحد", len(bot.photos) == 1, str(len(bot.photos)))

        markup = bot.photos[0].get("reply_markup") if bot.photos else None
        buttons = []
        if markup is not None:
            for row in getattr(markup, "inline_keyboard", []) or []:
                buttons.extend(row)
        urls = [getattr(button, "url", None) for button in buttons]
        check("أزرار المنشور = 3", len(buttons) == 3, str(len(buttons)))
        check(
            "رابط start في الزر الأول",
            bool(urls) and urls[0] and "start=" in urls[0],
            str(urls),
        )
        code = ""
        if result.get("movie"):
            code = str(result["movie"].get("code") or "")
        check(
            "رابط start يحمل رمز العمل",
            bool(code) and bool(urls) and urls[0].endswith(f"start={code}"),
            f"{urls[0] if urls else ''} vs {code}",
        )
        check("نُشر في القناة الرئيسية", bot.photos[0]["chat_id"] == "-1001", str(bot.photos[0]["chat_id"]))
        check("البوستر من TMDB", "poster.jpg" in str(bot.photos[0]["photo"]), str(bot.photos[0]["photo"]))
        check("نسخة الملف في قناة الأرشيف", len(bot.copies) == 1, str(bot.copies))

        movies = await db.list_movies(limit=10, published_only=True)
        check("العمل منشور في القاعدة", len(movies) == 1, str(len(movies)))
        check("العمل مرتبط للمنشور", bool(movies[0].get("main_message_id")), str(movies[0]))
        check("نوع العمل = فيلم", movies[0].get("media_type") == "movie", str(movies[0].get("media_type")))

        episodes = await db.get_episodes(movies[0]["id"])
        check("الملف مرتبط كحلقة", len(episodes) == 1, str(len(episodes)))
        check("رقم الحلقة = 1", int(episodes[0]["episode_number"]) == 1, str(episodes[0]))
        check("معرّف الملف محفوظ", episodes[0]["file_id"] == "FILE_1", str(episodes[0].get("file_id")))

        posts = await db.list_published_posts()
        check("تسجيل المنشور في published_posts", len(posts) == 1, str(len(posts)))
        check(
            "published_posts يحمل رمز التشغيل",
            bool(posts) and posts[0].get("start_param") == code,
            str(posts[0] if posts else None),
        )

        # ------------------------------------------------------------------
        # 4) منع التكرار
        # ------------------------------------------------------------------
        bot2 = FakeBot()
        result2 = await ap.publish_work(
            bot2,
            db,
            SETTINGS,
            tmdb,
            title="Interstellar",
            year=2014,
            payload={
                "file_id": "FILE_2",
                "file_unique_id": "FILE_2_u",
                "name": "Interstellar.2014.720p.mkv",
                "size": 400 * 1024 * 1024,
                "duration": 120,
            },
            caption="Interstellar 2014 720p",
            chat_id=123456,
            message_id=56,
        )
        check("حالة التكرار = مكرر", result2["status"] == "duplicate", str(result2.get("status")))
        check("لا منشور جديد عند التكرار", len(bot2.photos) == 0, str(len(bot2.photos)))
        movies_after = await db.list_movies(limit=10, published_only=True)
        check("عدد الأعمال لم يتغيّر", len(movies_after) == 1, str(len(movies_after)))
        posts_after = await db.list_published_posts()
        check("عدد المنشورات لم يتغيّر", len(posts_after) == 1, str(len(posts_after)))

        # ------------------------------------------------------------------
        # 5) لا يوجد تطابق → قائمة المراجعة اليدوية + تنبيه
        # ------------------------------------------------------------------
        bot3 = FakeBot()
        tmdb3 = FakeTMDB(results=[])
        message = make_message(bot3, USERBOT_ID, caption="فيلم لا يوجد 2099")
        await ap.handle_incoming_video(
            message, db=db, settings=SETTINGS, tmdb=tmdb3, lang="ar", state=fake_state()
        )
        pending = await db.list_auto_review_items("pending")
        check("الملف غير المطابق في قائمة المراجعة", len(pending) == 1, str(len(pending)))
        check("لا منشور بلا تطابق", len(bot3.photos) == 0, str(len(bot3.photos)))
        check("تنبيه الأدمن أُرسل", len(bot3.messages) >= 1, str(len(bot3.messages)))
        if bot3.messages:
            check(
                "نص التنبيه يحوي رقم العنصر",
                str(pending[0]["id"]) in bot3.messages[0]["text"],
                bot3.messages[0]["text"][:120],
            )

        # ------------------------------------------------------------------
        # 6) رسائل لا تخص اليوزربوت / تدفّق أدمن جارٍ / بوت احتياطي
        # ------------------------------------------------------------------
        bot4 = FakeBot()
        tmdb4 = FakeTMDB(results=[{"media_type": "movie", "tmdb_id": 157336, "title": "Interstellar", "year": 2014}])
        other = make_message(bot4, 999999, caption="Interstellar 2014")
        await ap.handle_incoming_video(
            other, db=db, settings=SETTINGS, tmdb=tmdb4, lang="ar", state=fake_state()
        )
        check("رسالة مستخدم آخر تُتجاهل", len(bot4.photos) == 0 and not bot4.messages, "تم 처리 رسالة غير اليوزربوت")

        bot5 = FakeBot()
        busy = make_message(bot5, USERBOT_ID, caption="Interstellar 2014")
        await ap.handle_incoming_video(
            busy, db=db, settings=SETTINGS, tmdb=tmdb4, lang="ar", state=fake_state("AdminFlow:waiting_episodes")
        )
        check("تدفّق أدمن جارٍ لا يُتداخل", len(bot5.photos) == 0, "تم النشر أثناء تدفّق أدمن")

        bot6 = FakeBot()
        backup_settings = SimpleNamespace(**{**SETTINGS.__dict__, "is_primary": False})
        backup = make_message(bot6, USERBOT_ID, caption="Interstellar 2014")
        await ap.handle_incoming_video(
            backup, db=db, settings=backup_settings, tmdb=tmdb4, lang="ar", state=fake_state()
        )
        check("البوت الاحتياطي لا ينشر", len(bot6.photos) == 0, "نشر البوت الاحتياطي")

        # ------------------------------------------------------------------
        # 7) عند غياب USERBOT_ID: لا معالجة إطلاقاً
        # ------------------------------------------------------------------
        bot7 = FakeBot()
        no_ub = SimpleNamespace(**{**SETTINGS.__dict__, "userbot_id": 0})
        await ap.handle_incoming_video(
            make_message(bot7, USERBOT_ID, caption="Interstellar 2014"),
            db=db,
            settings=no_ub,
            tmdb=tmdb4,
            lang="ar",
            state=fake_state(),
        )
        check("تعطيل USERBOT_ID يوقف المسار", len(bot7.photos) == 0, "تم النشر بلا USERBOT_ID")

        await db.close()

    print("=" * 60)
    print(f"نجح: {len(PASSED)} | فشل: {len(FAILED)}")
    for item in FAILED:
        print("  ✗", item)
    print("=" * 60)
    return 1 if FAILED else 0


def main() -> int:
    return asyncio.run(run_tests())


if __name__ == "__main__":
    raise SystemExit(main())