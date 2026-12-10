"""
tests/userbot_scraper_test.py — اختبار سكرابر اليوزربوت (Telethon)
==================================================================
يتحقق من:
    * تثبيت USERBOT_ID افتراضياً في config.py (7935190658) مع إمكانية التجاوز.
    * نقاط التوقف في database.py (حفظ/استرجاع/استمرار) وسقف السحب اليومي.
    * سجل المنشورات المعالجة (منع التكرار).
    * تحليل روابط الأزرار: استخراج بوت + رمز التشغيل.
    * التمييز بين الفيديو المباشر والبوستر ذي الزر.
    * كشف طلب الاشتراك الإجباري (قناة عامة / رابط دعوة / نص).
    * قراءة الإعدادات من البيئة مع رفض الإعدادات الناقصة.

التشغيل:
    python3 tests/userbot_scraper_test.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"  [نجح] {name}")
    else:
        FAILED.append(f"{name} — {detail}")
        print(f"  [فشل] {name} — {detail}")


# ---------------------------------------------------------------------------
# أدوات وهمية تحاكي رسائل تيليجرام
# ---------------------------------------------------------------------------
class FakeButton:
    def __init__(self, text: str = "", url: str = "") -> None:
        self.text = text
        self.url = url


class FakeDocument:
    """مستند وهمي يحاكي خصائص Document في تيليجرام."""

    def __init__(self, mime_type: str = "", file_name: str = "") -> None:
        self.mime_type = mime_type
        self.attributes = []
        if file_name:
            attr = SimpleNamespace()
            attr.__class__.__name__ = "DocumentAttributeFilename"
            attr.file_name = file_name
            self.attributes.append(attr)


class FakeMessage:
    def __init__(
        self,
        *,
        text: str = "",
        buttons: list[list[FakeButton]] | None = None,
        video: object | None = None,
        document: object | None = None,
        message_id: int = 1,
    ) -> None:
        self.text = text
        self.buttons = buttons or []
        self.video = video
        self.document = document
        self.id = message_id


# ---------------------------------------------------------------------------
# الاختبارات
# ---------------------------------------------------------------------------
def test_config_userbot_id() -> None:
    print("\n== config.py: تثبيت USERBOT_ID ==")
    import config

    check(
        "القيمة الافتراضية DEFAULT_USERBOT_ID = 7935190658",
        config.DEFAULT_USERBOT_ID == 7935190658,
        f"القيمة الحالية: {config.DEFAULT_USERBOT_ID}",
    )

    os.environ.pop("USERBOT_ID", None)
    os.environ["BOT_TOKEN"] = "123:ABC"
    os.environ["ADMIN_ID"] = "111"
    os.environ["MAIN_CHANNEL_ID"] = "@main"
    os.environ["ARCHIVE_CHANNEL_ID"] = "-1002"
    os.environ["TMDB_API_KEY"] = "key"
    settings = config.load_settings()
    check(
        "load_settings يقرأ USERBOT_ID الافتراضي دون ضبطه",
        settings.userbot_id == 7935190658,
        f"القيمة: {settings.userbot_id}",
    )

    os.environ["USERBOT_ID"] = "999"
    settings = config.load_settings()
    check(
        "متغير البيئة USERBOT_ID يتجاوز الافتراضي",
        settings.userbot_id == 999,
        f"القيمة: {settings.userbot_id}",
    )

    os.environ["USERBOT_ID"] = "0"
    settings = config.load_settings()
    check(
        "USERBOT_ID=0 يعطّل النشر التلقائي",
        settings.userbot_id == 0,
        f"القيمة: {settings.userbot_id}",
    )
    os.environ.pop("USERBOT_ID", None)

    check(
        "حقل userbot_id في dataclass يحمل الافتراضي",
        config.Settings(
            bot_token="", admin_id=0, main_channel_id="", archive_channel_id=0, tmdb_api_key=""
        ).userbot_id
        == 7935190658,
        "الحقل الافتراضي غير مطابق",
    )


async def test_database_checkpoints() -> None:
    print("\n== database.py: نقاط التوقف وسجل المعالجة ==")
    from database import Database

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "test.db")
        await db.connect()
        await db.init()

        # نقطة التوقف
        check(
            "لا توجد نقطة توقف في البداية",
            await db.get_scraper_checkpoint("history:chan") is None,
            "وجد نقطة توقف غير متوقعة",
        )
        await db.set_scraper_checkpoint(
            "history:chan", channel="chan", last_message_id=120, processed_count=3
        )
        row = await db.get_scraper_checkpoint("history:chan")
        check(
            "حفظ نقطة التوقف (آخر رسالة 120)",
            row is not None and int(row["last_message_id"]) == 120,
            f"الصف: {row}",
        )
        await db.set_scraper_checkpoint("history:chan", last_message_id=140)
        row = await db.get_scraper_checkpoint("history:chan")
        check(
            "تحديث نقطة التوقف مع الحفاظ على القناة",
            int(row["last_message_id"]) == 140 and row["channel"] == "chan",
            f"الصف: {row}",
        )

        # العدّاد اليومي والسقف
        day = "2026-01-01"
        check(
            "العدّاد اليومي يبدأ من صفر",
            await db.get_scraper_daily_count("history:daily", day) == 0,
            "العدّاد ليس صفراً",
        )
        reserved = [await db.reserve_scraper_slot("history:daily", day, 3) for _ in range(4)]
        check(
            "السقف اليومي يوقف الحجز بعد الحد (3)",
            reserved == [True, True, True, False],
            f"النتيجة: {reserved}",
        )
        check(
            "عدّاد اليوم يساوي عدد الحجوزات",
            await db.get_scraper_daily_count("history:daily", day) == 3,
            "العدّاد غير مطابق",
        )
        check(
            "يوم جديد يبدأ العدّاد من الصفر",
            await db.get_scraper_daily_count("history:daily", "2026-01-02") == 0,
            "العدّاد لم يُصفَّر لليوم الجديد",
        )
        check(
            "الحجز في يوم جديد ينجح",
            await db.reserve_scraper_slot("history:daily", "2026-01-02", 3) is True,
            "رُفض الحجز في يوم جديد",
        )

        # سجل المعالجة (منع التكرار)
        first = await db.mark_scraper_processed("scraper", "chan", 500, title="فيلم")
        second = await db.mark_scraper_processed("scraper", "chan", 500, title="فيلم")
        check(
            "تسجيل رسالة جديدة يعيد True",
            first is True,
            "لم تُسجَّل الرسالة",
        )
        check(
            "تسجيل نفس الرسالة يعيد False (منع التكرار)",
            second is False,
            "سُجّلت الرسالة مرتين",
        )
        check(
            "is_scraper_processed يعيد True للرسالة المسجّلة",
            await db.is_scraper_processed("scraper", "chan", 500) is True,
            "لم تُعتبر الرسالة معالجة",
        )
        check(
            "is_scraper_processed يعيد False لرسالة غير مسجّلة",
            await db.is_scraper_processed("scraper", "chan", 501) is False,
            "اعتُبرت الرسالة معالجة",
        )
        check(
            "حالة المعالجة تُقرأ بشكل صحيح",
            await db.get_scraper_processed_status("scraper", "chan", 500) == "done",
            "الحالة غير مطابقة",
        )
        await db.mark_scraper_processed("scraper", "chan", 502, status="blocked")
        check(
            "حالة blocked تُحفظ لتحديد طلبات الاشتراك",
            await db.get_scraper_processed_status("scraper", "chan", 502) == "blocked",
            "الحالة لم تُحفظ",
        )
        check(
            "عدّ المنشورات المعالجة يعمل",
            await db.count_scraper_processed("scraper") == 2,
            "العدّ غير صحيح",
        )

        await db.close()


def test_scraper_parsing() -> None:
    print("\n== userbot_scraper.py: تحليل المنشورات ==")
    import userbot_scraper as us

    # استخراج رابط البوت
    check(
        "استخراج اسم البوت ورمز التشغيل من الرابط",
        us.extract_bot_start("https://t.me/Cinema_Bot?start=XYZ123") == ("Cinema_Bot", "XYZ123"),
        "فشل الاستخراج",
    )
    check(
        "استخراج الرابط بدون https",
        us.extract_bot_start("t.me/MoviesBot?start=abc") == ("MoviesBot", "abc"),
        "فشل الاستخراج",
    )
    check(
        "لا استخراج من رابط بلا رمز تشغيل",
        us.extract_bot_start("https://t.me/SomeChannel") is None,
        "استخرج خطأً",
    )

    # الأزرار
    msg = FakeMessage(
        buttons=[[FakeButton("مشاهدة", "https://t.me/Cinema_Bot?start=CODE9")]]
    )
    check(
        "العثور على زر البوت داخل الأزرار",
        us.find_start_button(msg) == ("Cinema_Bot", "CODE9"),
        "لم يُعثر على الزر",
    )
    msg_text_only = FakeMessage(text="https://t.me/OtherBot?start=ZZZ")
    check(
        "العثور على رابط البوت داخل النص",
        us.find_start_button(msg_text_only) == ("OtherBot", "ZZZ"),
        "لم يُعثر على الرابط",
    )

    # الفيديو
    check(
        "رسالة فيديو تُعدّ فيديو مباشر",
        us.has_video(FakeMessage(video=object())) is True,
        "لم تُكتشف كفيديو",
    )
    doc = SimpleNamespace(mime_type="video/mp4", attributes=[])
    check(
        "مستند فيديو يُعدّ فيديو",
        us.has_video(FakeMessage(document=doc)) is True,
        "لم يُكتشف كفيديو",
    )
    poster = FakeMessage(
        text="فيلم جديد",
        buttons=[[FakeButton("شاهد", "https://t.me/Movies_Bot?start=1")]],
    )
    check(
        "البوستر ليس فيديو مباشر",
        us.has_video(poster) is False,
        "اعتُبر البوستر فيديو",
    )
    check(
        "البوستر بالزر مرشّح للمعالجة",
        us.is_candidate(poster) is True,
        "لم يُعتبر مرشّحاً",
    )
    check(
        "الرسالة النصية الفارغة ليست مرشّحة",
        us.is_candidate(FakeMessage(text="إعلان")) is False,
        "اعتُبرت مرشّحة",
    )

    # طلب الاشتراك
    sub_btn = FakeMessage(
        text="يجب عليك الاشتراك في القناة",
        buttons=[[FakeButton("اشترك", "https://t.me/Required_Channel")]],
    )
    result = us.detect_subscription_request(sub_btn)
    check(
        "كشف طلب اشتراك عبر زر قناة",
        result is not None and result.get("channel") == "Required_Channel",
        f"النتيجة: {result}",
    )
    invite = FakeMessage(
        text="انضم للقناة",
        buttons=[[FakeButton("انضمام", "https://t.me/+AbCdEfGhIjK")]],
    )
    result = us.detect_subscription_request(invite)
    check(
        "كشف طلب اشتراك عبر رابط دعوة",
        result is not None and "+AbCdEfGhIjK" in (result.get("url") or ""),
        f"النتيجة: {result}",
    )
    no_sub = FakeMessage(
        text="شاهد الفيلم الآن",
        buttons=[[FakeButton("تحميل", "https://t.me/Cinema_Bot?start=CODE")]],
    )
    check(
        "لا يُعتبر رابط البوت طلب اشتراك",
        us.detect_subscription_request(no_sub) is None,
        "اعتُبر طلب اشتراك",
    )
    plain = FakeMessage(text="الفيلم متاح الآن بجودة عالية")
    check(
        "النص العادي ليس طلب اشتراك",
        us.detect_subscription_request(plain) is None,
        "اعتُبر طلب اشتراك",
    )

    # تطبيع أسماء القنوات والبوتات
    check(
        "تطبيع رابط القناة",
        us.normalize_channel("https://t.me/My_Channel/") == "My_Channel",
        "فشل التطبيع",
    )
    check(
        "تطبيع اسم البوت",
        us.normalize_username("@CinemaOne1_Bot") == "CinemaOne1_Bot",
        "فشل التطبيع",
    )


def test_scraper_config() -> None:
    print("\n== userbot_scraper.py: قراءة الإعدادات ==")
    import userbot_scraper as us

    saved = dict(os.environ)
    for key in (
        "API_ID",
        "API_HASH",
        "TARGET_BOT_USERNAME",
        "SOURCE_CHANNELS",
        "SCRAPER_MODE",
    ):
        os.environ.pop(key, None)

    try:
        us.load_scraper_config()
        check("رفض الإعدادات الناقصة", False, "لم يُرفض أي خطأ")
    except RuntimeError:
        check("رفض الإعدادات الناقصة", True)

    os.environ["API_ID"] = "12345"
    os.environ["API_HASH"] = "hash_value"
    os.environ["TARGET_BOT_USERNAME"] = "@CinemaOne1_Bot"
    os.environ["SOURCE_CHANNELS"] = "@Chan_A, https://t.me/Chan_B , -1001234567890"

    cfg = us.load_scraper_config("monitor")
    check("قراءة API_ID", cfg.api_id == 12345, f"القيمة: {cfg.api_id}")
    check("قراءة بوت الهدف", cfg.target_bot == "CinemaOne1_Bot", f"القيمة: {cfg.target_bot}")
    check(
        "قراءة قنوات المصدر وتوحيدها",
        cfg.source_channels == ("Chan_A", "Chan_B", "-1001234567890"),
        f"القيمة: {cfg.source_channels}",
    )
    check("الوضع من سطر الأوامر", cfg.mode == "monitor", f"القيمة: {cfg.mode}")
    check(
        "فاصل المنشورات الجديدة 45–90 ثانية",
        (cfg.new_delay_min, cfg.new_delay_max) == (45.0, 90.0),
        f"القيمة: {cfg.new_delay_min}-{cfg.new_delay_max}",
    )
    check(
        "فاصل الأرشيف 3–5 دقائق",
        (cfg.history_delay_min, cfg.history_delay_max) == (180.0, 300.0),
        f"القيمة: {cfg.history_delay_min}-{cfg.history_delay_max}",
    )
    check(
        "سقف السحب اليومي 15 فيلماً",
        cfg.history_daily_limit == 15,
        f"القيمة: {cfg.history_daily_limit}",
    )

    os.environ["SCRAPER_MODE"] = "history"
    cfg = us.load_scraper_config()
    check("الوضع من البيئة", cfg.mode == "history", f"القيمة: {cfg.mode}")

    os.environ["SCRAPER_MODE"] = "wrong"
    try:
        us.load_scraper_config()
        check("رفض وضع غير معروف", False, "لم يُرفض")
    except RuntimeError:
        check("رفض وضع غير معروف", True)

    os.environ.clear()
    os.environ.update(saved)


def test_env_file() -> None:
    print("\n== userbot_scraper.py: قراءة ملف .env ==")
    import userbot_scraper as us

    saved = dict(os.environ)
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp) / ".env"
        env_file.write_text(
            "# تعليق\nAPI_ID=999\nAPI_HASH='quoted_hash'\nTARGET_BOT_USERNAME=@Bot_X\n",
            encoding="utf-8",
        )
        os.environ.pop("API_ID", None)
        us.load_env_file(env_file)
        check("قراءة API_ID من .env", os.environ.get("API_ID") == "999", "لم يُقرأ")
        check(
            "قراءة API_HASH مع إزالة الأقواس",
            os.environ.get("API_HASH") == "quoted_hash",
            f"القيمة: {os.environ.get('API_HASH')}",
        )
        check(
            "قراءة بوت الهدف من .env",
            os.environ.get("TARGET_BOT_USERNAME") == "@Bot_X",
            "لم يُقرأ",
        )
    os.environ.clear()
    os.environ.update(saved)


async def main() -> int:
    test_config_userbot_id()
    await test_database_checkpoints()
    test_scraper_parsing()
    test_scraper_config()
    test_env_file()

    print("\n" + "=" * 60)
    print(f"نجح: {len(PASSED)} | فشل: {len(FAILED)}")
    if FAILED:
        print("\nالإخفاقات:")
        for item in FAILED:
            print(f"  - {item}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))