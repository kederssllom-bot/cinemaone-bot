"""
tmdb_api.py — طبقة التكامل مع قاعدة بيانات TMDB (External Service Layer)
=========================================================================
مسؤوليات الوحدة:

    * البحث الذكي بالاسم العربي أو الإنجليزي، مع تنظيف تلقائي للمُدخل من
      الأقواس والسنوات (مثال: "Interstellar (2014)" ← الاسم "Interstellar"
      والسنة 2014).
    * البحث برقم TMDB أو معرّف IMDb (tt0111161) أو رابط IMDb كامل.
    * إرجاع أقرب النتائج مرتّبة تنازلياً حسب الشهرة (popularity) ليختار
      الأدمن العمل الشهير أول نتيجة دائماً.
    * جلب التفاصيل الكاملة: البوستر، القصة بالعربية، التقييم، التصنيفات،
      عدد المواسم والحلقات، المدة، وصور الخلفية.

قاعدة اللغة المعتمدة (مهمّة):
    * الاسم الإنجليزي (title للفيلم / name للمسلسل) والبوستر يُؤخذان دائماً
      من الاستجابة الإنجليزية (en-US) — فيظهر "Interstellar" بدل "بين النجوم"
      ويظهر البوستر الرسمي بالاسم الإنجليزي.
    * القصة (overview) والتصنيفات (genres) تُؤخذ من الاستجابة العربية (ar-SA).
    * إن غابت القصة العربية أو طابقت القصة الإنجليزية (كأفلام 2026 الحديثة
      التي لا يوفّرها TMDB مترجمة) تُترجم القصة الإنجليزية تلقائياً إلى
      العربية الفصحى عبر Google Translate المجاني، مع OpenRouter كمسار
      احتياطي — فلا تُكرَّر القصة الإنجليزية مرتين أبداً.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Sequence

import aiohttp

# ---------------------------------------------------------------------------
# أنماط التعرّف على مُدخلات الأدمن
# ---------------------------------------------------------------------------
IMDB_ID_RE = re.compile(r"(tt\d{6,9})", re.IGNORECASE)
IMDB_URL_RE = re.compile(r"imdb\.com/title/(tt\d{6,9})", re.IGNORECASE)
TMDB_ID_RE = re.compile(r"^[0-9]{1,9}$")
TMDB_URL_RE = re.compile(r"themoviedb\.org/(movie|tv)/([0-9]+)", re.IGNORECASE)

# ---------------------------------------------------------------------------
# أنماط تنظيف نص البحث
# ---------------------------------------------------------------------------
# سنة الإنتاج داخل النص: 1900–2099 (لا تُلتقط أرقام أطول)
YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
# أقواس مغلقة تحوي أي محتوى: (2014) أو [2014] أو {2014}
BRACKETS_RE = re.compile(r"[\(\[\{][^\(\)\[\]\{\}]*[\)\]\}]")
# أقواس مفردة
SINGLE_BRACKETS_RE = re.compile(r"[\(\)\[\]\{\}]")
# دقّة الصورة — تُحذف من اسم العمل (Interstellar 1080p ← Interstellar)
QUALITY_RE = re.compile(
    r"(?i)(?<!\w)(?:2160p|1080p|720p|480p|360p|uhd|fhd|hq|4k|2k|hd)(?!\w)"
)
# محارف زائدة تُزال من طرف الاسم المُنظَّف
EDGE_JUNK_RE = re.compile(r"^[\s\-–—:;,.|/]+|[\s\-–—:;,.|/]+$")

# ---------------------------------------------------------------------------
# اللغات
# ---------------------------------------------------------------------------
EN_LANGUAGE = "en-US"   # الاسم الرسمي + البوستر
AR_LANGUAGE = "ar-SA"   # القصة + التصنيفات

LANGUAGE_ALIASES: dict[str, str] = {
    "ar": AR_LANGUAGE,
    "ar-sa": AR_LANGUAGE,
    "ar_sa": AR_LANGUAGE,
    "en": EN_LANGUAGE,
    "en-us": EN_LANGUAGE,
    "en_us": EN_LANGUAGE,
}


def resolve_language(value: str | None, default: str) -> str:
    """توحيد رمز اللغة: "ar" ← "ar-SA"، و"en" ← "en-US"."""
    text = (value or "").strip()
    if not text:
        return default
    return LANGUAGE_ALIASES.get(text.lower(), text)



# ---------------------------------------------------------------------------
# الترجمة التلقائية للقصة إلى العربية
# ---------------------------------------------------------------------------
# المسار الأساسي: Google Translate المجاني (بلا مفتاح).
GOOGLE_TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single"
GOOGLE_TRANSLATE_PARAMS: dict[str, str] = {
    "client": "gtx",
    "sl": "en",
    "tl": "ar",
    "dt": "t",
}

# نقطة بديلة من نفس العائلة (تُستعمل عند تعذّر الأولى أو تحديد الطلبات)
GOOGLE_TRANSLATE_ALT_URL = "https://clients5.google.com/translate_a/t"
GOOGLE_TRANSLATE_ALT_PARAMS: dict[str, str] = {
    "client": "dict-chrome-ex",
    "sl": "en",
    "tl": "ar",
}

# أقصى حجم للنص المُرسل في طلب واحد (يُقسَّم النص الأطول)
TRANSLATE_CHUNK_SIZE = 900

# المسار الاحتياطي: OpenRouter (عنوانه ومفتاحه من إعدادات الذكاء الاصطناعي)
OPENROUTER_DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"

# أحرف عربية — تُستخدم للتأكد أن القصة «العربية» عربية فعلاً وليست إنجليزية
ARABIC_CHARS_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)


def is_arabic_text(text: str | None) -> bool:
    """هل يحتوي النص على أحرف عربية؟"""
    return bool(ARABIC_CHARS_RE.search(text or ""))


def _normalize_for_compare(text: str | None) -> str:
    """تطبيع النص للمقارنة (تُتجاهل المسافات وعلامات الترقيم)."""
    return re.sub(
        r"[\s\u064B-\u0652.,،؛;:!?\"'«»()\[\]\-—]+",
        "",
        text or "",
    ).lower()


def overview_needs_translation(
    arabic_overview: str | None,
    english_overview: str | None,
) -> bool:
    """
    هل تحتاج القصة العربية إلى ترجمة تلقائية؟

    نعم في الحالات التالية (وهي شائعة مع الأفلام الحديثة 2026 التي لا
    توفّرها TMDB مترجمة):
        * القصة العربية فارغة بينما القصة الإنجليزية متوفّرة.
        * القصة العربية مطابقة للقصة الإنجليزية حرفياً.
        * القصة العربية لا تحوي أي حرف عربي (أي أنها إنجليزية أصلاً).
    """
    ar = (arabic_overview or "").strip()
    en = (english_overview or "").strip()
    if not en:
        return False
    if not ar:
        return True
    if not is_arabic_text(ar):
        return True
    return _normalize_for_compare(ar) == _normalize_for_compare(en)


def _split_for_translation(
    text: str,
    limit: int = TRANSLATE_CHUNK_SIZE,
) -> list[str]:
    """تقسيم النص الطويل إلى جمل متوسطة الحجم قبل الترجمة."""
    if len(text) <= limit:
        return [text]

    sentences = re.split(r"(?<=[.!?\u061f\u2026])\s+", text)
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if not sentence.strip():
            continue
        if current and len(current) + len(sentence) + 1 > limit:
            chunks.append(current.strip())
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current.strip():
        chunks.append(current.strip())
    return chunks or [text]


def _clean_translation(text: str) -> str:
    """تنظيف النص المترجم (حذف الأقواس والوسوم والأسطر الزائدة)."""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^\x60\x60\x60[a-zA-Z]*\s*", "", cleaned)
    cleaned = re.sub(r"\s*\x60\x60\x60$", "", cleaned)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)          # حذف وسوم HTML
    cleaned = cleaned.strip().strip("\u201c\u201d\u2018\u2019").strip('"').strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _parse_google_translation(data: Any) -> str | None:
    """استخراج النص المترجم من استجابة Google Translate."""
    if not isinstance(data, list) or not data:
        return None
    segments = data[0]
    if not isinstance(segments, list):
        return None
    parts: list[str] = []
    for segment in segments:
        if isinstance(segment, list) and segment:
            first = segment[0]
            if isinstance(first, str) and first.strip():
                parts.append(first)
    text = " ".join(part.strip() for part in parts if part.strip())
    return text or None


def _parse_dict_chrome_translation(data: Any) -> str | None:
    """استخراج النص المترجم من استجابة نقطة Google البديلة."""
    if isinstance(data, str):
        return data.strip() or None
    if isinstance(data, list) and data:
        parts = [item for item in data if isinstance(item, str) and item.strip()]
        if parts:
            return " ".join(parts)
    return None


def _parse_openrouter_translation(data: Any) -> str | None:
    """استخراج النص المترجم من استجابة OpenRouter (chat/completions)."""
    if not isinstance(data, dict):
        return None
    choices = data.get("choices") or []
    if not isinstance(choices, list):
        return None
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "")
                for part in content
                if isinstance(part, dict)
            )
        if isinstance(content, str) and content.strip():
            return _clean_translation(content)
    return None


class OverviewTranslator:
    """
    مترجم القصة من الإنجليزية إلى العربية الفصحى.

    المسار الأساسي: Google Translate المجاني (بلا مفتاح).
    المسار الاحتياطي: OpenRouter — يُستخدم عند فشل Google Translate،
    وبياناته (المفتاح والعنوان وسلسلة النماذج) تأتي من إعدادات
    الذكاء الاصطناعي الموجودة في المشروع.

    الاستخدام:

        translator = OverviewTranslator(
            ai_api_key="sk-or-...",
            ai_base_url="https://openrouter.ai/api/v1",
        )
        arabic = await translator.translate_to_arabic("English overview...")
    """

    SYSTEM_PROMPT = (
        "أنت مترجم محترف يترجم نصوص الأفلام والمسلسلات إلى العربية الفصحى "
        "السليمة. أرجع الترجمة فقط دون أي شرح أو تعليق أو علامات اقتباس."
    )

    def __init__(
        self,
        *,
        ai_api_key: str | None = None,
        ai_base_url: str = "",
        ai_model: str = "",
        ai_models: Sequence[str] = (),
        timeout: int = 20,
        enabled: bool = True,
    ) -> None:
        self.ai_api_key = (ai_api_key or "").strip() or None
        self.ai_base_url = (ai_base_url or "").strip().rstrip("/")
        self.ai_model = (ai_model or "").strip()
        self.ai_models = tuple(m.strip() for m in ai_models if m and m.strip())
        self.timeout = timeout
        self.enabled = enabled
        self._cache: dict[str, str] = {}
        self._session: aiohttp.ClientSession | None = None

    # ------------------------------------------------------------------
    # إدارة الجلسة
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """فتح جلسة HTTP واحدة تُعاد استخدامها في كل الطلبات."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers={"Accept": "application/json"},
            )

    async def close(self) -> None:
        """إغلاق جلسة HTTP."""
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    # ------------------------------------------------------------------
    # الترجمة
    # ------------------------------------------------------------------
    async def translate_to_arabic(self, text: str) -> str | None:
        """
        ترجمة نص إنجليزي إلى عربية.

        تُرجع None عند تعذّر الترجمة (فلا يتعطّل عرض القصة).
        """
        source = (text or "").strip()
        if not source or not self.enabled:
            return None

        cached = self._cache.get(source)
        if cached:
            return cached

        translated = await self._translate_google(source)
        if not translated:
            translated = await self._translate_google_alt(source)
        if not translated:
            translated = await self._translate_openrouter(source)

        if translated:
            if len(self._cache) > 500:
                self._cache.clear()
            self._cache[source] = translated
        return translated

    async def _translate_google(self, text: str) -> str | None:
        """الترجمة عبر Google Translate المجاني."""
        parts: list[str] = []
        for chunk in _split_for_translation(text):
            piece = await self._translate_google_chunk(chunk)
            if not piece:
                return None
            parts.append(piece)
        joined = " ".join(part.strip() for part in parts if part.strip())
        return joined or None

    async def _translate_google_chunk(self, text: str) -> str | None:
        """طلب ترجمة واحد إلى Google Translate."""
        await self.start()
        assert self._session is not None

        params = dict(GOOGLE_TRANSLATE_PARAMS)
        params["q"] = text
        try:
            async with self._session.get(
                GOOGLE_TRANSLATE_URL, params=params
            ) as response:
                if response.status != 200:
                    return None
                data = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None

        parsed = _parse_google_translation(data)
        if not parsed:
            return None
        return _clean_translation(parsed)

    async def _translate_google_alt(self, text: str) -> str | None:
        """
        الترجمة عبر نقطة Google البديلة.

        تُستعمل عند تعذّر النقطة الأساسية (مثل تحديد الطلبات 429).
        """
        await self.start()
        assert self._session is not None

        params = dict(GOOGLE_TRANSLATE_ALT_PARAMS)
        params["q"] = text
        try:
            async with self._session.get(
                GOOGLE_TRANSLATE_ALT_URL, params=params
            ) as response:
                if response.status != 200:
                    return None
                data = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None

        parsed = _parse_dict_chrome_translation(data)
        if not parsed:
            return None
        return _clean_translation(parsed)

    async def _translate_openrouter(self, text: str) -> str | None:
        """الترجمة عبر OpenRouter (المسار الاحتياطي)."""
        if not self.ai_api_key:
            return None
        base_url = self.ai_base_url or OPENROUTER_DEFAULT_BASE_URL
        models = [m for m in (self.ai_model, *self.ai_models) if m]
        if not models:
            return None

        await self.start()
        assert self._session is not None

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.ai_api_key}",
        }
        for model in models:
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": self.SYSTEM_PROMPT},
                    {"role": "user", "content": text},
                ],
                "temperature": 0,
            }
            try:
                async with self._session.post(
                    f"{base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                ) as response:
                    if response.status != 200:
                        continue
                    data = await response.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                continue

            parsed = _parse_openrouter_translation(data)
            if parsed:
                return parsed
        return None


class TMDBError(Exception):
    """خطأ في الاتصال بخدمة TMDB."""


class TMDBClient:
    """
    عميل TMDB غير متزامن مبني على aiohttp.

    الاستخدام:

        client = TMDBClient(api_key="xxx", language="ar", fallback_language="en")
        results = await client.search("Interstellar (2014)")
        details = await client.get_details("movie", 157336)
    """

    BASE_URL = "https://api.themoviedb.org/3"

    def __init__(
        self,
        api_key: str,
        language: str = AR_LANGUAGE,
        fallback_language: str = EN_LANGUAGE,
        image_base: str = "https://image.tmdb.org/t/p",
        timeout: int = 20,
        translator: OverviewTranslator | None = None,
        translate_overview: bool = True,
    ) -> None:
        self.api_key = api_key
        # اللغة العربية: القصة والتصنيفات
        self.ar_language = resolve_language(language, AR_LANGUAGE)
        # اللغة الإنجليزية: الاسم الرسمي والبوستر
        self.en_language = resolve_language(fallback_language, EN_LANGUAGE)
        # أسماء قديمة kept للتوافق مع الكود السابق
        self.language = self.ar_language
        self.fallback_language = self.en_language
        self.image_base = image_base.rstrip("/")
        self.timeout = timeout
        # مترجم القصة العربية (Google Translate ثم OpenRouter كبديل)
        self.translator = translator
        self.translate_overview = translate_overview
        self._session: aiohttp.ClientSession | None = None
        self._genre_cache: dict[str, dict[int, str]] = {}

    # ------------------------------------------------------------------
    # إدارة الجلسة
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """فتح جلسة HTTP واحدة تُعاد استخدامها في كل الطلبات."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers={"Accept": "application/json"},
            )

    async def close(self) -> None:
        """إغلاق جلسة HTTP."""
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _request(
        self,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any] | list[Any] | None:
        """
        تنفيذ طلب GET على واجهة TMDB وإرجاع JSON، أو None عند الفشل.
        لا ترمي استثناءات HTTP كي لا يسقط التطبيق عند تعطّل الخدمة.
        """
        if self._session is None or self._session.closed:
            await self.start()
        assert self._session is not None

        query: dict[str, Any] = {"api_key": self.api_key}
        if params:
            query.update({key: value for key, value in params.items() if value is not None})

        url = f"{self.BASE_URL}{path}"
        try:
            async with self._session.get(url, params=query) as response:
                if response.status == 404:
                    return None
                if response.status == 401:
                    raise TMDBError(
                        "مفتاح TMDB غير صالح. تحقّق من TMDB_API_KEY في ملف .env."
                    )
                if response.status != 200:
                    return None
                return await response.json()
        except TMDBError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None

    async def _request_en(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        images: bool = False,
    ) -> dict[str, Any] | list[Any] | None:
        """
        طلب بالإنجليزية (en-US).

        عند images=True يُمرَّر include_image_language="en,null" فتُختار
        البوستر بالاسم الإنجليزي (أو الأصلي إن لم يوجد بوستر إنجليزي).
        """
        query: dict[str, Any] = dict(params or {})
        query["language"] = self.en_language
        if images:
            query["include_image_language"] = "en,null"
        return await self._request(path, query)

    async def _request_ar(
        self,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any] | list[Any] | None:
        """طلب بالعربية (ar-SA) — مصدر القصة والتصنيفات."""
        query: dict[str, Any] = dict(params or {})
        query["language"] = self.ar_language
        return await self._request(path, query)

    # ------------------------------------------------------------------
    # أدوات مساعدة
    # ------------------------------------------------------------------
    def parse_query(self, raw: str) -> dict[str, Any]:
        """
        تحليل مُدخل الأدمن وتحويله إلى نوع استعلام محدَّد.

        تعيد قاموساً يحوي:
            kind  — "imdb" | "tmdb" | "text"
            value — القيمة الفعلية للمُدخل
        """
        text = (raw or "").strip()
        if not text:
            return {"kind": "text", "value": ""}

        match = IMDB_URL_RE.search(text) or IMDB_ID_RE.search(text)
        if match:
            return {"kind": "imdb", "value": match.group(1).lower()}

        match = TMDB_URL_RE.search(text)
        if match:
            media_type = "tv" if match.group(1).lower() == "tv" else "movie"
            return {"kind": "tmdb", "value": match.group(2), "media_type": media_type}

        if TMDB_ID_RE.match(text):
            return {"kind": "tmdb", "value": text}

        return {"kind": "text", "value": text}

    @staticmethod
    def clean_query(raw: str) -> tuple[str, int | None]:
        """
        تنظيف نص البحث من الأقواس والسنوات تلقائياً.

        أمثلة:
            "Interstellar (2014)"     ← ("Interstellar", 2014)
            "Interstellar 2014"       ← ("Interstellar", 2014)
            "Interstellar (2014) 1080p" ← ("Interstellar", 2014)
            "2001: A Space Odyssey"   ← ("2001: A Space Odyssey", None)

        تعيد (الاسم المُنظَّف، السنة أو None).
        """
        text = (raw or "").strip()
        if not text:
            return "", None

        # رقم مجرّد = معرّف TMDB وليس سنة
        if text.isdigit():
            return text, None

        year: int | None = None
        year_span: tuple[int, int] | None = None
        for match in YEAR_RE.finditer(text):
            before = text[match.start() - 1] if match.start() > 0 else ""
            after = text[match.end()] if match.end() < len(text) else ""
            # "2001: A Space Odyssey" — الرقم جزء من الاسم وليس سنة
            if before.isalnum() or after.isalnum() or after == ":":
                continue
            year = int(match.group(1))
            year_span = match.span()
            break

        if year_span:
            text = text[: year_span[0]] + " " + text[year_span[1] :]

        # حذف الأقواس ومحتوياتها ثم الدقّة
        text = BRACKETS_RE.sub(" ", text)
        text = SINGLE_BRACKETS_RE.sub(" ", text)
        text = QUALITY_RE.sub(" ", text)
        text = re.sub(r"\s+", " ", text).strip()
        text = EDGE_JUNK_RE.sub("", text).strip()

        if not text:
            return "", None
        return text, year

    def poster_url(self, path: str | None, size: str = "w500") -> str | None:
        """رابط بوستر عالي الجودة."""
        if not path:
            return None
        return f"{self.image_base}/{size}{path}"

    def backdrop_url(self, path: str | None, size: str = "w780") -> str | None:
        """رابط صورة خلفية أفقية."""
        if not path:
            return None
        return f"{self.image_base}/{size}{path}"

    async def _genres_map(self, media_type: str) -> dict[int, str]:
        """خريطة معرّف التصنيف -> اسم التصنيف بالعربية (مع تخزين مؤقت)."""
        cached = self._genre_cache.get(media_type)
        if cached:
            return cached
        data = await self._request(f"/genre/{media_type}/list", {"language": self.ar_language})
        mapping: dict[int, str] = {}
        if isinstance(data, dict):
            for item in data.get("genres", []):
                mapping[int(item["id"])] = item.get("name", "")
        self._genre_cache[media_type] = mapping
        return mapping

    @staticmethod
    def _extract_year(data: dict[str, Any]) -> int | None:
        """استخراج سنة الإنتاج من الحقول المتاحة."""
        for key in ("release_date", "first_air_date", "air_date"):
            value = data.get(key)
            if value and len(value) >= 4:
                try:
                    return int(value[:4])
                except ValueError:
                    continue
        return None

    def _normalize(
        self,
        data: dict[str, Any],
        media_type: str,
        genres: dict[int, str] | None = None,
        arabic: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        توحيد شكل بيانات العمل بغض النظر عن نوعه (فيلم/مسلسل).

        data   — الاستجابة الإنجليزية (en-US): مصدر الاسم والبوستر.
        arabic — الاستجابة العربية (ar-SA): مصدر القصة والتصنيفات.
        """
        # الاسم الإنجليزي دائماً: title للفيلم وname للمسلسل
        title = (
            data.get("title")
            or data.get("name")
            or data.get("original_title")
            or data.get("original_name")
            or ""
        )
        original = data.get("original_title") or data.get("original_name") or ""
        genres_map = genres or {}

        title_ar = ""
        overview = ""
        genre_names: list[str] = []

        if arabic:
            title_ar = arabic.get("title") or arabic.get("name") or ""
            overview = arabic.get("overview") or ""
            genre_names = self._genre_names(arabic.get("genres"), genres_map)

        if not overview:
            # لا تُنسخ القصة الإنجليزية في الحقل العربي: الترجمة التلقائية
            # تتولّى توفير القصة العربية، وإلّا ظهر النص الإنجليزي مرتين.
            overview = ""

        if not genre_names:
            genre_names = self._genre_names(data.get("genres"), genres_map)

        runtime = data.get("runtime")
        if runtime is None:
            runtimes = data.get("episode_run_time") or []
            runtime = int(runtimes[0]) if runtimes else None

        return {
            "media_type": media_type,
            "tmdb_id": int(data.get("id") or 0),
            "title": title,                                  # الاسم الإنجليزي
            "title_en": title,
            "title_ar": title_ar or original or title,
            "original_title": original,
            "year": self._extract_year(data),
            "overview": overview,                            # القصة بالعربية
            "overview_en": data.get("overview") or "",
            "poster_path": data.get("poster_path"),          # البوستر الإنجليزي
            "backdrop_path": data.get("backdrop_path"),
            "rating": round(float(data.get("vote_average") or 0), 2),
            "vote_count": int(data.get("vote_count") or 0),
            "genres": genre_names,
            "runtime": runtime,
            "total_seasons": int(data.get("number_of_seasons") or 0),
            "total_episodes": int(data.get("number_of_episodes") or 0),
            "imdb_id": (data.get("external_ids") or {}).get("imdb_id"),
            "popularity": float(data.get("popularity") or 0),
        }


    async def _ensure_arabic_overview(self, item: dict[str, Any]) -> dict[str, Any]:
        """
        ضمان وجود قصة عربية سليمة داخل العنصر المُوحَّد.

        إن كانت القصة العربية فارغة أو مطابقة للقصة الإنجليزية (وهو ما يحدث
        مع الأفلام الحديثة التي لا يوفّرها TMDB مترجمة) تُترجم القصة
        الإنجليزية تلقائياً إلى العربية الفصحى.
        """
        if not self.translate_overview or self.translator is None:
            return item
        if not overview_needs_translation(
            item.get("overview"), item.get("overview_en")
        ):
            return item
        translated = await self.translator.translate_to_arabic(
            item.get("overview_en") or ""
        )
        if translated:
            item["overview"] = translated
        return item

    async def _normalize_async(
        self,
        data: dict[str, Any],
        media_type: str,
        genres: dict[int, str] | None = None,
        arabic: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """توحيد بيانات العمل ثم ترجمة القصة العربية عند الحاجة."""
        item = self._normalize(data, media_type, genres, arabic)
        return await self._ensure_arabic_overview(item)

    @staticmethod
    def _genre_names(
        raw_genres: Any,
        genres_map: dict[int, str],
    ) -> list[str]:
        """أسماء التصنيفات من استجابة TMDB (مصفوفة كائنات أو معرّفات)."""
        names: list[str] = []
        for genre in raw_genres or []:
            if isinstance(genre, dict):
                name = genre.get("name")
                if name:
                    names.append(name)
            elif isinstance(genre, int):
                name = genres_map.get(genre)
                if name:
                    names.append(name)
        return names

    # ------------------------------------------------------------------
    # البحث
    # ------------------------------------------------------------------
    async def _search_multi(
        self,
        title: str,
        language: str,
        year: int | None = None,
    ) -> list[dict[str, Any]]:
        """طلب بحث موحّد في TMDB وإرجاع عناصر الأفلام والمسلسلات فقط."""
        params: dict[str, Any] = {
            "query": title,
            "language": language,
            "include_adult": "false",
            "page": 1,
        }
        if year:
            params["year"] = year

        data = await self._request("/search/multi", params)
        if not isinstance(data, dict):
            return []
        return [
            item
            for item in data.get("results", []) or []
            if isinstance(item, dict) and item.get("media_type") in ("movie", "tv")
        ]

    async def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """
        البحث النصي في الأفلام والمسلسلات معاً.

        * يُنظَّف النص أولاً (تُحذف الأقواس والسنوات وتُستخرج السنة).
        * البحث الأساسي بالإنجليزية (en-US) → الاسم والبوستر إنجليزيان.
        * القصة والتصنيفات تُؤخذ من الاستجابة العربية (ar-SA).
        * الترتيب تنازلي حسب الشهرة (popularity) → العمل الشهير أولاً.

        تُرجع قائمة لا تتجاوز حدّ limit عنصراً، وكل عنصر بالشكل:
        {"media_type", "tmdb_id", "title", "title_en", "year", "rating",
         "poster_path", "overview", "genres", "popularity", ...}
        """
        title, year = self.clean_query(query)
        if not title:
            return []

        # 1) البحث الإنجليزي — مصدر الاسم والبوستر
        english_items = await self._search_multi(title, self.en_language, year)
        if not english_items and year:
            # السنة المُدخلة قد لا تطابق تاريخ TMDB ← إعادة البحث بدونها
            english_items = await self._search_multi(title, self.en_language, None)
        if not english_items:
            # المُدخل بالعربية ← بحث احتياطي ثم جلب التفاصيل بالإنجليزية
            return await self._search_arabic_fallback(title, year, limit)

        # 2) القصة والتصنيفات بالعربية
        arabic_items = await self._search_multi(title, self.ar_language, year)
        if not arabic_items and year:
            arabic_items = await self._search_multi(title, self.ar_language, None)
        arabic_map: dict[tuple[str, int], dict[str, Any]] = {}
        for item in arabic_items:
            key = (str(item.get("media_type")), int(item.get("id") or 0))
            arabic_map[key] = item

        results: list[dict[str, Any]] = []
        for item in english_items:
            media_type = str(item.get("media_type"))
            key = (media_type, int(item.get("id") or 0))
            genres = await self._genres_map(media_type)
            results.append(
                await self._normalize_async(
                    item, media_type, genres, arabic_map.get(key)
                )
            )

        return self._sort_by_popularity(results, year)[:limit]

    async def _search_arabic_fallback(
        self,
        title: str,
        year: int | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """
        بحث احتياطي بالعربية عندما لا يعيد البحث الإنجليزي أي نتيجة.

        النتائج تُحوَّل إلى تفاصيل إنجليزية (اسم + بوستر) حتى لا يظهر
        للمستخدم اسم مترجم، وتُرتَّب حسب الشهرة.
        """
        items = await self._search_multi(title, self.ar_language, year)
        if not items and year:
            items = await self._search_multi(title, self.ar_language, None)
        if not items:
            return []

        items.sort(key=lambda item: -float(item.get("popularity") or 0))
        chosen = items[: max(limit, 3)]

        details = await asyncio.gather(
            *(
                self.get_details(str(item.get("media_type")), int(item.get("id") or 0))
                for item in chosen
            ),
            return_exceptions=True,
        )

        results = [
            detail
            for detail in details
            if isinstance(detail, dict) and detail
        ]
        return self._sort_by_popularity(results, year)[:limit]

    @staticmethod
    def _sort_by_popularity(
        results: list[dict[str, Any]],
        year: int | None = None,
    ) -> list[dict[str, Any]]:
        """
        ترتيب النتائج تنازلياً حسب الشهرة (popularity).

        عند وجود سنة مستخرجة من المُدخل تُقدَّم النتيجة المطابقة لتلك
        السنة أولاً (ثم الشهرة داخل كل مجموعة).
        """

        def sort_key(item: dict[str, Any]) -> tuple[int, float]:
            if year:
                match = 0 if item.get("year") == year else 1
            else:
                match = 0
            return match, -float(item.get("popularity") or 0)

        return sorted(results, key=sort_key)

    async def find_by_imdb(self, imdb_id: str) -> list[dict[str, Any]]:
        """البحث بمعرّف IMDb وإرجاع كل النتائج المطابقة (أسماء إنجليزية)."""
        english = await self._request_en(
            f"/find/{imdb_id}",
            {"external_source": "imdb_id"},
        )
        if not isinstance(english, dict):
            return []

        arabic = await self._request_ar(
            f"/find/{imdb_id}",
            {"external_source": "imdb_id"},
        )

        results: list[dict[str, Any]] = []
        for media_type in ("movie", "tv"):
            genres = await self._genres_map(media_type)
            arabic_items: dict[int, dict[str, Any]] = {}
            if isinstance(arabic, dict):
                for item in arabic.get(f"{media_type}_results", []) or []:
                    if isinstance(item, dict):
                        arabic_items[int(item.get("id") or 0)] = item

            for item in english.get(f"{media_type}_results", []) or []:
                if not isinstance(item, dict):
                    continue
                results.append(
                    await self._normalize_async(
                        item,
                        media_type,
                        genres,
                        arabic_items.get(int(item.get("id") or 0)),
                    )
                )
        return results

    async def get_by_tmdb_id(
        self, tmdb_id: int, media_type: str | None = None
    ) -> dict[str, Any] | None:
        """
        جلب عمل بمعرّف TMDB. عند عدم تحديد النوع تُجرَّب الأفلام والمسلسلات
        بالترتيب ويُعتمد أول نتيجة صالحة.
        """
        candidates = [media_type] if media_type else ["movie", "tv"]
        for candidate in candidates:
            english = await self._request_en(
                f"/{candidate}/{tmdb_id}",
                {"append_to_response": "external_ids"},
                images=True,
            )
            if not isinstance(english, dict) or not english.get("id"):
                continue

            arabic = await self._request_ar(
                f"/{candidate}/{tmdb_id}",
                {"append_to_response": "external_ids"},
            )
            genres = await self._genres_map(candidate)
            return await self._normalize_async(
                english,
                candidate,
                genres,
                arabic if isinstance(arabic, dict) else None,
            )
        return None

    # ------------------------------------------------------------------
    # التفاصيل
    # ------------------------------------------------------------------
    async def get_details(self, media_type: str, tmdb_id: int) -> dict[str, Any] | None:
        """
        جلب التفاصيل الكاملة للعمل.

        تُجرى طلبان:
            1) بالإنجليزية (en-US) → الاسم الإنجليزي والبوستر الرسمي.
            2) بالعربية (ar-SA)    → القصة والتصنيفات بالعربية.
        وتُدمج النتيجتان في قاموس واحد.
        """
        english = await self._request_en(
            f"/{media_type}/{tmdb_id}",
            {"append_to_response": "external_ids"},
            images=True,
        )
        if not isinstance(english, dict) or not english.get("id"):
            # إعادة محاولة بدون تصفية الصور (قد يكون الفلتر هو سبب الرفض)
            english = await self._request_en(
                f"/{media_type}/{tmdb_id}",
                {"append_to_response": "external_ids"},
            )
        if not isinstance(english, dict) or not english.get("id"):
            return None

        arabic = await self._request_ar(
            f"/{media_type}/{tmdb_id}",
            {"append_to_response": "external_ids"},
        )

        genres = await self._genres_map(media_type)
        return await self._normalize_async(
            english,
            media_type,
            genres,
            arabic if isinstance(arabic, dict) else None,
        )

    # ------------------------------------------------------------------
    # تشغيل متعدد
    # ------------------------------------------------------------------
    async def lookup(self, raw: str, limit: int = 5) -> list[dict[str, Any]]:
        """
        نقطة الدخول الموحّدة: تستقبل مُدخل الأدمن وتعيد أقرب النتائج.

        تدعم:
            * نص حر (عربي/إنجليزي)
            * معرّف IMDb (tt0111161) أو رابط IMDb
            * رقم TMDB أو رابط TMDB
        """
        parsed = self.parse_query(raw)
        kind = parsed["kind"]

        if kind == "imdb":
            found = await self.find_by_imdb(parsed["value"])
            if found:
                return found[:limit]
            return await self.search(parsed["value"], limit)

        if kind == "tmdb":
            media_type = parsed.get("media_type")
            details = await self.get_by_tmdb_id(int(parsed["value"]), media_type)
            if details:
                return [details]
            return await self.search(parsed["value"], limit)

        return await self.search(parsed["value"], limit)
