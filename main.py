"""
main.py — نقطة الدخول والتشغيل (Composition Root)
==================================================
هنا تُركَّب كل القطع معاً:

    * تحميل متغيرات البيئة من ملف .env.
    * إنشاء البوت والموزّع (Dispatcher).
    * إنشاء قاعدة البيانات وعميل TMDB والمساعد الذكي.
    * تسجيل الوسائط (Middlewares) والراوترات (Routers).
    * تشغيل النسخ الاحتياطي التلقائي كل 24 ساعة.
    * استقبال التحديثات عبر Polling وإيقاف الخدمة بأمان.

للتشغيل:

    python main.py
"""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, Message
from aiogram.utils.token import Token

from admin_handlers import router as admin_router
from admin_handlers import run_backup
from ai_assistant import AIAssistant
from config import settings
from database import Database
from locales import TEXT
from middlewares import DatabaseMiddleware, UserStateMiddleware
from tmdb_api import TMDBClient
from user_handlers import router as user_router

# ---------------------------------------------------------------------------
# تحميل متغيرات البيئة
# ---------------------------------------------------------------------------
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - اختياري
    pass

# إعادة تحميل الإعدادات بعد قراءة .env
import importlib
import config as config_module

importlib.reload(config_module)
settings = config_module.settings

# ---------------------------------------------------------------------------
# السجلات
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("ximaplus")

# ---------------------------------------------------------------------------
# روابط الأقسام في ||
# ---------------------------------------------------------------------------
COMMANDS: list[BotCommand] = [
    BotCommand(command="start", description="البدء / فتح عمل"),
    BotCommand(command="catalog", description="تصفح الأعمال المنشورة"),
    BotCommand(command="profile", description="حسابي ونقاطي ورتبتي"),
    BotCommand(command="ask", description="اسأل المساعد الذكي"),
    BotCommand(command="help", description="دليل الاستخدام"),
    BotCommand(command="id", description="معرّف حسابي"),
    BotCommand(command="admin", description="لوحة الإدارة (للمالك فقط)"),
]


# ---------------------------------------------------------------------------
# حلقة النسخ الاحتياطي التلقائي
# ---------------------------------------------------------------------------
async def backup_loop(bot: Bot, db: Database) -> None:
    """
    إرسال نسخة احتياطية من ملف database.db إلى حساب المالك كل 24 ساعة.

    المهمة تعمل في الخلفية طوال عمر البوت، وتتوقف تلقائياً عند الإغلاق.
    """
    interval = max(1, settings.backup_interval_hours) * 3600
    logger.info("بدأت حلقة النسخ الاحتياطي (كل %d ساعة).", settings.backup_interval_hours)

    while True:
        try:
            await asyncio.sleep(interval)
            if not settings.backup_enabled:
                logger.info("النسخ الاحتياطي التلقائي معطّل؛ تخطّي الدورة.")
                continue
            ok = await run_backup(bot, settings, db)
            logger.info("النسخ الاحتياطي الدوري: %s", "تم" if ok else "فشل")
        except asyncio.CancelledError:
            logger.info("أُوقفت حلقة النسخ الاحتياطي.")
            raise
        except Exception as exc:  # pragma: no cover - شبكة / نظام ملفات
            logger.error("خطأ في حلقة النسخ الاحتياطي: %s", exc)


# ---------------------------------------------------------------------------
# تجميع التطبيق
# ---------------------------------------------------------------------------
async def on_startup(bot: Bot, db: Database, tmdb: TMDBClient, ai: AIAssistant) -> None:
    """تهيئة الخدمات بعد بدء التشغيل."""
    settings.ensure_dirs()

    await db.connect()
    await db.init()
    await tmdb.start()
    await ai.start()

    me = await bot.get_me()
    logger.info("البوت يعمل باسم: @%s (المعرّف: %s)", me.username, me.id)
    logger.info("الدور: %s", "ناشر" if settings.is_primary else "خدمة/احتياطي")
    logger.info("عدد البوتات على أزرار المشاهدة: %d", len(settings.server_bots))

    try:
        await bot.set_my_commands(COMMANDS)
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("تعذّر ضبط أوامر البوت: %s", exc)


async def on_shutdown(bot: Bot, db: Database, tmdb: TMDBClient, ai: AIAssistant) -> None:
    """إغلاق الخدمات بأمان."""
    logger.info("جارٍ إغلاق البوت...")
    await tmdb.close()
    await ai.close()
    await db.close()


# ---------------------------------------------------------------------------
# نقطة التشغيل
# ---------------------------------------------------------------------------
async def main() -> None:
    """بدء الاستقبال عبر Polling."""
    if not settings.bot_token:
        logger.error("BOT_TOKEN غير مضبوط. انسخ .env.example إلى .env واملأ القيم.")
        return

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode="HTML"),
    )

    dp = Dispatcher(storage=MemoryStorage())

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

    # الوسائط الخارجية (خارجية تحديث واحد تنطبق على كل أنواع التحديثات)
    # ملاحظة: في aiogram 3 تُنفَّذ الوسائط الخارجية بترتيب عكسي للتسجيل،
    # لذلك نُسجّل وسائط قاعدة البيانات أولاً لتكون UserStateMiddleware
    # هي الأ outermost (تُنشئ المستخدم قبل قراءة لغته).
    dp.update.outer_middleware(
        DatabaseMiddleware(db=db, settings=settings, tmdb=tmdb, ai=ai)
    )
    dp.update.outer_middleware(UserStateMiddleware(db=db))

    # الراوترات: المستخدم أولاً ثم لوحة الأدمن
    dp.include_router(user_router)
    dp.include_router(admin_router)

    # معالج الأخطاء العام
    @dp.errors()
    async def error_handler(event: Any, update: Any) -> bool:
        logger.exception("خطأ أثناء معالجة التحديث: %s", update)
        return True

    dp.startup.register(on_startup, bot, db, tmdb, ai)
    dp.shutdown.register(on_shutdown, bot, db, tmdb, ai)

    backup_task: asyncio.Task | None = None

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("بدأ استقبال التحديثات...")
        if settings.backup_enabled:
            backup_task = asyncio.create_task(backup_loop(bot, db))
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    except (KeyboardInterrupt, SystemExit):
        logger.info("تم إيقاف البوت يدوياً.")
    finally:
        if backup_task is not None:
            backup_task.cancel()
            try:
                await backup_task
            except (asyncio.CancelledError, Exception):
                pass
        await bot.session.close()
        logger.info("تم إغلاق الجلسة.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
