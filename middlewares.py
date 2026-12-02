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
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, User

from config import Settings
from database import Database
from locales import normalize_language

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
    """دالة مساعدة بسيطة للتحقق من هوية الأدمن داخل المعالجات."""
    user = event.from_user
    return bool(user and user.id == settings.admin_id)
