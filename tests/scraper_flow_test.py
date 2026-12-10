"""
tests/scraper_flow_test.py — اختبار تدفّق السكرابر (بلا شبكة)
============================================================
يستخدم عميل تيليجرام وهمياً للتأكد من:
    * المنشور المباشر (فيديو)  → يُنزَّل ويُرفع إلى بوت الهدف.
    * البوستر ذي زر (t.me/Bot?start=CODE) → إرسال /start للرمز، انتظار
      الفيديو، ثم رفعه لبوت الهدف.
    * رد بوت المصدر بطلب اشتراك → لا اشتراك تلقائي، بل تنبيه بالقناة،
      ولا يُرفع أي ملف.
    * طابور المنشورات الجديدة: ترتيب المعالجة وفاصل زمني بين كل عنصر.
    * نقاط التوقف: لا يُرسل نفس المنشور مرتين.

التشغيل:
    python3 tests/scraper_flow_test.py
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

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
# عميل تيليجرام وهمي
# ---------------------------------------------------------------------------
class FakeClient:
    """بديل مبسّط لـ TelegramClient يختبر منطق السكرابر بلا شبكة."""

    def __init__(self) -> None:
        self.sent_files: list[dict[str, Any]] = []
        self.sent_messages: list[tuple[Any, str]] = []
        self.handlers: list[Any] = []
        self.reply_factory: Any = None
        self.on_calls: int = 0
        self.last_sent_id: int = 0
        self.recent_messages: list[Any] = []

    async def get_entity(self, name: Any) -> Any:
        return SimpleNamespace(username=str(name), id=abs(hash(str(name))) % 100000)

    async def download_media(self, message: Any, file: Any = None) -> str:
        path = Path(str(file))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake-video-bytes")
        return str(path)

    async def send_file(self, entity: Any, file: Any = None, **kwargs: Any) -> Any:
        self.sent_files.append({"entity": entity, "file": file, **kwargs})
        return SimpleNamespace(id=len(self.sent_files))

    async def send_message(self, entity: Any, text: str) -> Any:
        self.sent_messages.append((entity, text))
        self.last_sent_id += 1
        if self.reply_factory is not None:
            reply = self.reply_factory(text)
            if reply is not None:
                await self.deliver(reply)
        return SimpleNamespace(id=self.last_sent_id)

    async def get_messages(self, entity: Any, limit: int = 0, **kwargs: Any) -> Any:
        """آخر الرسائل في المحادثة (كما في تيليجرام)."""
        messages = list(self.recent_messages)
        return messages[-limit:] if limit else messages

    async def deliver(self, message: Any) -> None:
        """توصيل رسالة وهمية إلى كل المعالجات المسجّلة."""
        for handler in list(self.handlers):
            await handler(SimpleNamespace(message=message))

    def on(self, event: Any = None) -> Any:
        """نفس سلوك client.on: ديكور يسجّل المعالج ويعيده."""
        self.on_calls += 1

        def decorator(func: Any) -> Any:
            self.add_event_handler(func, event)
            return func

        return decorator

    def add_event_handler(self, callback: Any, event: Any = None) -> None:
        self.handlers.append(callback)

    def remove_event_handler(self, callback: Any) -> None:
        if callback in self.handlers:
            self.handlers.remove(callback)


# صنف وهمي باسم DocumentAttributeFilename (السكربت يفحص اسم الصنف)
FilenameAttribute = type("DocumentAttributeFilename", (), {})


class FakeCallbackButton:
    """زر callback (له data) — مثل زر «مشاهدة» في بوت المصدر."""

    def __init__(self, text: str = "مشاهدة", data: bytes = b"watch") -> None:
        self.text = text
        self.data = data
        self.url = None


def make_button_message(message_id: int = 55, on_click: Any = None) -> Any:
    """رسالة فيها زر callback؛ الضغط عليه يستدعي on_click (إن وُجد)."""
    button = FakeCallbackButton()
    message = SimpleNamespace(
        id=message_id,
        text="اضغط لمشاهدة الفيلم",
        buttons=[[button]],
        video=None,
        document=None,
        media=None,
        chat_id=SimpleNamespace(channel_id=777),
        clicked=False,
        clicked_index=None,
    )

    async def click(index: int = 0) -> Any:
        message.clicked = True
        message.clicked_index = index
        if on_click is not None:
            await on_click()
        return True

    message.click = click
    return message


def make_video_message(message_id: int = 10, text: str = "") -> Any:
    document = SimpleNamespace(mime_type="video/mp4", attributes=[])
    attr = FilenameAttribute()
    attr.file_name = "Interstellar.2014.1080p.mp4"
    document.attributes.append(attr)
    return SimpleNamespace(
        id=message_id,
        text=text,
        buttons=[],
        video=object(),
        document=document,
        media=document,
        chat_id=SimpleNamespace(channel_id=555),
    )


def make_file_message(message_id: int = 60, text: str = "") -> Any:
    """رسالة تحمل ملفاً (ليس فيديو) — تُلتقط بفحص آخر الرسائل."""
    document = SimpleNamespace(mime_type="application/pdf", attributes=[])
    return SimpleNamespace(
        id=message_id,
        text=text,
        buttons=[],
        video=None,
        document=document,
        media=document,
        chat_id=SimpleNamespace(channel_id=777),
    )


def make_poster_message(message_id: int = 20, code: str = "CODE9") -> Any:
    button = SimpleNamespace(text="مشاهدة", url=f"https://t.me/Movies_Bot?start={code}")
    return SimpleNamespace(
        id=message_id,
        text="فيلم جديد بجودة عالية",
        buttons=[[button]],
        video=None,
        document=None,
        chat_id=SimpleNamespace(channel_id=555),
    )


def make_subscribe_reply() -> Any:
    button = SimpleNamespace(text="اشترك", url="https://t.me/Required_Channel")
    return SimpleNamespace(
        id=99,
        text="يجب عليك الاشتراك في القناة أولاً",
        buttons=[[button]],
        video=None,
        document=None,
        media=None,
        chat_id=SimpleNamespace(channel_id=777),
    )


class TempDB:
    """قاعدة بيانات مؤقتة تُغلق دائماً (وإلا علقت العملية عند الخروج)."""

    def __init__(self) -> None:
        from database import Database

        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "test.db")

    async def __aenter__(self) -> Any:
        await self.db.connect()
        await self.db.init()
        return self.db

    async def __aexit__(self, *exc: Any) -> None:
        await self.db.close()
        self._tmp.cleanup()


async def build_scraper(client: FakeClient, db: Any, **overrides: Any) -> Any:
    import userbot_scraper as us

    settings: dict[str, Any] = dict(
        api_id=1,
        api_hash="hash",
        target_bot="CinemaOne1_Bot",
        source_channels=("@Movies_A",),
        new_delay_min=0.01,
        new_delay_max=0.02,
        history_delay_min=0.01,
        history_delay_max=0.02,
        history_daily_limit=15,
        media_timeout=5,
        notify_target="me",
    )
    settings.update(overrides)
    cfg = us.ScraperConfig(**settings)
    scraper = us.Scraper(client, db, cfg)
    await scraper.setup()
    return scraper


async def test_direct_video() -> None:
    print("\n== المنشور المباشر (فيديو) ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db)

        message = make_video_message()
        status = await scraper.handle_message(message, "Movies_A")
        check("حالة المنشور المباشر = delivered", status == "delivered", f"الحالة: {status}")
        check(
            "تم رفع ملف واحد إلى بوت الهدف",
            len(client.sent_files) == 1,
            f"العدد: {len(client.sent_files)}",
        )
        if client.sent_files:
            sent = client.sent_files[0]
            check("الملف مرفوع لبوت الهدف", sent["entity"] is scraper.target_entity, "الكيان غير صحيح")
            check(
                "اسم الملف الأصلي محفوظ",
                "Interstellar.2014.1080p.mp4" in str(sent["file"]),
                f"المسار: {sent['file']}",
            )
            check(
                "الملف المؤقت حُذف بعد الرفع",
                not Path(str(sent["file"])).exists(),
                "الملف المؤقت ما زال موجوداً",
            )
        check(
            "لا رسائل نصية مرسلة في المسار المباشر",
            not client.sent_messages,
            f"الرسائل: {client.sent_messages}",
        )

        await db.mark_scraper_processed("scraper", "Movies_A", message.id, status="delivered")
        check(
            "الرسالة المسجّلة تُعتبر معالجة",
            await db.is_scraper_processed("scraper", "Movies_A", message.id) is True,
            "لم تُسجَّل",
        )


async def test_start_button_flow() -> None:
    print("\n== البوستر مع زر رابط بوت ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db)

        # بوت المصدر يردّ بفيديو بعد /start
        client.reply_factory = lambda text: make_video_message(777)

        poster = make_poster_message()
        status = await scraper.handle_message(poster, "Movies_A")
        check("حالة البوستر = delivered", status == "delivered", f"الحالة: {status}")
        check(
            "أُرسل /start مع رمز التشغيل",
            any("/start CODE9" in text for _, text in client.sent_messages),
            f"الرسائل: {[t for _, t in client.sent_messages]}",
        )
        check("تم رفع فيديو واحد", len(client.sent_files) == 1, f"العدد: {len(client.sent_files)}")
        if client.sent_files:
            check(
                "الكابشن مأخوذ من نص المنشور الأصلي",
                "فيلم جديد" in str(client.sent_files[0].get("caption") or ""),
                f"الكابشن: {client.sent_files[0].get('caption')!r}",
            )


async def test_auto_click_watch_button() -> None:
    print("\n== الضغط التلقائي على زر «مشاهدة» ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db)

        # بوت المصدر يردّ برسالة فيها زر «مشاهدة» (callback) بلا فيديو،
        # وبعد الضغط يرسل الفيديو.
        async def on_click() -> None:
            await client.deliver(make_video_message(778))

        button_message = make_button_message(55, on_click=on_click)
        client.reply_factory = lambda text: button_message

        poster = make_poster_message(22, "CODE11")
        status = await scraper.handle_message(poster, "Movies_A")
        check("حالة التدفّق = delivered", status == "delivered", f"الحالة: {status}")
        check("تم الضغط على الزر", button_message.clicked is True, "لم يُضغط الزر")
        check(
            "الضغط على الزر الأول (الفهرس 0)",
            button_message.clicked_index == 0,
            f"الفهرس: {button_message.clicked_index}",
        )
        check("تم رفع الفيديو بعد الضغط", len(client.sent_files) == 1, f"العدد: {len(client.sent_files)}")


async def test_poll_catches_video() -> None:
    print("\n== التقاط الفيديو عبر الفحص الدوري ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db, poll_interval=0.05, poll_limit=3)

        video = make_video_message(778)

        async def on_click() -> None:
            # الفيديو يصل ولا يمرّ عبر معالج الأحداث (الحالة التي كانت تفشل)
            client.recent_messages = [video]

        button_message = make_button_message(56, on_click=on_click)
        client.reply_factory = lambda text: button_message
        client.last_sent_id = 500  # رقم رسالة /start

        poster = make_poster_message(23, "CODE12")
        status = await scraper.handle_message(poster, "Movies_A")
        check(
            "حالة التدفّق = delivered (عبر الفحص الدوري)",
            status == "delivered",
            f"الحالة: {status}",
        )
        check("تم رفع الفيديو", len(client.sent_files) == 1, f"العدد: {len(client.sent_files)}")


async def test_poll_catches_any_media() -> None:
    print("\n== الفحص الدوري يلتقط أي رسالة وسائط ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db, poll_interval=0.05, poll_limit=3)

        file_message = make_file_message(779, text="ملف الفيلم")

        async def on_click() -> None:
            client.recent_messages = [file_message]

        button_message = make_button_message(58, on_click=on_click)
        client.reply_factory = lambda text: button_message
        client.last_sent_id = 500

        poster = make_poster_message(25, "CODE14")
        status = await scraper.handle_message(poster, "Movies_A")
        check("حالة التدفّق = delivered (ملف وسائط)", status == "delivered", f"الحالة: {status}")
        check("تم رفع الملف", len(client.sent_files) == 1, f"العدد: {len(client.sent_files)}")
        if client.sent_files:
            check(
                "الكابشن من نص الرسالة",
                client.sent_files[0].get("caption") == "ملف الفيلم",
                f"الكابشن: {client.sent_files[0].get('caption')!r}",
            )


async def test_poll_ignores_old_video() -> None:
    print("\n== الفحص الدوري لا يلتقط فيديو قديماً ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(
            client, db, poll_interval=0.05, poll_limit=3, media_timeout=1
        )

        async def on_click() -> None:
            # فيديو أقدم من رسالة /start ⇒ لا يُلتقط
            client.recent_messages = [make_video_message(400)]

        button_message = make_button_message(57, on_click=on_click)
        client.reply_factory = lambda text: button_message
        client.last_sent_id = 500

        poster = make_poster_message(24, "CODE13")
        status = await scraper.handle_message(poster, "Movies_A")
        check("لم تُرسل ملفات قديمة", not client.sent_files, "رُفع ملف قديم")
        check("الحالة ليست delivered", status != "delivered", f"الحالة: {status}")


async def test_monitor_registration() -> None:
    print("\n== تسجيل مستمع المراقبة ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db)
        await scraper.start_monitor()
        check(
            "استُخدم الديكور client.on(events.NewMessage)",
            client.on_calls == 1,
            f"عدد الاستدعاءات: {client.on_calls}",
        )
        check("تم تسجيل معالج واحد", len(client.handlers) == 1, f"العدد: {len(client.handlers)}")
        check("حُفظ مرجع المعالج", scraper._monitor_handler is not None, "لا مرجع")


async def test_subscribe_request() -> None:
    print("\n== طلب الاشتراك الإجباري ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db)

        client.reply_factory = lambda text: make_subscribe_reply()

        poster = make_poster_message(21, "CODE10")
        status = await scraper.handle_message(poster, "Movies_A")
        check("حالة المنشور = blocked", status == "blocked", f"الحالة: {status}")
        check("لم يُرفع أي ملف", not client.sent_files, "رُفع ملف رغم الحجب")
        alerts = [text for _, text in client.sent_messages if "اشتراك" in text]
        check("وصل تنبيه بالاشتراك", bool(alerts), f"الرسائل: {client.sent_messages}")
        if alerts:
            check(
                "التنبيه يحوي رابط القناة المطلوبة",
                "Required_Channel" in alerts[0],
                f"التنبيه: {alerts[0][:120]}",
            )


async def test_queue_worker() -> None:
    print("\n== طابور المنشورات الجديدة ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db)

        first = make_video_message(31)
        second = make_video_message(32)
        await scraper.queue.put((first, "Movies_A"))
        await scraper.queue.put((second, "Movies_A"))

        worker = asyncio.create_task(scraper.queue_worker())
        await asyncio.wait_for(scraper.queue.join(), timeout=10)
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass

        check("تم رفع الملفين", len(client.sent_files) == 2, f"العدد: {len(client.sent_files)}")
        check(
            "كلا المنشورين سُجِّلا في سجل المعالجة",
            await db.count_scraper_processed("scraper") == 2,
            f"العدد: {await db.count_scraper_processed('scraper')}",
        )


async def test_history_checkpoint() -> None:
    print("\n== نقطة توقف الأرشيف ==")
    async with TempDB() as db:
        client = FakeClient()
        scraper = await build_scraper(client, db)

        # قناة فيها ثلاث رسائل فيديو فقط (ترتيب تنازلي كما ي-return تيليجرام)
        page = [make_video_message(103), make_video_message(102), make_video_message(101)]

        async def fake_get_messages(entity: Any, limit: int = 0, offset_id: int = 0) -> Any:
            if offset_id:
                return [m for m in page if m.id < offset_id]
            return list(page)

        client.get_messages = fake_get_messages  # type: ignore[assignment]

        await scraper.scrape_history("Movies_A", object())

        check(
            "تم رفع أفلام الأرشيف",
            len(client.sent_files) == 3,
            f"العدد: {len(client.sent_files)}",
        )
        checkpoint = await db.get_scraper_checkpoint("history:Movies_A")
        check(
            "نقطة التوقف محفوظة (آخر رسالة معالجة 101)",
            checkpoint is not None and int(checkpoint["last_message_id"]) == 101,
            f"الصف: {checkpoint}",
        )

        # تشغيل ثانٍ: لا إعادة إرسال (نفس الرسائل مسجّلة)
        before = len(client.sent_files)
        await scraper.scrape_history("Movies_A", object())
        check(
            "لا إعادة إرسال في التشغيل الثاني",
            len(client.sent_files) == before,
            f"أُرسل {len(client.sent_files) - before} ملفاً مكرراً",
        )


async def main() -> int:
    await test_direct_video()
    await test_start_button_flow()
    await test_auto_click_watch_button()
    await test_poll_catches_video()
    await test_poll_catches_any_media()
    await test_poll_ignores_old_video()
    await test_monitor_registration()
    await test_subscribe_request()
    await test_queue_worker()
    await test_history_checkpoint()

    print("\n" + "=" * 60)
    print(f"نجح: {len(PASSED)} | فشل: {len(FAILED)}")
    if FAILED:
        print("\nالإخفاقات:")
        for item in FAILED:
            print(f"  - {item}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))