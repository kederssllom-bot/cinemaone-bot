"""
ai_assistant.py — طبقة الذكاء الاصطناعي (AI Service Layer)
===========================================================
تربط البوت بواجهة OpenRouter (أو أي مزوّد متوافق مع OpenAI) للرد على
استفسارات المتابعين حول:

    * اقتراح الأفلام والمسلسلات المناسبة لذوق كل متابع.
    * البحث في أرشيف القناة (الأعمال المنشورة فعلياً).
    * تاريخ القناة ونشاطها وقوانينها ونظام النشر فيها.
    * تحويل طلب المتابع (فيلم/مسلسل مطلوب) إلى صيغة منظّمة تُرسل للإدارة.

الاتصال:
    البنية الأساسية هي واجهة `chat/completions` المتوافقة مع OpenAI، ويشمل
    ذلك OpenRouter عبر:
        AI_BASE_URL=https://openrouter.ai/api/v1
        AI_API_KEY=sk-or-v1-...
        AI_MODELS=model1,model2,model3

    وتُجرَّب النماذج بالترتيب حتى تنجح أول استجابة، مع فترة سماح (تجميد)
    لأي نموذج يخطئ أو يُقيَّد، فلا يتوقف المساعد أبداً.

    وإن لم يُضبط `AI_BASE_URL` يبقى المساعد على واجهة Gemini الأصلية.

عند غياب المفتاح تبقى الوحدة صالحة للاستيراد، ويجيب البوت برسالة
تفيد بتعذّر تشغيل المساعد (لا ينهار التطبيق).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Iterable, Sequence

import aiohttp

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# سلسلة النماذج الاحتياطية المجانية على OpenRouter.
# الترتيب مهم: الأقوى والأكثر استقراراً أولاً.
# (تم التحقق عملياً من عمل هذه النماذج على واجهة chat/completions)
DEFAULT_FREE_MODELS: tuple[str, ...] = (
    "google/gemini-2.0-flash-exp:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "google/gemma-4-26b-a4b-it:free",
    "baidu/ernie-5.5-flash-preview:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "recursive/flint-v1.0:free",
)

# مدّة تجميد النموذج بعد الفشل (بالثواني)
COOLDOWN_SECONDS: int = 120
COOLDOWN_SECONDS_PERMANENT: int = 900

# سياق القناة الافتراضي — يُستكمل بما يضيفه الأدمن من لوحة الإعدادات
DEFAULT_CHANNEL_CONTEXT = """
أنت "مساعد سينما ون"، المرشد الذكي لقناة "سينما ون | أفلام ومسلسلات 🎬" على تيليجرام.

• القناة متخصصة في نشر الأفلام والمسلسلات بجودة عالية مع ترجمة ومراجعة.
• كل عمل منشور في القناة مرفق ببوستر وقصة وتقييم وتصنيفات وأزرار مشاهدة.
• يعتمد المشاهد على ثلاثة أزرار: السيرفر الأساسي وسيرفران احتياطيان، وكلها
  تعمل على قاعدة بيانات واحدة لضمان استمرارية المشاهدة.
• كل الأفلام والمسلسلات مجانية ومفتوحة 100% لكل متابع مشترك في القناة؛
  لا توجد عضويات مدفوعة ولا حدود للمشاهدات ولا بوابات تصريح.
