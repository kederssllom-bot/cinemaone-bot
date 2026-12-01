"""
tmdb_api.py — طبقة التكامل مع قاعدة بيانات TMDB (External Service Layer)
=========================================================================
مسؤوليات الوحدة:

    * البحث الذكي بالاسم العربي أو الإنجليزي.
    * البحث برقم TMDB أو معرّف IMDb (tt0111161) أو رابط IMDb كامل.
    * إرجاع أقرب النتائج مرتّبة ليختار الأدمن النتيجة الصحيحة.
    * جلب التفاصيل الكاملة: البوستر، القصة بالعربية، التقييم، التصنيفات،
      عدد المواسم والحلقات، المدة، وصور الخلفية.

لا تحتفظ هذه الوحدة بحالة تيليجرام؛ تُعيد قاموسات بايثون عادية فقط.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Iterable

import aiohttp

# ---------------------------------------------------------------------------
# أنماط التعرّف على مُدخلات الأدمن
# ---------------------------------------------------------------------------
IMDB_ID_RE = re.compile(r"(tt\d{6,9})", re.IGNORECASE)
IMDB_URL_RE = re.compile(r"imdb\.com/title/(tt\d{6,9})", re.IGNORECASE)
TMDB_ID_RE = re.compile(r"^[0-9]{1,9}$")
TMDB_URL_RE = re.compile(r"themoviedb\.org/(movie|tv)/([0-9]+)", re.IGNORECASE)


class TMDBError(Exception):
    """خطأ في الاتصال بخدمة TMDB."""


class TMDBClient:
    """
    عميل TMDB غير متزامن مبني على aiohttp.

    الاستخدام:

        client = TMDBClient(api_key="xxx", language="ar")
        results = await client.search("الجزيرة")
        details = await client.get_details("tv", 1234)
    """

    BASE_URL = "https://api.themoviedb.org/3"

    def __init__(
        self,
        api_key: str,
        language: str = "ar",
        fallback_language: str = "en",
        image_base: str = "https://image.tmdb.org/t/p",
        timeout: int = 20,
    ) -> None:
        self.api_key = api_key
        self.language = language
        self.fallback_language = fallback_language
        self.image_base = image_base.rstrip("/")
        self.timeout = timeout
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
        """خريطة معرّف التصنيف -> اسم التصنيف (مع تخزين مؤقت)."""
        cached = self._genre_cache.get(media_type)
        if cached:
            return cached
        data = await self._request(f"/genre/{media_type}/list", {"language": self.fallback_language})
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
    ) -> dict[str, Any]:
        """توحيد شكل بيانات العمل بغض النظر عن نوعه (فيلم/مسلسل)."""
        title = data.get("title") or data.get("name") or data.get("original_title") or ""
        original = data.get("original_title") or data.get("original_name") or ""
        genres_map = genres or {}
        genre_names: list[str] = []
        for genre in data.get("genres", []) or []:
            if isinstance(genre, dict):
                name = genre.get("name")
                if name:
                    genre_names.append(name)
            elif isinstance(genre, int):
                name = genres_map.get(genre)
                if name:
                    genre_names.append(name)

        runtime = data.get("runtime")
        if runtime is None:
            runtimes = data.get("episode_run_time") or []
            runtime = int(runtimes[0]) if runtimes else None

        return {
            "media_type": media_type,
            "tmdb_id": int(data.get("id") or 0),
            "title": title,
            "original_title": original,
            "year": self._extract_year(data),
            "overview": data.get("overview") or "",
            "poster_path": data.get("poster_path"),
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

    # ------------------------------------------------------------------
    # البحث
    # ------------------------------------------------------------------
    async def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """
        البحث النصي في الأفلام والمسلسلات معاً.

        تُرجع قائمة لا تتجاوز حدّ limit عنصراً، وكل عنصر بالشكل:
        {"media_type", "tmdb_id", "title", "year", "rating", "poster_path",
         "overview", "genres", ...}

        ملاحظة: البحث ينفَّذ بلغتين (العربية ثم الإنجليزية) وتُدمج النتائج
        لأن بعض الأعمال لا تملك ترجمة عربية في TMDB.
        """
        if not query.strip():
            return []

        collected: dict[tuple[str, int], dict[str, Any]] = {}

        for language in (self.language, self.fallback_language):
            data = await self._request(
                "/search/multi",
                {"query": query, "language": language, "include_adult": "false"},
            )
            if not isinstance(data, dict):
                continue
            for item in data.get("results", []):
                media_type = item.get("media_type")
                if media_type not in ("movie", "tv"):
                    continue
                key = (media_type, int(item.get("id") or 0))
                if key in collected:
                    continue
                genres = await self._genres_map(media_type)
                collected[key] = self._normalize(item, media_type, genres)
            if len(collected) >= limit:
                break

        results = list(collected.values())

        # ترتيب: التطابق في الاسم أولاً، ثم الأحدث، ثم الأعلى تقييماً.
        query_norm = query.strip().lower()

        def sort_key(item: dict[str, Any]) -> tuple[int, float, float]:
            title = (item.get("title") or "").lower()
            original = (item.get("original_title") or "").lower()
            exact = 0 if (query_norm and (query_norm in title or query_norm in original)) else 1
            year = float(item.get("year") or 0)
            return (exact, -year, -float(item.get("rating") or 0))

        results.sort(key=sort_key)
        return results[:limit]

    async def find_by_imdb(self, imdb_id: str) -> list[dict[str, Any]]:
        """البحث بمعرّف IMDb وإرجاع كل النتائج المطابقة."""
        data = await self._request(
            f"/find/{imdb_id}",
            {"external_source": "imdb_id", "language": self.language},
        )
        results: list[dict[str, Any]] = []
        if not isinstance(data, dict):
            return results
        for media_type in ("movie", "tv"):
            genres = await self._genres_map(media_type)
            for item in data.get(f"{media_type}_results", []) or []:
                results.append(self._normalize(item, media_type, genres))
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
            data = await self._request(
                f"/{candidate}/{tmdb_id}",
                {"language": self.language, "append_to_response": "external_ids"},
            )
            if isinstance(data, dict) and data.get("id"):
                genres = await self._genres_map(candidate)
                return self._normalize(data, candidate, genres)
        return None

    # ------------------------------------------------------------------
    # التفاصيل
    # ------------------------------------------------------------------
    async def get_details(self, media_type: str, tmdb_id: int) -> dict[str, Any] | None:
        """
        جلب التفاصيل الكاملة للعمل.

        تُجرى طلبان: الأول باللغة المفضّلة (العربية) للحصول على القصة العربية،
        والثاني بالإنجليزية للحصول على الاسم الإنجليزي، وتُدمج النتيجتان.
        """
        primary = await self._request(
            f"/{media_type}/{tmdb_id}",
            {"language": self.language, "append_to_response": "external_ids"},
        )
        if not isinstance(primary, dict) or not primary.get("id"):
            primary = await self._request(
                f"/{media_type}/{tmdb_id}",
                {"language": self.fallback_language, "append_to_response": "external_ids"},
            )
        if not isinstance(primary, dict) or not primary.get("id"):
            return None

        secondary = await self._request(
            f"/{media_type}/{tmdb_id}",
            {"language": self.fallback_language},
        )

        genres = await self._genres_map(media_type)
        normalized = self._normalize(primary, media_type, genres)

        if isinstance(secondary, dict) and secondary.get("id"):
            english_title = secondary.get("title") or secondary.get("name") or ""
            normalized["title_en"] = english_title
            normalized["overview_en"] = secondary.get("overview") or ""
            if not normalized.get("overview"):
                normalized["overview"] = secondary.get("overview") or ""

        if not normalized.get("title_en"):
            normalized["title_en"] = normalized.get("original_title") or ""

        return normalized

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
