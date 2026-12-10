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
import hashlib
import logging
import hmac
import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, Chat, Message, Update, User
from aiohttp import web

try:
    import aiogram as _aiogram
except ImportError:  # pragma: no cover - نادر
    _aiogram = None  # type: ignore[assignment]

from admin_handlers import router as admin_router
from admin_handlers import run_backup, stop_episode_worker
from ai_assistant import AIAssistant
from auto_publisher import router as auto_router
from archive_watcher import router as archive_router
from archive_watcher import start_archive_worker, stop_archive_worker
from config import settings
from database import Database
from db_backup import DatabaseBackupManager, restore_database_from_archive
from locales import TEXT
from middlewares import DatabaseMiddleware, SubscriptionMiddleware, UserStateMiddleware
from services import notify_admin, set_translator
from tmdb_api import OverviewTranslator, TMDBClient
from user_handlers import chat_router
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
    BotCommand(command="import", description="استيراد الحلقات من ملف CSV"),
    BotCommand(command="codes", description="رموز الأعمال المنشورة"),
]


# ---------------------------------------------------------------------------
# التحقق من رمز البوت (متوافق مع جميع إصدارات aiogram)
# ---------------------------------------------------------------------------
# ملاحظة مهمة:
#   أسماء الاستثناءات في aiogram تختلف بين الإصدارات؛ فاستثناء
#   "TokenValidationError" مثلاً يتوفّر من aiogram 3.25 فصاعداً فقط،
#   واستيراده من aiogram.utils.token يُسقط التطبيق على الإصدارات الأقدم
#   (3.24 وما قبلها) بخطأ ImportError. لذلك لا نستورد أي اسم محدّد من
#   تلك الوحدة، ونستخدم الاستثناء العام Exception في كل مواضع الفحص.
# ---------------------------------------------------------------------------
def ensure_valid_token(token: str) -> str:
    """
    فحص صيغة رمز البوت قبل إنشاء كائن Bot.

    ترمي استثناءً عاماً (RuntimeError وهو تابع لـ Exception) برسالة عربية
    واضحة، فيظهر سبب الخطأ في سجل Render بدل انهيار غامض.
    """
    cleaned = (token or "").strip()
    if not cleaned:
        raise RuntimeError(
            "BOT_TOKEN غير مضبوط. انسخ ملف .env.example إلى .env "
            "وضع رمز البوت الذي حصلت عليه من BotFather."
        )
    if ":" not in cleaned:
        raise RuntimeError(
            "صيغة BOT_TOKEN غير صحيحة: يجب أن يكون بالشكل <رقم_البوت>:<الرمز>."
        )
    head, _, tail = cleaned.partition(":")
    if len(head) < 5 or len(tail) < 20:
        raise RuntimeError(
            "رمز البوت يبدو ناقصاً أو مبتوراً. انسخه كاملاً من BotFather "
            "دون مسافات أو علامات اقتباس."
        )
    return cleaned


# ---------------------------------------------------------------------------
# خادم الويب المدمج (aiohttp) — يحوّل البوت إلى Web Service على Render
# ---------------------------------------------------------------------------
# الغرض: تشغيلة Bوت عبر Polling داخل حاوية Render تتطلّب أن يستمع
# التطبيق على منفذ محدَّد (PORT)، وإلا أنهت المنصة الخدمة.
# مسار /health يرد بـ "OK" ليعمل كفحص حالة (health check) في Render.
# ---------------------------------------------------------------------------
async def health_handler(request: web.Request) -> web.Response:
    """
    مسار فحص الحالة: يرد بالنص "OK" كنص عادي.

    تستخدمه Render كأ فحص صحة، ويصلح أيضاً للخدمات الدورية التي
    تمنع إيقاف الخدمة المجانية بعد الخمول.
    """
    return web.Response(text="OK", content_type="text/plain")


