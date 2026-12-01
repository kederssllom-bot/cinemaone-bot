"""
ai_assistant.py — طبقة الذكاء الاصطناعي (AI Service Layer)
===========================================================
تربط البوت بواجهة Gemini API للإجابة عن استفسارات المتابعين حول:

    * تاريخ القناة ونشاطها.
    * قوانين القناة ونظام النشر فيها.
    * الأعمال المنشورة وأوصافها.
    * تحويل طلب المتابع (فيلم/مسلسل مطلوب) إلى صيغة منظّمة تُرسل للإدارة.

المتغيّرات المطلوبة في ملف .env:

    AI_API_KEY=your_gemini_api_key
    AI_MODEL=gemini-2.0-flash

عند غياب المفتاح تبقى الوحدة صالحة للاستيراد، ويجيب البوت برسالة
تفيد بتعذّر تشغيل المساعد (لا ينهار التطبيق).
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Iterable

import aiohttp

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# سياق القناة الافتراضي — يُستكمل بما يضيفه الأدمن من لوحة الإعدادات
DEFAULT_CHANNEL_CONTEXT = """
أنت مساعد قناة "أفلام ومسلسلات سيما بلس | CimaPlus TV" على تيليجرام.

• القناة متخصصة في نشر الأفلام والمسلسلات بجودة عالية مع ترجمة ومراجعة.
• كل عمل منشور في القناة مرفق ببوستر وقصة وتقييم وتصنيفات وأزرار مشاهدة.
• يعتمد المشاهد على ثلاثة أزرار: السيرفر الأساسي وسيرفران احتياطيان، وكلها
  تعمل على قاعدة بيانات واحدة لضمان استمرارية المشاهدة.
• ملفات الفيديو تُحذف من محادثة المشاهد بعد 60 ثانية حمايةً لحقوق النشر.
• تُحذف الطلبات المكررة، ولا يُطلب أي عمل غير مرخّص أو غير متاح للنشر.
""".strip()


class AIAssistant:
    """
    مساعد ذكي يعتمد على Gemini API مع شبكة أمان إجرائية.

    الاستخدام:

        assistant = AIAssistant(api_key=..., model=..., channel_context=...)
        answer = await assistant.ask("متى بدأت القناة؟", language="ar")
        parsed = await assistant.classify_request("أريد فيلم Dune Part Two")
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-2.0-flash",
        enabled: bool = True,
        channel_context: str = "",
        timeout: int = 45,
    ) -> None:
        self.api_key = (api_key or "").strip() or None
        self.model = model
        self.enabled = enabled and bool(self.api_key)
        self.channel_context = channel_context.strip() or DEFAULT_CHANNEL_CONTEXT
        self.timeout = timeout
        self._session: aiohttp.ClientSession | None = None

    # ------------------------------------------------------------------
    # إدارة الجلسة
    # ------------------------------------------------------------------
    async def start(self) -> None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers={"Content-Type": "application/json"},
            )

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    @property
    def is_available(self) -> bool:
        """هل يمكن تشغيل المساعد الآن؟"""
        return self.enabled and bool(self.api_key)

    # ------------------------------------------------------------------
    # بناء الطلب
    # ------------------------------------------------------------------
    def _system_instruction(self, language: str) -> str:
        """تعليمات النظام التي تضبط أسلوب الإجابة ولغةَها."""
        language_rule = (
            "أجب بالعربية الفصحى الخالية تماماً من العامية."
            if language == "ar"
            else "Reply in clear, professional English."
        )
        return (
            f"{self.channel_context}\n\n"
            f"{language_rule}\n"
            "استخدم الفصحى المبسطة دون مبالغة، وكن موجزاً (من جملة إلى ثلاث جمل). "
            "لا تختلق معلومات غير موجودة في سياق القناة؛ إن لم تعرف فالإجابة: "
            "غير متوفر لديّ الآن.\n"
            "أعد الإجابة بصيغة نصية عادية بلا تنسيق Markdown."
        )

    def _build_payload(self, prompt: str, language: str) -> dict[str, Any]:
        """بناء جسم الطلب المرسل إلى Gemini."""
        return {
            "systemInstruction": {"parts": [{"text": self._system_instruction(language)}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.4,
                "topP": 0.9,
                "maxOutputTokens": 700,
            },
        }

    async def _call(self, prompt: str, language: str) -> str | None:
        """
        تنفيذ الطلب الفعلي وإرجاع نص الإجابة، أو None عند الفشل.
        """
        if not self.is_available:
            return None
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

    # ------------------------------------------------------------------
    # الواجهة العامة
    # ------------------------------------------------------------------
    async def ask(
        self,
        question: str,
        language: str = "ar",
        context: str | None = None,
    ) -> str | None:
        """
        طرح سؤال على المساعد الذكي وإرجاع الإجابة.

        تعيد None إذا كان المفتاح غير مضبوط أو فشل الاتصال.
        """
        question = (question or "").strip()
        if not question:
            return None

        parts: list[str] = []
        if context:
            parts.append(f"معلومات إضافية متاحة:\n{context}")
        parts.append(f"سؤال المتابع:\n{question}")
        prompt = "\n\n".join(parts)

        answer = await self._call(prompt, language)
        return answer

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
