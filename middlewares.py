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
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, User

from config import Settings
from database import Database
from locales import normalize_language

logger = logging.getLogger(__name__)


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
        me = getattr(bot, "me", None) if bot is not None else None
        data["bot_username"] = me.username if me else None

        return await handler(event, data)


class UserStateMiddleware(BaseMiddleware):
    """
    تجديد سجل المستخدم قبل كل معالجة (تحديث الاسم واسم المستخدم)
    وحفظ اللغة المختارة في المعالجات السابقة.
    """

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db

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

        return await handler(event, data)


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
