"""
premium.py — نظام الاشتراكات والربح (Freemium + VIP)
======================================================
طبقة منفصلة تتولى منطق الربح، وهي مسؤولة عن:

    * المشاهدات المجانية اليومية (5 افتراضياً) — موحّدة عبر البوتات
      الثلاثة لأنها محفوظة في قاعدة البيانات المشتركة.
    * عضوية VIP التي تسري على البوتات الثلاثة معاً (جدول users).
    * باقات الاشتراك وأثمانها (أسبوعي / شهري) القابلة للتعديل من /admin.
    * طرق الدفع الثلاث: Telegram Stars، شام كاش، وUSDT.
    * إعدادات رابط الاختصار المربح (الموقع + مفتاح API + التشغيل/الإيقاف).

مبدأ التصميم: كل الأسعار والإعدادات تُقرأ من جدول settings في قاعدة
البيانات (تُعدَّل من لوحة الأدمن)، وتُستكمل بالقيم الافتراضية من
config.py عند غيابها، فتبقى القيم الافتراضية صالحة للعمل فوراً.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from database import Database, from_iso, to_iso, utcnow

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# مفاتيح الإعدادات (جدول settings — تُعدَّل من لوحة الأدمن)
# ---------------------------------------------------------------------------
SETTING_PREMIUM_ENABLED = "premium_enabled"
SETTING_FREE_VIEWS = "free_daily_views"
SETTING_QUOTA_HOURS = "free_quota_hours"

SETTING_PRICE_WEEKLY_OLD = "vip_price_weekly_old"
SETTING_PRICE_WEEKLY_NEW = "vip_price_weekly_new"
SETTING_PRICE_MONTHLY_OLD = "vip_price_monthly_old"
SETTING_PRICE_MONTHLY_NEW = "vip_price_monthly_new"
SETTING_PRICE_WEEKLY_USD = "vip_price_weekly_usd"
SETTING_PRICE_MONTHLY_USD = "vip_price_monthly_usd"

SETTING_STARS_ENABLED = "stars_enabled"
SETTING_STARS_WEEKLY = "stars_price_weekly"
SETTING_STARS_MONTHLY = "stars_price_monthly"

SETTING_SHAMCASH_ENABLED = "shamcash_enabled"
SETTING_SHAMCASH_ACCOUNT = "shamcash_account"
SETTING_SHAMCASH_HOLDER = "shamcash_holder"
SETTING_SHAMCASH_NOTE = "shamcash_note"

SETTING_USDT_ENABLED = "usdt_enabled"
SETTING_USDT_ADDRESS = "usdt_address"
SETTING_USDT_NETWORK = "usdt_network"

SETTING_SHORTENER_ENABLED = "shortener_enabled"
SETTING_SHORTENER_URL = "shortener_base_url"
SETTING_SHORTENER_API_KEY = "shortener_api_key"

# ---------------------------------------------------------------------------
# الباقات وطرق الدفع
# ---------------------------------------------------------------------------
PLAN_WEEKLY = "weekly"
PLAN_MONTHLY = "monthly"

PLAN_DAYS: dict[str, int] = {
    PLAN_WEEKLY: 7,
    PLAN_MONTHLY: 30,
}

METHOD_STARS = "stars"
METHOD_SHAMCASH = "shamcash"
METHOD_USDT = "usdt"

PAYMENT_METHODS: tuple[str, ...] = (METHOD_STARS, METHOD_SHAMCASH, METHOD_USDT)

# ---------------------------------------------------------------------------
# مستويات الوصول
# ---------------------------------------------------------------------------
# direct    : تسليم فوري بلا روابط ولا حدود (VIP أو تصريح من النقاط)
# quota     : المشاهدات المجانية متاحة — تمرّ عبر رابط الاختصار المربح
# exhausted : نفدت المشاهدات اليومية — تُعرض خيارات الشراء/النقاط/الدعوة
ACCESS_DIRECT = "direct"
ACCESS_QUOTA = "quota"
ACCESS_EXHAUSTED = "exhausted"

# رموز حالة طلب الدفع
PAYMENT_PENDING = "pending"
PAYMENT_APPROVED = "approved"
PAYMENT_REJECTED = "rejected"

STARS_CURRENCY = "XTR"

# بادئة حمولة الفاتورة
PAYLOAD_PREFIX = "vip"


# ---------------------------------------------------------------------------
# قراءات إعدادات آمنة
# ---------------------------------------------------------------------------
async def _setting_int(db: Database, key: str, default: int) -> int:
    """قراءة إعداد رقمي من قاعدة البيانات مع قيمة افتراضية آمنة."""
    raw = await db.get_setting(key)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("قيمة الإعداد %s غير صالحة: %r", key, raw)
        return default


async def _setting_text(db: Database, key: str, default: str = "") -> str:
    raw = await db.get_setting(key)
    if raw is None:
        return default
    return str(raw).strip()


# ---------------------------------------------------------------------------
# تفعيل النظام والمشاهدات المجانية
# ---------------------------------------------------------------------------
async def is_enabled(db: Database, settings: Any) -> bool:
    """هل نظام الاشتراكات (مجاني + VIP) مفعّل؟"""
    default = bool(getattr(settings, "premium_enabled", True))
    return await db.get_bool_setting(SETTING_PREMIUM_ENABLED, default)


async def free_views_limit(db: Database, settings: Any) -> int:
    """عدد المشاهدات المجانية اليومية (5 افتراضياً)."""
    default = int(getattr(settings, "free_daily_views", 5))
    return max(0, await _setting_int(db, SETTING_FREE_VIEWS, default))


async def quota_window_hours(db: Database, settings: Any) -> int:
    """مدة نافذة المشاهدات المجانية بالساعات (24 افتراضياً)."""
    default = int(getattr(settings, "free_quota_hours", 24))
    return max(1, await _setting_int(db, SETTING_QUOTA_HOURS, default))


async def get_quota(db: Database, settings: Any, user_id: int) -> dict[str, Any]:
    """
    حالة المشاهدات المجانية للمستخدم.

    النافذة تدوم 24 ساعة من أول استهلاك، وتُجدَّد تلقائياً بعدها.
    """
    limit = await free_views_limit(db, settings)
    hours = await quota_window_hours(db, settings)
    now = utcnow()

    used = 0
    start = now
    row = await db.get_daily_usage(user_id)
    if row:
        raw_start = from_iso(row.get("window_start"))
        used = int(row.get("used") or 0)
        if raw_start is None or (now - raw_start) >= timedelta(hours=hours):
            # انتهت النافذة → تجديد تلقائي
            used = 0
            start = now
            await db.reset_daily_usage(user_id, to_iso(now))
        else:
            start = raw_start

    renew_at = start + timedelta(hours=hours)
    return {
        "limit": limit,
        "used": used,
        "remaining": max(0, limit - used),
        "renew_at": renew_at,
        "window_start": start,
        "window_hours": hours,
    }


async def consume_free_view(db: Database, settings: Any, user_id: int) -> bool:
    """
    استهلاك مشاهدة مجانية واحدة.

    تعيد True عند نجاح الاستهلاك، وFalse عند نفاد الحد.
    """
    limit = await free_views_limit(db, settings)
    if limit <= 0:
        return False

    hours = await quota_window_hours(db, settings)
    now = utcnow()

    row = await db.get_daily_usage(user_id)
    if row:
        raw_start = from_iso(row.get("window_start"))
        if raw_start is None or (now - raw_start) >= timedelta(hours=hours):
            await db.reset_daily_usage(user_id, to_iso(now))
    else:
        await db.reset_daily_usage(user_id, to_iso(now))

    return await db.increment_daily_usage(user_id, limit, to_iso(now))


# ---------------------------------------------------------------------------
# رابط الاختصار المربح
# ---------------------------------------------------------------------------
async def get_shortener_config(db: Database, settings: Any) -> dict[str, Any]:
    """إعدادات رابط الاختصار (الموقع + مفتاح API + التشغيل/الإيقاف)."""
    enabled = await db.get_bool_setting(
        SETTING_SHORTENER_ENABLED,
        bool(getattr(settings, "shortener_enabled_default", False)),
    )
    base_url = await _setting_text(
        db, SETTING_SHORTENER_URL, str(getattr(settings, "shortener_base_url", "") or "")
    )
    api_key = await _setting_text(db, SETTING_SHORTENER_API_KEY, "")
    return {
        "enabled": bool(enabled),
        "base_url": base_url,
        "api_key": api_key,
    }


async def shortener_ready(db: Database, settings: Any) -> bool:
    """هل رابط الاختصار جاهز للاستخدام (مفعّل ومضبوط)؟"""
    config = await get_shortener_config(db, settings)
    return bool(config["enabled"] and config["base_url"])


# ---------------------------------------------------------------------------
# تقييم صلاحية الوصول
# ---------------------------------------------------------------------------
async def evaluate_access(db: Database, settings: Any, user_id: int) -> dict[str, Any]:
    """
    تقييم صلاحية المستخدم للوصول إلى المحتوى.

    تُعيد قاموساً يحتوي:
        level      : direct | quota | exhausted
        needs_link : هل يجب المرور برابط الاختصار المربح؟
        consume    : هل تُحتسب مشاهدة مجانية عند التسليم؟
        remaining  : المشاهدات المجانية المتبقية
        limit      : الحد اليومي
        reason     : سبب التصنيف (vip / pass / shortener / quota / exhausted)
    """
    quota = await get_quota(db, settings, user_id)
    base = {
        "remaining": quota["remaining"],
        "limit": quota["limit"],
        "renew_at": quota["renew_at"],
    }

    # 1) العضوية VIP — تسري على البوتات الثلاثة معاً (جدول users).
    if await db.is_vip(user_id):
        return {
            **base, "level": ACCESS_DIRECT, "needs_link": False,
            "consume": False, "reason": "vip",
        }

    # 2) تصريح المشاهدة الممنوح بالنقاط — يعمل بلا حدود وبلا رابط.
    if await db.get_watch_pass(user_id):
        return {
            **base, "level": ACCESS_DIRECT, "needs_link": False,
            "consume": False, "reason": "pass",
        }

    link_ready = await shortener_ready(db, settings)

    # 3) نظام الاشتراكات معطّل → السلوك القديم (رابط الاختصار فقط).
    if not await is_enabled(db, settings):
        if link_ready:
            return {
                **base, "level": ACCESS_QUOTA, "needs_link": True,
                "consume": False, "reason": "shortener",
            }
        return {
            **base, "level": ACCESS_DIRECT, "needs_link": False,
            "consume": False, "reason": "free",
        }

    # 4) النظام مفعّل: تُحسب المشاهدات المجانية اليومية.
    if quota["remaining"] <= 0:
        return {
            **base, "level": ACCESS_EXHAUSTED, "needs_link": False,
            "consume": False, "reason": "exhausted",
        }

    if link_ready:
        return {
            **base, "level": ACCESS_QUOTA, "needs_link": True,
            "consume": True, "reason": "shortener",
        }

    return {
        **base, "level": ACCESS_DIRECT, "needs_link": False,
        "consume": True, "reason": "quota",
    }


# ---------------------------------------------------------------------------
# الأسعار
# ---------------------------------------------------------------------------
async def get_prices(db: Database, settings: Any) -> dict[str, dict[str, int]]:
    """أسعار الباقات بالليرة السورية القديمة والجديدة."""
    weekly_old = await _setting_int(
        db, SETTING_PRICE_WEEKLY_OLD,
        int(getattr(settings, "vip_price_weekly_old", 10000)),
    )
    weekly_new = await _setting_int(
        db, SETTING_PRICE_WEEKLY_NEW,
        int(getattr(settings, "vip_price_weekly_new", 100)),
    )
    monthly_old = await _setting_int(
        db, SETTING_PRICE_MONTHLY_OLD,
        int(getattr(settings, "vip_price_monthly_old", 30000)),
    )
    monthly_new = await _setting_int(
        db, SETTING_PRICE_MONTHLY_NEW,
        int(getattr(settings, "vip_price_monthly_new", 300)),
    )
    weekly_usd = await _setting_int(
        db, SETTING_PRICE_WEEKLY_USD,
        int(getattr(settings, "vip_price_weekly_usd", 1)),
    )
    monthly_usd = await _setting_int(
        db, SETTING_PRICE_MONTHLY_USD,
        int(getattr(settings, "vip_price_monthly_usd", 3)),
    )
    return {
        PLAN_WEEKLY: {
            "old": weekly_old, "new": weekly_new, "days": PLAN_DAYS[PLAN_WEEKLY],
            "usd": weekly_usd,
        },
        PLAN_MONTHLY: {
            "old": monthly_old, "new": monthly_new, "days": PLAN_DAYS[PLAN_MONTHLY],
            "usd": monthly_usd,
        },
    }


async def get_stars_prices(db: Database, settings: Any) -> dict[str, int]:
    """أسعار الباقات بالنجوم (مستقلة عن أسعار الليرة)."""
    weekly = await _setting_int(
        db, SETTING_STARS_WEEKLY, int(getattr(settings, "stars_price_weekly", 100))
    )
    monthly = await _setting_int(
        db, SETTING_STARS_MONTHLY, int(getattr(settings, "stars_price_monthly", 300))
    )
    return {PLAN_WEEKLY: weekly, PLAN_MONTHLY: monthly}


async def get_payment_methods(db: Database, settings: Any) -> dict[str, dict[str, Any]]:
    """إعدادات طرق الدفع الثلاث كما حدّدها الأدمن."""
    stars = await get_stars_prices(db, settings)
    return {
        METHOD_STARS: {
            "enabled": await db.get_bool_setting(
                SETTING_STARS_ENABLED,
                bool(getattr(settings, "stars_enabled", True)),
            ),
            "weekly": stars[PLAN_WEEKLY],
            "monthly": stars[PLAN_MONTHLY],
        },
        METHOD_SHAMCASH: {
            "enabled": await db.get_bool_setting(
                SETTING_SHAMCASH_ENABLED,
                bool(getattr(settings, "shamcash_enabled", False)),
            ),
            "account": await _setting_text(
                db, SETTING_SHAMCASH_ACCOUNT,
                str(getattr(settings, "shamcash_account", "") or ""),
            ),
            "holder": await _setting_text(
                db, SETTING_SHAMCASH_HOLDER,
                str(getattr(settings, "shamcash_holder", "") or ""),
            ),
            "note": await _setting_text(
                db, SETTING_SHAMCASH_NOTE,
                str(getattr(settings, "shamcash_note", "") or ""),
            ),
        },
        METHOD_USDT: {
            "enabled": await db.get_bool_setting(
                SETTING_USDT_ENABLED,
                bool(getattr(settings, "usdt_enabled", False)),
            ),
            "address": await _setting_text(
                db, SETTING_USDT_ADDRESS,
                str(getattr(settings, "usdt_address", "") or ""),
            ),
            "network": await _setting_text(
                db, SETTING_USDT_NETWORK,
                str(getattr(settings, "usdt_network", "") or ""),
            ),
        },
    }


# ---------------------------------------------------------------------------
# طلبات الدفع
# ---------------------------------------------------------------------------
def plan_days(plan: str) -> int:
    """عدد أيام الباقة (7 أسبوعياً، 30 شهرياً)."""
    return PLAN_DAYS.get(plan, PLAN_DAYS[PLAN_MONTHLY])


def build_invoice_payload(
    user_id: int, plan: str, method: str, request_id: int
) -> str:
    """بناء حمولة الفاتورة: vip:<user>:<plan>:<method>:<request>."""
    return f"{PAYLOAD_PREFIX}:{int(user_id)}:{plan}:{method}:{int(request_id)}"


def parse_invoice_payload(payload: str) -> dict[str, Any] | None:
    """تحليل حمولة الفاتورة وإرجاع بياناتها."""
    if not payload or not payload.startswith(f"{PAYLOAD_PREFIX}:"):
        return None
    parts = payload.split(":")
    if len(parts) != 5:
        return None
    try:
        return {
            "user_id": int(parts[1]),
            "plan": parts[2],
            "method": parts[3],
            "request_id": int(parts[4]),
        }
    except (TypeError, ValueError):
        return None


async def approve_payment_request(
    db: Database, request_id: int
) -> tuple[bool, str]:
    """
    قبول طلب الدفع وتفعيل عضوية VIP فوراً.

    تعيد (هل نجحت؟، رسالة توضيحية).
    """
    request = await db.get_payment_request(request_id)
    if request is None:
        return False, "not_found"
    if request.get("status") == PAYMENT_APPROVED:
        return False, "already"

    user_id = int(request.get("user_id") or 0)
    plan = str(request.get("plan") or PLAN_MONTHLY)
    days = plan_days(plan)

    await db.grant_vip(user_id, days)
    await db.set_payment_status(request_id, PAYMENT_APPROVED)
    return True, "ok"


async def reject_payment_request(db: Database, request_id: int) -> bool:
    """رفض طلب الدفع."""
    request = await db.get_payment_request(request_id)
    if request is None:
        return False
    await db.set_payment_status(request_id, PAYMENT_REJECTED)
    return True


# ---------------------------------------------------------------------------
# تنسيقات مساعدة
# ---------------------------------------------------------------------------
def format_money(amount: int) -> str:
    """تنسيق مبلغ مع فواصل الآلاف."""
    try:
        return f"{int(amount):,}"
    except (TypeError, ValueError):
        return str(amount)


def renewal_note(until: datetime) -> str:
    """صيغة نصية لتاريخ انتهاء العضوية."""
    return until.strftime("%Y-%m-%d %H:%M")
