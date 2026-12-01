"""
run_all.py — مُشغّل البوتات الثلاثة في عملية واحدة (Web Service واحد)
===================================================================
لماذا هذا الملف؟
    البوتات الثلاثة (الأساسي + الاحتياطيان) يجب أن تشترك في **قاعدة بيانات
    واحدة** حتى يظهر المحتوى نفسه على أزرار المشاهدة الثلاثة.
    على Render كل خدمة ويب لها قرص مؤقت منفصل، فثلاث خدمات = ثلاث قواعد
    بيانات. تشغيل العمليات الثلاث داخل **حاوية واحدة** يحل المشكلة:
    تشترك جميعها في نفس الملف مع وضع WAL.

المتغيّرات:
    BOT_TOKEN    : توكن البوت الأساسي (يفتح خادم الويب على PORT)
    BOT_TOKEN_2  : توكن الاحتياطي الأول (خدمة فقط)
    BOT_TOKEN_3  : توكن الاحتياطي الثاني (خدمة فقط)

قواعد التشغيل:
    * البوت الأساسي وحده يشغّل خادم الويب (/health) — لأن المنفذ واحد.
    * أي عملية تتوقف تُعاد تشغيلها تلقائياً بعد 5 ثوانٍ.
    * عند وصول SIGTERM (إيقاف Render) تُنهى كل العمليات الفرعية بشكل نظيف.

التشغيل:
    python run_all.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from typing import Sequence

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("run_all")

# (متغيّر البيئة الذي يحمل التوكن، الدور)
WORKERS: tuple[tuple[str, str], ...] = (
    ("BOT_TOKEN", "primary"),
    ("BOT_TOKEN_2", "backup"),
    ("BOT_TOKEN_3", "backup"),
)

RESTART_DELAY = 5


async def run_worker(token_var: str, role: str) -> None:
    """
    تشغيل بوت واحد في عملية فرعية مع إعادة تشغيل تلقائية عند التوقف.
    """
    token = (os.getenv(token_var) or "").strip()
    if not token:
        logger.info("تخطّي %s: لم يُضبط متغيّر البيئة.", token_var)
        return

    env = os.environ.copy()
    env["BOT_TOKEN"] = token
    env["BOT_ROLE"] = role
    if role == "backup":
        # البوت الاحتياطي لا يشغّل خادم الويب (المنفذ محجوز لل أساسي)
        env["WEB_ENABLED"] = "false"

    logger.info("بدء تشغيل %s (الدور: %s)...", token_var, role)

    while True:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "main.py",
            env=env,
        )
        try:
            code = await process.wait()
        except asyncio.CancelledError:
            logger.info("إيقاف عملية %s ...", token_var)
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=10)
            except asyncio.TimeoutError:
                process.kill()
            raise

        logger.warning(
            "توقّفت عملية %s (رمز الخروج %s) — إعادة التشغيل بعد %d ثانية.",
            token_var,
            code,
            RESTART_DELAY,
        )
        await asyncio.sleep(RESTART_DELAY)


async def shutdown(tasks: Sequence[asyncio.Task]) -> None:
    """إيقاف كل العمليات الفرعية بشكل نظيف."""
    logger.info("استُلمت إشارة الإيقاف — إيقاف العمليات...")
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def main() -> None:
    """نقطة التشغيل."""
    active = [
        (token_var, role)
        for token_var, role in WORKERS
        if (os.getenv(token_var) or "").strip()
    ]

    if not active:
        logger.error(
            "لم يُضبط أي توكن. ضع BOT_TOKEN (و BOT_TOKEN_2 / BOT_TOKEN_3 اختيارياً) "
            "في متغيّرات البيئة."
        )
        return

    logger.info("عدد البوتات التي ستعمل: %d", len(active))
    tasks = [
        asyncio.create_task(run_worker(token_var, role), name=token_var)
        for token_var, role in active
    ]

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def request_stop() -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop)
        except (NotImplementedError, RuntimeError):  # pragma: no cover - ويندوز
            pass

    waiter = asyncio.create_task(stop_event.wait())
    done, pending = await asyncio.wait(
        [waiter, *tasks], return_when=asyncio.FIRST_COMPLETED
    )
    waiter.cancel()

    await shutdown([task for task in tasks if task in pending])
    logger.info("تم إيقاف كل البوتات.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
