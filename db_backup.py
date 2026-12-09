"""
db_backup.py — النسخ الاحتياطي والاستعادة الدائمة لقاعدة البيانات
========================================================================
الهدف:
    حماية قاعدة البيانات المحلية (cinemaone.db) من الضياع — وهو ما يحدث
    كلما أُعيد نشر الخدمة على Render (قرص مؤقت جديد في كل مرة).

الآلية عملياً:
    1) نسخ احتياطي تلقائي: كلما أُضيف عمل أو حلقة أو نُشر فيلم أو عُدّلت
       الإعدادات، يُرفع ملف cinemaone.db صامتاً إلى قناة الأرشيف
       (ARCHIVE_CHANNEL_ID) مع الوسم #CINEMAONE_DB_BACKUP، ويُثبَّت بصمت،
       وتُحذف النسخة السابقة — فتبقى رسالة واحدة مثبتة دائماً لأحدث نسخة.
       كل ذلك مع «debounce» بمقدار 10 ثوانٍ حتى لا يتضخّم عدد الرسائل
       عند الإضافة الجماعية (30-50 ملفاً دفعة واحدة).

    2) استعادة تلقائية عند الإقلاع: إذا كانت قاعدة البيانات المحلية جديدة
       أو فارغة، يقرأ البوت الرسالة المثبتة في قناة الأرشيف (get_chat)،
       فإن وجد ملف .db يحمل الوسم #CINEMAONE_DB_BACKUP حمّله واستبدل
       قاعدة البيانات المحلية به — قبل بدء استقبال أي رسالة.

ملاحظات تقنية:
    * تُنسخ قاعدة البيانات عبر واجهة «backup» في مكتبة sqlite3 القياسية،
      فتكون النسخة متسقة تماماً حتى مع وجود ملف WAL مفتوح.
    * الاستبدال يتم عبر os.replace (عملية ذرّية) بعد حذف ملفات WAL/SHM
      القديمة، حتى لا تُطبَّق بيانات قديمة على الملف المستعاد.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from aiogram import Bot
from aiogram.types import FSInputFile

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# الثوابت
# ---------------------------------------------------------------------------
# الوسم الذي يميّز رسالة النسخ الاحتياطي (يُبحث عنه في الكابشن)
DB_BACKUP_TAG = "#CINEMAONE_DB_BACKUP"
# اسم الملف المرفوع (يجب أن ينتهي بـ .db ليُكتشف عند الاستعادة)
DB_BACKUP_FILENAME = "cinemaone.db"
# مهلة الـ debounce: تُجمَّع التعديلات المتقاربة في نسخة واحدة
BACKUP_DEBOUNCE_SECONDS = 10.0
# أقصى مدة انتظار عند تعذّر الاستعادة (لا تُعلّق الإقلاع إلى الأبد)
RESTORE_LOCK_WAIT_SECONDS = 90.0


# ---------------------------------------------------------------------------
# أدوات مساعدة على ملفات SQLite
# ---------------------------------------------------------------------------
def create_snapshot(source: Path, target: Path) -> bool:
    """
    إنشاء نسخة متسقة من قاعدة بيانات SQLite في ملف مستقل.

    تُستخدم واجهة «backup» في مكتبة sqlite3 القياسية (تعمل في خيط منفصل)
    فتُنسخ كل الصفوف بشكل صحيح حتى لو كان الملف في وضع WAL مفتوحاً.

    تُعيد True عند النجاح و False عند الفشل.
    """
    source = Path(source)
    target = Path(target)
    if not source.exists():
        logger.warning("لا توجد قاعدة بيانات لإنشاء نسخة منها: %s", source)
        return False
    try:
        if source.stat().st_size == 0:
            logger.warning("ملف قاعدة البيانات فارغ — لا حاجة لنسخة: %s", source)
            return False
    except OSError as exc:
        logger.warning("تعذّر قراءة ملف قاعدة البيانات: %s", exc)
        return False

    source_conn: sqlite3.Connection | None = None
    target_conn: sqlite3.Connection | None = None
    try:
        source_conn = sqlite3.connect(str(source), timeout=20)
        target_conn = sqlite3.connect(str(target), timeout=20)
        source_conn.backup(target_conn)
        target_conn.commit()
        return True
    except sqlite3.Error as exc:
        logger.error("فشل إنشاء نسخة من قاعدة البيانات: %s", exc)
        return False
    finally:
        for conn in (target_conn, source_conn):
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:  # pragma: no cover - إغلاق
                    pass


def is_valid_sqlite(path: Path) -> bool:
    """هل الملف ملف SQLite صالح (فيه جداول)؟"""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return False
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(path), timeout=10)
        row = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table'"
        ).fetchone()
        return bool(row and int(row[0]) > 0)
    except sqlite3.Error:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:  # pragma: no cover - إغلاق
                pass


def local_database_is_empty(path: Path) -> bool:
    """
    هل قاعدة البيانات المحلية «جديدة أو فارغة» (تحتاج استعادة)؟

    تكون فارغة إذا:
        * الملف غير موجود، أو
        * حجمه صفر، أو
        * لا يحتوي على أي بيانات (لا أعمال ولا حلقات ولا مستخدمين ولا مسودات).
    """
    path = Path(path)
    if not path.exists():
        return True
    try:
        if path.stat().st_size == 0:
            return True
    except OSError:
        return True

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(path), timeout=10)
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        for table in (
            "movies", "episodes", "users", "archive_drafts", "published_posts",
        ):
            if table not in tables:
                continue
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if int(count or 0) > 0:
                return False
        return True
    except sqlite3.Error:
        # ملف تالف أو غير قابل للقراءة → يُعتبر فارغاً (تُستعاد من الأرشيف)
        return True
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:  # pragma: no cover - إغلاق
                pass


# ---------------------------------------------------------------------------
# التعرّف على رسائل النسخ الاحتياطي
# ---------------------------------------------------------------------------
def is_backup_message(message: Any) -> bool:
    """
    هل هذه الرسالة نسخة احتياطية لقاعدة البيانات؟

    تُعتمد علامتان:
        * وجود الوسم #CINEMAONE_DB_BACKUP في الكابشن.
        * أو كون الملف المرفق من نوع .db.

    تُستخدم في الأرشيف لتجاهل هذه الرسائل (فهي ليست films).
    """
    if message is None:
        return False

    caption = str(getattr(message, "caption", "") or "")
    if DB_BACKUP_TAG.lower() in caption.lower():
        return True

    document = getattr(message, "document", None)
    if document is not None:
        file_name = str(getattr(document, "file_name", "") or "")
        if file_name.lower().endswith(".db"):
            return True
    return False


def backup_message_id(message: Any) -> int | None:
    """رقم رسالة النسخة الاحتياطية (إن وُجد)."""
    if message is None:
        return None
    try:
        return int(getattr(message, "message_id"))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# مدير النسخ الاحتياطي التلقائي
# ---------------------------------------------------------------------------
class DatabaseBackupManager:
    """
    جدولة وإرسال النسخ الاحتياطي التلقائي لقاعدة البيانات.

    الاستخدام:
        manager = DatabaseBackupManager(bot, settings, db_path)
        db.set_mutation_listener(manager.request_backup)
    """

    def __init__(
        self,
        bot: Bot,
        settings: Any,
        db_path: Path | str | None = None,
    ) -> None:
        self.bot = bot
        self.settings = settings
        self.db_path: Path = Path(
            db_path or getattr(settings, "database_path", "cinemaone.db")
        )

        # البوت الناشر وحده يرفع النسخ (البوتات الاحتياطية تتشارك نفس
        # الملف، فرفع ثلاث نسخ في نفس اللحظة يسبّب تضارباً بلا فائدة).
        self.enabled: bool = bool(getattr(settings, "is_primary", True))

        self._timer: asyncio.TimerHandle | None = None
        self._generation: int = 0
        self._sending: bool = False
        self._reason: str = ""
        self._previous_message_id: int | None = None
        self._closed: bool = False

    # ------------------------------------------------------------------
    # الجدولة (debounce)
    # ------------------------------------------------------------------
    def request_backup(self, reason: str = "") -> None:
        """
        طلب نسخة احتياطية (مع تأخير 10 ثوانٍ).

        كل طلب جديد يُلغي المؤقّت السابق ويبدأ من جديد — فتصبح هناك
        نسخة واحدة فقط بعد آخر تعديل، مهما تكرّرت التعديلات في الثواني
        العشر الأولى (فهرسة جماعية مثلاً).
        """
        if not self.enabled or self._closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover - خارج حلقة الأحداث
            return

        self._reason = reason or self._reason
        self._generation += 1
        generation = self._generation

        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

        self._timer = loop.call_later(
            BACKUP_DEBOUNCE_SECONDS,
            lambda: loop.create_task(self._run(generation)),
        )

    async def _run(self, generation: int) -> None:
        """تنفيذ النسخة بعد انقضاء مهلة الـ debounce."""
        if generation != self._generation:
            return  # وصل طلب أحدث — المؤقّت الأحدث سيتكفّل بالنسخة
        # انتظار انتهاء أي نسخة جارية (حتى لا تتقطع عملية رفع)
        waited = 0.0
        while self._sending and waited < 60:
            await asyncio.sleep(0.5)
            waited += 0.5
        if self._sending:
            logger.info("تأجيل النسخة الاحتياطية — هناك نسخة جارية بالفعل.")
            return
        self._sending = True
        try:
            await self.send_backup(self._reason)
        except asyncio.CancelledError:  # pragma: no cover - إيقاف
            raise
        except Exception as exc:  # pragma: no cover - شبكة / نظام ملفات
            logger.error("خطأ في النسخ الاحتياطي التلقائي: %s", exc)
        finally:
            self._sending = False

    def close(self) -> None:
        """إلغاء المؤقّت عند إيقاف البوت."""
        self._closed = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    # ------------------------------------------------------------------
    # إرسال النسخة
    # ------------------------------------------------------------------
    async def send_backup(self, reason: str = "") -> bool:
        """
        رفع ملف قاعدة البيانات إلى قناة الأرشيف (صامتاً) وتثبيته.

        الخطوات:
            1) نسخة متسقة من الملف في مجلد مؤقت.
            2) إرسالها كملف cinemaone.db مع الوسم #CINEMAONE_DB_BACKUP
               وبدون إشعار (disable_notification=True).
            3) تثبيتها بصمت (pin_chat_message + disable_notification=True).
            4) حذف النسخة السابقة حتى تبقى رسالة واحدة مثبتة دائماً.
        """
        archive_chat = int(getattr(self.settings, "archive_channel_id", 0) or 0)
        if not archive_chat:
            return False

        temp_path = Path(tempfile.gettempdir()) / (
            f"cinemaone-backup-{os.getpid()}-{int(time.time() * 1000)}.db"
        )
        created = await asyncio.to_thread(create_snapshot, self.db_path, temp_path)
        if not created:
            return False

        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            document = FSInputFile(str(temp_path), filename=DB_BACKUP_FILENAME)
            message = await self.bot.send_document(
                chat_id=archive_chat,
                document=document,
                caption=(
                    f"{DB_BACKUP_TAG}\n"
                    f"🗄 نسخة احتياطية تلقائية لقاعدة بيانات Cinema One\n"
                    f"🕒 {stamp}"
                    + (f"\n📌 {reason}" if reason else "")
                ),
                disable_notification=True,
            )
            new_message_id = backup_message_id(message)

            # التثبيت الصامت — يبقى آخر نسخة مثبتة في القناة
            if new_message_id is not None:
                try:
                    await self.bot.pin_chat_message(
                        chat_id=archive_chat,
                        message_id=new_message_id,
                        disable_notification=True,
                    )
                except Exception as exc:  # pragma: no cover - صلاحيات
                    logger.warning("تعذّر تثبيت النسخة الاحتياطية: %s", exc)

            # حذف النسخة السابقة (تبقى رسالة واحدة مثبتة)
            await self._delete_previous_backup(archive_chat)
            self._previous_message_id = new_message_id

            logger.info(
                "تم رفع النسخة الاحتياطية إلى قناة الأرشيف%s.",
                f" ({reason})" if reason else "",
            )
            return True
        except Exception as exc:  # pragma: no cover - شبكة
            logger.error("فشل رفع النسخة الاحتياطية: %s", exc)
            return False
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:  # pragma: no cover - تنظيف
                pass

    async def _delete_previous_backup(self, archive_chat: int) -> None:
        """حذف رسالة النسخة الاحتياطية السابقة إن كانت معروفة."""
        if self._previous_message_id is None:
            return
        try:
            await self.bot.delete_message(
                chat_id=archive_chat,
                message_id=self._previous_message_id,
            )
        except Exception as exc:  # pragma: no cover - الرسالة محذوفة أصلاً
            logger.debug("تعذّر حذف النسخة الاحتياطية السابقة: %s", exc)
        finally:
            self._previous_message_id = None


# ---------------------------------------------------------------------------
# الاستعادة التلقائية عند الإقلاع
# ---------------------------------------------------------------------------
async def find_pinned_backup_message(bot: Bot, archive_chat: int) -> Any | None:
    """
    البحث عن رسالة النسخة الاحتياطية المثبتة في قناة الأرشيف.

    تُقرأ الرسالة المثبتة عبر get_chat (كما هو مطلوب: نسخة واحدة مثبتة
    دائماً لأحدث نسخة احتياطية).
    """
    try:
        chat = await bot.get_chat(archive_chat)
    except Exception as exc:  # pragma: no cover - شبكة / صلاحيات
        logger.warning("تعذّر قراءة قناة الأرشيف (%s): %s", archive_chat, exc)
        return None

    pinned = getattr(chat, "pinned_message", None)
    if pinned is None:
        return None
    if not is_backup_message(pinned):
        return None
    return pinned


def _acquire_restore_lock(lock_path: Path) -> int | None:
    """
    حجز ملف القفل لمنع عمليتين من الاستعادة في الوقت نفسه.

    تعيد واصف الملف عند النجاح، أو None إذا كان القفل محجوزاً (عملية أخرى
    تستعيد الآن) أو تعذّر حجزه.
    """
    for _ in range(2):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("utf-8"))
            return fd
        except FileExistsError:
            # قفل قديم من عملية انهارت؟ يُتجاهل بعد دقيقتين
            try:
                stale = time.time() - lock_path.stat().st_mtime > 120
            except OSError:
                stale = False
            if not stale:
                return None
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:  # pragma: no cover - تعذّر الحذف
                return None
        except OSError:  # pragma: no cover - صلاحيات المجلد
            return None
    return None


async def restore_database_from_archive(
    bot: Bot,
    settings: Any,
    db_path: Path | str | None = None,
) -> bool:
    """
    استعادة قاعدة البيانات من قناة الأرشيف عند الإقلاع.

    تُنفَّذ فقط إذا كانت قاعدة البيانات المحلية جديدة أو فارغة، وتسبق
    استقبال أي رسالة (تُستدعى من on_startup قبل connect()).

    تُعيد True إذا تمت الاستعادة.
    """
    archive_chat = int(getattr(settings, "archive_channel_id", 0) or 0)
    if not archive_chat:
        return False

    target = Path(db_path or getattr(settings, "database_path", "cinemaone.db"))
    target.parent.mkdir(parents=True, exist_ok=True)

    empty = await asyncio.to_thread(local_database_is_empty, target)
    if not empty:
        logger.info("قاعدة البيانات المحلية تحتوي بيانات — لا حاجة للاستعادة.")
        return False

    logger.info("قاعدة البيانات المحلية فارغة — جارٍ الاستعادة من قناة الأرشيف...")

    lock_path = target.with_name(target.name + ".restore.lock")
    lock_fd: int | None = _acquire_restore_lock(lock_path)
    if lock_fd is None:
        # عملية أخرى تستعيد الآن → انتظارها ثم إعادة الفحص
        logger.info("توجد عملية استعادة أخرى — انتظارها...")
        waited = 0.0
        while waited < RESTORE_LOCK_WAIT_SECONDS:
            await asyncio.sleep(1.0)
            waited += 1.0
            if not await asyncio.to_thread(local_database_is_empty, target):
                logger.info("تمت الاستعادة بواسطة عملية أخرى.")
                return True
        logger.warning("انتهت مهلة انتظار عملية الاستعادة الأخرى.")
        return False

    try:
        pinned = await find_pinned_backup_message(bot, archive_chat)
        if pinned is None:
            logger.info("لا توجد نسخة احتياطية مثبتة في قناة الأرشيف.")
            return False

        document = getattr(pinned, "document", None)
        if document is None:
            logger.info("الرسالة المثبتة ليست ملف قاعدة بيانات.")
            return False

        file_id = getattr(document, "file_id", None)
        if not file_id:
            return False

        temp_path = target.with_name(target.name + ".restore.tmp")
        try:
            await bot.download(file_id, destination=temp_path)
        except Exception as exc:  # pragma: no cover - شبكة
            logger.error("فشل تنزيل النسخة الاحتياطية: %s", exc)
            return False

        try:
            valid = await asyncio.to_thread(is_valid_sqlite, temp_path)
            if not valid:
                logger.warning("الملف المنزَّل ليس قاعدة بيانات صالحة — أُلغي الاستعادة.")
                return False

            # فحص أخير: لو امتلأت القاعدة المحلية أثناء التنزيل فلا نُفسدها
            if not await asyncio.to_thread(local_database_is_empty, target):
                logger.info("قاعدة البيانات المحلية امتلأت أثناء التنزيل — أُلغيت الاستعادة.")
                return False

            # حذف ملفات WAL/SHM القديمة قبل الاستبدال (وإلا طُبِّقت بيانات قديمة)
            for suffix in ("-wal", "-shm"):
                try:
                    target.with_name(target.name + suffix).unlink(missing_ok=True)
                except OSError:  # pragma: no cover - تنظيف
                    pass

            os.replace(str(temp_path), str(target))
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:  # pragma: no cover - تنظيف
                pass

        logger.info("تمت استعادة قاعدة البيانات من قناة الأرشيف بنجاح.")
        return True
    finally:
        if lock_fd is not None:
            try:
                os.close(lock_fd)
            except OSError:  # pragma: no cover - إغلاق
                pass
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:  # pragma: no cover - تنظيف
                pass
