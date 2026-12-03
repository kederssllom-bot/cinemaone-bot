"""
archive_parser.py — استخراج اسم العمل وسنته من ملفات قناة الأرشيف
=================================================================
يقبل البوت ملفات فيديو تُرفع إلى قناة الأرشيف بأسماء مثل:

    Interstellar.2014.1080p.BluRay.x264-GRP.mkv
    S01E03.Breaking.Bad.720p.WEB-DL.x264.mkv
    [Arabic] Dune Part Two (2024) [2160p] [WEB-DL].mkv

فيستخرج منها:

    * اسم العمل (نظيفاً من رموز الجودة والصيغ والفواصل).
    * سنة الإنتاج إن وُجدت.
    * جودة الفيديو.

كما يقرأ الكابشن (تعليق الملف) وهو غالباً متعدد الأسطر، فيستخرج منه
العنوان الإنجليزي من أول سطر نظيف، ويتخلّص من:

    * معرّفات تيلجرام (@username) والروابط (t.me/...).
    * الإيموجيات ورموز الفواصل (🔹 | • —).
    * الكلمات العربية الشائعة في وصف الفيديوهات (الجودة، مترجم، مدبلج،
      كامل، فيلم، مسلسل، حصرياً، مشاهدة، تحميل).
    * رموز المنصات والجودات (DSNP، NF، AMZN، HMAX، ATVP، WEBRip،
      WEB-DL، HDRip، HDCAM، DVDRip، x265، HEVC، 10bit، AAC، DD5.1).
    * سطور الحقوق والمعرّفات في أسفل الكابشن (لا يُؤخذ منها العنوان).

ثم يُستعمل الاسم والسنة للبحث في TMDB عبر clean_query في tmdb_api.py.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# أنماط معرّفات تيلجرام والروابط
# ---------------------------------------------------------------------------
# روابط تيليجرام (بصيغة كاملة أو مختصرة): https://t.me/xxx أو t.me/xxx
TELEGRAM_LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/\S*",
    re.IGNORECASE,
)

# أي رابط آخر (http/https/www)
URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)

# معرّف تيليجرام: @username  (لا يُلتقط لو كان جزءاً من بريد إلكتروني)
TELEGRAM_HANDLE_RE = re.compile(r"(?<![\w@])@[A-Za-z0-9_]+")

# معرّف يحتوي نقطة (نمط شائع مثل @t.me_link)
DOTTED_HANDLE_RE = re.compile(r"(?<![\w@])@[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+")

# بريد إلكتروني (يُحذف مع معرّفات تيلجرام)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# ---------------------------------------------------------------------------
# الإيموجيات ورموز الفواصل
# ---------------------------------------------------------------------------
EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF"   # الرموز التعبيرية (🔹 🎬 ⚠️ …)
    "\U0001F1E6-\U0001F1FF"   # أعلام الدول
    "\u2190-\u21FF"           # الأسهم
    "\u2300-\u23FF"           # رموز تقنية (⏱ ⏳ ▶ …)
    "\u25A0-\u27BF"           # الأشكال الهندسية (★ ✔ ▪ …)
    "\u2B00-\u2BFF"
    "\uFE0F\u200D]"           # محدّدات الإيموجي
)

# رموز الفواصل بين أجزاء العنوان
SEPARATOR_RE = re.compile(
    r"[|•▸▪◾▶▷➤⟫»›⇒→\u2014\u2013~]"
)

# ---------------------------------------------------------------------------
# الكلمات العربية الشائعة في وصف الفيديوهات
# ---------------------------------------------------------------------------
ARABIC_NOISE_WORDS: tuple[str, ...] = (
    # الجودة
    "الجودة", "بالجودة", "جودة", "بجودة", "بدقة",
    # الترجمة والدبلجة
    "مترجم", "مترجمة", "مترجمه", "مدبلج", "مدبلجة", "ترجمة",
    # نوع المحتوى
    "كامل", "كاملة", "فيلم", "مسلسل", "حلقات", "حلقة",
    # التسويق
    "حصريا", "حصري", "مشاهدة", "تحميل", "مجانا", "مباشر",
)

# سطور الحقوق والمعرّفات (تُتجاهل عند استخراج العنوان)
CREDIT_LINE_KEYWORDS: tuple[str, ...] = (
    # عربية
    "حقوق", "محفوظ", "محفوظة", "تابعونا", "اشترك", "اشتركوا",
    "انضم", "قناتنا", "النشر", "الملكية", "الجميع",
    # english
    "rights reserved", "all rights", "copyright", "subscribe",
    "follow us", "join us", "join our", "our channel", "telegram",
    "website", "www.", "powered by", "made with",
)


def _word_pattern(words: Sequence[str]) -> str:
    """
    بناء نمط كلمات يتجاهل التشكيل العربي في نهاية الكلمة.

    مثال: «حصرياً» تُطابَق بالكلمة «حصريا» مع علامة التشكيل.
    """
    parts = [re.escape(word) + r"[\u064B-\u065F\u0670]*" for word in words]
    return r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)"


# نمط الكلمات العربية الشائعة (تُحذف من الكابشن)
ARABIC_NOISE_RE = re.compile(_word_pattern(ARABIC_NOISE_WORDS))

# أحرف لاتينية (تُستعمل للتأكد أن الاسم المستخرج إنجليزي)
LATIN_RE = re.compile(r"[A-Za-z]")

# ---------------------------------------------------------------------------
# أنماط
# ---------------------------------------------------------------------------
# امتدادات الملفات (تُحذف من نهاية الاسم)
EXTENSION_RE = re.compile(
    r"\.(mkv|mp4|avi|mov|wmv|flv|ts|m2ts|webm|m4v|mpg|mpeg|3gp|ogv|vob"
    r"|part|srt|sub|ass|nfo|rar|zip|7z)$",
    re.IGNORECASE,
)

# سنة الإنتاج داخل الاسم (1900–2099)
YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")

# الأقواس (تحوي عادةً رموز الجودة)
BRACKET_RE = re.compile(r"[\(\[\{]([^\(\)\[\]\{\}]*)[\)\]\}]")

# علامات الموسم والحلقة (تُحذف — هي ليست من اسم العمل)
SEASON_EPISODE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bs\d{1,2}\s*e\d{1,3}\b"),
    re.compile(r"(?i)\bs\d{1,2}\b"),
    re.compile(r"(?i)\be\d{1,3}\b"),
    re.compile(r"(?i)\bseason\s*\d{1,2}\b"),
    re.compile(r"(?i)\bepisode\s*\d{1,3}\b"),
    re.compile(r"(?i)\bep\.?\s*\d{1,3}\b"),
    re.compile(r"(?i)\bse\s*\d{1,2}\s*e(?:p)?\s*\d{1,3}\b"),
    re.compile(r"(?:الموسم|الحلقة|الحلقه|سلسلة)\s*\d{1,3}"),
)

# رموز الجودة والمصدر والترميز والمنصّات — تُحذف من الاسم
JUNK_WORDS: tuple[str, ...] = (
    # الجودة
    "2160p", "1440p", "1080p", "1080i", "720p", "576p", "480p", "360p", "240p",
    "4k", "8k", "uhd", "fhd", "hd", "hdr", "hdr10", "dolbyvision",
    # المصدر
    "bluray", "blu-ray", "bdrip", "brrip", "bdremux", "remux", "webrip",
    "web-dl", "webdl", "web", "hdtv", "dvdrip", "dvd", "dvd5", "dvd9",
    "hdrip", "camrip", "telesync", "scr", "hdcam",
    # رموز المنصّات (Disney+ / Netflix / Amazon / HBO Max / Apple TV+)
    "dsnp", "nf", "amzn", "hmax", "atvp", "hbo",
    # الترميز والصوت
    "x264", "x265", "h264", "h265", "hevc", "avc", "av1", "vp9", "xvid",
    "10bit", "8bit", "aac", "aac2", "ac3", "eac3", "dts", "dts-hd", "truehd",
    "atmos", "ddp", "dd5.1", "dd7.1", "ddp5.1", "ddp7.1", "flac", "opus",
    # الإصدارات والوسوم
    "subs", "subbed", "dubbed", "multi", "dual", "repack", "proper",
    "internal", "limited", "complete", "torrent", "yify", "rarbg",
    "retail", "unrated", "imax", "extended", "remastered",
    # لغات الترجمة الشائعة في أسماء الملفات
    "arabic", "ara", "dub", "sub", "tam", "hindi",
)

# وسوم اللغة التي تُحذف من داخل الأقواس فقط
LANG_TAG_RE = re.compile(
    r"(?i)^(?:arabic|english|french|spanish|turkish|arabic|dubbed|subbed"
    r"|multi|dual|ara|eng|ar|en|fr|es|tr)$"
)

# نمط مطابقة رموز الجودة ككلمات مستقلة
JUNK_RE = re.compile(
    r"(?i)(?<![a-z0-9])(?:" + "|".join(re.escape(word) for word in JUNK_WORDS) + r")(?![a-z0-9])"
)

# أنماط الصوت (5.1 / 7.1) — تُحذف كوحدات كاملة
AUDIO_CHANNEL_RE = re.compile(r"(?i)(?<![a-z0-9])[257]\.[01](?![0-9])")

# خرائط الجودة (نفس منطق detect_quality في لوحة الأدمن)
QUALITY_PATTERNS: tuple[tuple[str, str], ...] = (
    ("2160p", "4K"),
    ("4k", "4K"),
    ("uhd", "4K"),
    ("1080p", "1080p"),
    ("fhd", "1080p"),
    ("1080", "1080p"),
    ("720p", "720p"),
    ("hd", "720p"),
    ("480p", "480p"),
    ("sd", "480p"),
    ("360p", "360p"),
)

# محارف تُزال من طرف الاسم
EDGE_JUNK_RE = re.compile(r"^[\s\-–—:;,.|_]+|[\s\-–—:;,.|_]+$")

# امتدادات الفيديو المقبولة (لتجاهل المرفقات الأخرى مثل الترجمات)
VIDEO_EXTENSIONS: tuple[str, ...] = (
    ".mkv", ".mp4", ".avi", ".mov", ".wmv", ".flv", ".ts", ".m2ts",
    ".webm", ".m4v", ".mpg", ".mpeg", ".3gp", ".ogv", ".vob", ".mp4v",
)

# أسماء عامة لا تصلح أن تكون عنوان عمل (تُفضَّل المصادر الأخرى)
WEAK_TITLES: frozenset[str] = frozenset(
    {
        "video", "videos", "file", "files", "movie", "movies", "film",
        "clip", "download", "downloaded", "unknown", "untitled", "test",
        "media", "vid", "part", "sample", "new", "copy", "final",
    }
)


def looks_like_video(file_name: str | None) -> bool:
    """هل يشير اسم الملف إلى فيديو؟ (يُتجاهل ما عدا ذلك)"""
    if not file_name:
        return True
    return file_name.strip().lower().endswith(VIDEO_EXTENSIONS)


@dataclass(slots=True)
class ParsedName:
    """نتيجة تحليل اسم ملف: الاسم والسنة والجودة."""

    title: str = ""
    year: int | None = None
    quality: str = "720p"
    season: int | None = None
    episode: int | None = None

    @property
    def searchable(self) -> str:
        """الاسم بصيغة صالحة للبحث في TMDB (تُعيد استخراج السنة)."""
        if self.year:
            return f"{self.title} ({self.year})"
        return self.title


def detect_quality(text: str | None) -> str:
    """استنتاج جودة الفيديو من نص (اسم ملف أو تعليق)."""
    lowered = (text or "").lower()
    for pattern, quality in QUALITY_PATTERNS:
        if pattern in lowered:
            return quality
    return "720p"


def _extract_year(text: str) -> tuple[int | None, str]:
    """
    استخراج سنة الإنتاج من النص.

    تُتجاهل السنة يليها «:» مباشرة (مثل «2001: A Space Odyssey»)،
    لأنها جزء من اسم العمل لا سنة إنتاج.
    """
    year: int | None = None
    span: tuple[int, int] | None = None
    for match in YEAR_RE.finditer(text):
        after = text[match.end()] if match.end() < len(text) else ""
        if after == ":":
            continue
        year = int(match.group(1))
        span = match.span()
        break

    if span is None:
        return None, text
    return year, text[: span[0]] + " " + text[span[1] :]


def _extract_season_episode(text: str) -> tuple[int | None, int | None]:
    """
    استخراج رقم الموسم والحلقة من اسم الملف (مثل S02E05).

    تُرجع (الموسم، الحلقة) أو (None, None) إن لم يوجدا.
    """
    season: int | None = None
    episode: int | None = None

    match = re.search(r"(?i)\bs(\d{1,2})\s*e(\d{1,3})\b", text)
    if match:
        season = int(match.group(1))
        episode = int(match.group(2))
        return season, episode

    match = re.search(r"(?i)\bseason\s*(\d{1,2})\b", text)
    if match:
        season = int(match.group(1))

    match = re.search(r"(?i)\b(?:episode|ep\.?)\s*(\d{1,3})\b", text)
    if match:
        episode = int(match.group(1))

    return season, episode


def _unwrap_brackets(text: str) -> str:
    """
    تفكيك الأقواس: يُحذف محتواها إن كان رموز جودة، ويُحتفظ بمحتواه
    إن كان اسماً جزءاً من العنوان (مثل «(2014)»).
    """

    def replace(match: re.Match[str]) -> str:
        inner = match.group(1)
        if not inner.strip():
            return " "
        if (
            JUNK_RE.search(inner)
            or AUDIO_CHANNEL_RE.search(inner)
            or LANG_TAG_RE.match(inner.strip())
        ):
            return " "
        return " " + inner + " "

    return BRACKET_RE.sub(replace, text)


def _clean_title(text: str) -> str:
    """
    تنظيف النص النهائي ليصير اسم عمل صالحاً للبحث.

    تُحذف المعرّفات (‏@username و t.me/...) قبل تحويل «_» و«-» إلى
    مساحات، وإلّا تغيّر شكل المعرّف قبل حذفه.
    """
    text = _strip_identifiers(text)
    cleaned = text.replace(".", " ").replace("_", " ").replace("+", " ")
    cleaned = cleaned.replace("-", " ").replace("–", " ").replace("—", " ")
    cleaned = cleaned.replace("~", " ").replace("•", " ")
    cleaned = AUDIO_CHANNEL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return EDGE_JUNK_RE.sub("", cleaned).strip()


# ---------------------------------------------------------------------------
# تنظيف الكابشن
# ---------------------------------------------------------------------------
def _strip_identifiers(text: str) -> str:
    """
    حذف معرّفات تيلجرام (@username) والروابط (t.me/...) والبريد الإلكتروني.

    الترتيب مهم: تُحذف المعرّفات أولاً (قبل تحويل «_» أو «-» إلى مساحات)
    حتى لا يتحوّل «@Mr_A_93 Aquaman» إلى «Mr A 93 Aquaman».
    """
    cleaned = TELEGRAM_LINK_RE.sub(" ", text)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = EMAIL_RE.sub(" ", cleaned)
    cleaned = DOTTED_HANDLE_RE.sub(" ", cleaned)
    cleaned = TELEGRAM_HANDLE_RE.sub(" ", cleaned)
    return cleaned


def _remove_emoji(text: str) -> str:
    """حذف الإيموجيات من النص."""
    return EMOJI_RE.sub(" ", text)


def _is_credit_line(text: str) -> bool:
    """هل هذا سطر حقوق أو معرّفات (لا يُؤخذ منه اسم العمل)؟"""
    lowered = (text or "").lower()
    for keyword in CREDIT_LINE_KEYWORDS:
        if keyword in lowered:
            return True
    return False


def _first_cut_index(text: str) -> int | None:
    """موضع أول رمز فاصل أو كلمة عربية في النص (لقطعه)."""
    positions: list[int] = []
    match = SEPARATOR_RE.search(text)
    if match:
        positions.append(match.start())
    match = ARABIC_NOISE_RE.search(text)
    if match:
        positions.append(match.start())
    if not positions:
        return None
    return min(positions)


def _title_from_line(line: str) -> str:
    """
    استخراج اسم العمل من سطر واحد.

    تُحذف معرّفات تيلجرام والروابط والإيموجيات، ثم يُؤخذ الجزء السابق
    لأول رمز فاصل أو كلمة عربية (وهو عادةً العنوان الإنجليزي).
    """
    text = _strip_identifiers(line)
    text = _remove_emoji(text)

    cut = _first_cut_index(text)
    head = text[:cut].strip() if cut is not None else text.strip()
    if head and LATIN_RE.search(head):
        return head

    # لا يوجد عنوان إنجليزي قبل أول رمز/كلمة ← حذف الكلمات العربية
    # ورموز الفواصل من السطر كله (كحالة: «فيلم مترجم بجودة WEB-DL»).
    fallback = ARABIC_NOISE_RE.sub(" ", text)
    fallback = SEPARATOR_RE.sub(" ", fallback)
    fallback = re.sub(r"\s+", " ", fallback).strip()
    return fallback


def _build_parsed(text: str, quality: str) -> ParsedName:
    """
    تحويل اسم مرشَّح إلى (اسم + سنة + جودة + موسم + حلقة).

    ينظّف الأقواس والرموز و Quality ومطابقة رموز المنصّات والجودات.
    """
    year: int | None = None
    season: int | None = None
    episode: int | None = None

    # 1) حذف الامتداد
    text = EXTENSION_RE.sub("", text)

    # 2) استخراج السنة
    year, text = _extract_year(text)

    # 3) استخراج الموسم والحلقة ثم حذف علاماتها
    season, episode = _extract_season_episode(text)
    for pattern in SEASON_EPISODE_PATTERNS:
        text = pattern.sub(" ", text)

    # 4) تفكيك الأقواس
    text = _unwrap_brackets(text)

    # 5) القطع عند أول رمز جودة/مصدر (يتخلص من اسم مجموعة الإصدار)
    junk_match = JUNK_RE.search(text)
    if junk_match:
        text = text[: junk_match.start()]

    # 6) حذف ما تبقّى من الرموز
    text = JUNK_RE.sub(" ", text)

    # 7) تنظيف الاسم
    title = _clean_title(text)
    if not title:
        return ParsedName(
            year=year, quality=quality, season=season, episode=episode
        )

    return ParsedName(
        title=title,
        year=year,
        quality=quality,
        season=season,
        episode=episode,
    )


def _title_score(parsed: ParsedName) -> int:
    """
    تقييم اسم مستخرج لاختيار الأفضل بين اسم الملف والكابشن.

    تُفضَّل الأسماء التي تحمل سنة واسماً إنجليزياً واضحاً، وتُستبعد
    الأسماء العامة (video / file / movie …).
    """
    title = (parsed.title or "").strip().lower()
    score = 0
    if title in WEAK_TITLES:
        score -= 10
    if parsed.year:
        score += 3
    if len(title) >= 3:
        score += 1
    if LATIN_RE.search(title):
        score += 1
    return score


def parse_media_name(*sources: str | None) -> ParsedName:
    """
    تحليل أسماء الملفات/التعليقات واستخراج اسم العمل وسنته وجودته.

    تُجرّب المصادر بالترتيب (اسم الملف ثم الكابشن) ويُعتمد أفضل نتيجة:
    الاسم الإنجليزي من أول سطر نظيف، مع الأفضلية للاسم الذي يحمل سنة.
    """
    best: ParsedName | None = None

    for source in sources:
        if not source:
            continue
        parsed = _parse_one(source)
        if not parsed.title:
            continue
        if best is None or _title_score(parsed) > _title_score(best):
            best = parsed

    return best or ParsedName()


def _parse_one(raw: str) -> ParsedName:
    """
    تحليل نص واحد (اسم ملف أو تعليق).

    النصوص متعدّدة الأسطر (الكابشن) تُقرأ سطراً سطراً: يؤخذ أول سطر
    نظيف (قبل أي رمز فاصل أو كلمة عربية) ولا تُؤخذ سطور الحقوق أو
    المعرّفات في الأسفل.
    """
    text = (raw or "").strip()
    if not text:
        return ParsedName()

    quality = detect_quality(text)
    fallback: ParsedName | None = None

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue

        candidate = _title_from_line(line)
        if not candidate:
            continue
        if _is_credit_line(candidate):
            continue

        parsed = _build_parsed(candidate, quality)
        if not parsed.title:
            continue
        # أسماء عامة (video / file / movie …) ليست عنوان عمل ← تخطَّ السطر
        if parsed.title.strip().lower() in WEAK_TITLES:
            continue
        if LATIN_RE.search(parsed.title):
            return parsed
        if fallback is None:
            fallback = parsed

    return fallback or ParsedName(quality=quality)