async def root_handler(request: web.Request) -> web.Response:
    """
    صفحة جذرية تعرض حالة البوت ونسخة aiogram ونسخة النشر ونبض البوتات.

    فائدتها التشخيصية: تخبرك أي إصدار من الكود يعمل فعلياً على الخادم،
    وأي البوتات تعمل الآن — فيُستبعد الالتباس بين نسخة محلية وأخرى منشورة.
    """
    username = request.app.get("bot_username") or "CinemaOne1_Bot"
    version = request.app.get("aiogram_version") or "?"
    commit = request.app.get("commit") or "local"
    port = request.app.get("port") or "?"
    db: Database | None = request.app.get("db")

    lines = [
        f"Cinema One Bot is running. @{username}",
        f"aiogram: {version}",
        f"build: {commit}",
        f"port: {port}",
    ]

    if db is not None:
        try:
            beats = await db.get_heartbeats()
        except Exception:  # pragma: no cover - تشخيص فقط
            beats = []
        if beats:
            lines.append("bots:")
            for beat in beats:
                updated = beat.get("updated_at") or "?"
                age = _seconds_since(updated)
                lines.append(
                    f"  - @{beat.get('username') or '?'} "
                    f"[{beat.get('role') or '?'}] "
                    f"last heartbeat: {age}s ago"
                )

        try:
            diagnostics = await db.get_diagnostics()
        except Exception:  # pragma: no cover - تشخيص فقط
            diagnostics = {}

        if diagnostics.get("updates_seen"):
            lines.append(f"updates seen: {diagnostics['updates_seen']}")
        if diagnostics.get("last_update"):
            lines.append(f"last update: {diagnostics['last_update']}")
        if diagnostics.get("last_error"):
            lines.append(f"last error: {diagnostics['last_error'][:600]}")

    return web.Response(text="\n".join(lines), content_type="text/plain")


def _seconds_since(timestamp: str | None) -> int:
    """عدد الثواني منذ الطابع الزمني المخزَّن (أو -1 عند الفشل)."""
    if not timestamp:
        return -1
    try:
        parsed = datetime.fromisoformat(timestamp)
    except (ValueError, TypeError):
        return -1
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - parsed).total_seconds()))


async def selftest_handler(request: web.Request) -> web.Response:
    """
    فحص ذاتي حيّ: يمرّر رسالة /start عبر الموزّع المنشور فعلياً.

    يثبت أن نسخة الخادم تعمل (الوسيط + الراوتر + المعالج + تيليجرام)،
    بدل الاكتفاء بأن الخدمة تعمل.

    محمي بمفتاح سرّي (بصمة رمز البوت) حتى لا يستغله أحد في إرسال
    رسائل غير مرغوبة إلى حساب المالك.
    """
    key = request.query.get("k", "")
    expected = request.app.get("selftest_key") or ""
    if not expected or not hmac.compare_digest(key, expected):
        return web.Response(text="غير مصرّح", status=403)

    dp = request.app.get("dispatcher")
    bot = request.app.get("bot")
    settings = request.app.get("settings")
    if dp is None or bot is None or settings is None:
        return web.Response(text="غير جاهز", status=503)

    admin_id = settings.admin_id
    now = datetime.now(timezone.utc)
    message = Message(
        message_id=int.from_bytes(os.urandom(4), 'big'),
        date=now,
        chat=Chat(id=admin_id, type="private"),
        from_user=User(id=admin_id, is_bot=False, first_name='Selftest'),
        text="/start",
    )
    update = Update(
        update_id=int.from_bytes(os.urandom(4), 'big'), message=message
    )

    try:
        await dp.feed_update(bot, update)
    except Exception as exc:
        import traceback

        return web.Response(
            text=f"خطأ: {type(exc).__name__}: {exc}\n"
            + traceback.format_exc()[-1500:],
            status=500,
        )

    diag: dict[str, str] = {}
    db = request.app.get("db")
    if db is not None:
        try:
            diag = await db.get_diagnostics()
        except Exception:
            diag = {}

    # فحص اختياري للمساعد الذكي (?ai=1) — يثبت أن إعداد الذكاء
    # الاصطناعي في الخادم المنشور يعمل فعلاً.
    ai_report = ""
    if request.query.get("ai") in ("1", "true", "yes"):
        ai = request.app.get("ai")
        if ai is None or not getattr(ai, "is_available", False):
            ai_report = "المساعد الذكي غير مُهيّأ (AI_API_KEY أو AI_BASE_URL ناقص)"
        else:
            try:
                answer = await ai.ask(
                    "اقترح مسلسلاً واحداً بجملة واحدة.", language="ar"
                )
                ai_report = ((answer or "لم يصل رد")[:280]) + " | النموذج: " + (
                    getattr(ai, "last_model", "") or "?"
                )
            except Exception as exc:  # pragma: no cover - تشخيص فقط
                ai_report = f"خطأ: {type(exc).__name__}: {exc}"

    payload = {"diagnostics": diag}
    if ai_report:
        payload["ai"] = ai_report

    # فحص الاشتراك الإجباري (?sub=1) — يتحقق من قدرة الخادم المنشور
    # على قراءة عضوية الأعضاء في القناة الرئيسية فعلياً.
    if request.query.get("sub") in ("1", "true", "yes"):
        try:
            from subscription import check_subscription

            db_ref = request.app.get("db")
            is_sub, missing = await check_subscription(
                bot, db_ref, settings, settings.admin_id, force=True
            )
            payload["subscription"] = (
                f"admin subscribed: {is_sub} | missing: {missing}"
            )
        except Exception as exc:  # pragma: no cover - تشخيص فقط
            payload["subscription"] = f"error: {type(exc).__name__}: {exc}"

    return web.Response(
        text="تم بنجاح | " + json.dumps(payload, ensure_ascii=False),
        content_type="text/plain",
    )


