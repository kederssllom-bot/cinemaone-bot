"""
e2e_start.py — اختبار شامل حقيقي: تمرير رسالة /start عبر الموزّع نفسه.
====================================================================
الهدف: كشف أي خطأ في سلسلة معالجة الرسائل (وسيط -> راوتر -> معالج)
باستخدام بوت تيليجرام حقيقي، وإرسال رد فعلي للمالك.

لا يبدأ أي استقبال (polling) حتى لا يتعارض مع نسخة Render.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import traceback
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logging.getLogger("aiohttp").setLevel(logging.WARNING)

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.types import Chat, Message, Update, User

from ai_assistant import AIAssistant
from config import settings
from database import Database
from main import build_dispatcher
from tmdb_api import TMDBClient

ADMIN_ID = int(os.environ["ADMIN_ID"])


async def main() -> int:
    token = os.environ["BOT_TOKEN"]
    bot = Bot(token=token, default=DefaultBotProperties(parse_mode="HTML"))

    db = Database(settings.database_path)
    tmdb = TMDBClient(
        api_key=settings.tmdb_api_key,
        language=settings.tmdb_language,
        fallback_language=settings.tmdb_fallback_language,
    )
    ai = AIAssistant(
        api_key=settings.ai_api_key,
        model=settings.ai_model,
        enabled=settings.ai_enabled,
        channel_context=settings.channel_rules,
    )
    runtime: dict = {}
    dp = build_dispatcher(bot, db, tmdb, ai, settings, runtime)

    print("=== resolved update types ===")
    print(sorted(dp.resolve_used_update_types()))

    await dp.emit_startup()
    print("=== startup done, bot username:", runtime.get("bot_username"), "===")

    now = datetime.now(timezone.utc)
    chat = Chat(id=ADMIN_ID, type="private")
    from_user = User(
        id=ADMIN_ID,
        is_bot=False,
        first_name="Owner",
        last_name="E2E",
        username="e2e_owner",
        language_code="ar",
    )
    message = Message(
        message_id=999001,
        date=now,
        chat=chat,
        from_user=from_user,
        text="/start",
    )
    update = Update(update_id=999001, message=message)

    print("=== feeding update /start ===")
    try:
        await dp.feed_update(bot, update)
        print("=== feed_update returned without raising ===")
    except Exception:
        print("=== EXCEPTION FROM feed_update ===")
        traceback.print_exc()
        await dp.emit_shutdown()
        await bot.session.close()
        return 1

    try:
        diag = await db.get_diagnostics()
        print("=== diagnostics ===")
        for k, v in diag.items():
            print("  %s: %s" % (k, v))
    except Exception as exc:
        print("diagnostics read failed:", exc)

    await dp.emit_shutdown()
    await bot.session.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
