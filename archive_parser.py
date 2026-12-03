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

ثم يُستعمل الاسم والسنة للبحث في TMDB عبر clean_query في tmdb_api.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# الأنماط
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

# رموز الجودة والمصدر والترميز — تُحذف من الاسم
JUNK_WORDS: tuple[str, ...] = (
    # الجودة
    "2160p", "1440p", "1080p", "1080i", "720p", "576p", "480p", "360p", "240p",
    "4k", "8k", "uhd", "fhd", "hd", "hdr", "hdr10", "dolbyvision",
    # المصدر
    "bluray", "blu-ray", "bdrip", "brrip", "bdremux", "remux", "webrip",
    "web-dl", "webdl", "web", "hdtv", "dvdrip", "dvd", "dvd5", "dvd9",
    "hdrip", "camrip", "telesync", "scr",
    # الترميز والصوت
    "x264", "x265", "h264", "h265", "hevc", "avc", "av1", "vp9", "xvid",
    "10bit", "8bit", "aac", "aac2", "ac3", "eac3", "dts", "dts-hd", "truehd",
    "atmos", "ddp", "flac", "opus",
    # الإصدارات والوسوم
    "subs", "subbed", "dubbed", "multi", "dual", "repack", "proper",
    "internal", "limited", "complete", "torrent", "yify", "rarbg",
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
    """تنظيف النص النهائي ليصير اسم عمل صالحاً للبحث."""
    cleaned = text.replace(".", " ").replace("_", " ").replace("+", " ")
    cleaned = cleaned.replace("-", " ").replace("–", " ").replace("—", " ")
    cleaned = cleaned.replace("~", " ").replace("•", " ")
    cleaned = AUDIO_CHANNEL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return EDGE_JUNK_RE.sub("", cleaned).strip()


def parse_media_name(*sources: str | None) -> ParsedName:
    """
    تحليل أسماء الملفات/التعليقات واستخراج اسم العمل وسنته وجودته.

    تُجرّب المصادر بالترتيب ويُعتمد أول مصدر ينتج اسماً غير فارغ.
    """
    for source in sources:
        if not source:
            continue
        parsed = _parse_one(source)
        if parsed.title:
            return parsed
    return ParsedName()


def _parse_one(raw: str) -> ParsedName:
    """تحليل نص واحد (اسم ملف أو تعليق)."""
    text = (raw or "").strip()
    if not text:
        return ParsedName()

    quality = detect_quality(text)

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