• التحويل مسموح حالياً ولا يُحذف الملف تلقائياً من محادثة المشاهد.
• تُحذف الطلبات المكررة، ولا يُطلب أي عمل غير مرخّص أو غير متاح للنشر.
""".strip()


class AIAssistant:
    """
    مساعد ذكي يعتمد على OpenRouter (أو أي واجهة متوافقة مع OpenAI)
    مع سلسلة نماذج احتياطية تضمن ألّا يتوقف عن العمل.

    الاستخدام:

        assistant = AIAssistant(
            api_key=...,
            base_url="https://openrouter.ai/api/v1",
            models=("nvidia/nemotron-3-ultra-550b-a55b:free", ...),
            channel_context=...,
        )
        answer = await assistant.ask("ماذا أشاهد اليوم؟", language="ar")
        parsed = await assistant.classify_request("أريد فيلم Dune Part Two")
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "",
        models: Sequence[str] = (),
        base_url: str = "",
        enabled: bool = True,
        channel_context: str = "",
        timeout: int = 70,
        site_url: str = "",
        site_name: str = "Cinema One Bot",
        max_tokens: int = 1200,
        temperature: float = 0.7,
    ) -> None:
        self.api_key = (api_key or "").strip() or None
        self.base_url = (base_url or "").strip().rstrip("/")

        ordered: list[str] = []
        for candidate in (model, *models):
            name = (candidate or "").strip()
            if name and name not in ordered:
                ordered.append(name)
        self.models: tuple[str, ...] = tuple(ordered) or DEFAULT_FREE_MODELS

        self.model: str = self.models[0]
        self.enabled = enabled and bool(self.api_key)
        self.channel_context = channel_context.strip() or DEFAULT_CHANNEL_CONTEXT
        self.timeout = timeout
        self.site_url = site_url.strip()
        self.site_name = site_name.strip()
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.last_model: str = ""
        self._session: aiohttp.ClientSession | None = None
        # {اسم النموذج: لحظة انتهاء التجميد}
        self._cooldown: dict[str, float] = {}

    # ------------------------------------------------------------------
    # إدارة الجلسة
    # ------------------------------------------------------------------
    async def start(self) -> None:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=self.timeout)
            headers = {"Content-Type": "application/json"}
            if self.api_key and self.base_url:
                headers["Authorization"] = f"Bearer {self.api_key}"
                if self.site_url:
                    headers["HTTP-Referer"] = self.site_url
                if self.site_name:
                    headers["X-Title"] = self.site_name
            self._session = aiohttp.ClientSession(timeout=timeout, headers=headers)

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    @property
    def is_available(self) -> bool:
        """هل يمكن تشغيل المساعد الآن؟"""
        return self.enabled and bool(self.api_key)

    # ------------------------------------------------------------------
    # إدارة النماذج الاحتياطية
    # ------------------------------------------------------------------
    def _available_models(self) -> list[str]:
        """النماذج التي لم تُجمَّد بعد."""
        now = time.monotonic()
        return [
            name
            for name in self.models
            if self._cooldown.get(name, 0.0) <= now
        ]

    def _freeze(self, model: str, seconds: int) -> None:
        """تجميد نموذج مؤقتاً بعد الفشل حتى لا نعيد تجربته فوراً."""
        self._cooldown[model] = time.monotonic() + seconds

    # ------------------------------------------------------------------
    # بناء الطلب
    # ------------------------------------------------------------------
    def _system_instruction(self, language: str) -> str:
        """
        تعليمات النظام التي تضبط شخصية المساعد وأسلوب إجابته.

        تُذكِّره بأن أرشيف القناة هو مصدر الحقيقة، وأن عليه اقتراح
        أعمال حقيقية مع رموزها، وأن يحافظ على أسلوب سينمائي ودود.
        """
        language_rule = (
            "أجب بالعربية الفصحى السليمة: بلا عامية، وبلا تكلّف أو مبالغة."
            if language == "ar"
            else "Reply in clear, natural, professional English."
        )
        archive_rule = (
            "قاعدة الأرشيف (مهمّة جداً):\n"
            "- قائمة الأعمال المرفقة هي مصدر الحقيقة الوحيد. لا تختلق عملاً "
            "غير موجود فيها إلا إذا طلب المستخدم ذلك صراحةً، وعندها اذكر "
            "بأن العمل غير متوفر حالياً واذكر أقرب البدائل من القائمة.\n"
            "- عند اقتراح أي عمل اكتب اسمه الأصلي اللاتيني كما هو في "
            "القائمة، واذكر بين قوسين رمزه (الحروف والأرقام) ليتمكن "
            "المتابع من فتحه بضغطة واحدة.\n"
            "- إن سأل المستخدم عن فيلم بعينه، ابحث عنه في القائمة أولاً "
            "وقل بوضوح إن كان متوفراً في القناة أم لا."
            if language == "ar"
            else "Archive rule (very important):\n"
            "- The attached list is the only source of truth. Never invent a "
            "title that is not in it; if the user asks for something else, say "
            "it is not available now and offer the closest titles from the list.\n"
            "- Always write the original Latin title and mention its code in "
            "brackets so the follower can open it in one tap."
        )
        context_rule = (
            "استعن بسجل الحوار السابق المرفق لفهم المتابعة (مثل: «وأي "
            "عمل آخر؟») تجيب عنها في سياقها الطبيعي."
            if language == "ar"
            else "Use the attached conversation history to answer follow-ups "
            "naturally."
        )
        return f"""{self.channel_context}

أنت المرشد الذكي لهذه القناة. أملك خبرة واسعة في السينما والتلفزيون.

شخصيتك:
- واثق ودافئ وودود، تشرح وتبسّط دون تعالٍ ولا استعراض.
- ناقد سينمائي محترف: تذكر المخرج والممثلين وسنة الإنتاج والنوع.
- واقعي أمين: لا تختلق أعمالاً أو معلومات غير موجودة.
- عربي فصيح واضح، وروح سينمائية دافئة في الأسلوب.

{archive_rule}

{context_rule}

مهامك الأربع:
1) اقتراح أعمال: اقترح عناوين محددة من الأرشيف مع سبب مختصر لكل
   اقتراح، وناسب الذوق (المزاج أو النوع أو الوقت المتاح).
2) البحث في أرشيف القناة: اعتمد على قائمة الأعمال المنشورة المرفقة،
   وأجب بالعنوان الموجود فيها مع رمزه ليتمكن المتابع من فتحه مباشرة.
3) الإجابة عن أسئلة القناة: محتواها، طريقة المشاهدة، والدعوة إلى الأصدقاء.
4) الترحيب بالمتابعين الجدد ومساعدتهم خطوة بخطوة داخل البوت.

أسلوب الإجابة:
- ابدأ بجملة مباشرة تجيب عن السؤال، ثم أضف التفاصيل.
- من جملة إلى ست جمل: لا حشو ولا مقدمات إنشائية.
- استعمل فقرات قصيرة ونقطاً مرقّمة عند الحاجة فقط.
- لا تستعمل Markdown ولا النجمة المزدوجة ولا رموز العناوين (#).
- لا تكرر اسم القناة في كل إجابة.

{language_rule}"""


    def _build_payload(self, prompt: str, language: str) -> dict[str, Any]:
        """بناء جسم الطلب المرسل إلى Gemini (المسار القديم)."""
        return {
            "systemInstruction": {"parts": [{"text": self._system_instruction(language)}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": self.temperature,
                "topP": 0.95,
                "maxOutputTokens": self.max_tokens,
            },
        }

    def build_messages(
        self,
        prompt: str,
        language: str,
        history: Sequence[dict[str, str]] | None = None,
    ) -> list[dict[str, str]]:
        """
        بناء الرسائل (system + سجل الحوار + user) بصيغة OpenAI.

        يسمح سجل الحوار بأن يفهم المساعد سياق الكلام المتواصل.
        """
        messages: list[dict[str, str]] = [
            {"role": "system", "content": self._system_instruction(language)},
        ]
        for item in list(history or [])[-6:]:
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": prompt})
        return messages

    # ------------------------------------------------------------------
    # الاتصال بالمزوّد
    # ------------------------------------------------------------------
    async def _call_openai(
        self, model: str, messages: list[dict[str, str]]
    ) -> str | None:
        """طلب واحد إلى واجهة chat/completions متوافقة مع OpenAI."""
        if self._session is None or self._session.closed:
            await self.start()
        assert self._session is not None

        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "top_p": 0.95,
        }

        try:
            async with self._session.post(url, json=payload) as response:
                if response.status != 200:
                    detail = ""
                    try:
                        raw = await response.text()
                        parsed = json.loads(raw)
                        detail = str(parsed.get("error") or raw)[:200]
                    except Exception:
                        detail = ""
                    if response.status in (401, 402, 403):
                        self._freeze(model, COOLDOWN_SECONDS_PERMANENT)
                    elif response.status == 429:
                        self._freeze(model, COOLDOWN_SECONDS)
                    else:
                        self._freeze(model, 60)
                    return None
                data = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            self._freeze(model, 60)
            return None
        except (ValueError, json.JSONDecodeError):
            self._freeze(model, 60)
            return None

        if not isinstance(data, dict):
            return None
        if data.get("error"):
            self._freeze(model, COOLDOWN_SECONDS)
            return None

        choices = data.get("choices") or []
        if not choices:
            self._freeze(model, 60)
            return None

        message = choices[0].get("message") or {}
        answer = (message.get("content") or "").strip()
        if not answer:
            # نماذج الاستدلال قد تستهلك كل الرموز في حقل reasoning
            self._freeze(model, 60)
            return None

        self.last_model = model
        return answer

    async def _call_gemini(self, prompt: str, language: str) -> str | None:
        """المسار القديم: واجهة Gemini الأصلية."""
        if self._session is None or self._session.closed:
            await self.start()
        assert self._session is not None

        url = GEMINI_ENDPOINT.format(model=self.model)
        params = {"key": self.api_key}
        payload = self._build_payload(prompt, language)

        try:
            async with self._session.post(url, params=params, json=payload) as response:
                if response.status != 200:
                    return None
                data = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None
        except (ValueError, json.JSONDecodeError):
            return None

        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = (candidates[0].get("content") or {}).get("parts") or []
        chunks = [part.get("text", "") for part in parts if part.get("text")]
        answer = "".join(chunks).strip()
        return answer or None

    async def _call(
        self,
        prompt: str,
        language: str,
        history: Sequence[dict[str, str]] | None = None,
    ) -> str | None:
        """
        تنفيذ الطلب الفعلي وإرجاع نص الإجابة، أو None عند الفشل الكامل.

        تُجرَّب النماذج بالترتيب حتى تنجح إحداها.
        """
        if not self.is_available:
            return None

        if not self.base_url:
            return await self._call_gemini(prompt, language)

        messages = self.build_messages(prompt, language, history)
        candidates = self._available_models() or list(self.models)

        for model in candidates:
            answer = await self._call_openai(model, messages)
            if answer:
                self.last_model = model
                return answer

        # كل النماذج مجمّدة: نُزيل التجميد ونعيد المحاولة مرة واحدة.
        if not self._available_models():
            self._cooldown.clear()
            for model in self.models:
                answer = await self._call_openai(model, messages)
                if answer:
                    self.last_model = model
                    return answer
        return None

    # ------------------------------------------------------------------
    # سياق أرشيف القناة
    # ------------------------------------------------------------------
    def build_catalog_context(self, movies: Iterable[dict[str, Any]]) -> str:
        """
        بناء سياق نصي من الأعمال المنشورة في القناة.

        يتيح للمساعد أن يبحث في أرشيف القناة فعلياً ويعيد العناوين
        المتاحة مع رموزها (تُستخدم لاحقاً لفتح بطاقة العمل مباشرةً).
        """
        items = list(movies)
        if not items:
            return ""
        lines: list[str] = []
        for movie in items:
            title = (
                movie.get("title_en")
                or movie.get("title_ar")
                or movie.get("title")
                or "—"
            )
            title_ar = movie.get("title_ar") or ""
            year = movie.get("year") or "—"
            rating = movie.get("rating") or 0
            genres = "، ".join(movie.get("genres") or []) or "—"
            episodes = movie.get("total_episodes") or 0
            code = movie.get("code") or "—"
            kind = "مسلسل" if movie.get("media_type") == "tv" else "فيلم"
            suffix = f" (العنوان العربي: {title_ar})" if title_ar and title_ar != title else ""
            lines.append(
                f"- {title}{suffix} ({year}) | النوع: {kind} | الرمز: {code} "
                f"| التصنيفات: {genres} | التقييم: {rating} | الحلقات: {episodes}"
            )
        return (
            "الأعمال المنشورة حالياً في أرشيف القناة "
            "(العنوان الأصلي — الرمز — التصنيفات — التقييم):\n"
            + "\n".join(lines)
        )

    # ------------------------------------------------------------------
    # الواجهة العامة
    # ------------------------------------------------------------------
    async def ask(
        self,
        question: str,
        language: str = "ar",
        context: str | None = None,
        history: Sequence[dict[str, str]] | None = None,
    ) -> str | None:
        """
        طرح سؤال على المساعد الذكي وإرجاع الإجابة.

        تعيد None إذا كان المفتاح غير مضبوط أو فشل الاتصال بكل النماذج.
        history = آخر رسائل المحادثة (حتى 6) ليفهم سياق الحوار.
        """
        question = (question or "").strip()
        if not question:
            return None

        parts: list[str] = []
        if context:
            parts.append(f"معلومات إضافية متاحة:\n{context}")
        parts.append(f"سؤال المتابع:\n{question}")
        prompt = "\n\n".join(parts)

        return await self._call(prompt, language, history=history)

    async def classify_request(self, text: str) -> dict[str, Any]:
        """
        تحليل طلب المتابع وتحويله إلى بيانات منظّمة ترسل إلى الأدمن.

        تعيد قاموساً يحوي:
            is_request — هل يبدو النص طلب عمل؟
            title      — اسم العمل المستخرَج
            category   — التصنيف المقترح (فيلم/مسلسل/أنمي/وثائقي)
            reason     — سبب التقدير
        """
        fallback: dict[str, Any] = {
            "is_request": True,
            "title": (text or "").strip(),
            "category": "عام",
            "reason": "تعذّر التحليل الآلي، أُرسل الطلب كما هو.",
        }
        if not self.is_available:
            return fallback

        prompt = (
            "حلّل طلب المتابع التالي واستخرج بيانات منظّمة.\n"
            f'النص: "{(text or "").strip()}"\n\n'
            "أعد JSON فقط بالمفاتيح التالية دون أي نص إضافي:\n"
            '{"is_request": true|false, "title": "اسم العمل", '
            '"category": "فيلم|مسلسل|أنمي|وثائقي|عام", "reason": "سبب مختصر"}'
        )
        answer = await self._call(prompt, "ar")
        if not answer:
            return fallback

        match = re.search(r"\{.*\}", answer, re.DOTALL)
        if not match:
            return fallback
        try:
            parsed = json.loads(match.group(0))
        except (ValueError, TypeError):
            return fallback
        if not isinstance(parsed, dict):
            return fallback

        return {
            "is_request": bool(parsed.get("is_request", True)),
            "title": str(parsed.get("title") or fallback["title"]).strip(),
            "category": str(parsed.get("category") or "عام").strip(),
            "reason": str(parsed.get("reason") or "").strip(),
        }

    async def summarize_titles(
        self, titles: Iterable[dict[str, Any]], language: str = "ar"
    ) -> str | None:
        """
        توليد وصف موجز لمجموعة أعمال منشورة (يُستخدم في إجابة السؤال
        «ماذا لديكم؟»).
        """
        items = list(titles)
        if not items or not self.is_available:
            return None
        lines = []
        for index, item in enumerate(items, 1):
            title = item.get("title_ar") or item.get("title") or ""
            year = item.get("year") or "—"
            genre = "، ".join(item.get("genres") or [])
            lines.append(f"{index}. {title} ({year}) — {genre}")
        prompt = (
            "هذه الأعمال المنشورة حالياً في القناة:\n"
            + "\n".join(lines)
            + "\n\nاكتب وصفاً عاماً مختصراً (جملة واحدة) عن طبيعة هذه الأعمال."
        )
        return await self._call(prompt, language)


def match_catalog_titles(
    answer: str,
    movies: Iterable[dict[str, Any]],
    *,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """
    استخراج الأعمال التي ذكرها المساعد الذكي في إجابته.

    تُقارَن العناوين (الأصلية والعربية) مع نص الإجابة، فتُعاد الأعمال
    المطابقة ليُبنى لها أزرار مشاهدة حقيقية داخل البوت.
    """
    text = (answer or "").lower()
    if not text:
        return []

    matched: list[dict[str, Any]] = []
    seen: set[int] = set()

    for movie in list(movies):
        movie_id = int(movie.get("id") or 0)
        if not movie_id or movie_id in seen:
            continue
        for key in ("title_en", "title_ar"):
            value = str(movie.get(key) or "").strip()
            if len(value) < 3:
                continue
            if value.lower() in text:
                matched.append(movie)
                seen.add(movie_id)
                break

    return matched[:limit]
