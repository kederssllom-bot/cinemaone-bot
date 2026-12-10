"""
middlewares.py — الوسائط (Middlewares)
=====================================
الوسائط هي طبقة الاعتراض التي تُغذّي المعالجات بالسياق المشترك:

    * تحميل المستخدم من قاعدة البيانات وتحديث اسمه.
    * تحديد لغة المستخدم وحقنها في المعالجات.
    * توفير الخدمات (قاعدة البيانات، TMDB، المساعد الذكي) داخل المعالجات
      عبر المعامل data بدل الاستيراد المباشر، ما يسهّل الاختبار.

كما توفّر فلتراً للتحقق من هوية الأدمن: أي مستخدم غير ADMIN_ID يُتجاهل
تماماً ولا يستقبل أي رد.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, User

from config import Settings
from database import Database
from locales import normalize_language, tr
from subscription import (
    extract_delivery_intent,
    extract_user_id,
    is_language_event,
    is_subscription_check_event,
    is_force_subscribe_enabled,
    missing_channels,
    prompt_subscribe,
)

logger = logging.getLogger(__name__)


async def resolve_bot_username(bot: Any) -> str | None:
    """
    استخراج اسم المستخدم (@username) من كائن البوت.

    ملاحظة حرجة (سبب توقف البوت عن الرد سابقاً):
        في aiogram 3 خاصية \"me\" هي **طريقة غير متزامنة** (Cached alias for
        getMe) وليست خاصية بيانات. فاستخدامها كقيمة مباشرة —
        `getattr(bot, "me", None).username` — يُنتج
        AttributeError: 'function' object has no attribute 'username'
        داخل الوسيط، فتُسقط **كل** التحديثات قبل وصولها إلى أي معالج
        (ويبتلع معالج الأخطاء الاستثناء بصمت).

    لذلك ننتظر الدالة إن كانت قابلة للاستدعاء، ونقرأ الخاصية إن كانت كائناً.
    """
    if bot is None:
        return None

    me = getattr(bot, "me", None)
    if callable(me):
        try:
            me = await me()
        except Exception as exc:  # pragma: no cover - شبكة فقط
            logger.warning("تعذّر جلب بيانات البوت: %s", exc)
            return None

    username = getattr(me, "username", None)
    return username or None


class DatabaseMiddleware(BaseMiddleware):
    """
    حقن الخدمات والمستخدم في data لكل تحديث قادم من تيليجرام.

    كل معالج يستقبل معاملات مثل:
        db       : Database
        settings : Settings
        tmdb     : TMDBClient
        ai       : AIAssistant
        lang     : str
        user     : dict (بيانات المستخدم)
        is_new   : bool (هل هذا أول ظهور للمستخدم؟)
    """

    def __init__(
        self,
        db: Database,
        settings: Settings,
        tmdb: Any,
        ai: Any,
    ) -> None:
        super().__init__()
        self.db = db
        self.settings = settings
        self.tmdb = tmdb
        self.ai = ai

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        # الخدمات المشتركة لكل المعالجات
        data["db"] = self.db
        data["settings"] = self.settings
        data["tmdb"] = self.tmdb
        data["ai"] = self.ai

        user: User | None = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        data["user"] = await self.db.get_user(user.id)
        data["lang"] = normalize_language(data["user"].get("language") if data["user"] else None)

        bot = data.get("bot")
        data["bot_username"] = await resolve_bot_username(bot)

        return await handler(event, data)


class SubscriptionMiddleware(BaseMiddleware):
    """
    حارس الاشتراك الإجباري — يمنع استخدام البوت بالكامل قبل التحقق.

    يعمل على مستوى التحديث كله (قبل أي راوتر)، فيمنع:
        * أوامر /start وأي رسالة نصية (ومنها المحادثة الحرّة مع الذكاء).
        * الضغط على أي زر (callback_query).
        * فتح بطاقة أي عمل أو طلب مشاهدة.

    ولا يعترض على:
        * زر «تحققت من الاشتراك» (وإلا استحال التحقق منه).
        * أزرار اختيار اللغة (حتى يتمكّن المستخدم من ضبط لغته).
        * حساب المالك (حماية من قفل الأدمن على نفسه).
    """

    def __init__(
        self,
        db: Database,
        settings: Settings,
        throttle: int = 30,
    ) -> None:
        super().__init__()
        self.db = db
        self.settings = settings
        self.throttle = throttle
        self._last_prompt: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not await is_force_subscribe_enabled(self.db, self.settings):
            return await handler(event, data)

        user_id = extract_user_id(event)
        if user_id is None:
            return await handler(event, data)

        # المالك لا يُحجب أبداً (حماية من القفل)
        if user_id == getattr(self.settings, "admin_id", 0):
            return await handler(event, data)

        # حساب اليوزربوت (من يرسل ملفات الفيديو للنشر التلقائي) لا يُحجب
        # أيضاً — وإلا لم تصل ملفاته إلى معالج النشر التلقائي أبداً.
        try:
            userbot_id = int(getattr(self.settings, "userbot_id", 0) or 0)
        except (TypeError, ValueError):
            userbot_id = 0
        if userbot_id and user_id == userbot_id:
            return await handler(event, data)

        # زر التحقق من الاشتراك واختيار اللغة يمرّان دائماً
        if is_subscription_check_event(event) or is_language_event(event):
            return await handler(event, data)

        # طلبات التشغيل (فتح رابط فيلم من القناة أو «▶️ مشاهدة الفيلم الآن»)
        # تمرّ إلى المعالج، فيتحقق من الاشتراك بنفسه ويحفظ النية حتى
        # تُسلَّم فور تأكيد المستخدم لاشتراكه.
        if extract_delivery_intent(event) is not None:
            return await handler(event, data)

        bot = data.get("bot")
        missing = await missing_channels(bot, self.db, self.settings, user_id)
        if not missing:
            return await handler(event, data)

        await self._notify(bot, event, user_id, missing)

        # عدم تمرير الحدث إلى الراوترات = حجب كامل
        return None

    async def _notify(
        self,
        bot: Any,
        event: Any,
        user_id: int,
        missing: list[str],
    ) -> None:
        """إشعار المستخدم بالاشتراك المطلوب (مع منع التكرار السريع)."""
        lang = "ar"
        try:
            record = await self.db.get_user(user_id)
            if record:
                lang = normalize_language(record.get("language"))
        except Exception:  # pragma: no cover - قاعدة البيانات
            pass

        # زر مضغوط: تنبيه فوري وإيقاف مؤشر الانتظار.
        # (الرسائل لا تدعم show_alert، فيُشترط وجود data في الحدث
        # —which يعني استعلاماً عن زر— قبل استدعاء answer)
        if getattr(event, "data", None) is not None and callable(
            getattr(event, "answer", None)
        ):
            try:
                await event.answer(tr("subscribe_alert", lang), show_alert=True)
            except Exception:  # pragma: no cover - غير حرج
                pass

        now = time.monotonic()
        if (now - self._last_prompt.get(user_id, 0.0)) < self.throttle:
            return
        self._last_prompt[user_id] = now

        try:
            await prompt_subscribe(
                bot=bot,
                db=self.db,
                settings=self.settings,
                user_id=user_id,
                lang=lang,
            )
        except Exception as exc:  # pragma: no cover - غير حرج
            logger.warning("تعذّر إرسال رسالة الاشتراك للمستخدم %s: %s", user_id, exc)


class UserStateMiddleware(BaseMiddleware):
    """
    تجديد سجل المستخدم قبل كل معالجة (تحديث الاسم واسم المستخدم)
    وحفظ اللغة المختارة في المعالجات السابقة.
    """

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        self._count = 0

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        existing = await self.db.get_user(user.id)
        is_new = existing is None

        record = await self.db.ensure_user(
            user_id=user.id,
            username=user.username,
            full_name=user.full_name,
            language=(existing or {}).get("language"),
        )
        data["user"] = record
        data["is_new"] = is_new

        # --- عدّاد التحديثات + التقاط الأخطاء (لتشخيص الخدمة من الخارج) ---
        try:
            await self.db.set_diagnostic(
                "last_update", f"{event.__class__.__name__} @ {datetime.now(timezone.utc).isoformat()}"
            )
            await self.db.set_diagnostic("updates_seen", str(self._count + 1))
            self._count += 1
        except Exception:  # pragma: no cover - التشخيص لا يجب أن يُعطّل الخدمة
            pass

        try:
            return await handler(event, data)
        except Exception as exc:
            await self._record_error(exc)
            raise

    async def _record_error(self, exc: Exception) -> None:
        """حفظ آخر خطأ في قاعدة البيانات ليظهر في صفحة الحالة."""
        import traceback

        detail = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)[-4:]
        )
        try:
            await self.db.set_diagnostic(
                "last_error",
                f"{type(exc).__name__}: {exc}\n{detail}"[:1200],
            )
            await self.db.set_diagnostic(
                "last_error_at", datetime.now(timezone.utc).isoformat()
            )
        except Exception:  # pragma: no cover
            pass


class AdminFilter:
    """
    فلتر هوية الأدمن.

    لا يُعد "BaseMiddleware" لأنه يُستخدم كفلتر (Filter) داخل الراوترات.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def __call__(
        self,
        event: Message | CallbackQuery,
        settings: Settings | None = None,
    ) -> bool:
        """يعيد True فقط لمالك البوت."""
        user = event.from_user
        if user is None:
            return False
        admin_id = (settings or self.settings).admin_id
        return user.id == admin_id


def is_admin(event: Message | CallbackQuery, settings: Settings) -> bool:
    """
    هل المستخدم هو الأدمن؟

    ولوحة الأدمن متاحة على البوت الرسمي (primary) فقط — فالبوتان
    الاحتياطيان يعرضان واجهة المشاهد نفسها بلا أي لوحة إدارة.
    """
    user = event.from_user
    if not (user and user.id == settings.admin_id):
        return False
    return bool(getattr(settings, "is_primary", True))
