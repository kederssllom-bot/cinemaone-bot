"""
subscription.py — الاشتراك الإجباري (Force Subscribe)
======================================================
طبقة منفصلة تتولى:

    * تحديد القنوات التي يجب الاشتراك فيها (القناة الرئيسية + الإضافية).
    * التحقق الفعلي من اشتراك المتابع عبر واجهة تيليجرام (getChatMember).
    * عرض رسالة الطلب الأنيقة مع زر الانتقال المباشر وزر «تحققت من الاشتراك».
    * منع الوصول إلى المحتوى (المشاهدة والتحميل) قبل التحقق.

مبدأ صارم: لا يُسلَّم أي ملف قبل أن يؤكد تيليجرام أن المستخدم مشترك فعلاً.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Sequence

from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup

from config import STYLE_PRIMARY, STYLE_SUCCESS
from database import Database
from keyboards import build_keyboard, styled_button
from locales import tr

logger = logging.getLogger(__name__)

# مفاتيح الإعدادات في جدول settings
SETTING_ENABLED = "force_subscribe_enabled"
SETTING_CHANNELS = "force_subscribe_channels"

# حالات العضوية التي تعني "مشترك"
SUBSCRIBED_STATUSES = {"creator", "administrator", "member"}

# مدة حفظ نتيجة الفحص (بالثواني) — لتفادي تكرار استدعاءات تيليجرام
CACHE_TTL = 30

# ذاكرة مؤقتة: (المستخدم، القناة) -> (وقت الانتهاء، النتيجة)
_cache: dict[tuple[int, str], tuple[float, bool]] = {}


# ---------------------------------------------------------------------------
# أدوات القنوات
# ---------------------------------------------------------------------------
def normalize_channel(channel: str) -> str:
    """توحيد صيغة القناة: @name أو -1001234567890."""
    value = (channel or "").strip()
    if not value:
        return ""
    if value.lstrip("-").isdigit():
        return value
    if value.startswith("@"):
        return value
    return f"@{value}"


def channel_public_link(channel: str) -> str | None:
    """
    رابط الانضمام المباشر لقناة (من اسم المستخدم فقط).

    القنوات المعرّفة بأرقام لا تملك رابطاً عاماً — فيُعرض اسمها فقط.
    """
    value = normalize_channel(channel)
    if not value.startswith("@"):
        return None
    return f"https://t.me/{value.lstrip('@')}"


def display_channel(channel: str) -> str:
    """اسم القناة كما يُعرض للمستخدم."""
    value = normalize_channel(channel)
    if value.startswith("@"):
        return value
    return f"قناة ({value})" if value else "—"


# ذاكرة مؤقتة لروابط القنوات: (المعرّف) -> (وقت الانتهاء، الرابط)
_link_cache: dict[str, tuple[float, str | None]] = {}


async def resolve_channel_link(bot: Any, channel: str) -> str | None:
    """
    رابط الانضمام المباشر لقناة.

    إن كانت القناة معرَّفة باسم مستخدم يُبنى الرابط مباشرة، وإن كانت معرَّفة
    بمعرّف رقمي فيُستعلم من تيليجرام عن اسمها العام (فتعمل زر الاشتراك
    حتى مع المعرّفات الرقمية).
    """
    value = normalize_channel(channel)
    link = channel_public_link(value)
    if link:
        return link

    cached = _link_cache.get(value)
    if cached and cached[0] > time.monotonic():
        return cached[1]

    resolved: str | None = None
    try:
        chat = await bot.get_chat(value)
        username = getattr(chat, "username", None)
        if username:
            resolved = f"https://t.me/{str(username).lstrip('@')}"
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("تعذّر استنتاج رابط القناة %s: %s", value, exc)

    _link_cache[value] = (time.monotonic() + 600, resolved)
    return resolved


async def resolve_channel_links(
    bot: Any, channels: Sequence[str]
) -> dict[str, str | None]:
    """روابط الانضمام لكل القنوات المطلوبة."""
    links: dict[str, str | None] = {}
    for channel in channels:
        links[channel] = await resolve_channel_link(bot, channel)
    return links


# ---------------------------------------------------------------------------
# القنوات المطلوبة
# ---------------------------------------------------------------------------
async def get_extra_channels(db: Database) -> list[str]:
    """القنوات الإجبارية الإضافية المضافة من لوحة الأدمن."""
    raw = await db.get_setting(SETTING_CHANNELS, "") or ""
    raw = raw.strip()
    if not raw:
        return []
    channels: list[str] = []
    if raw.startswith("["):
        import json

        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            data = []
        for item in data if isinstance(data, list) else []:
            value = normalize_channel(str(item))
            if value and value not in channels:
                channels.append(value)
        return channels

    for piece in raw.replace(";", ",").split(","):
        value = normalize_channel(piece)
        if value and value not in channels:
            channels.append(value)
    return channels


async def set_extra_channels(db: Database, channels: Sequence[str]) -> None:
    """حفظ القنوات الإجبارية الإضافية."""
    import json

    clean: list[str] = []
    for item in channels:
        value = normalize_channel(str(item))
        if value and value not in clean:
            clean.append(value)
    await db.set_setting(SETTING_CHANNELS, json.dumps(clean, ensure_ascii=False))


def extract_user_id(event: Any) -> int | None:
    """
    استخراج معرّف المستخدم من أي نوع من التحديثات.

    يعمل مع الرسالة والاستعلام عن زر، ومع كائن التحديث نفسه.
    """
    inner = getattr(event, "event", None)
    candidates = [inner, event]
    for candidate in candidates:
        if candidate is None:
            continue
        user = getattr(candidate, "from_user", None)
        if user is not None and getattr(user, "id", None):
            return int(user.id)
    return None


def is_subscription_check_event(event: Any) -> bool:
    """هل هذا الحدث هو زر «تحققت من الاشتراك»؟ (يجب أن يمرّ دائماً)."""
    inner = getattr(event, "event", None)
    for candidate in (inner, event):
        if candidate is None:
            continue
        data = getattr(candidate, "data", None)
        if isinstance(data, str) and data.startswith("sub:"):
            return True
    return False


def is_language_event(event: Any) -> bool:
    """هل هذا الحدث هو اختيار اللغة؟ (يُسمح به دائماً)."""
    inner = getattr(event, "event", None)
    for candidate in (inner, event):
        if candidate is None:
            continue
        data = getattr(candidate, "data", None)
        if isinstance(data, str) and data.startswith("lang:"):
            return True
    return False


def extract_delivery_intent(event: Any) -> tuple[str, str] | None:
    """
    استخراج نية التشغيل من الحدث.

    تعيد ("code", رمز العمل) عند فتح رابط فيلم من قناة المنشور،
    أو ("movie_id", معرّف العمل) عند الضغط على «▶️ مشاهدة الفيلم الآن».

    تُعيد None إن لم يكن الحدث طلب تشغيل. هذه الأحداث تمرّ إلى
    المعالج الذي يتحقق من الاشتراك بنفسه ويحفظ النية لحين التأكيد.
    """
    inner = getattr(event, "event", None)
    candidates = [inner, event]

    for candidate in candidates:
        if candidate is None:
            continue
        data = getattr(candidate, "data", None)
        if isinstance(data, str):
            match = re.fullmatch(r"mv:(\d+):play", data)
            if match:
                return ("movie_id", match.group(1))

    for candidate in candidates:
        if candidate is None:
            continue
        text = getattr(candidate, "text", None)
        if not isinstance(text, str):
            continue
        stripped = text.strip()
        if not stripped.startswith("/start"):
            continue
        parts = stripped.split(maxsplit=1)
        if len(parts) < 2:
            continue
        payload = parts[1].strip()
        if not payload or payload.startswith("ref_") or payload.startswith("pass"):
            continue
        return ("code", payload)
    return None


async def seed_main_channel(db: Database, settings: Any) -> bool:
    """
    تهيئة قناة الاشتراك الإجباري: إضافة القناة الرئيسية إلى جدول القنوات.

    تُنفَّذ عند كل بدء تشغيل، فتعمل مع قاعدة بيانات جديدة تماماً.
    تعيد True إذا أضافت القناة من جديد.
    """
    main = normalize_channel(str(getattr(settings, "main_channel_id", "") or ""))
    if not main:
        return False
    channels = await get_extra_channels(db)
    if main in channels:
        return False
    channels.insert(0, main)
    await set_extra_channels(db, channels)
    return True


# القنوات الإضافية القابلة للإزالة (القناة الرئيسية لا تُزال)
async def get_removable_channels(db: Database, settings: Any) -> list[str]:
    main = normalize_channel(str(getattr(settings, "main_channel_id", "") or ""))
    return [c for c in await get_extra_channels(db) if c != main]


async def get_required_channels(db: Database, settings: Any) -> list[str]:
    """
    القنوات التي يجب الاشتراك فيها.

    القناة الرئيسية مطلوبة دائماً، وبعدها القنوات الإضافية من لوحة الأدمن.
    """
    channels: list[str] = []
    main = normalize_channel(str(getattr(settings, "main_channel_id", "") or ""))
    if main:
        channels.append(main)
    for extra in await get_extra_channels(db):
        if extra not in channels:
            channels.append(extra)
    return channels


async def is_force_subscribe_enabled(db: Database, settings: Any) -> bool:
    """هل الاشتراك مفعّل؟ (مفعّل افتراضياً)."""
    default = bool(getattr(settings, "force_subscribe_enabled", True))
    return await db.get_bool_setting(SETTING_ENABLED, default)


# ---------------------------------------------------------------------------
# التحقق الفعلي من تيليجرام
# ---------------------------------------------------------------------------
async def is_subscribed_to(bot: Any, channel: str, user_id: int) -> bool:
    """
    هل المستخدم مشترك في القناة؟

    تُستخدم واجهة getChatMember الرسمية، أي أن التحقق حقيقي وليس افتراضياً.
    """
    if not channel or not user_id:
        return False

    cached = _cache.get((user_id, channel))
    if cached and cached[0] > time.monotonic():
        return cached[1]

    try:
        member = await bot.get_chat_member(channel, user_id)
    except TelegramAPIError as exc:
        detail = str(getattr(exc, "message", "") or exc).lower()
        if "not found" in detail or "member" in detail:
            # تيليجرام لا يدرج غير الأعضاء في قائمة أعضاء القناة
            _cache[(user_id, channel)] = (time.monotonic() + CACHE_TTL, False)
            return False
        logger.warning("تعذّر التحقق من اشتراك %s في %s: %s", user_id, channel, exc)
        return False
    except Exception as exc:  # pragma: no cover - شبكة
        logger.warning("خطأ غير متوقع أثناء التحقق من الاشتراك: %s", exc)
        return False

    status = str(getattr(member, "status", "") or "")
    if status in SUBSCRIBED_STATUSES:
        result = True
    elif status == "restricted":
        # عضو مقيّد لكنه ما زال مشتركاً في القناة
        result = bool(getattr(member, "is_member", False))
    else:
        result = False

    _cache[(user_id, channel)] = (time.monotonic() + CACHE_TTL, result)
    return result


async def missing_channels(
    bot: Any,
    db: Database,
    settings: Any,
    user_id: int,
    *,
    force: bool = False,
) -> list[str]:
    """القنوات التي لم يشترك فيها المستخدم بعد."""
    required = await get_required_channels(db, settings)
    missing: list[str] = []
    for channel in required:
        if force:
            _cache.pop((user_id, channel), None)
        if not await is_subscribed_to(bot, channel, user_id):
            missing.append(channel)
    return missing


async def check_subscription(
    bot: Any,
    db: Database,
    settings: Any,
    user_id: int,
    *,
    force: bool = False,
) -> tuple[bool, list[str]]:
    """
    فحص اشتراك المستخدم.

    تعيد (هل هو مشترك؟، القنوات الناقصة).
    """
    if not await is_force_subscribe_enabled(db, settings):
        return True, []
    missing = await missing_channels(bot, db, settings, user_id, force=force)
    return (not missing), missing


# ---------------------------------------------------------------------------
# الواجهة مع المستخدم
# ---------------------------------------------------------------------------
def subscribe_keyboard(
    lang: str,
    channels: Sequence[str],
    links: dict[str, str | None] | None = None,
) -> InlineKeyboardMarkup:
    """
    لوحة أزرار طلب الاشتراك:
        * زر انتقال مباشر لكل قناة (إن كان لها رابط).
        * زر «تحققت من الاشتراك» للتحقق الفعلي.
    """
    links = links or {}
    rows: list[list[Any]] = []
    for channel in channels:
        link = links.get(channel) or channel_public_link(channel)
        if link:
            rows.append(
                [
                    styled_button(
                        f"{tr('subscribe_btn_join', lang)} — {display_channel(channel)}",
                        url=link,
                        style=STYLE_PRIMARY,
                    )
                ]
            )
    rows.append(
        [
            styled_button(
                tr("subscribe_btn_check", lang),
                callback_data="sub:check",
                style=STYLE_SUCCESS,
            )
        ]
    )
    return build_keyboard(rows)


def subscribe_text(lang: str, channels: Sequence[str]) -> str:
    """نص رسالة طلب الاشتراك."""
    lines = "\n".join(f"📢 {display_channel(channel)}" for channel in channels)
    return (
        f"{tr('subscribe_required_title', lang)}\n\n"
        f"{tr('subscribe_required_body', lang)}\n\n"
        f"{lines}\n\n"
        f"{tr('subscribe_required_note', lang)}"
    )


async def prompt_subscribe(
    bot: Any,
    db: Database,
    settings: Any,
    user_id: int,
    lang: str,
    *,
    chat_id: int | None = None,
    **kwargs: Any,
) -> None:
    """
    إرسال رسالة طلب الاشتراك (مع الأزرار) للمستخدم.

    لا تُرسل شيئاً إن كان مشتركاً فعلاً.
    """
    if not await is_force_subscribe_enabled(db, settings):
        return

    missing = await missing_channels(bot, db, settings, user_id)
    if not missing:
        return

    try:
        links = await resolve_channel_links(bot, missing)
        await bot.send_message(
            chat_id=chat_id or user_id,
            text=subscribe_text(lang, missing),
            reply_markup=subscribe_keyboard(lang, missing, links),
            disable_web_page_preview=True,
            **kwargs,
        )
    except TelegramAPIError as exc:
        logger.warning("تعذّر إرسال رسالة طلب الاشتراك: %s", exc)


async def enforce_subscription(
    bot: Any,
    db: Database,
    settings: Any,
    user_id: int,
    lang: str,
    *,
    chat_id: int | None = None,
) -> bool:
    """
    حارس الاشتراك الإجباري.

    يعيد True إن كان المستخدم مشتركاً (أو كانت الميزة معطّلة)،
    وإلا يعرض رسالة الطلب ويعيد False.
    """
    if not await is_force_subscribe_enabled(db, settings):
        return True

    missing = await missing_channels(bot, db, settings, user_id)
    if not missing:
        return True

    await prompt_subscribe(
        bot=bot,
        db=db,
        settings=settings,
        user_id=user_id,
        lang=lang,
        chat_id=chat_id,
    )
    return False
