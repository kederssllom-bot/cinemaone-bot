"""
tests/episode_batch_check.py — فحص معالجة الحلقات بالدفعات (الطابور)
=================================================================
يتحقق من:
    * أن الحلقات المرسلة دفعةً واحدة تُحفظ بأرقام متسلسلة (1، 2، 3 …)
      وليست كلها بالرقم نفسه («الحلقة 1» لكل الحلقات).
    * أن غياب الرقم في النص يجعل الرقم = آخر حلقة محفوظة في نفس
      الموسم + واحد.
    * أن الرقم المكتوب في النص (كابشن أو اسم ملف) يُستخدم كما هو.
    * أن دالة الاستخراج لا تُرجع أي رقم افتراضي.

التشغيل:

    python -m tests.episode_batch_check
"""

from __future__ import annotations

import asyncio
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
from tests.smoke_test import FakeBot, FakeMessage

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


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "batch.db")
        await db.connect()
        await db.init()
        bot = FakeBot()
        state = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=111, user_id=111),
        )
        try:
            movie_id = await db.create_movie(
                code="BATCH01",
                media_type="tv",
                title_ar="مسلسل الدفعة",
                title_en="Batch Series",
                year=2024,
            )

            # --- 1) دفعة بلا أرقام ⇒ ترقيم تلقائي متسلسل ---
            await state.set_state(admin_handlers.AdminFlow.waiting_episodes)
            await state.update_data(staging_movie_id=movie_id, staged_message_ids=[])

            messages = [make_message(bot, 500 + index) for index in range(5)]
            # تُسلَّم الدفعة كلها معاً (كما يفعل aiogram مع الألبوم)
            await asyncio.gather(
                *(
                    admin_handlers.on_admin_episode(
                        message, db=db, settings=settings, lang="ar", state=state
                    )
                    for message in messages
                )
            )
            await admin_handlers.drain_episode_queue()

            episodes = await db.get_episodes(movie_id)
            numbers = [int(ep["episode_number"]) for ep in episodes]
            check(len(episodes) == 5, "استلام حلقات الدفعة كاملةً")
            check(numbers == [1, 2, 3, 4, 5], "ترقيم الدفعة متسلسل (1، 2، 3، 4، 5)")
            check(
                [int(ep["episode"]) for ep in episodes] == [1, 2, 3, 4, 5],
                "العمود التاريخي يوافق الرقم الحقيقي",
            )
            check(
                len({int(ep["episode_number"]) for ep in episodes}) == 5,
                "لا تكرار في أرقام الحلقات",
            )

            # --- 2) رقم في الكابشن ⇒ يُستخدم كما هو ---
            await state.set_state(admin_handlers.AdminFlow.waiting_episodes)
            await state.update_data(staging_movie_id=movie_id, staged_message_ids=[])
            message = make_message(bot, 600, caption="الحلقة 9")
            await admin_handlers.on_admin_episode(
                message, db=db, settings=settings, lang="ar", state=state
            )
            await admin_handlers.drain_episode_queue()
            episodes = await db.get_episodes(movie_id)
            check(
                int(episodes[-1]["episode_number"]) == 9,
                "الرقم المكتوب في النص يُستخدم كما هو",
            )

            # --- 3) إعادة رفع نفس الرقم ⇒ ترقيم تلقائي بعد آخر حلقة ---
            message = make_message(bot, 601, caption="الحلقة 9")
            await admin_handlers.on_admin_episode(
                message, db=db, settings=settings, lang="ar", state=state
            )
            await admin_handlers.drain_episode_queue()
            episodes = await db.get_episodes(movie_id)
            check(
                int(episodes[-1]["episode_number"]) == 10,
                "تكرار الرقم ⇒ آخر حلقة محفوظة + واحد",
            )

            # --- 4) الرقم في اسم الملف يُستخدم أيضاً ---
            message = make_message(bot, 602, file_name="series.s01e07.1080p.mp4")
            await admin_handlers.on_admin_episode(
                message, db=db, settings=settings, lang="ar", state=state
            )
            await admin_handlers.drain_episode_queue()
            episodes = await db.get_episodes(movie_id)
            numbers = [int(ep["episode_number"]) for ep in episodes]
            check(7 in numbers, "الرقم في اسم الملف (S01E07) يُستخدم")
            check(
                int(episodes[-1]["season"]) == 1,
                "الموسم من اسم الملف يُستخدم",
            )
            check(len(episodes) == 8, "عدد الحلقات بعد إضافة السابعة")

            # --- 5) الاستخراج لا يخترع أي رقم ---
            check(
                admin_handlers.extract_season_episode("ملف بلا أرقام") == (None, None),
                "لا رقم افتراضي عند غياب الأرقام",
            )
            check(
                admin_handlers.extract_season_episode("الحلقة 0") == (None, None),
                "الرقم صفر لا يُعتبر رقماً صالحاً",
            )
            check(
                admin_handlers.extract_season_episode("S01E03") == (1, 3),
                "الصيغة المدمجة تعمل",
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