async def start_web_server(
    settings: Any,
    bot_username: str,
    db: Database | None = None,
    dp: Dispatcher | None = None,
    bot: Bot | None = None,
    ai: Any | None = None,
) -> web.AppRunner:
    """
    تشغيل خادم الويب المدمج وإرجاع مُشغّله (AppRunner) لإيقافه لاحقاً.

    لا يفشل التطبيق إن تعذّر حجز المنفذ: يُسجَّل الخطأ ويُكمل البوت
    عمله بالـ Polling (مفيد للتشغيل المحلي أو عند تعارض المنفذ).
    """
    app = web.Application()
    app["bot_username"] = bot_username
    app["db"] = db
    app["aiogram_version"] = getattr(_aiogram, "__version__", "?")
    app["commit"] = os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("GIT_COMMIT") or "local"
    app["port"] = settings.port
    app["settings"] = settings
    app["dispatcher"] = dp
    app["bot"] = bot
    app["ai"] = ai
    app["selftest_key"] = hashlib.sha256(
        str(getattr(settings, "bot_token", "") or "").encode()
    ).hexdigest()[:16]
    app.router.add_get("/health", health_handler)
    app.router.add_get("/", root_handler)
    app.router.add_get("/selftest", selftest_handler)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, settings.web_host, settings.port)
    await site.start()
    logger.info(
        "خادم الويب يعمل على %s:%s — المسار /health جاهز",
        settings.web_host,
        settings.port,
    )
    return runner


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
async def on_startup(
    bot: Bot,
    db: Database,
    tmdb: TMDBClient,
    ai: AIAssistant,
    runtime: dict[str, Any],
) -> None:
    """تهيئة الخدمات بعد بدء التشغيل."""
    settings.ensure_dirs()

    # --- الاستعادة التلقائية لقاعدة البيانات من قناة الأرشيف ---
    # إذا كانت قاعدة البيانات المحلية جديدة أو فارغة (وهو حال القرص
    # المؤقت على Render بعد كل نشر) تُستعاد آخر نسخة مثبتة في قناة
    # الأرشيف *قبل* فتح الاتصال واستقبال أي رسالة.
    try:
        await restore_database_from_archive(bot, settings)
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("تعذّرت استعادة قاعدة البيانات من الأرشيف: %s", exc)

    await db.connect()
    await db.init()
    await tmdb.start()
    await ai.start()

    # --- مدير النسخ الاحتياطي التلقائي ---
    # كل إضافة/نشر/تعديل إعدادات يجدول نسخة (debounce 10 ثوانٍ) تُرفع
    # صامتة إلى قناة الأرشيف وتُثبَّت، فتُحفظ البيانات دائماً.
    backup_manager = DatabaseBackupManager(
        bot=bot,
        settings=settings,
        db_path=settings.database_path,
    )
    db.set_mutation_listener(backup_manager.request_backup)
    runtime["db_backup_manager"] = backup_manager
    logger.info(
        "النسخ الاحتياطي التلقائي: %s",
        "مفعّل (كل 10 ثوانٍ بعد آخر تعديل)" if backup_manager.enabled
        else "معطّل لهذا البوت",
    )

    # --- عامل طابور الأرشيف ---
    # يعالج رسائل قناة الأرشيف واحدة تلو الأخرى فلا يسقط أي فيلم.
    await start_archive_worker(db, settings, tmdb)

    try:
        me = await bot.get_me()
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "تعذّر الاتصال بتيليجرام. تأكد من صحة BOT_TOKEN ومن أن البوت "
            "ليس موقوفاً: %s",
            exc,
        )
        raise
    runtime["bot_username"] = me.username
    logger.info("البوت يعمل باسم: @%s (المعرّف: %s)", me.username, me.id)
    logger.info("الدور: %s", "ناشر" if settings.is_primary else "خدمة/احتياطي")
    logger.info("عدد البوتات على أزرار المشاهدة: %d", len(settings.server_bots))

    try:
        await bot.set_my_commands(COMMANDS)
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("تعذّر ضبط أوامر البوت: %s", exc)

    # --- تهيئة قنوات الاشتراك الإجباري ---
    # تُضاف القناة الرئيسية تلقائياً إلى جدول القنوات، فتعمل الميزة
    # حتى مع قاعدة بيانات جديدة تماماً.
    try:
        from subscription import seed_main_channel

        if await seed_main_channel(db, settings):
            logger.info(
                "تمت تهيئة قناة الاشتراك الإجباري: %s", settings.main_channel_id
            )
    except Exception as exc:  # pragma: no cover - تشخيص فقط
        logger.warning("تعذّرت تهيئة قنوات الاشتراك الإجباري: %s", exc)

    # --- التحقق من جاهزية فحص الاشتراك الإجباري ---
    # (يتطلب أن يكون البوت مشرفاً في القناة الرئيسية)
    try:
        await bot.get_chat_member(settings.main_channel_id, bot.id)
        logger.info(
            "فحص الاشتراك الإجباري جاهز على القناة %s.",
            settings.main_channel_id,
        )
    except Exception as exc:  # pragma: no cover - تشخيص فقط
        logger.warning(
            "تعذّر فحص العضوية في القناة الرئيسية %s: %s — تأكد أن البوت "
            "مشرف فيها (مع صلاحية قراءة الأعضاء) وإلا لن يتمكّن أحد من المشاهدة.",
            settings.main_channel_id,
            exc,
        )

    # --- نبض حياة البوت (للتشخيص متعدد البوتات) ---
    token_hash = hashlib.sha256(settings.bot_token.encode()).hexdigest()[:16]
    await db.upsert_heartbeat(
        token_hash=token_hash,
        username=me.username,
        role=settings.bot_role,
        pid=os.getpid(),
    )

    async def heartbeat_loop() -> None:
        while True:
            try:
                await asyncio.sleep(60)
                await db.upsert_heartbeat(
                    token_hash=token_hash,
                    username=me.username,
                    role=settings.bot_role,
                    pid=os.getpid(),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - تشخيص فقط
                logger.warning("تعذّر تحديث نبض البوت: %s", exc)

    runtime["heartbeat_task"] = asyncio.create_task(heartbeat_loop())

    # --- تشغيل خادم الويب المدمج ---
    if settings.web_enabled:
        try:
            runtime["web_runner"] = await start_web_server(
                settings, me.username, db, runtime.get("dispatcher"), bot, ai
            )
        except OSError as exc:
            logger.error(
                "تعذّر تشغيل خادم الويب على المنفذ %s: %s "
                "(يستمر البوت بالـ Polling)",
                settings.port,
                exc,
            )
    else:
        logger.info("خادم الويب المدمج معطّل (WEB_ENABLED=false).")


async def on_shutdown(
    bot: Bot,
    db: Database,
    tmdb: TMDBClient,
    ai: AIAssistant,
    runtime: dict[str, Any],
) -> None:
    """إغلاق الخدمات بأمان."""
    logger.info("جارٍ إغلاق البوت...")

    heartbeat_task: asyncio.Task | None = runtime.get("heartbeat_task")
    if heartbeat_task is not None:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except (asyncio.CancelledError, Exception):
            pass

    runner: web.AppRunner | None = runtime.get("web_runner")
    if runner is not None:
        try:
            await runner.cleanup()
            logger.info("أُوقف خادم الويب.")
        except Exception as exc:  # pragma: no cover - إيقاف
            logger.warning("تعذّر إيقاف خادم الويب: %s", exc)

    await stop_archive_worker()
    await stop_episode_worker()

    backup_manager = runtime.get("db_backup_manager")
    if backup_manager is not None:
        backup_manager.close()

    await tmdb.close()
    await ai.close()
    await db.close()


# ---------------------------------------------------------------------------
# نقطة التشغيل
# ---------------------------------------------------------------------------
def build_dispatcher(
    bot: Bot,
    db: Database,
    tmdb: TMDBClient,
    ai: AIAssistant,
    settings: Any,
    runtime: dict[str, Any],
) -> Dispatcher:
    """
    بناء الموزّع (Dispatcher) بكل الوسائط والراوترات.

    منفصل عن main() ليكون قابلاً للاختبار: يمكن تغذية تحديثات حقيقية
    عبر dp.feed_update(...) للتحقق من سلسلة المعالجة كاملة.
    """
    dp = Dispatcher(storage=MemoryStorage())

    # الوسائط الخارجية (خارجية تحديث واحد تنطبق على كل أنواع التحديثات)
    # ملاحظة: في aiogram 3 تُنفَّذ الوسائط الخارجية بترتيب التسجيل،
    # فأول مسجَّل هو الأ outermost.
    #
    # 1) SubscriptionMiddleware أولاً: حارس الاشتراك الإجباري يمنع أي
    #    استخدام للبوت قبل التحقق (رسائل وأزرار وذكاء اصطناعي).
    # 2) DatabaseMiddleware: يحقن الخدمات (db/settings/tmdb/ai) في data.
    # 3) UserStateMiddleware: ينشئ/يحدّث سجل المستخدم ويضبط is_new.
    dp.update.outer_middleware(
        SubscriptionMiddleware(db=db, settings=settings)
    )
    dp.update.outer_middleware(
        DatabaseMiddleware(db=db, settings=settings, tmdb=tmdb, ai=ai)
    )
    dp.update.outer_middleware(UserStateMiddleware(db=db))

    # الراوترات بالترتيب:
    #   0) النشر التلقائي من حساب اليوزربوت — أولاً كي لا يبتلع أي
    #      راوتر آخر ملفات الفيديو الواردة منه.
    #   1) المستخدم (الأوامر والتصفح والتدفّقات)
    #   2) لوحة الأدمن (أوامر الإدارة)
    #   3) المحادثة الحرّة مع المساعد الذكي — أخيراً كي لا يبتلع
    #      أوامر البوت أو الإدارة.
    dp.include_router(auto_router)
    dp.include_router(user_router)
    dp.include_router(admin_router)
    # مراقبة قناة الأرشيف (فهرسة الملفات الجديدة تلقائياً)
    dp.include_router(archive_router)
    dp.include_router(chat_router)

    # معالج الأخطاء العام — يحفظ الخطأ في قاعدة البيانات ليظهر في صفحة الحالة
    last_alert_at: float = 0.0

    @dp.errors()
    async def error_handler(event: Any, update: Any) -> bool:
        logger.exception("خطأ أثناء معالجة التحديث: %s", update)
        try:
            import traceback

            exc = getattr(event, "exception", None)
            detail = (
                "".join(
                    traceback.format_exception(
                        type(exc), exc, exc.__traceback__
                    )[-5:]
                )
                if exc
                else ""
            )
            await db.set_diagnostic(
                "last_error",
                f"{type(exc).__name__}: {exc}\n{detail}"[:1200] if exc else "unknown error",
            )
            await db.set_diagnostic(
                "last_error_at", datetime.now(timezone.utc).isoformat()
            )
        except Exception:  # pragma: no cover - تشخيص فقط
            pass

        # --- شبكة أمان: إشعار المالك فوراً بأي خطأ غير معالَج ---
        # (بدون ذلك يبتلع معالج الأخطاء الاستثناء بصمت ولا يُعرف أن البوت متوقف)
        try:
            nonlocal last_alert_at
            exc = getattr(event, "exception", None)
            now = time.monotonic()
            if exc is not None and (now - last_alert_at) > 60:
                last_alert_at = now
                update_id = getattr(update, "update_id", "?")
                await notify_admin(
                    bot,
                    settings,
                    "⚠️ <b>خطأ في البوت</b>\n"
                    f"<code>{type(exc).__name__}</code>: {str(exc)[:300]}\n\n"
                    f"<i>update_id: {update_id}</i>",
                )
        except Exception:  # pragma: no cover - إشعار فقط
            pass
        return True

    runtime["dispatcher"] = dp
    runtime["bot"] = bot
    register_lifecycle(dp, bot, db, tmdb, ai, runtime)
    return dp


def register_lifecycle(
    dp: Dispatcher,
    bot: Bot,
    db: Database,
    tmdb: TMDBClient,
    ai: AIAssistant,
    runtime: dict[str, Any],
) -> None:
    """
    تسجيل دوال الإقلاع والإغلاق في الموزّع (Dispatcher).

    ملاحظة مهمة:
        `dp.startup.register` في aiogram 3 يقبل المعالِج فقط، ولا يقبل وسائط
        إضافية (تُفسَّر كـ filters وتُسقط الإقلاع بخطأ TypeError).
        لذلك نغلّف دوال الإقلاف والإغلاق في دوال مغلقة تلتقط الاعتماديات.
    """
    async def _on_startup(*_args: Any) -> None:
        await on_startup(bot, db, tmdb, ai, runtime)

    async def _on_shutdown(*_args: Any) -> None:
        await on_shutdown(bot, db, tmdb, ai, runtime)

    dp.startup.register(_on_startup)
    dp.shutdown.register(_on_shutdown)


async def main() -> None:
    """بدء الاستقبال عبر Polling."""
    # --- التحقق من الرمز قبل إنشاء البوت (استثناء عام، متوافق مع كل الإصدارات) ---
    try:
        token = ensure_valid_token(settings.bot_token)
    except Exception as exc:  # noqa: BLE001 - نعرض الرسالة كما هي
        logger.error("%s", exc)
        return

    try:
        bot = Bot(
            token=token,
            default=DefaultBotProperties(parse_mode="HTML"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("تعذّر إنشاء البوت. تأكد من صحة BOT_TOKEN: %s", exc)
        return

    # --- استعادة قاعدة البيانات من قناة الأرشيف (أقرب نقطة للإقلاع) ---
    # تُنفَّذ قبل بدء الـ Polling حتى لا يستقبل البوت أي رسالة قبل
    # استرجاع آخر نسخة احتياطية (مهم على Render بسبب القرص المؤقت).
    try:
        await restore_database_from_archive(bot, settings)
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("تعذّرت استعادة قاعدة البيانات من الأرشيف: %s", exc)

    dp = Dispatcher(storage=MemoryStorage())

    # قاعدة بيانات محلية فقط: SQLite عبر aiosqlite (ملف cinemaone.db)
    db = Database(settings.database_path)
    # مترجم القصة: Google Translate المجاني أولاً، ثم OpenRouter كبديل
    translator = OverviewTranslator(
        ai_api_key=settings.ai_api_key,
        ai_base_url=settings.ai_base_url,
        ai_model=settings.ai_model,
        ai_models=settings.ai_models,
    )
    set_translator(translator)
    tmdb = TMDBClient(
        api_key=settings.tmdb_api_key,
        language=settings.tmdb_language,
        fallback_language=settings.tmdb_fallback_language,
        translator=translator,
    )
    ai = AIAssistant(
        api_key=settings.ai_api_key,
        model=settings.ai_model,
        models=settings.ai_models,
        base_url=settings.ai_base_url,
        enabled=settings.ai_enabled,
        channel_context=settings.channel_rules,
        site_url=settings.ai_site_url,
        site_name=settings.ai_site_name,
    )

    runtime: dict[str, Any] = {}
    dp = build_dispatcher(bot, db, tmdb, ai, settings, runtime)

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
