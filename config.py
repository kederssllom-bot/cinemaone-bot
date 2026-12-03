"""
config.py — طبقة الإعدادات (Configuration Layer)
=================================================
كل الثوابت ومتغيرات البيئة تتجمّع هنا، ولا تقرأ أي وحدة أخرى البيئة (os.getenv)
مباشرةً. هذا يضمن أن يبقى منطق المشروع قابلاً للاختبار والتغيير من مكان واحد.

اتجاه الاعتماد داخل البنية النظيفة:

    config.py  ──►  لا يعتمد على أي شيء داخل المشروع
    database.py / tmdb_api.py / ai_assistant.py  ──►  تعتمد على config
    locales.py / keyboards.py  ──►  تعتمد على config
    user_handlers.py / admin_handlers.py  ──►  تعتمد على الخدمات السابقة
    main.py  ──►  نقطة التجميع (Composition Root)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# ثوابت عامة
# ---------------------------------------------------------------------------
BASE_DIR: Path = Path(__file__).resolve().parent
DATA_DIR: Path = BASE_DIR / "data"
BACKUP_DIR: Path = DATA_DIR / "backups"
LOG_DIR: Path = DATA_DIR / "logs"

DEFAULT_DATABASE_PATH: Path = DATA_DIR / "database.db"
DEFAULT_LANGUAGE: str = "ar"
SUPPORTED_LANGUAGES: tuple[str, ...] = ("ar", "en")

# إعدادات الذكاء الاصطناعي الافتراضية (OpenRouter — واجهة متوافقة مع OpenAI)
DEFAULT_AI_MODEL: str = "google/gemini-2.0-flash-exp:free"
DEFAULT_AI_BASE_URL: str = "https://openrouter.ai/api/v1"

# ألوان الأزرار المتاحة في Bot API 7.0+ (danger = أحمر، success = أخضر، primary = أزرق)
STYLE_DANGER: str = "danger"
STYLE_SUCCESS: str = "success"
STYLE_PRIMARY: str = "primary"
VALID_BUTTON_STYLES: tuple[str, ...] = (STYLE_DANGER, STYLE_SUCCESS, STYLE_PRIMARY)


# ---------------------------------------------------------------------------
# قارئات متغيرات البيئة
# ---------------------------------------------------------------------------
def _get(key: str, default: str = "") -> str:
    """قراءة متغير بيئة نصّي مع تنظيف المسافات وإرجاع قيمة افتراضية عند الفراغ."""
    value = os.getenv(key)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def _get_int(key: str, default: int = 0) -> int:
    """قراءة متغير بيئة رقمي مع رسالة خطأ واضحة عند значение غير صالح."""
    raw = _get(key)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:  # pragma: no cover - خطأ إعداد
        raise ValueError(
            f"قيمة المتغير البيئي {key} يجب أن تكون رقمًا صحيحًا، القيمة الحالية: {raw!r}"
        ) from exc


def _get_bool(key: str, default: bool = False) -> bool:
    """قراءة متغير بيئة منطقي يقبل القيم: 1/true/yes/on/y."""
    raw = _get(key).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "y", "نعم"}


def _get_list(key: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    """قراءة متغير بيئة على شكل قائمة مفصولة بفواصل (مثال: SERVER_BOTS)."""
    raw = _get(key)
    if not raw:
        return default
    parts = [part.strip().lstrip("@") for part in raw.split(",")]
    return tuple(part for part in parts if part)


# ---------------------------------------------------------------------------
# كائن الإعدادات
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Settings:
    """الحاوية الوحيدة لكل إعدادات التشغيل."""

    # --- المصادقة ---
    bot_token: str
    admin_id: int

    # --- القنوات ---
    # main_channel_id: يقبل المعرّف الرقمي (-100123...) أو اسم المستخدم (@CinemaOne_AR)
    main_channel_id: str
    archive_channel_id: int

    # --- TMDB ---
    tmdb_api_key: str
    tmdb_language: str = "ar"
    tmdb_fallback_language: str = "en"
    tmdb_image_base: str = "https://image.tmdb.org/t/p"

    # --- البوتات ---
    bot_role: str = "primary"                      # primary | backup
    server_bots: tuple[str, ...] = field(default_factory=tuple)

    # --- الذكاء الاصطناعي ---
    ai_api_key: str | None = None
    ai_model: str = DEFAULT_AI_MODEL
    ai_models: tuple[str, ...] = field(default_factory=tuple)
    ai_base_url: str = ""
    ai_site_url: str = ""
    ai_site_name: str = "Cinema One Bot"
    ai_enabled: bool = True

    # --- الحماية والحذف ---
    media_delete_after: int = 60                  # ثوانٍ لحذف الملف بعد الإرسال
    # الحماية والحذف التلقائي (معطّل الحالية: تحويل مسموح وبلا حذف تلقائي)
    media_protection_enabled: bool = False
    delete_warning_enabled: bool = True

    # --- الاشتراك الإجباري ---
    force_subscribe_enabled: bool = True
    force_subscribe_channels: tuple[str, ...] = field(default_factory=tuple)

    # --- نظام التصاريح والنقاط ---
    watch_pass_hours: int = 24
    points_per_referral: int = 10
    points_to_unlock: int = 20
    shortener_enabled_default: bool = False
    shortener_base_url: str = ""

    # --- نظام الاشتراكات والربح (Freemium + VIP) ---
    premium_enabled: bool = True
    free_daily_views: int = 5           # مشاهدات مجانية يومياً
    free_quota_hours: int = 24           # مدة تجديد المشاهدات المجانية
    vip_price_weekly_old: int = 10000    # ليرة سورية قديمة
    vip_price_weekly_new: int = 100      # ليرة سورية جديدة
    vip_price_monthly_old: int = 30000
    vip_price_monthly_new: int = 300
    vip_price_weekly_usd: int = 1
    vip_price_monthly_usd: int = 3
    stars_enabled: bool = True
    stars_price_weekly: int = 100
    stars_price_monthly: int = 300
    shamcash_enabled: bool = False
    shamcash_account: str = ""
    shamcash_holder: str = ""
    shamcash_note: str = ""
    usdt_enabled: bool = False
    usdt_address: str = ""
    usdt_network: str = ""

    # --- النسخ الاحتياطي ---
    backup_interval_hours: int = 24
    backup_enabled: bool = True

    # --- خادم الويب المدمج (منصة Render / Web Service) ---
    web_enabled: bool = True
    web_host: str = "0.0.0.0"
    port: int = 8080

    # --- التخزين ---
    database_path: Path = DEFAULT_DATABASE_PATH
    backup_dir: Path = BACKUP_DIR
    log_dir: Path = LOG_DIR

    # --- سلوكيات عامة ---
    allow_reports: bool = True
    inline_enabled: bool = True
    channel_rules: str = ""

    # ------------------------------------------------------------------
    @property
    def is_primary(self) -> bool:
        """هل هذا البوت هو البوت الناشر (المسؤول عن النشر في القناة)؟"""
        return self.bot_role.lower() == "primary"

    @property
    def server_count(self) -> int:
        """عدد أزرار المشاهدة (السيرفرات) المعرّفة."""
        return max(1, len(self.server_bots))

    def ensure_dirs(self) -> None:
        """إنشاء المجلدات المطلوبة مسبقاً (قاعدة البيانات، النسخ، السجلات)."""
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    """
    بناء كائن الإعدادات من متغيرات البيئة مع فحوص سلامة أساسية.

    المتغيرات الإلزامية:
        BOT_TOKEN            — رمز بوت تيليجرام من BotFather
        ADMIN_ID             — رقم المالك (المستخدم الذي يُمنح صلاحيات الأدمن)
        MAIN_CHANNEL_ID      — معرّف قناة النشر (يبدأ عادة بـ -100)
        ARCHIVE_CHANNEL_ID   — معرّف قناة الأرشيف الخاصة
        TMDB_API_KEY         — مفتاح TMDB API المجاني
    """
    bot_token = _get("BOT_TOKEN")
    if not bot_token:
        raise RuntimeError(
            "متغير البيئة BOT_TOKEN غير مضبوط. انسخ ملف .env.example إلى .env "
            "ثم ضع رمز البوت الذي حصلت عليه من BotFather."
        )

    admin_id = _get_int("ADMIN_ID", 0)
    if not admin_id:
        raise RuntimeError(
            "متغير البيئة ADMIN_ID غير مضبوط. ضع رقم حسابك الرقمي (User ID) "
            "كتابةً صحيحة (مثال: 123456789)."
        )

    main_channel_id = _get("MAIN_CHANNEL_ID")
    if not main_channel_id:
        raise RuntimeError("متغير البيئة MAIN_CHANNEL_ID غير مضبوط.")
    # يقبل "@username" أو المعرّف الرقمي
    if not (main_channel_id.startswith("@") or main_channel_id.lstrip("-").isdigit()):
        raise RuntimeError(
            "قيمة MAIN_CHANNEL_ID يجب أن تكون معرّفاً رقمياً (-100...) أو اسم مستخدم (@...)."
        )

    archive_channel_id = _get_int("ARCHIVE_CHANNEL_ID", 0)
    if not archive_channel_id:
        raise RuntimeError("متغير البيئة ARCHIVE_CHANNEL_ID غير مضبوط.")

    tmdb_api_key = _get("TMDB_API_KEY")
    if not tmdb_api_key:
        raise RuntimeError(
            "متغير البيئة TMDB_API_KEY غير مضبوط. احصل على مفتاح مجاني من "
            "themoviedb.org/settings/api ثم انسخه إلى .env."
        )

    ai_key = _get("AI_API_KEY") or None

    # عنوان الخدمة: OpenRouter افتراضياً لمفاتيحه (sk-or-)، وGemini لغيره
    ai_base_url = _get("AI_BASE_URL").strip().rstrip("/")
    if not ai_base_url and (ai_key or "").startswith("sk-or-"):
        ai_base_url = DEFAULT_AI_BASE_URL

    return Settings(
        bot_token=bot_token,
        admin_id=admin_id,
        main_channel_id=main_channel_id,
        archive_channel_id=archive_channel_id,
        tmdb_api_key=tmdb_api_key,
        tmdb_language=_get("TMDB_LANGUAGE", "ar"),
        tmdb_fallback_language=_get("TMDB_FALLBACK_LANGUAGE", "en"),
        bot_role=_get("BOT_ROLE", "primary").lower(),
        server_bots=_get_list("SERVER_BOTS"),
        ai_api_key=ai_key,
        ai_model=_get("AI_MODEL", DEFAULT_AI_MODEL),
        ai_models=tuple(
            m.strip() for m in _get("AI_MODELS", "").split(",") if m.strip()
        ),
        ai_base_url=ai_base_url,
        ai_site_url=_get("AI_SITE_URL"),
        ai_site_name=_get("AI_SITE_NAME", "Cinema One Bot"),
        ai_enabled=_get_bool("AI_ENABLED", True),
        media_delete_after=_get_int("MEDIA_DELETE_AFTER", 60),
        media_protection_enabled=_get_bool("PROTECTION_ENABLED", False),
        delete_warning_enabled=_get_bool("DELETE_WARNING_ENABLED", True),
        force_subscribe_enabled=_get_bool("FORCE_SUBSCRIBE_ENABLED", True),
        force_subscribe_channels=_get_list("FORCE_SUBSCRIBE_CHANNELS"),
        watch_pass_hours=_get_int("WATCH_PASS_HOURS", 24),
        points_per_referral=_get_int("POINTS_PER_REFERRAL", 10),
        points_to_unlock=_get_int("POINTS_TO_UNLOCK", 20),
        shortener_enabled_default=_get_bool("SHORTENER_ENABLED", False),
        shortener_base_url=_get("SHORTENER_BASE_URL"),
        premium_enabled=_get_bool("PREMIUM_ENABLED", True),
        free_daily_views=_get_int("FREE_DAILY_VIEWS", 5),
        free_quota_hours=_get_int("FREE_QUOTA_HOURS", 24),
        vip_price_weekly_old=_get_int("VIP_PRICE_WEEKLY_OLD", 10000),
        vip_price_weekly_new=_get_int("VIP_PRICE_WEEKLY_NEW", 100),
        vip_price_monthly_old=_get_int("VIP_PRICE_MONTHLY_OLD", 30000),
        vip_price_monthly_new=_get_int("VIP_PRICE_MONTHLY_NEW", 300),
        vip_price_weekly_usd=_get_int("VIP_PRICE_WEEKLY_USD", 1),
        vip_price_monthly_usd=_get_int("VIP_PRICE_MONTHLY_USD", 3),
        stars_enabled=_get_bool("STARS_ENABLED", True),
        stars_price_weekly=_get_int("STARS_PRICE_WEEKLY", 100),
        stars_price_monthly=_get_int("STARS_PRICE_MONTHLY", 300),
        shamcash_enabled=_get_bool("SHAMCASH_ENABLED", False),
        shamcash_account=_get("SHAMCASH_ACCOUNT"),
        shamcash_holder=_get("SHAMCASH_HOLDER"),
        shamcash_note=_get("SHAMCASH_NOTE"),
        usdt_enabled=_get_bool("USDT_ENABLED", False),
        usdt_address=_get("USDT_ADDRESS"),
        usdt_network=_get("USDT_NETWORK"),
        backup_interval_hours=_get_int("BACKUP_INTERVAL_HOURS", 24),
        backup_enabled=_get_bool("BACKUP_ENABLED", True),
        database_path=Path(_get("DATABASE_PATH", str(DEFAULT_DATABASE_PATH))),
        backup_dir=Path(_get("BACKUP_DIR", str(BACKUP_DIR))),
        log_dir=Path(_get("LOG_DIR", str(LOG_DIR))),
        allow_reports=_get_bool("ALLOW_REPORTS", True),
        web_enabled=_get_bool("WEB_ENABLED", True),
        web_host=_get("WEB_HOST", "0.0.0.0"),
        port=_get_int("PORT", 8080),
        inline_enabled=_get_bool("INLINE_ENABLED", True),
        channel_rules=_get("CHANNEL_RULES"),
    )


# ---------------------------------------------------------------------------
# نسخة إعدادات جاهزة للاستيراد (تُحمَّل مرة واحدة عند بدء التشغيل)
# ---------------------------------------------------------------------------
try:
    settings: Settings = load_settings()
except RuntimeError:  # pragma: no cover - يسمح باستيراد الوحدة قبل ضبط البيئة
    settings = Settings(
        bot_token="",
        admin_id=0,
        main_channel_id="",
        archive_channel_id=0,
        tmdb_api_key="",
    )
