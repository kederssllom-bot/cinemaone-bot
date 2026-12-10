"""
userbot_scraper.py — سكرابر اليوزربوت (Telethon)
=================================================
سكربت مستقل (خارج مسار البوت نفسه) ينسخ الأفلام من قنوات المصدر إلى بوت
الهدف (CinemaOne) الذي يتعرّف على مُرسِل الفيديو وي نشره في القناة تلقائياً.

الوظائف:
    1) مراقبة المنشورات الجديدة في قنوات المصدر (SOURCE_CHANNELS) فور وصولها.
    2) سحب الأرشيف القديم (History Scraping) مع نقطة توقف محفوظة في قاعدة
       البيانات (جدول scraper_checkpoints) فيكمل من حيث توقّف بلا تكرار.
    3) التعامل مع المنشورات:
        • ملف فيديو مباشر  → يُنزَّل ويُعاد رفعه إلى بوت الهدف (إعادة رفع
          لا転送: البوت يميّز المُرسِل بالمعرّف، والرسالة المُعاد رفعها
          تصل من حساب اليوزربوت نفسه فتُنشر تلقائياً).
        • بوستر + زر رابط بوت (t.me/BotUsername?start=XXXX) → استخراج اسم
          البوت ورمز التشغيل، إرسال ‎/start XXXX‎ لذلك البوت، انتظار وصول
          الفيديو، ثم إعادة رفعه وإرساله لبوت الهدف.
        • رد بوت المصدر يطلب اشتراكاً إجبارياً في قناة → لا يشترك تلقائياً
          (حماية من الحظر)، بل يصلك تنبيه برابط القناة للاشتراك اليدوي.
    4) حماية من الحظر:
        • المنشورات الجديدة: طابور + فاصل زمني عشوائي 45–90 ثانية بين كل
          فيلم وآخر.
        • الأرشيف القديم: حد أقصى 15 فيلماً في اليوم + فاصل زمني عشوائي
          3–5 دقائق بين كل فيلم وآخر.

الإعدادات (متغيرات البيئة أو ملف .env في جذر المشروع):
    API_ID, API_HASH, TARGET_BOT_USERNAME, SOURCE_CHANNELS      (إلزامية)
    SCRAPER_SESSION, SCRAPER_DB_PATH, SCRAPER_MODE, SCRAPER_PAGE_SIZE,
    SCRAPER_NEW_DELAY_MIN, SCRAPER_NEW_DELAY_MAX,
    SCRAPER_HISTORY_DELAY_MIN, SCRAPER_HISTORY_DELAY_MAX,
    SCRAPER_HISTORY_DAILY_LIMIT, SCRAPER_MEDIA_TIMEOUT,
    SCRAPER_NOTIFY_TARGET, SCRAPER_RETRY_BLOCKED

التشغيل:
    python3 userbot_scraper.py --mode monitor   # مراقبة المنشورات الجديدة
    python3 userbot_scraper.py --mode history   # سحب الأرشيف القديم فقط
    python3 userbot_scraper.py --mode both      # الاثنان معاً (افتراضي)
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import logging
import os
import random
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from telethon import TelegramClient, events, utils
from telethon.errors import FloodWaitError, RPCError

from database import Database


# ---------------------------------------------------------------------------
# مسارات وثوابت
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
TMP_DIR = DATA_DIR / "tmp"
LOG_DIR = DATA_DIR / "logs"

# نطاق واحد لكل المنشورات المعالجة — يُشارك بين وضع المر ووضع الأرشيف،
# فلا يُرسل نفس المنشور مرتين مهما كان الوضع الذي عالجه.
PROCESSED_SCOPE = "scraper"
# نطاق نقطة التوقف لكل قناة أرشيف: "history:<القناة>"
HISTORY_SCOPE = "history:"
# نطاق عدّاد السقف اليومي (15 فيلماً في اليوم)
DAILY_SCOPE = "history:daily"

# أقصى عدد ضغطات تلقائية على أزرار بوت المصدر داخل تدفّق واحد
# (حماية من الحلقة اللانهائية إن كان البوت يردّ برسائل أزرار متكررة).
MAX_AUTO_CLICKS: int = 4

VIDEO_EXTENSIONS: tuple[str, ...] = (
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v",
    ".mpg", ".mpeg", ".ts", ".wmv", ".flv", ".3gp",
)

# رابط بوت مع رمز تشغيل: t.me/BotUsername?start=XXXX
BOT_START_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/"
    r"([A-Za-z0-9_]{4,32})\?start=([A-Za-z0-9_\-]{1,64})",
    re.IGNORECASE,
)
# رابط دعوة لقناة خاصة: t.me/+Hash  أو  t.me/joinchat/Hash
INVITE_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me)/\+([A-Za-z0-9_\-]{5,})", re.IGNORECASE
)
JOINCHAT_RE = re.compile(r"joinchat/([A-Za-z0-9_\-]{5,})", re.IGNORECASE)
# رابط قناة عامة: t.me/ChannelName
CHANNEL_URL_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/([A-Za-z0-9_]{4,32})(?![\w?])",
    re.IGNORECASE,
)
# إشارة (@اسم) داخل النص
MENTION_RE = re.compile(r"@([A-Za-z0-9_]{4,32})\b")
# فعل صريح يدل على طلب انضمام
JOIN_VERB_RE = re.compile(r"(اشترك|انضم|سجّل|subscribe|join)", re.IGNORECASE)

# كلمات قوية تدل على طلب اشتراك إجباري
STRONG_SUBSCRIBE_WORDS: tuple[str, ...] = (
    "يجب عليك", "الاشتراك الإجباري", "اشتراك إجباري", "اشترك في",
    "subscribe to", "join the channel", "must subscribe", "members only",
)
# كلمات أضعف — تُقبل فقط مع رابط قناة/دعوة أو نص زرّ
WEAK_SUBSCRIBE_WORDS: tuple[str, ...] = (
    "اشترك", "اشتراك", "الاشتراك", "انضم", "انضمام", "القناة", "القنوات",
    "subscribe", "subscription", "join", "channel",
)

logger = logging.getLogger("userbot_scraper")


# ---------------------------------------------------------------------------
# أدوات مساعدة عامة
# ---------------------------------------------------------------------------
def load_env_file(path: Path) -> None:
    """قراءة ملف .env وتصدير محتواه إلى متغيرات البيئة (دون تجاوز الموجود)."""
    if not path.exists():
        return
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - ملف غير قابل للقراءة
        logger.warning("تعذّرت قراءة %s: %s", path, exc)
        return
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def normalize_channel(value: str) -> str:
    """توحيد شكل قناة المصدر: @name أو t.me/name أو -100... (يبقى كما هو)."""
    text = (value or "").strip()
    if not text:
        return ""
    if text.lower().startswith(("http://", "https://")):
        text = text.rstrip("/").split("/")[-1]
    if text.startswith("+") or text.startswith("joinchat"):
        return text
    return text.lstrip("@").strip()


def normalize_username(value: str) -> str:
    """توحيد اسم بوت الهدف (بلا @)."""
    text = (value or "").strip()
    if text.lower().startswith(("http://", "https://")):
        text = text.rstrip("/").split("/")[-1]
    return text.lstrip("@").strip()


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("قيمة %s غير رقمية (%r) — استخدمت الافتراضي %s", key, raw, default)
        return default


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("قيمة %s غير رقمية (%r) — استخدمت الافتراضي %s", key, raw, default)
        return default


def _env_bool(key: str, default: bool = False) -> bool:
    raw = os.getenv(key, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "y", "نعم"}


# ---------------------------------------------------------------------------
# الإعدادات
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ScraperConfig:
    """كل إعدادات السكربت في مكان واحد."""

    api_id: int
    api_hash: str
    target_bot: str
    source_channels: tuple[str, ...]
    session_name: str = "userbot_scraper"
    db_path: Path = DATA_DIR / "cinemaone.db"
    mode: str = "both"
    # فاصل المنشورات الجديدة: 45–90 ثانية
    new_delay_min: float = 45.0
    new_delay_max: float = 90.0
    # فاصل الأرشيف القديم: 3–5 دقائق
    history_delay_min: float = 180.0
    history_delay_max: float = 300.0
    # سقف الأرشيف اليومي
    history_daily_limit: int = 15
    # حجم صفحة السحب الواحدة
    page_size: int = 50
    # مهلة انتظار فيديو بوت المصدر
    media_timeout: int = 180
    # فحص دوري لآخر الرسائل من بوت المصدر (لتقط الفيديو حتى لو فاته
    # معالج الأحداث بعد الضغط على زر «مشاهدة»)
    poll_interval: float = 3.0
    poll_limit: int = 3
    # وجهة التنبيهات (me = الرسائل المحفوظة)
    notify_target: str = "me"
    # إعادة محاولة المنشورات المحظورة (طلب اشتراك)
    retry_blocked: bool = False


def load_scraper_config(mode_override: str | None = None) -> ScraperConfig:
    """قراءة الإعدادات من البيئة مع فحوص واضحة ورسائل عربية مفهومة."""
    api_id_raw = os.getenv("API_ID", "").strip()
    if not api_id_raw:
        raise RuntimeError(
            "متغير البيئة API_ID غير مضبوط. ضع رقم API ID من my.telegram.org "
            "في ملف .env أو في بيئة التشغيل."
        )
    try:
        api_id = int(api_id_raw)
    except ValueError as exc:
        raise RuntimeError(f"قيمة API_ID يجب أن تكون رقماً صحيحاً، الحالية: {api_id_raw!r}") from exc

    api_hash = os.getenv("API_HASH", "").strip()
    if not api_hash:
        raise RuntimeError(
            "متغير البيئة API_HASH غير مضبوط. ضع الـ API hash من my.telegram.org في .env."
        )

    target_bot = normalize_username(os.getenv("TARGET_BOT_USERNAME", ""))
    if not target_bot:
        raise RuntimeError(
            "متغير البيئة TARGET_BOT_USERNAME غير مضبوط. ضع اسم بوت الهدف "
            "(بلا @) الذي ستُرسل إليه ملفات الفيديو."
        )

    raw_sources = os.getenv("SOURCE_CHANNELS", "")
    sources = tuple(
        value for value in (normalize_channel(part) for part in raw_sources.split(",")) if value
    )
    if not sources:
        raise RuntimeError(
            "متغير البيئة SOURCE_CHANNELS غير مضبوط. ضع قنوات المصدر مفصولة بفواصل "
            "(مثال: @Movies_A, -1001234567890, https://t.me/Movies_B)."
        )

    mode = (mode_override or os.getenv("SCRAPER_MODE", "both")).strip().lower()
    if mode not in {"monitor", "history", "both"}:
        raise RuntimeError(
            f"وضع غير معروف: {mode!r}. القيم المسموحة: monitor / history / both."
        )

    db_raw = os.getenv("SCRAPER_DB_PATH", "").strip() or os.getenv("DATABASE_PATH", "").strip()

    return ScraperConfig(
        api_id=api_id,
        api_hash=api_hash,
        target_bot=target_bot,
        source_channels=sources,
        session_name=os.getenv("SCRAPER_SESSION", "userbot_scraper").strip() or "userbot_scraper",
        db_path=Path(db_raw) if db_raw else DATA_DIR / "cinemaone.db",
        mode=mode,
        new_delay_min=_env_float("SCRAPER_NEW_DELAY_MIN", 45.0),
        new_delay_max=_env_float("SCRAPER_NEW_DELAY_MAX", 90.0),
        history_delay_min=_env_float("SCRAPER_HISTORY_DELAY_MIN", 180.0),
        history_delay_max=_env_float("SCRAPER_HISTORY_DELAY_MAX", 300.0),
        history_daily_limit=_env_int("SCRAPER_HISTORY_DAILY_LIMIT", 15),
        page_size=max(1, _env_int("SCRAPER_PAGE_SIZE", 50)),
        media_timeout=_env_int("SCRAPER_MEDIA_TIMEOUT", 180),
        poll_interval=_env_float("SCRAPER_POLL_INTERVAL", 3.0),
        poll_limit=max(1, _env_int("SCRAPER_POLL_LIMIT", 3)),
        notify_target=os.getenv("SCRAPER_NOTIFY_TARGET", "me").strip() or "me",
        retry_blocked=_env_bool("SCRAPER_RETRY_BLOCKED", False),
    )


# ---------------------------------------------------------------------------
# تحليل المنشورات
# ---------------------------------------------------------------------------
def extract_bot_start(text: str) -> tuple[str, str] | None:
    """استخراج (اسم البوت، رمز التشغيل) من رابط t.me/Bot?start=CODE."""
    match = BOT_START_RE.search(text or "")
    if not match:
        return None
    return match.group(1), match.group(2)


def message_buttons(message: Any) -> list[tuple[str, str]]:
    """قائمة (نص الزر، رابط الزر) لكل الأزرار المضمّنة في الرسالة."""
    result: list[tuple[str, str]] = []
    try:
        rows = getattr(message, "buttons", None) or []
    except Exception:  # pragma: no cover - رسالة بلا أزرار
        rows = []
    for row in rows:
        for button in row:
            url = getattr(button, "url", None)
            if url:
                result.append((getattr(button, "text", "") or "", str(url)))
    return result


def find_start_button(message: Any) -> tuple[str, str] | None:
    """البحث عن رابط بوت برمز تشغيل داخل الأزرار (أو داخل نص الرسالة)."""
    for _, url in message_buttons(message):
        found = extract_bot_start(url)
        if found:
            return found
    return extract_bot_start(getattr(message, "text", "") or "")


def first_button_of(message: Any) -> Any:
    """أول زر في الرسالة (callback أو رابط)، أو None إن لم تكن هناك أزرار."""
    try:
        rows = getattr(message, "buttons", None) or []
    except Exception:  # pragma: no cover - رسالة بلا أزرار
        return None
    for row in rows:
        for button in row:
            return button
    return None


def has_media(message: Any) -> bool:
    """هل تحمل الرسالة أي وسائط (فيديو، ملف، صورة)؟"""
    return getattr(message, "media", None) is not None


def has_video(message: Any) -> bool:
    """هل الرسالة تحمل ملف فيديو (فيديو عادي أو مستند فيديو)؟"""
    if getattr(message, "video", None) is not None:
        return True
    document = getattr(message, "document", None)
    if document is None:
        return False
    mime = (getattr(document, "mime_type", "") or "").lower()
    if mime.startswith("video/"):
        return True
    for attribute in getattr(document, "attributes", None) or []:
        if type(attribute).__name__ == "DocumentAttributeFilename":
            name = (getattr(attribute, "file_name", "") or "").lower()
            if name.endswith(VIDEO_EXTENSIONS):
                return True
    return False


def is_candidate(message: Any) -> bool:
    """هل الرسالة تستحق المعالجة (فيديو مباشر أو رابط بوت برمز تشغيل)؟"""
    if has_video(message):
        return True
    return find_start_button(message) is not None


def _has_word(haystack: str, words: Sequence[str]) -> bool:
    lowered = haystack.lower()
    return any(word.lower() in lowered for word in words)


def detect_subscription_request(message: Any) -> dict[str, Any] | None:
    """
    هل يطلب بوت المصدر اشتراكاً إجبارياً في قناة؟

    يعيد قاموساً فيه (channel, url, title) إن كان الطلب واضحاً، وNone فيما عدا ذلك.
    """
    text = getattr(message, "text", "") or ""
    buttons = message_buttons(message)
    button_text = " ".join(item[0] for item in buttons)
    haystack = f"{text} {button_text}"

    strong = _has_word(haystack, STRONG_SUBSCRIBE_WORDS)
    weak = _has_word(haystack, WEAK_SUBSCRIBE_WORDS)

    # 1) أزرار بدعوة انضمام (قناة خاصة)
    for label, url in buttons:
        if INVITE_RE.search(url) or JOINCHAT_RE.search(url):
            if strong or _has_word(label, WEAK_SUBSCRIBE_WORDS):
                return {"channel": "", "url": url, "title": label or text[:120]}

    # 2) أزرار قنوات عامة
    for label, url in buttons:
        if BOT_START_RE.search(url):
            continue  # رابط بوت برمز تشغيل — ليس قناة اشتراك
        match = CHANNEL_URL_RE.search(url)
        if match:
            if strong or _has_word(label, WEAK_SUBSCRIBE_WORDS):
                return {
                    "channel": match.group(1),
                    "url": url,
                    "title": label or text[:120],
                }

    # 3) رابط قناة داخل النص
    if strong or (weak and JOIN_VERB_RE.search(text)):
        match = INVITE_RE.search(text) or JOINCHAT_RE.search(text)
        if match:
            return {"channel": "", "url": match.group(0), "title": text[:120]}
        for candidate in CHANNEL_URL_RE.finditer(text):
            if BOT_START_RE.search(candidate.group(0)):
                continue  # رابط بوت برمز تشغيل — ليس قناة اشتراك
            return {
                "channel": candidate.group(1),
                "url": candidate.group(0),
                "title": text[:120],
            }
        mention = MENTION_RE.search(text)
        if mention:
            return {
                "channel": mention.group(1),
                "url": f"https://t.me/{mention.group(1)}",
                "title": text[:120],
            }

    return None


# ---------------------------------------------------------------------------
# السكربت الرئيسي
# ---------------------------------------------------------------------------
class Scraper:
    """منطق السحب والإرسال."""

    def __init__(self, client: TelegramClient, db: Database, cfg: ScraperConfig) -> None:
        self.client = client
        self.db = db
        self.cfg = cfg
        self.queue: asyncio.Queue = asyncio.Queue()
        self.sources: list[tuple[str, Any]] = []
        self.source_peers: list[Any] = []
        self.target_entity: Any = None
        self.labels_by_id: dict[int, str] = {}
        self._monitor_handler: Any = None

    # ------------------------------------------------------------------
    # التهيئة
    # ------------------------------------------------------------------
    async def setup(self) -> None:
        """حل بوت الهدف وقنوات المصدر."""
        self.target_entity = await self.client.get_entity(self.cfg.target_bot)
        logger.info("بوت الهدف: @%s", self.cfg.target_bot)

        for raw in self.cfg.source_channels:
            try:
                entity = await self.client.get_entity(raw)
            except (ValueError, RPCError) as exc:
                logger.error("تعذّر الوصول إلى قناة المصدر %s: %s", raw, exc)
                continue
            label = getattr(entity, "username", None) or getattr(entity, "title", None) or raw
            label = str(label).lstrip("@")
            self.sources.append((label, entity))
            # مراجع الإدخال (InputPeer) — تُستخدم في بانيات الأحداث
            # حتى لا تُحلّ الكيانات مجدداً أثناء معالجة التحديثات.
            try:
                self.source_peers.append(await self.client.get_input_entity(entity))
            except Exception:  # pragma: no cover - كيان غير قابل للحل
                self.source_peers.append(entity)
            try:
                self.labels_by_id[utils.get_peer_id(entity)] = label
            except Exception:  # pragma: no cover - معرّف غير معروف
                pass
            logger.info("قناة المصدر: %s", label)

        if not self.sources:
            raise RuntimeError("لم يُعثر على أي قناة مصدر صالحة — تحقّق من SOURCE_CHANNELS.")

    # ------------------------------------------------------------------
    # أدوات مساعدة
    # ------------------------------------------------------------------
    def _label_of(self, message: Any, fallback: str = "") -> str:
        try:
            chat_id = utils.get_peer_id(message.chat_id)
        except Exception:  # pragma: no cover
            chat_id = 0
        return self.labels_by_id.get(chat_id, fallback or "unknown")

    @staticmethod
    def _original_file_name(message: Any) -> str:
        """اسم الملف الأصلي من خصائص المستند (بلا مسارات خطرة)."""
        document = getattr(message, "document", None)
        if document is None:
            return ""
        for attribute in getattr(document, "attributes", None) or []:
            if type(attribute).__name__ == "DocumentAttributeFilename":
                name = (getattr(attribute, "file_name", "") or "").strip()
                name = os.path.basename(name.replace("\\", "/"))
                name = re.sub(r"[^A-Za-z0-9_\.\- ]", "_", name).strip()
                if name:
                    return name[:120]
        return ""

    @staticmethod
    def _document_attributes(message: Any) -> list[Any]:
        """خصائص المستند الأصلية (اسم الملف + مدة الفيديو) لنقلها مع الملف."""
        from telethon.tl import types as tl_types

        document = getattr(message, "document", None)
        if document is None:
            return []
        wanted = (
            tl_types.DocumentAttributeFilename,
            tl_types.DocumentAttributeVideo,
            tl_types.DocumentAttributeAudio,
        )
        return [
            attribute
            for attribute in getattr(document, "attributes", None) or []
            if isinstance(attribute, wanted)
        ]

    async def _already_done(self, channel: str, message_id: int) -> bool:
        """هل سبق معالجة هذه الرسالة؟ (يراعي إعادة محاولة المحظورة)."""
        if not self.cfg.retry_blocked:
            return await self.db.is_scraper_processed(PROCESSED_SCOPE, channel, message_id)
        status = await self.db.get_scraper_processed_status(PROCESSED_SCOPE, channel, message_id)
        return status == "done"

    async def notify(self, text: str) -> None:
        """إرسال تنبيه للمالك (الرسائل المحفوظة افتراضياً)."""
        target = self.cfg.notify_target or "me"
        try:
            await self.client.send_message(target, text)
            logger.info("تم إرسال التنبيه إلى %s", target)
        except Exception as exc:
            logger.error("تعذّر إرسال التنبيه إلى %s: %s", target, exc)
            print(text)

    # ------------------------------------------------------------------
    # إرسال الفيديو إلى بوت الهدف
    # ------------------------------------------------------------------
    async def deliver_video(self, video_message: Any, source_message: Any = None) -> bool:
        """
        نسخ ملف الفيديو إلى بوت الهدف.

        تُعاد نسخة الملف (تنزيل + رفع) عمداً بدل التحويل (forward): البوت
        يميّز المرسل بمعرّفه (USERBOT_ID)، والرسالة المُعاد رفعها تصل من
        حساب اليوزربوت نفسه، بينما الرسالة المُحوَّلة تصل باسم القناة الأصلية
        فلا يتعرّف عليها البوت.
        """
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        base_name = self._original_file_name(video_message)
        if not base_name:
            base_name = (
                f"media_{video_message.id}.jpg"
                if getattr(video_message, "photo", None) is not None
                else f"video_{video_message.id}.mp4"
            )
        temp_path = TMP_DIR / f"{video_message.id}_{base_name}"

        try:
            path = await self.client.download_media(video_message, file=str(temp_path))
            if not path or not Path(path).exists():
                logger.error("فشل تنزيل الفيديو من الرسالة %s", video_message.id)
                return False

            caption = (getattr(video_message, "text", "") or "").strip()
            if not caption and source_message is not None:
                caption = (getattr(source_message, "text", "") or "").strip()
            caption = caption[:1024] or None

            document = getattr(video_message, "document", None)
            mime_type = (getattr(document, "mime_type", None) or None) if document else None
            was_video = getattr(video_message, "video", None) is not None
            is_photo = getattr(video_message, "photo", None) is not None
            if mime_type is None and is_photo:
                mime_type = "image/jpeg"

            await self.client.send_file(
                self.target_entity,
                file=str(path),
                caption=caption,
                attributes=self._document_attributes(video_message) or None,
                force_document=not (was_video or is_photo),
                mime_type=mime_type,
                supports_streaming=was_video,
            )
            logger.info("تم إرسال الفيديو %s إلى @%s", video_message.id, self.cfg.target_bot)
            return True
        except FloodWaitError as exc:
            wait = min(int(exc.seconds or 60), 900)
            logger.warning("تلقي Telegram حدّ تفاعل (FloodWait) — انتظار %s ثانية", wait)
            await asyncio.sleep(wait)
            return False
        except Exception as exc:
            logger.exception("فشل إرسال الفيديو %s: %s", video_message.id, exc)
            return False
        finally:
            try:
                if temp_path.exists():
                    temp_path.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------
    # التعامل مع المنشورات
    # ------------------------------------------------------------------
    async def handle_message(self, message: Any, channel: str) -> str:
        """
        معالجة منشور واحد.

        يعيد: delivered | blocked | skipped | failed
        """
        try:
            if has_video(message):
                ok = await self.deliver_video(message, message)
                return "delivered" if ok else "failed"

            found = find_start_button(message)
            if found:
                bot_username, start_param = found
                return await self._handle_start_button(
                    message, bot_username, start_param, channel
                )

            return "skipped"
        except Exception as exc:  # pragma: no cover - حارس أمان
            logger.exception("خطأ أثناء معالجة الرسالة %s: %s", getattr(message, "id", "?"), exc)
            return "failed"

    async def _handle_start_button(
        self,
        post: Any,
        bot_username: str,
        start_param: str,
        channel: str,
    ) -> str:
        """بوستر فيه رابط بوت: أرسل /start للرمز، انتظر الفيديو، ثم انقله."""
        logger.info(
            "منشور %s (%s): رابط بوت @%s?start=%s — إرسال /start",
            getattr(post, "id", "?"),
            channel,
            bot_username,
            start_param,
        )
        try:
            bot_entity = await self.client.get_entity(bot_username)
        except (ValueError, RPCError) as exc:
            logger.error("تعذّر الوصول إلى بوت المصدر @%s: %s", bot_username, exc)
            return "failed"

        # يُسجَّل مستمع الردّ قبل إرسال /start حتى لا تفوتنا رسالة البوت
        outcome = await self._wait_for_bot_media(
            bot_entity,
            self.cfg.media_timeout,
            send=lambda: self.client.send_message(bot_entity, f"/start {start_param}"),
        )
        kind = outcome.get("kind")

        if kind == "video":
            ok = await self.deliver_video(outcome["message"], post)
            return "delivered" if ok else "failed"

        if kind == "subscribe":
            await self._notify_subscription(outcome, bot_username, start_param, channel)
            return "blocked"

        logger.warning(
            "لم تصل رسالة فيديو من @%s خلال %s ثانية (رمز التشغيل %s)",
            bot_username,
            self.cfg.media_timeout,
            start_param,
        )
        return "failed"

    async def _wait_for_bot_media(
        self,
        bot_entity: Any,
        timeout: int,
        send: Any = None,
    ) -> dict[str, Any]:
        """
        انتظار أول رسالة قادمة من بوت المصدر (فيديو أو طلب اشتراك).

        يُسجَّل المستمع أولاً ثم تُرسل رسالة /start (عبر المعامل send)،
        فلا تفوتنا رسالة البوت لو ردّ فوراً.

        إذا ردّ البوت برسالة أزرار (أولها «مشاهدة») بلا فيديو،
        يُضغط الزر الأول تلقائياً ثم ننتظر وصول الفيديو — سواء أرسله
        في رسالة جديدة أو عدّل الرسالة نفسها.

        إلى جانب معالج الأحداث يعمل فحص دوري (كل 3 ثوانٍ) لآخر 3 رسائل
        في محادثة البوت، فيُلتقط الفيديو حتى لو لم يمرّ الحدث علينا.
        """
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        clicked_ids: set[int] = set()
        clicks = 0
        sent_event = asyncio.Event()
        base_message_id = 0

        async def poller() -> None:
            """
            فحص دوري لآخر الرسائل من بوت المصدر.

            بعض البوتات ترسل الفيديو دون أن يمرّ الحدث عبر معالج الأحداث
            (خاصة بعد الضغط على زر «مشاهدة») — فنقرأ آخر الرسائل مباشرةً
            ونلتقط الفيديو لحظة وصوله.
            """
            try:
                await asyncio.wait_for(sent_event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                return
            while not future.done():
                await asyncio.sleep(self.cfg.poll_interval)
                if future.done():
                    break
                try:
                    recent = await self.client.get_messages(
                        bot_entity, limit=self.cfg.poll_limit
                    )
                except Exception as exc:
                    logger.debug("تعذّر فحص آخر الرسائل: %s", exc)
                    continue
                candidates = []
                for message in recent or []:
                    message_id = int(getattr(message, "id", 0) or 0)
                    if base_message_id and message_id <= base_message_id:
                        continue  # رسالة أقدم من رسالة البداية
                    if not has_media(message):
                        continue
                    candidates.append(message)

                # الأولوية لفيديو/ملف، ثم لأي رسالة وسائط بلا أزرار
                # (الرسالة التي فيها أزرار هي البوستر لا الملف المطلوب).
                chosen = None
                for message in candidates:
                    if has_video(message):
                        chosen = message
                        break
                if chosen is None:
                    for message in candidates:
                        if first_button_of(message) is None:
                            chosen = message
                            break
                if chosen is None:
                    continue

                if not future.done():
                    logger.info(
                        "التقطتُ الملف من آخر الرسائل (المعرّف %s)",
                        getattr(chosen, "id", "?"),
                    )
                    future.set_result({"kind": "video", "message": chosen})
                return

        async def handler(event: Any) -> None:
            nonlocal clicks
            if future.done():
                return
            message = event.message
            if has_video(message):
                future.set_result({"kind": "video", "message": message})
                return

            button = first_button_of(message)
            if button is not None:
                label = (getattr(button, "text", "") or "").strip()
                if _has_word(label, WEAK_SUBSCRIBE_WORDS):
                    # زر اشتراك ⇒ لا يُضغط (حماية من الاشتراك التلقائي)
                    subscription = detect_subscription_request(message)
                    if subscription:
                        future.set_result(
                            {
                                "kind": "subscribe",
                                "message": message,
                                "subscription": subscription,
                            }
                        )
                    return

                if getattr(button, "data", None):
                    # زر «مشاهدة» (callback) ⇒ نضغطه وننتظر الفيديو
                    message_id = int(getattr(message, "id", 0) or 0)
                    if message_id in clicked_ids or clicks >= MAX_AUTO_CLICKS:
                        return
                    clicked_ids.add(message_id)
                    if await self._click_first_button(message):
                        clicks += 1
                        logger.info(
                            "ضغطتُ زر «%s» في رسالة البوت (المعرّف %s) — بانتظار الفيديو…",
                            label or "مشاهدة",
                            message_id,
                        )
                    return

            subscription = detect_subscription_request(message)
            if subscription:
                future.set_result(
                    {
                        "kind": "subscribe",
                        "message": message,
                        "subscription": subscription,
                    }
                )

        # نسمع الرسائل الجديدة وتعديلات الرسائل معاً: قد يرسل البوت
        # الفيديو في رسالة جديدة أو يُلحقه بالرسالة نفسها بعد الضغط.
        self.client.add_event_handler(
            handler, events.NewMessage(from_users=bot_entity)
        )
        self.client.add_event_handler(
            handler, events.MessageEdited(from_users=bot_entity)
        )
        poll_task = asyncio.create_task(poller())
        try:
            if send is not None:
                try:
                    sent = await send()
                except FloodWaitError as exc:
                    wait = min(int(exc.seconds or 60), 900)
                    logger.warning("FloodWait عند إرسال /start — انتظار %s ثانية", wait)
                    await asyncio.sleep(wait)
                    sent = await send()
                except RPCError as exc:
                    logger.error("تعذّر إرسال /start: %s", exc)
                    sent_event.set()
                    return {"kind": "error", "error": str(exc)}
                # رقم رسالة البداية: كل فيديو بعده فهو جديد ولا يُلتقط خطأً
                base_message_id = int(getattr(sent, "id", 0) or 0)
            sent_event.set()
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            return {"kind": "timeout"}
        finally:
            self.client.remove_event_handler(handler)
            poll_task.cancel()
            await asyncio.gather(poll_task, return_exceptions=True)

    async def _click_first_button(self, message: Any) -> bool:
        """الضغط على أول زر في رسالة بوت المصدر (زر «مشاهدة» عادةً)."""
        try:
            await message.click(0)
            return True
        except Exception as exc:
            logger.warning(
                "تعذّر الضغط على الزر في الرسالة %s: %s",
                getattr(message, "id", "?"),
                exc,
            )
            return False

    async def _notify_subscription(
        self,
        outcome: dict[str, Any],
        bot_username: str,
        start_param: str,
        channel: str,
    ) -> None:
        """تنبيه المالك بطلب الاشتراك — بلا اشتراك تلقائي (حماية من الحظر)."""
        subscription = outcome.get("subscription") or {}
        url = subscription.get("url") or ""
        name = subscription.get("channel") or ""
        target = f"@{name}" if name else (url or "قناة دعوة")
        text = (
            "⚠️ طلب اشتراك إجباري من بوت المصدر\n\n"
            f"• القناة: {target}\n"
            f"• رابط القناة: {url}\n"
            f"• بوت المصدر: @{bot_username}\n"
            f"• رمز التشغيل: {start_param}\n"
            f"• القناة المصدر: {channel}\n\n"
            "لم يتم الاشتراك تلقائياً (حماية من الحظر).\n"
            "اشترك في القناة يدوياً ثم أعد تشغيل السكربت — "
            "المنشورBlocked يُعاد معالجته عند إعادة التشغيل "
            "(أو فعّل SCRAPER_RETRY_BLOCKED=1)."
        )
        await self.notify(text)

    # ------------------------------------------------------------------
    # وضع المراقبة (المنشورات الجديدة)
    # ------------------------------------------------------------------
    async def start_monitor(self) -> None:
        """
        تسجيل مستمع المنشورات الجديدة في قنوات المصدر.

        يُستخدم الديكور @self.client.on(events.NewMessage(chats=...)) — وهو
        الشكل المعتمد في تيليجرام: يسجّل المعالج على العميل فوراً، ويحمي من
        أخطاء حلّ الكيانات (.UpdateUserStatus) أثناء معالجة التحديثات.
        """
        entities = self.source_peers or [entity for _, entity in self.sources]

        @self.client.on(events.NewMessage(chats=entities))
        async def monitor_handler(event: Any) -> None:
            message = event.message
            if not is_candidate(message):
                return
            label = self._label_of(message)
            await self.queue.put((message, label))
            logger.info("منشور جديد في %s (المعرّف %s) — أُضيف للطابور", label, message.id)

        self._monitor_handler = monitor_handler
        logger.info("بدأت مراقبة المنشورات الجديدة في %d قناة.", len(entities))

    async def queue_worker(self) -> None:
        """
        عامل الطابور: يعالج المنشورات الجديدة واحداً واحداً.

        فاصل عشوائي 45–90 ثانية بين كل فيلم وآخر (حماية من الحظر).
        """
        first = True
        while True:
            message, label = await self.queue.get()
            try:
                if not first:
                    delay = random.uniform(self.cfg.new_delay_min, self.cfg.new_delay_max)
                    logger.info("انتظار %.0f ثانية قبل معالجة المنشور %s…", delay, message.id)
                    await asyncio.sleep(delay)
                first = False

                if await self._already_done(label, message.id):
                    logger.info("المنشور %s مُعالج مسبقاً — تُخطّى", message.id)
                    continue

                status = await self.handle_message(message, label)
                await self.db.mark_scraper_processed(
                    PROCESSED_SCOPE,
                    label,
                    message.id,
                    title=(getattr(message, "text", "") or "")[:200],
                    status=status,
                )
                logger.info("اكتمل المنشور %s (الحالة: %s)", message.id, status)
            except Exception as exc:  # pragma: no cover - حارس أمان
                logger.exception("خطأ في عامل الطابور: %s", exc)
            finally:
                self.queue.task_done()

    # ------------------------------------------------------------------
    # وضع سحب الأرشيف القديم
    # ------------------------------------------------------------------
    async def scrape_all_history(self) -> None:
        """سحب أرشيف كل قناة مصدر بالترتيب."""
        for label, entity in self.sources:
            try:
                await self.scrape_history(label, entity)
            except Exception as exc:  # pragma: no cover - حارس أمان
                logger.exception("فشل سحب أرشيف %s: %s", label, exc)

    async def scrape_history(self, label: str, entity: Any) -> None:
        """
        المرور على الرسائل القديمة وإرسال ما يناسب منها.

        نقطة التوقف (آخر رسالة تمت معالجتها) محفوظة في قاعدة البيانات،
        فيكمل السكربت من حيث توقف في التشغيل التالي بلا تكرار.
        """
        scope = f"{HISTORY_SCOPE}{label}"
        checkpoint = await self.db.get_scraper_checkpoint(scope)
        last_id = int((checkpoint or {}).get("last_message_id") or 0)
        processed = int((checkpoint or {}).get("processed_count") or 0)
        logger.info(
            "سحب أرشيف %s — آخر رسالة تمت معالجتها: %s",
            label,
            last_id if last_id else "لا يوجد (نبدأ من البداية)",
        )

        today = date.today().isoformat()
        delivered = 0
        first = True
        offset = last_id

        while True:
            try:
                page = await self.client.get_messages(
                    entity, limit=self.cfg.page_size, offset_id=offset
                )
            except FloodWaitError as exc:
                wait = min(int(exc.seconds or 60), 900)
                logger.warning("FloodWait أثناء جلب صفحة — انتظار %s ثانية", wait)
                await asyncio.sleep(wait)
                continue
            except RPCError as exc:
                logger.error("تعذّر جلب رسائل %s: %s", label, exc)
                break

            if not page:
                break

            for message in page:  # من الأحدث إلى الأقدم داخل الصفحة
                offset = message.id

                if await self._already_done(label, message.id):
                    await self.db.set_scraper_checkpoint(
                        scope, channel=label, last_message_id=message.id, processed_count=processed
                    )
                    continue

                if not is_candidate(message):
                    await self.db.set_scraper_checkpoint(
                        scope, channel=label, last_message_id=message.id, processed_count=processed
                    )
                    continue

                # السقف اليومي: 15 فيلماً فقط في اليوم
                reserved = await self.db.reserve_scraper_slot(
                    DAILY_SCOPE, today, self.cfg.history_daily_limit
                )
                if not reserved:
                    logger.info(
                        "بلغ السقف اليومي (%s فيلماً) — تُوقف سحب الأرشيف حتى الغد.",
                        self.cfg.history_daily_limit,
                    )
                    return

                if not first:
                    delay = random.uniform(self.cfg.history_delay_min, self.cfg.history_delay_max)
                    logger.info("انتظار %.0f ثانية قبل معالجة الرسالة %s…", delay, message.id)
                    await asyncio.sleep(delay)
                first = False

                status = await self.handle_message(message, label)
                await self.db.mark_scraper_processed(
                    PROCESSED_SCOPE,
                    label,
                    message.id,
                    title=(getattr(message, "text", "") or "")[:200],
                    status=status,
                )
                processed += 1
                if status == "delivered":
                    delivered += 1
                await self.db.set_scraper_checkpoint(
                    scope, channel=label, last_message_id=message.id, processed_count=processed
                )

            # الصفحة التالية أقدم من آخر رسالة عالجناها

        logger.info(
            "انتهى سحب أرشيف %s — عدد المعالجة: %s (المُرسل: %s)",
            label,
            processed,
            delivered,
        )

    # ------------------------------------------------------------------
    # التشغيل
    # ------------------------------------------------------------------
    async def run(self) -> None:
        """يشغّل الوضع المطلوب."""
        tasks: list[asyncio.Task] = []
        if self.cfg.mode in ("monitor", "both"):
            await self.start_monitor()
            tasks.append(asyncio.create_task(self.queue_worker()))
        if self.cfg.mode in ("history", "both"):
            tasks.append(asyncio.create_task(self.scrape_all_history()))

        if not tasks:
            raise RuntimeError("لا يوجد وضع للعمل.")

        await asyncio.gather(*tasks)


# ---------------------------------------------------------------------------
# نقطة الدخول
# ---------------------------------------------------------------------------
def build_logger() -> logging.Logger:
    """تسجيل السجلات في الطرفية وفي ملف logs/scraper.log."""
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    logger.addHandler(stream)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(LOG_DIR / "scraper.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:  # pragma: no cover - نظام ملفات للقراءة فقط
        pass
    return logger


async def run_scraper(cfg: ScraperConfig) -> None:
    """تهيئة الجلسة والاتصال ثم تشغيل السكربط."""
    db = Database(cfg.db_path)
    await db.connect()
    await db.init()

    session_file = BASE_DIR / f"{cfg.session_name}.session"
    client = TelegramClient(str(session_file), cfg.api_id, cfg.api_hash)

    logger.info("جارٍ بدء الجلسة: %s", session_file.name)
    try:
        started = client.start()
        if inspect.isawaitable(started):
            await started
    except (EOFError, RuntimeError) as exc:
        await client.disconnect()
        await db.close()
        raise RuntimeError(
            "تعذّر تسجيل الدخول. شغّل السكربت مرة واحدة في طرفية تفاعلية لإدخال "
            f"رقم الهاتف وكود التحقق (الخطأ: {exc})."
        ) from exc

    if not await client.is_user_authorized():
        await client.disconnect()
        await db.close()
        raise RuntimeError("الجلسة غير مصرّح بها — احذف ملف الجلسة وأعد التشغيل لتسجيل الدخول.")

    me = await client.get_me()
    logger.info("تم تسجيل الدخول بحساب: %s", getattr(me, "username", None) or getattr(me, "id", "?"))
    logger.info("الوضع: %s | بوت الهدف: @%s", cfg.mode, cfg.target_bot)

    scraper = Scraper(client, db, cfg)
    try:
        await scraper.setup()
        await scraper.run()
    finally:
        await client.disconnect()
        await db.close()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="سحب الأفلام من قنوات المصدر وإرسالها لبوت الهدف (Telethon)."
    )
    parser.add_argument(
        "--mode",
        choices=("monitor", "history", "both"),
        default=None,
        help="monitor = المنشورات الجديدة فقط، history = الأرشيف القديم فقط، both = الاثنان.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    load_env_file(BASE_DIR / ".env")
    build_logger()

    try:
        cfg = load_scraper_config(args.mode)
    except RuntimeError as exc:
        logger.error("إعدادات غير مكتملة: %s", exc)
        return 2

    logger.info(
        "الإعدادات: الوضع=%s | الهدف=@%s | المصادر=%s | فاصل الجديد=%.0f–%.0fث | "
        "فاصل الأرشيف=%.0f–%.0fث | سقف اليوم=%s",
        cfg.mode,
        cfg.target_bot,
        ", ".join(cfg.source_channels),
        cfg.new_delay_min,
        cfg.new_delay_max,
        cfg.history_delay_min,
        cfg.history_delay_max,
        cfg.history_daily_limit,
    )

    try:
        asyncio.run(run_scraper(cfg))
    except KeyboardInterrupt:
        logger.info("أُوقف السكربت بواسطة المستخدم.")
    except RuntimeError as exc:
        logger.error("خطأ: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())