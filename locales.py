"""
locales.py — طبقة النصوص والترجمة (Localization Layer)
=======================================================
جميع النصوص والأزرار وكلمات واجهة المستخدم موجودة في هذا الملف فقط،
ولا يُثبَّت أي نص داخل أي وحدة أخرى. دعم لغتين:

    * "ar" — العربية الفصحى الرسمية (خالية تماماً من العامية)
    * "en" — English

طريقة الاستخدام:

    from locales import tr
    tr("btn_random", lang)          # -> "🎲 اقترح لي عملاً"
    tr("points_balance", lang, points=12)
"""

from __future__ import annotations

import re
from typing import Any

DEFAULT_LANGUAGE: str = "ar"
SUPPORTED_LANGUAGES: tuple[str, ...] = ("ar", "en")

# أسماء اللغات كما تظهر في أزرار اختيار اللغة
LANGUAGE_LABELS: dict[str, str] = {
    "ar": "🇸🇦 العربية",
    "en": "🇺🇸 English",
}

# الشعار / اسم القناة الرسمي
CHANNEL_NAME_AR: str = "سينما ون | أفلام ومسلسلات 🎬"
CHANNEL_NAME_EN: str = "Cinema One | Films & Series 🎬"

# ---------------------------------------------------------------------------
# أزرار الكيبورد السفلي الدائم (ReplyKeyboard)
# ---------------------------------------------------------------------------
# كل زر: الإجراء -> (النص بالعربية، النص بالإنجليزية)
REPLY_BUTTONS: dict[str, tuple[str, str]] = {
    # أزرار القائمة الرئيسية (تسعة أزرار فقط — بلا تصفح لكل الأفلام
    # أو المسلسلات، فحُذفت نهائياً).
    "search": ("🔍 بحث", "🔍 Search"),
    "latest": ("🆕 أحدث الإضافات", "🆕 Latest additions"),
    "top": ("🔥 الأعلى تقييماً", "🔥 Top rated"),
    "random": ("🎲 اقترح لي عملاً", "🎲 Suggest me a title"),
    "my_list": ("⭐ قائمتي", "⭐ My list"),
    "continue": ("⏯ متابعة المشاهدة", "⏯ Continue watching"),
    "request": ("📝 اطلب عملاً", "📝 Request a title"),
    "profile": ("👤 حسابي", "👤 My account"),
    "home": ("🏠 القائمة الرئيسية", "🏠 Main menu"),
    # إجراءات إضافية (تصل عبر صفحة «👤 حسابي» وبلا زر في القائمة الرئيسية)
    "invite": ("👥 ادعُ أصدقاءك", "👥 Invite friends"),
    "help": ("❓ المساعدة", "❓ Help"),
    "lang": ("🌐 اللغة", "🌐 Language"),
    # أزرار الرجوع الذكية (الكيبورد السفلي الديناميكي أثناء تصفّح المسلسل)
    "back": ("🔙 رجوع", "🔙 Back"),
    "back_seasons": ("🔙 رجوع للمواسم", "🔙 Back to seasons"),
    "home_full": ("🏠 القائمة الرئيسية", "🏠 Main menu"),
}

# نمط نص زر الموسم في الكيبورد السفلي الديناميكي (عربي/إنجليزي)
SEASON_REPLY_RE = re.compile(r"^(?:🗂\s*)?(?:الموسم|Season)\s*(\d+)\s*$", re.IGNORECASE)


def season_reply_number(text: str) -> int | None:
    """
    رقم الموسم من نص زر الكيبورد السفلي.

    يعيد None إن لم يكن النص زر موسم (مثل «🗂 الموسم 2» أو «Season 2»).
    """
    match = SEASON_REPLY_RE.match((text or "").strip())
    if not match:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def reply_text(action: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """نص زر الكيبورد السفلي بحسب الإجراء واللغة."""
    entry = REPLY_BUTTONS.get(action)
    if not entry:
        return ""
    return entry[0] if normalize_language(lang) == "ar" else entry[1]

def reply_action(text: str, lang: str | None = None) -> str:
    """
    الإجراء المقابل لنص زر الكيبورد السفلي (ونص فارغ إن لم يكن زراً).

    عند عدم تحديد اللغة يُقبل أي نص مطابق لأي لغة.
    """
    value = (text or "").strip()
    if not value:
        return ""
    code = normalize_language(lang) if lang else None
    for action, pair in REPLY_BUTTONS.items():
        if code == "ar" and value == pair[0]:
            return action
        if code == "en" and value == pair[1]:
            return action
        if code is None and value in pair:
            return action
    return ""



# ---------------------------------------------------------------------------
# قاموس النصوص
# ---------------------------------------------------------------------------
# كل مفتاح يمتلك قاموساً يحتوي على النص العربي والنص الإنجليزي.
TEXT: dict[str, dict[str, str]] = {

    # =======================================================================
    # اختيار اللغة / اللغة
    # =======================================================================
    "choose_language_title": {
        "ar": "🌍 اختر لغتك | Choose your language",
        "en": "🌍 Choose your language | اختر لغتك",
    },
    "lang_ar": {"ar": "🇸🇦 العربية", "en": "🇸🇦 العربية"},
    "lang_en": {"ar": "🇺🇸 English", "en": "🇺🇸 English"},
    "lang_changed": {
        "ar": "✅ تم تغيير اللغة بنجاح.",
        "en": "✅ Language changed successfully.",
    },
    "lang_saved": {
        "ar": "✅ تم حفظ اللغة العربية.",
        "en": "✅ English has been saved.",
    },
    "btn_change_lang": {
        "ar": "🌐 تغيير اللغة",
        "en": "🌐 Change language",
    },

    # =======================================================================
    # الترحيب والقائمة الرئيسية
    # =======================================================================
    "welcome_title": {
        "ar": "🎬 أهلاً بك في {channel}",
        "en": "🎬 Welcome to {channel}",
    },
    "welcome_body": {
        "ar": (
            "شكراً لاختيارك قناة {channel}.\n\n"
            "تقدّم لك هذه المنصة أحدث الأفلام والمسلسلات بجودة عالية، "
            "مع ترجمة ومراجعة دقيقة للقصة والتصنيفات.\n\n"
            "يمكنك:\n"
            "• تصفح الأفلام والمسلسلات المنشورة\n"
            "• المشاهدة عبر ثلاثة سيرفرات تعمل بالتوازي\n"
            "• تقييم الأعمال وإضافتها إلى قائمتك\n"
            "• طلب عمل غير متوفر عبر زر الطلب\n\n"
            "اضغط الأزرار أدناه للبدء."
        ),
        "en": (
            "Thank you for choosing {channel}.\n\n"
            "This platform provides the latest movies and TV series in high "
            "quality, with accurate dubbing and reviewed summaries, "
            "ratings and genres.\n\n"
            "You can:\n"
            "• Browse published movies and series\n"
            "• Watch through three parallel servers\n"
            "• Rate works and add them to your list\n"
            "• Request a title that is not available\n\n"
            "Use the buttons below to begin."
        ),
    },
    "welcome_ref_body": {
        "ar": (
            "🎁 انضممت بدعوة من صديق! تم منح صديقك {points} نقاط مكافأة "
            "لدعوتك. يمكنك أنت أيضاً دعوة أصدقائك من قسم (ادعُ أصدقاءك) "
            "لجمع المزيد من النقاط."
        ),
        "en": (
            "🎁 You joined through a friend's invite! Your friend was credited "
            "{points} bonus points for inviting you. You can also invite your own "
            "friends from the (Invite your friends) section to collect more "
            "points!"
        ),
    },
    "welcome_back": {
        "ar": "👋 مرحباً بعودتك إلى {channel}.",
        "en": "👋 Welcome back to {channel}.",
    },
    "btn_random": {
        "ar": "🎲 اقترح لي عملاً",
        "en": "🎲 Suggest me a title",
    },
    "btn_continue": {
        "ar": "⏯ متابعة المشاهدة",
        "en": "⏯ Continue watching",
    },
    "btn_catalog": {
        "ar": "🎬 تصفح الأعمال",
        "en": "🎬 Browse catalog",
    },
    "btn_search": {
        "ar": "🔍 بحث",
        "en": "🔍 Search",
    },
    "btn_latest": {
        "ar": "🆕 أحدث الإضافات",
        "en": "🆕 Latest additions",
    },
    "btn_top": {
        "ar": "🔥 الأعلى تقييماً",
        "en": "🔥 Top rated",
    },
    "btn_my_list": {
        "ar": "⭐ قائمتي",
        "en": "⭐ My list",
    },
    "btn_request": {
        "ar": "📝 اطلب عملاً",
        "en": "📝 Request a title",
    },
    "btn_profile": {
        "ar": "👤 حسابي",
        "en": "👤 My account",
    },
    "btn_main_menu": {
        "ar": "🏠 القائمة الرئيسية",
        "en": "🏠 Main menu",
    },
    "btn_work_info": {
        "ar": "ℹ️ معلومات العمل",
        "en": "ℹ️ Work info",
    },
    "btn_share": {
        "ar": "📤 ادعُ أصدقاءك",
        "en": "📤 Invite friends",
    },
    "btn_help": {
        "ar": "❓ المساعدة",
        "en": "❓ Help",
    },
    "btn_home": {
        "ar": "🏠 الرئيسية",
        "en": "🏠 Home",
    },
    "btn_back": {
        "ar": "🔙 رجوع",
        "en": "🔙 Back",
    },
    "btn_close": {
        "ar": "✖️ إغلاق",
        "en": "✖️ Close",
    },
    "btn_cancel": {
        "ar": "🚫 إلغاء",
        "en": "🚫 Cancel",
    },

    # =======================================================================
    # المساعدة والنشر
    # =======================================================================
    "help_body": {
        "ar": (
            "❓ <b>دليل الاستخدام</b>\n\n"
            "<b>المشاهدة:</b> افتح منشور أي عمل في القناة، ثم اضغط زر "
            "«المشاهدة» المرتبط بالسيرفر الذي يناسبك. يعمل "
            "الزر عبر ثلاثة سيرفرات مستقلة لضمان استمرارية المشاهدة.\n\n"
            "<b>الحلقات:</b> تُرتَّب الحلقات تلقائياً حسب ترتيب وصولها، "
            "ويُحدَّث المنشور الأصلي تلقائياً عند إضافة حلقة جديدة.\n\n"
            "<b>التقييم والقائمة:</b> يمكنك تقييم العمل وإضافته إلى قائمتك "
            "للوصول إليه لاحقاً.\n\n"
            "<b>الطلب:</b> إذا لم تجد العمل المطلوب، استخدم زر الطلب لإرسال "
            "طلبك مباشرةً إلى إدارة القناة.\n\n"
            "<b>الحماية:</b> تُحذف ملفات الفيديو من محادثتك بعد 60 ثانية "
            "حمايةً لحقوق النشر."
        ),
        "en": (
            "❓ <b>User guide</b>\n\n"
            "<b>Watching:</b> open the post of any title in the channel and "
            "press the “Watch” button that points to the server that suits "
            "you. The button is backed by three independent servers to "
            "guarantee continuous playback.\n\n"
            "<b>Episodes:</b> episodes are numbered automatically in arrival "
            "order, and the original post is updated automatically whenever "
            "a new episode is added.\n\n"
            "<b>Ratings and list:</b> you can rate a title and add it to your "
            "list to reach it later.\n\n"
            "<b>Requests:</b> if the title you need is missing, use the "
            "request button to send your request straight to the channel "
            "management.\n\n"
            "<b>Protection:</b> video files are deleted from your chat after "
            "60 seconds to protect copyright."
        ),
    },

    # =======================================================================
    # بطاقة العمل (Movie / Series card)
    # =======================================================================
    "movie_card_title": {
        "ar": "🎬 {title}",
        "en": "🎬 {title}",
    },
    "movie_views": {"ar": "👁 المشاهدات", "en": "👁 Views"},
    "movie_rating": {"ar": "⭐ التقييم", "en": "⭐ Rating"},
    "movie_genres": {"ar": "🎭 التصنيفات", "en": "🎭 Genres"},
    "movie_runtime": {"ar": "⏱ المدة", "en": "⏱ Runtime"},
    "movie_seasons": {"ar": "🗂 عدد المواسم", "en": "🗂 Seasons"},
    "movie_episodes": {"ar": "🎞 عدد الحلقات", "en": "🎞 Episodes"},
    "movie_year": {"ar": "📅 سنة الإنتاج", "en": "📅 Year"},
    "movie_type_movie": {"ar": "🎥 فيلم", "en": "🎥 Movie"},
    "movie_type_series": {"ar": "📺 مسلسل", "en": "📺 Series"},
    "movie_no_overview": {
        "ar": "لا تتوفر قصة لهذا العمل حالياً.",
        "en": "No summary is available for this title yet.",
    },
    "movie_no_poster": {
        "ar": "لا يتوفر غلاف لهذا العمل.",
        "en": "No poster is available for this title.",
    },
    "episodes_available": {
        "ar": "🎞 الحلقات المتاحة: {count}",
        "en": "🎞 Available episodes: {count}",
    },

    # =======================================================================
    # قالب منشور القناة + بطاقة البوت (تسليم الملف + القالب الجديد)
    # =======================================================================
    "post_movie_title": {
        "ar": "🎬 فيلم : {title} ({year})",
        "en": "🎬 Movie : {title} ({year})",
    },
    "post_series_title": {
        "ar": "📺 مسلسل : {title} ({year})",
        "en": "📺 Series : {title} ({year})",
    },
    "post_label_movie": {"ar": "🎬 فيلم :", "en": "🎬 Movie :"},
    "post_label_series": {"ar": "📺 مسلسل :", "en": "📺 Series :"},
    "post_rating_line": {
        "ar": "⭐ التقييم : {rating} / 10",
        "en": "⭐ Rating : {rating} / 10",
    },
    "post_genres_line": {
        "ar": "🎭 التصنيف : {genres}",
        "en": "🎭 Genres : {genres}",
    },
    "post_year_line": {
        "ar": "📅 سنة الإنتاج : {year}",
        "en": "📅 Release Year : {year}",
    },
    "post_runtime_line": {
        "ar": "⏱️ مدة العرض : {runtime}",
        "en": "⏱️ Runtime : {runtime}",
    },
    "post_seasons_line": {
        "ar": "📚 عدد المواسم : {count}",
        "en": "📚 Seasons : {count}",
    },
    "post_episodes_line": {
        "ar": "🎞️ عدد الحلقات : {count}",
        "en": "🎞️ Episodes : {count}",
    },
    "post_language_line": {
        "ar": "🎙️ اللغة / الترجمة : مترجم للعربية",
        "en": "🎙️ Language / Subtitles : Arabic Subtitles",
    },
    "post_views_line": {
        "ar": "👁️ المشاهدات : {count}",
        "en": "👁️ Views : {count}",
    },
    "post_separator": {"ar": "-------", "en": "-------"},
    "post_story_movie": {"ar": "📝 قصة الفيلم :", "en": "📝 Movie Story :"},
    "post_story_series": {"ar": "📝 قصة المسلسل :", "en": "📝 Series Story :"},
    "post_links_header": {
        "ar": "⚙️ روابط التحميل والمشاهدة 👇",
        "en": "⚙️ Download & Watch Links 👇",
    },
    "btn_watch_movie": {"ar": "🎬 مشاهدة الفيلم", "en": "🎬 Watch Movie"},
    "btn_watch_series": {"ar": "📺 مشاهدة المسلسل", "en": "📺 Watch Series"},
    "btn_download_primary": {
        "ar": "📥 تحميل السيرفر الرئيسي",
        "en": "📥 Download Main Server",
    },
    "btn_download_backup": {
        "ar": "🔄 تحميل سيرفر احتياطي",
        "en": "🔄 Download Backup Server",
    },
    "btn_watch_now": {"ar": "▶️ مشاهدة الفيلم الآن", "en": "▶️ Watch Movie Now"},
    "btn_watch_now_series": {
        "ar": "▶️ مشاهدة المسلسل الآن",
        "en": "▶️ Watch Series Now",
    },
    "movie_no_file": {
        "ar": "لا يوجد ملف متاح لهذا العمل حالياً.",
        "en": "No file is available for this title yet.",
    },
    "btn_seasons": {"ar": "🗂 المواسم", "en": "🗂 Seasons"},
    "btn_episodes": {"ar": "🎞 الحلقات", "en": "🎞 Episodes"},
    "btn_qualities": {"ar": "🎥 الجودات", "en": "🎥 Qualities"},
    "btn_rate": {"ar": "⭐ تقييم العمل", "en": "⭐ Rate this title"},
    "btn_add_list": {"ar": "⭐ إضافة لقائمتي", "en": "⭐ Add to my list"},
    "btn_remove_list": {"ar": "➖ إزالة من قائمتي", "en": "➖ Remove from my list"},
    "btn_report": {"ar": "⚠️ أبلغ عن عطل", "en": "⚠️ Report an issue"},
    "btn_play": {"ar": "▶️ مشاهدة", "en": "▶️ Watch"},
    "btn_ask_ai": {"ar": "🤖 اسأل المساعد", "en": "🤖 Ask the assistant"},
    "season_title": {"ar": "🗂 الموسم {season}", "en": "🗂 Season {season}"},
    "episode_button": {"ar": "▶️ الحلقة {episode}", "en": "▶️ Episode {episode}"},
    "quality_prompt": {
        "ar": "🎥 اختر الجودة المناسبة:",
        "en": "🎥 Choose the quality you prefer:",
    },
    "quality_button": {"ar": "{quality}", "en": "{quality}"},
    "no_episodes_yet": {
        "ar": "لم تُضف حلقات لهذا العمل بعد.",
        "en": "No episodes have been added to this title yet.",
    },
    "no_movies_in_catalog": {
        "ar": "لم يُنشر أي عمل بعد.",
        "en": "No title has been published yet.",
    },
    "catalog_header": {
        "ar": "🎬 <b>الأعمال المنشورة ({count})</b>\nاختر عملاً لعرض تفاصيله.",
        "en": "🎬 <b>Published titles ({count})</b>\nChoose a title to see details.",
    },
    "latest_header": {
        "ar": "🆕 <b>أحدث الإضافات</b>\nآخر {count} أعمال أُضيفت للمكتبة.",
        "en": "🆕 <b>Latest additions</b>\nThe last {count} titles added to the library.",
    },
    "top_header": {
        "ar": "🔥 <b>الأعلى تقييماً</b>\nأفضل {count} أعمال حسب تقييم الجمهور.",
        "en": "🔥 <b>Top rated</b>\nThe best {count} titles by audience rating.",
    },

    # =======================================================================
    # التقييم
    # =======================================================================
    "rate_prompt": {
        "ar": "⭐ قيّم هذا العمل:",
        "en": "⭐ Rate this title:",
    },
    "rate_fire": {"ar": "🔥 ممتاز", "en": "🔥 Excellent"},
    "rate_like": {"ar": "👍 جيد", "en": "👍 Good"},
    "rate_dislike": {"ar": "👎 ضعيف", "en": "👎 Weak"},
    "rate_thanks": {
        "ar": "✅ شكراً لك، تم تسجيل تقييمك: {emoji}",
        "en": "✅ Thank you, your rating was recorded: {emoji}",
    },
    "rate_changed": {
        "ar": "✅ تم تحديث تقييمك: {emoji}",
        "en": "✅ Your rating was updated: {emoji}",
    },
    "rate_fire_text": {
        "ar": "🔥 عمل متميز يستحق المشاهدة.",
        "en": "🔥 An outstanding title that deserves to be watched.",
    },
    "rate_like_text": {
        "ar": "👍 عمل جيد ويستحق المتابعة.",
        "en": "👍 A good title that is worth following.",
    },
    "rate_dislike_text": {
        "ar": "👎 عمل لا يرقى لتوقعاتكم.",
        "en": "👎 A title that falls short of expectations.",
    },

    # =======================================================================
    # القائمة الشخصية والبلاغات
    # =======================================================================
    "list_added": {
        "ar": "✅ تمت إضافة «{title}» إلى قائمتك.",
        "en": "✅ “{title}” was added to your list.",
    },
    "list_removed": {
        "ar": "🗑 تمت إزالة «{title}» من قائمتك.",
        "en": "🗑 “{title}” was removed from your list.",
    },
    "list_empty": {
        "ar": "قائمتك فارغة حالياً. أضف أعمالاً لتظهر هنا.",
        "en": "Your list is empty at the moment. Add titles to see them here.",
    },
    "list_header": {
        "ar": "🔖 <b>قائمتك ({count})</b>",
        "en": "🔖 <b>Your list ({count})</b>",
    },
    "report_prompt": {
        "ar": "⚠️ اكتب وصفاً مختصراً للعطل، ثم أرسل رسالتك.",
        "en": "⚠️ Write a short description of the problem, then send your message.",
    },
    "report_sent": {
        "ar": "✅ تم إرسال بلاغك إلى إدارة القناة. شكراً لك.",
        "en": "✅ Your report was sent to the channel management. Thank you.",
    },
    "report_admin_alert": {
        "ar": (
            "⚠️ <b>بلاغ جديد من متابع</b>\n"
            "المستخدم: {user} (<code>{user_id}</code>)\n"
            "العمل: {title}\n"
            "رقم الحلقة: {episode}\n"
            "الوصف: {text}"
        ),
        "en": (
            "⚠️ <b>New issue report</b>\n"
            "User: {user} (<code>{user_id}</code>)\n"
            "Title: {title}\n"
            "Episode: {episode}\n"
            "Description: {text}"
        ),
    },
    "request_prompt": {
        "ar": "📩 اكتب اسم العمل الذي تريده، وسنضيفه عند توفّره.",
        "en": "📩 Write the title you need and we will add it once available.",
    },
    "request_sent": {
        "ar": "✅ تم إرسال طلبك إلى إدارة القناة. سيتم التواصل معك عند توفّر العمل.",
        "en": "✅ Your request was sent to the channel management. You will be informed once it is available.",
    },
    "request_admin_alert": {
        "ar": (
            "📩 <b>طلب عمل جديد</b>\n"
            "المستخدم: {user} (<code>{user_id}</code>)\n"
            "العمل المطلوب: {text}\n"
            "التصنيف المقترح: {category}"
        ),
        "en": (
            "📩 <b>New title request</b>\n"
            "User: {user} (<code>{user_id}</code>)\n"
            "Requested title: {text}\n"
            "Suggested category: {category}"
        ),
    },

    # =======================================================================
    # إرسال الملفات والحماية
    # =======================================================================
    "sending_file": {
        "ar": "⏳ جارٍ إرسال الملف، تفضّل لحظةً...",
        "en": "⏳ Sending the file, please wait a moment...",
    },
    "delete_warning": {
        "ar": (
            "⚠️ <b>تنبيه حماية الحقوق</b>\n"
            "سيُحذف هذا الملف من المحادثة بعد {seconds} ثانية حمايةً لحقوق "
            "النشر. يُرجى بدء المشاهدة قبل انتهاء المهلة."
        ),
        "en": (
            "⚠️ <b>Copyright protection notice</b>\n"
            "This file will be deleted from the chat after {seconds} seconds "
            "to protect copyright. Please start playback before the deadline."
        ),
    },
    "file_deleted_notice": {
        "ar": "🗑 انتهت المهلة وتم حذف الملف. لضمان حق جميع المشاهدين، يرجى إعادة التحميل عند الحاجة.",
        "en": "🗑 The deadline has passed and the file was deleted. To ensure fair access for all viewers, please download it again when needed.",
    },
    "send_failed": {
        "ar": "⚠️ تعذّر إرسال الملف. يرجى المحاولة لاحقاً أو تجربة سيرفر آخر.",
        "en": "⚠️ The file could not be sent. Please try again later or use another server.",
    },
    "episode_unavailable": {
        "ar": "⚠️ هذه الحلقة غير متاحة حالياً.",
        "en": "⚠️ This episode is not available at the moment.",
    },

    # =======================================================================
    # الاقتراح العشوائي والمتابعة
    # =======================================================================
    "random_title": {
        "ar": "🎲 <b>اقتراح اليوم</b>",
        "en": "🎲 <b>Today's suggestion</b>",
    },
    "random_body": {
        "ar": "اخترنا لك «{title}» ({year}) — تقييم {rating}/10.\n{overview}",
        "en": "We picked “{title}” ({year}) — rated {rating}/10.\n{overview}",
    },
    "continue_none": {
        "ar": "لم تبدأ أي مشاهدة بعد. اختر عملاً من القائمة الرئيسية.",
        "en": "You have not started watching anything yet. Choose a title from the main menu.",
    },
    "continue_body": {
        "ar": (
            "▶️ <b>متابعة المشاهدة</b>\n"
            "آخر عمل شاهدته: {title}\n"
            "آخر حلقة: {episode}\n\n"
            "اضغط الزر أدناه لمتابعة المشاهدة من حيث توقفت."
        ),
        "en": (
            "▶️ <b>Continue watching</b>\n"
            "Last title you watched: {title}\n"
            "Last episode: {episode}\n\n"
            "Press the button below to resume from where you stopped."
        ),
    },

    # =======================================================================
    # الحساب والرتب
    # =======================================================================
    "profile_title": {"ar": "👤 <b>حسابك</b>", "en": "👤 <b>Your account</b>"},
    "profile_body": {
        "ar": (
            "👤 <b>حسابك في {channel}</b>\n\n"
            "🆔 المعرّف: <code>{user_id}</code>\n"
            "🌍 اللغة: {language}\n"
            "💎 الرصيد: {points} نقطة\n"
            "🎞 عدد المشاهدات: {watches}\n"
            "🏅 رتبتك: {rank}\n"
            "👥 عدد الدعوات: {referrals}"
        ),
        "en": (
            "👤 <b>Your account on {channel}</b>\n\n"
            "🆔 ID: <code>{user_id}</code>\n"
            "🌍 Language: {language}\n"
            "💎 Balance: {points} points\n"
            "🎞 Watches: {watches}\n"
            "🏅 Rank: {rank}\n"
            "👥 Invites: {referrals}"
        ),
    },
    "rank_new": {"ar": "مشاهد جديد", "en": "New viewer"},
    "rank_lover": {"ar": "عاشق السينما", "en": "Cinema lover"},
    "rank_critic": {"ar": "ناقد", "en": "Critic"},
    "rank_ambassador": {"ar": "سفير سينما ون", "en": "Cinema One ambassador"},
    "rank_progress": {
        "ar": "المشاهدات المتبقية للترقية: {count}",
        "en": "Watches remaining for the next rank: {count}",
    },
    "share_body": {
        "ar": (
            "📤 <b>ادعُ أصدقاءك</b>\n\n"
            "شارك هذا الرابط مع أصدقائك. عند تسجيل أي منهم عبر الرابط، "
            "تُضاف {points} نقطة إلى رصيدك.\n\n"
            "<code>{link}</code>"
        ),
        "en": (
            "📤 <b>Invite your friends</b>\n\n"
            "Share this link with your friends. Every friend who signs up "
            "through it adds {points} points to your balance.\n\n"
            "<code>{link}</code>"
        ),
    },
    "referral_registered": {
        "ar": "🎁 تم تسجيل دعوتك. أُضيفت {points} نقطة إلى رصيدك.",
        "en": "🎁 Your invite was registered. {points} points were added to your balance.",
    },


    # =======================================================================
    # الاشتراك الإجباري (Force Subscribe)
    # =======================================================================
    "subscribe_required_title": {
        "ar": "📢 اشتراك في القناة مطلوب",
        "en": "📢 A subscription is required",
    },
    "subscribe_required_body": {
        "ar": "للمتابعة واستخدام البوت ومشاهدة الأفلام والمسلسلات، "
              "اشترك أولاً في القنوات التالية:",
        "en": "To continue, use the bot and watch movies and series, "
              "please subscribe to the following channels first:",
    },
    "subscribe_required_note": {
        "ar": "بعد الاشتراك، اضغط زر «تحققت من الاشتراك» وسنتحقق من اشتراكك "
              "فوراً للدخول.",
        "en": "After subscribing, tap \"I've subscribed\" and we will verify "
              "it immediately.",
    },
    "subscribe_btn_join": {
        "ar": "📢 اشترك في القناة",
        "en": "📢 Subscribe to the channel",
    },
    "subscribe_btn_check": {
        "ar": "✅ تحققت من الاشتراك",
        "en": "✅ I've subscribed",
    },
    "subscribe_checking": {
        "ar": "🔄 جارٍ التحقق من اشتراكك...",
        "en": "🔄 Verifying your subscription...",
    },
    "subscribe_success": {
        "ar": "✅ تم التحقق من اشتراكك. أهلاً بك! 🎬",
        "en": "✅ Your subscription is verified. Welcome! 🎬",
    },
    "subscribe_failed": {
        "ar": "⚠️ لم يتم التحقق بعد. تأكد أنك اشتركت في القناة ثم أعد المحاولة.",
        "en": "⚠️ Not verified yet. Make sure you subscribed, then try again.",
    },
    "subscribe_check_error": {
        "ar": "⚠️ تعذّر التحقق الآن. حاول بعد قليل.",
        "en": "⚠️ Could not verify right now. Please try again shortly.",
    },
    "subscribe_alert": {
        "ar": "📢 اشترك في القناة أولاً للمتابعة.",
        "en": "📢 Please subscribe to the channel first.",
    },

    # =======================================================================
    # لوحة الأدمن — الاشتراك الإجباري
    # =======================================================================
    "admin_btn_force_sub": {
        "ar": "📢 قنوات الاشتراك الإجباري",
        "en": "📢 Mandatory subscription channels",
    },
    "admin_force_sub_title": {
        "ar": "📢 <b>الاشتراك الإجباري</b>\n\nالحالة: {state}\n\n"
              "<b>القنوات المطلوبة للاشتراك:</b>\n{channels}\n\n"
              "{main_hint}",
        "en": "📢 <b>Mandatory subscription</b>\n\nStatus: {state}\n\n"
              "<b>Channels users must join:</b>\n{channels}\n\n"
              "{main_hint}",
    },
    "admin_force_sub_channel_line": {
        "ar": "• {channel}",
        "en": "• {channel}",
    },
    "admin_force_sub_main_note": {
        "ar": "ℹ️ القناة الرئيسية مطلوبة دائماً ولا يمكن إزالتها.",
        "en": "ℹ️ The main channel is always required and cannot be removed.",
    },
    "admin_force_sub_empty": {
        "ar": "لا توجد قنوات إجبارية إضافية.",
        "en": "There are no additional mandatory channels.",
    },
    "admin_force_sub_add_btn": {
        "ar": "➕ إضافة قناة إجبارية",
        "en": "➕ Add a mandatory channel",
    },
    "admin_force_sub_remove_btn": {
        "ar": "🗑 إزالة",
        "en": "🗑 Remove",
    },
    "admin_force_sub_prompt": {
        "ar": "📎 أرسل اسم القناة (مثال: <code>@MyChannel</code>) أو معرّفها "
              "الرقمي (<code>-1001234567890</code>).\n\n"
              "يجب أن يكون البوت مشرفاً في القناة مع صلاحية قراءة الأعضاء، "
              "وأن تكون القناة عامة لتظهر زر الاشتراك المباشر.\n\n"
              "أرسل <code>إلغاء</code> للتراجع.",
        "en": "📎 Send the channel username (e.g. <code>@MyChannel</code>) or its "
              "numeric id (<code>-1001234567890</code>).\n\n"
              "The bot must be an admin there with member-reading rights, and "
              "the channel must be public for the direct subscribe button.\n\n"
              "Send <code>cancel</code> to abort.",
    },
    "admin_force_sub_added": {
        "ar": "✅ تمت إضافة القناة <b>{channel}</b> إلى قنوات الاشتراك الإجباري.",
        "en": "✅ Channel <b>{channel}</b> was added to the mandatory list.",
    },
    "admin_force_sub_removed": {
        "ar": "✅ تمت إزالة القناة <b>{channel}</b>.",
        "en": "✅ Channel <b>{channel}</b> was removed.",
    },
    "admin_force_sub_invalid": {
        "ar": "⚠️ تعذّر التحقق من القناة. تأكد أن البوت مشرف فيها (مع صلاحية "
              "قراءة الأعضاء) وأن المعرّف صحيح.",
        "en": "⚠️ Could not verify that channel. Make sure the bot is an admin "
              "there (with member-reading rights) and that the id is correct.",
    },
    "admin_force_sub_duplicate": {
        "ar": "ℹ️ هذه القناة مضافة مسبقاً.",
        "en": "ℹ️ That channel is already on the list.",
    },
    # =======================================================================
    # نظام التصاريح والنقاط
    # =======================================================================
    "link_visited": {
        "ar": "✅ شكراً لك، تم تسجيل فتح الرابط. اضغط «المتابعة» للمشاهدة.",
        "en": "✅ Thank you, the link visit was recorded. Press “Continue” to watch.",
    },

    # =======================================================================
    # المساعد الذكي
    # =======================================================================
    "ai_prompt": {
        "ar": "🤖 اكتب سؤالك حول القناة أو الأعمال، وسأجيبك.",
        "en": "🤖 Write your question about the channel or the titles and I will answer.",
    },
    "ai_thinking": {
        "ar": "🤖 جارٍ إعداد الإجابة...",
        "en": "🤖 Preparing the answer...",
    },
    "ai_unavailable": {
        "ar": "⚠️ المساعد الذكي غير متاح حالياً. يمكنك إرسال طلبك إلى الإدارة من زر الطلب.",
        "en": "⚠️ The assistant is currently unavailable. You can send your request to the management using the request button.",
    },
    "ai_answer": {
        "ar": "🤖 <b>المساعد الذكي</b>\n\n{answer}",
        "en": "🤖 <b>Smart assistant</b>\n\n{answer}",
    },
    "ai_answer_short": {
        "ar": "🤖 {answer}",
        "en": "🤖 {answer}",
    },

    # =======================================================================
    # البحث الفوري (Inline Mode)
    # =======================================================================
    "inline_no_results": {
        "ar": "لم يُعثر على نتائج مطابقة.",
        "en": "No matching results were found.",
    },
    "inline_choose": {
        "ar": "اكتب اسم العمل للبحث عن الأنسب.",
        "en": "Type a title to search for it.",
    },
    "search_results_header": {
        "ar": "🔎 <b>نتائج البحث ({count})</b>",
        "en": "🔎 <b>Search results ({count})</b>",
    },
    "inline_result_movie": {"ar": "فيلم", "en": "Movie"},
    "inline_result_series": {"ar": "مسلسل", "en": "Series"},

    # ==========================================================================
    # لوحة الأدمن
    # =======================================================================
    "admin_menu_title": {
        "ar": "🛠 <b>لوحة إدارة {channel}</b>\nاختر العملية المطلوبة:",
        "en": "🛠 <b>{channel} management panel</b>\nChoose the operation:",
    },
    "admin_only": {
        "ar": "🚫 هذه اللوحة مخصصة لمالك البوت فقط.",
        "en": "🚫 This panel is restricted to the bot owner.",
    },
    "admin_ignored": {
        "ar": "🚫 تم تجاهل الطلب.",
        "en": "🚫 The request was ignored.",
    },
    "admin_btn_add": {
        "ar": "➕ إضافة فيلم/مسلسل",
        "en": "➕ Add a movie/series",
    },
    "admin_btn_add_episodes": {
        "ar": "➕ إضافة حلقات لعمل منشور",
        "en": "➕ Add episodes to a published title",
    },
    "admin_btn_archive_drafts": {
        "ar": "📥 مسودات الأرشيف الجاهزة",
        "en": "📥 Ready archive drafts",
    },
    "admin_archive_drafts_title": {
        "ar": (
            "📥 <b>مسودات الأرشيف الجاهزة</b> ({count})\n\n"
            "اضغط «👁️ معاينة ونشر» لمعاينة البطاقة كما ستظهر في القناة،\n"
            "أو «🚀 نشر الكل تلقائياً» لنشرها دفعة واحدة."
        ),
        "en": (
            "📥 <b>Ready archive drafts</b> ({count})\n\n"
            "Tap “👁️ Preview & publish” to see the post exactly as it will "
            "appear in the channel, or “🚀 Publish all” to publish them all.",
        ),
    },
    "admin_archive_drafts_empty": {
        "ar": (
            "لا توجد مسودات جاهزة حالياً.\n"
            "ارفع ملف فيديو إلى قناة الأرشيف وسيُفهرس تلقائياً."
        ),
        "en": (
            "There are no ready drafts yet.\n"
            "Upload a video to the archive channel and it will be indexed "
            "automatically."
        ),
    },
    "admin_archive_publish_all": {
        "ar": "🚀 نشر الكل تلقائياً",
        "en": "🚀 Publish all automatically",
    },
    "admin_archive_rescan": {
        "ar": "🔄 إعادة فحص المسودات غير المطابقة",
        "en": "🔄 Rescan unmatched drafts",
    },
    "admin_archive_rescan_none": {
        "ar": "✅ لا توجد مسودات غير مطابقة لإعادة فحصها.",
        "en": "✅ There are no unmatched drafts to rescan.",
    },
    "admin_archive_rescan_started": {
        "ar": "🔄 جارٍ إعادة فحص المسودات غير المطابقة…",
        "en": "🔄 Rescanning unmatched drafts…",
    },
    "admin_archive_rescan_done": {
        "ar": (
            "🔄 <b>إعادة فحص المسودات</b>\n"
            "تمت مطابقة {matched} من {total} مسودة غير مطابقة."
        ),
        "en": (
            "🔄 <b>Drafts rescan</b>\n"
            "Matched {matched} out of {total} unmatched drafts."
        ),
    },
    "admin_archive_publish_all_yes": {
        "ar": "✅ نعم، انشر الكل",
        "en": "✅ Yes, publish all",
    },
    "admin_archive_publish_all_no": {
        "ar": "❌ إلغاء",
        "en": "❌ Cancel",
    },
    "admin_archive_publish_all_confirm": {
        "ar": (
            "🚀 <b>نشر {count} مسودة</b> في القناة الرئيسية؟\n\n"
            "يُنشر كل عمل تباعاً بفاصل 3 ثوانٍ لتفادي حدود تيلجرام."
        ),
        "en": (
            "🚀 <b>Publish {count} drafts</b> to the main channel?\n\n"
            "Each title is published in turn with a 3-second gap to avoid "
            "Telegram rate limits."
        ),
    },
    "admin_archive_publish_all_confirm_skipped": {
        "ar": (
            "⚠️ {count} مسودة بلا مطابقة TMDB أو بلا صورة بوستر لن تُنشر — "
            "راجعها يدوياً."
        ),
        "en": (
            "⚠️ {count} draft(s) with no TMDB match or poster will not be "
            "published — please review them manually."
        ),
    },
    "admin_archive_publish_all_none_ready": {
        "ar": (
            "🚫 لا توجد مسودات صالحة للنشر الآن: {count} مسودة بلا مطابقة "
            "TMDB أو بلا صورة بوستر.\n"
            "استعمل «🔍 تغيير نتيجة TMDB» أو ارفعها في قناة الأرشيف من جديد."
        ),
        "en": (
            "🚫 No publishable drafts right now: {count} draft(s) have no TMDB "
            "match or poster.\n"
            "Use “🔍 Change TMDB result” or re-upload them to the archive "
            "channel."
        ),
    },
    "admin_archive_publishing": {
        "ar": "⏳ جارٍ نشر {count} مسودة في القناة…",
        "en": "⏳ Publishing {count} drafts to the channel…",
    },
    "admin_archive_publish_all_done": {
        "ar": (
            "🚀 اكتمل النشر: نجحت {published} مسودة، فشلت {failed}، "
            "وتُخطّت {skipped} مسودة (بلا مطابقة TMDB أو بلا صورة)."
        ),
        "en": (
            "🚀 Publishing finished: {published} succeeded, {failed} failed, "
            "{skipped} skipped (no TMDB match or no poster)."
        ),
    },
    "admin_archive_draft_not_publishable": {
        "ar": (
            "🚫 المسودة بلا مطابقة TMDB أو بلا صورة بوستر — لم تُنشر.\n"
            "استعمل «🔍 تغيير نتيجة TMDB» لربطها بالعمل الصحيح."
        ),
        "en": (
            "🚫 The draft has no TMDB match or poster — it was not published.\n"
            "Use “🔍 Change TMDB result” to link it to the right title."
        ),
    },
    "admin_archive_confirm_publish": {
        "ar": "✅ تأكيد ونشر في القناة",
        "en": "✅ Confirm & publish to channel",
    },
    "admin_archive_edit_text": {
        "ar": "✏️ تعديل النص",
        "en": "✏️ Edit text",
    },
    "admin_archive_change_tmdb": {
        "ar": "🔍 تغيير نتيجة TMDB",
        "en": "🔍 Change TMDB result",
    },
    "admin_archive_delete": {
        "ar": "🗑️ حذف المسودة",
        "en": "🗑️ Delete draft",
    },
    "admin_archive_back_list": {
        "ar": "↩️ رجوع إلى قائمة المسودات",
        "en": "↩️ Back to the drafts list",
    },
    "admin_archive_edit_prompt": {
        "ar": "✏️ أرسل النص الجديد للمنشور (سيُستعمل كما هو):",
        "en": "✏️ Send the new post text (it will be used as is):",
    },
    "admin_archive_text_updated": {
        "ar": "✏️ تم تحديث نص المسودة. هذه هي المعاينة قبل النشر:",
        "en": "✏️ Draft text updated. Here is the preview before publishing:",
    },
    "admin_archive_tmdb_prompt": {
        "ar": "🔍 أرسل اسم العمل كما هو في TMDB للبحث عن نتيجة بديلة:",
        "en": "🔍 Send the title as it appears on TMDB to find an alternative:",
    },
    "admin_archive_tmdb_empty": {
        "ar": "🔍 لا توجد نتائج مطابقة.",
        "en": "🔍 No matching results.",
    },
    "admin_archive_tmdb_updated": {
        "ar": "🔍 تم تحديث نتيجة TMDB. هذه هي المعاينة قبل النشر:",
        "en": "🔍 TMDB result updated. Here is the preview before publishing:",
    },
    "admin_archive_draft_published": {
        "ar": "✅ تم نشر العمل في القناة الرئيسية.",
        "en": "✅ The title has been published to the main channel.",
    },
    "admin_archive_draft_deleted": {
        "ar": "🗑️ تم حذف المسودة.",
        "en": "🗑️ The draft has been deleted.",
    },
    "admin_archive_draft_unmatched": {
        "ar": (
            "⚠️ لم يُطابق هذا الملف مع أي عمل في TMDB.\n"
            "استعمل «🔍 تغيير نتيجة TMDB» لاختيار العمل الصحيح."
        ),
        "en": (
            "⚠️ This file did not match any TMDB title.\n"
            "Use “🔍 Change TMDB result” to pick the right one."
        ),
    },
    "admin_btn_custom": {
        "ar": "🧰 صانع المنشورات",
        "en": "🧰 Custom post builder",
    },
    "admin_btn_requests": {
        "ar": "📩 الطلبات الواردة",
        "en": "📩 Incoming requests",
    },
    "admin_btn_reports": {
        "ar": "⚠️ بلاغات الأعطال",
        "en": "⚠️ Issue reports",
    },
    "admin_btn_stats": {
        "ar": "📊 إحصاءات المنصة",
        "en": "📊 Platform statistics",
    },
    "admin_btn_settings": {
        "ar": "⚙️ إعدادات النظام",
        "en": "⚙️ System settings",
    },
    "admin_btn_backup": {
        "ar": "💾 نسخة احتياطية الآن",
        "en": "💾 Backup now",
    },
    "admin_state_on": {"ar": "مُفعّل", "en": "Enabled"},
    "admin_state_off": {"ar": "مُعطّل", "en": "Disabled"},
    "admin_search_prompt": {
        "ar": (
            "🔎 أرسل اسم العمل:\n"
            "• بالعربية أو الإنجليزية، أو\n"
            "• رقم IMDb (مثال: tt0111161)، أو\n"
            "• رقم TMDB (مثال: 278)\n"
            "• أو رابط IMDb كامل."
        ),
        "en": (
            "🔎 Send the title:\n"
            "• in Arabic or English, or\n"
            "• an IMDb id (example: tt0111161), or\n"
            "• a TMDB id (example: 278)\n"
            "• or a full IMDb URL."
        ),
    },
    "admin_search_results": {
        "ar": "🔎 تم العثور على {count} نتائج. اختر العمل الصحيح:",
        "en": "🔎 {count} results were found. Choose the correct title:",
    },
    "admin_search_empty": {
        "ar": "🔎 لم يُعثر على نتائج مطابقة. تأكد من الإملاء أو جرّب الرقم.",
        "en": "🔎 No matching results were found. Check the spelling or try the numeric id.",
    },
    "admin_movie_details": {
        "ar": (
            "🎬 <b>{title}</b> ({year})\n"
            "📺 النوع: {type}\n"
            "⭐ التقييم: {rating}/10\n"
            "🎭 التصنيفات: {genres}\n"
            "🗂 المواسم: {seasons}\n"
            "🎞 الحلقات: {episodes}\n\n"
            "أرسل الحلقات عبر إعادة التوجيه من قناة الأرشيف، أو انتقل إلى "
            "المعاينة."
        ),
        "en": (
            "🎬 <b>{title}</b> ({year})\n"
            "📺 Type: {type}\n"
            "⭐ Rating: {rating}/10\n"
            "🎭 Genres: {genres}\n"
            "🗂 Seasons: {seasons}\n"
            "🎞 Episodes: {episodes}\n\n"
            "Send the episodes by forwarding them from the archive channel, "
            "or move to the preview."
        ),
    },
    "admin_episodes_prompt": {
        "ar": (
            "📥 <b>استقبال الحلقات</b>\n\n"
            "أعد توجيه الحلقات من قناة الأرشيف إلى هذه المحادثة. يُرقّم البوت "
            "كل حلقاتك تلقائياً بالترتيب (الحلقة 1، 2، 3...)، ويحفظ معرّف "
            "الملف ومعرّف الرسالة الأصلية في قناة الأرشيف.\n\n"
            "بعد الانتهاء أرسل كلمة <b>تم</b> أو اضغط زر «تم استلام الحلقات»."
        ),
        "en": (
            "📥 <b>Receiving episodes</b>\n\n"
            "Forward the episodes from the archive channel to this chat. The "
            "bot numbers them automatically in order (Episode 1, 2, 3...), and "
            "stores both the file id and the original message id in the "
            "archive channel.\n\n"
            "When you are done, send the word <b>done</b> or press the “episodes "
            "received” button."
        ),
    },
    "admin_episode_received": {
        "ar": "✅ تم استلام الحلقة {episode} ({quality}). العدد الكلي: {count}.",
        "en": "✅ Episode {episode} ({quality}) was received. Total: {count}.",
    },
    "admin_episodes_finish_btn": {
        "ar": "✅ تم استلام الحلقات",
        "en": "✅ Episodes received",
    },
    "admin_episodes_finish_btn_alt": {
        "ar": "📤 حفظ ومتابعة",
        "en": "📤 Save and continue",
    },
    "admin_episodes_empty": {
        "ar": "لم يتم استلام أي حلقة بعد.",
        "en": "No episode has been received yet.",
    },
    "admin_preview_title": {
        "ar": "👁 <b>معاينة قبل النشر</b>",
        "en": "👁 <b>Preview before publishing</b>",
    },
    "admin_preview_caption": {
        "ar": (
            "🎬 <b>{title}</b> ({year})\n\n"
            "{overview}\n\n"
            "⭐ {rating}/10  •  🎭 {genres}\n"
            "👁 المشاهدات: {views}\n"
            "🎞 الحلقات المتاحة: {episodes}"
        ),
        "en": (
            "🎬 <b>{title}</b> ({year})\n\n"
            "{overview}\n\n"
            "⭐ {rating}/10  •  🎭 {genres}\n"
            "👁 Views: {views}\n"
            "🎞 Available episodes: {episodes}"
        ),
    },
    "admin_btn_edit_text": {
        "ar": "✏️ تعديل النص يدوياً",
        "en": "✏️ Edit the text manually",
    },
    "admin_btn_confirm_publish": {
        "ar": "✅ تأكيد ونشر",
        "en": "✅ Confirm and publish",
    },
    "admin_btn_change_poster": {
        "ar": "🖼 تغيير البوستر",
        "en": "🖼 Change poster",
    },
    "admin_change_poster_prompt": {
        "ar": (
            "📸 أرسل صورة البوستر الجديدة لهذا العمل.\n"
            "ستُحفظ الصورة (file_id) وتُستخدم بدل صورة TMDB في المعاينة "
            "وفي المنشور في القناة."
        ),
        "en": (
            "📸 Send the new poster image for this title.\n"
            "It will be saved (file_id) and used instead of the TMDB image "
            "in the preview and in the channel post."
        ),
    },
    "admin_change_poster_cancelled": {
        "ar": "❌ تم إلغاء تغيير البوستر.",
        "en": "❌ Changing the poster was cancelled.",
    },
    "admin_poster_need_photo": {
        "ar": "⚠️ أرسل صورة صالحة (JPG/PNG) لتغيير البوستر.",
        "en": "⚠️ Send a valid image (JPG/PNG) to change the poster.",
    },
    "admin_poster_updated": {
        "ar": "✅ تم تحديث البوستر.",
        "en": "✅ The poster was updated.",
    },
    "admin_poster_channel_updated": {
        "ar": "🖼 تم تحديث صورة المنشور في القناة.",
        "en": "🖼 The channel post image was updated.",
    },
    "admin_poster_channel_failed": {
        "ar": (
            "⚠️ حُفظ البوستر الجديد، لكن تعذّر تحديث صورة المنشور في القناة."
        ),
        "en": (
            "⚠️ The new poster was saved, but the channel post image could "
            "not be updated."
        ),
    },
    "admin_no_poster_warning": {
        "ar": "⚠️ لا يوجد بوستر، اضغط 🖼 تغيير البوستر",
        "en": "⚠️ No poster, press 🖼 Change poster",
    },
    "admin_edit_prompt": {
        "ar": "✏️ أرسل النص الجديد للمنشور:",
        "en": "✏️ Send the new text of the post:",
    },
    "admin_text_updated": {
        "ar": "✅ تم تحديث النص. راجع المعاينة ثم أكّد النشر.",
        "en": "✅ The text was updated. Review the preview then confirm publishing.",
    },
    "admin_published": {
        "ar": "✅ تم نشر العمل بنجاح في القناة.",
        "en": "✅ The title was published successfully in the channel.",
    },
    "admin_publish_failed": {
        "ar": "⚠️ فشل النشر: {error}",
        "en": "⚠️ Publishing failed: {error}",
    },
    "admin_post_updated": {
        "ar": "♻️ تم تحديث المنشور الأصلي في القناة بالحلقات الجديدة.",
        "en": "♻️ The original channel post was updated with the new episodes.",
    },
    "admin_new_episode_notice": {
        "ar": "📥 تمت إضافة {count} حلقة إلى «{title}».",
        "en": "📥 {count} episode(s) were added to “{title}”.",
    },
    "admin_cleaned_chat": {
        "ar": "🧹 تم حذف نسخ الحلقات من محادثة الأدمن.",
        "en": "🧹 The episode copies were deleted from the admin chat.",
    },
    "admin_archive_hint": {
        "ar": (
            "ℹ️ يجب أن يكون البوت مشرفاً في قناة الأرشيف حتى يستطيع نسخ "
            "الملفات منها إلى المستخدمين. كذلك لا تنسَ إضافة البوتات "
            "الاحتياطية كمرشفين في القناة نفسها."
        ),
        "en": (
            "ℹ️ The bot must be an administrator in the archive channel so it "
            "can copy files from it to users. Do not forget to add the backup "
            "bots as administrators in the same channel."
        ),
    },
    "admin_select_movie": {
        "ar": "🎬 اختر العمل الذي تريد إضافة حلقات إليه:",
        "en": "🎬 Choose the title you want to add episodes to:",
    },
    "admin_no_movies": {
        "ar": "لا توجد أعمال منشورة بعد. أضف عملاً أولاً.",
        "en": "No titles have been published yet. Add one first.",
    },
    "admin_custom_intro": {
        "ar": "🧰 <b>صانع المنشورات</b>\n\nأرسل نص المنشور (وقد ترفق صورة).",
        "en": "🧰 <b>Custom post builder</b>\n\nSend the post text (you may attach a photo).",
    },
    "admin_custom_buttons_prompt": {
        "ar": (
            "🔘 أرسل أزرار المنشور، كل زر في سطر:\n"
            "<code>النص | https://الرابط | اللون</code>\n\n"
            "الألوان المتاحة: <code>red</code> أو <code>green</code> أو "
            "<code>blue</code>.\n"
            "مثال:\n"
            "<code>الموقع الرسمي | https://example.com | red</code>\n"
            "<code>انضم لقناة | https://t.me/example | green</code>\n\n"
            "أرسل <b>بدون</b> إذا لم ترغب في إضافة أزرار."
        ),
        "en": (
            "🔘 Send the post buttons, one per line:\n"
            "<code>Label | https://url | colour</code>\n\n"
            "Available colours: <code>red</code>, <code>green</code> or "
            "<code>blue</code>.\n"
            "Example:\n"
            "<code>Official site | https://example.com | red</code>\n"
            "<code>Join channel | https://t.me/example | green</code>\n\n"
            "Send <b>none</b> if you do not want to add buttons."
        ),
    },
    "admin_custom_no_buttons": {
        "ar": "بدون أزرار — نشر الآن",
        "en": "No buttons — publish now",
    },
    "admin_custom_publish_btn": {
        "ar": "🟢 نشر الآن",
        "en": "🟢 Publish now",
    },
    "admin_custom_edit_btn": {
        "ar": "✏️ تعديل",
        "en": "✏️ Edit",
    },
    "admin_custom_done": {
        "ar": "✅ تم نشر المنشور المخصص بنجاح.",
        "en": "✅ The custom post was published successfully.",
    },
    "admin_custom_buttons_saved": {
        "ar": "✅ تم حفظ الأزرار ({count}). راجع المعاينة ثم انشر.",
        "en": "✅ The buttons were saved ({count}). Review the preview then publish.",
    },
    "admin_stats_body": {
        "ar": (
            "📊 <b>إحصاءات المنصة</b>\n\n"
            "👥 المتابعون: {users}\n"
            "🎬 الأعمال المنشورة: {movies}\n"
            "🎞 الحلقات: {episodes}\n"
            "👁 إجمالي المشاهدات: {views}\n"
            "⭐ عدد التقييمات: {ratings}\n"
            "📩 الطلبات: {requests}\n"
            "⚠️ البلاغات: {reports}\n"
            "💎 إجمالي النقاط: {points}"
        ),
        "en": (
            "📊 <b>Platform statistics</b>\n\n"
            "👥 Users: {users}\n"
            "🎬 Published titles: {movies}\n"
            "🎞 Episodes: {episodes}\n"
            "👁 Total views: {views}\n"
            "⭐ Ratings: {ratings}\n"
            "📩 Requests: {requests}\n"
            "⚠️ Reports: {reports}\n"
            "💎 Total points: {points}"
        ),
    },
    "admin_requests_empty": {
        "ar": "لا توجد طلبات واردة.",
        "en": "There are no incoming requests.",
    },
    "admin_requests_list": {
        "ar": "📩 <b>الطلبات الواردة ({count})</b>\n\n{items}",
        "en": "📩 <b>Incoming requests ({count})</b>\n\n{items}",
    },
    "admin_reports_empty": {
        "ar": "لا توجد بلاغات عوطل.",
        "en": "There are no issue reports.",
    },
    "admin_reports_list": {
        "ar": "⚠️ <b>بلاغات الأعطال ({count})</b>\n\n{items}",
        "en": "⚠️ <b>Issue reports ({count})</b>\n\n{items}",
    },
    "admin_backup_done": {
        "ar": "💾 تم إرسال النسخة الاحتياطية إلى حسابك.",
        "en": "💾 The backup was sent to your account.",
    },
    "admin_backup_failed": {
        "ar": "⚠️ فشل إرسال النسخة الاحتياطية: {error}",
        "en": "⚠️ Sending the backup failed: {error}",
    },
    # ----------------------------------------------------------------------
    # قنوات النشر (أفلام / مسلسلات / أنمي) ونوع العمل
    # ----------------------------------------------------------------------
    "admin_btn_channels": {
        "ar": "🎬📺🎌 قنوات النشر",
        "en": "🎬📺🎌 Publish channels",
    },
    "admin_channels_title": {
        "ar": "🎬 <b>قنوات النشر</b>\n\n{lines}\n\n{note}",
        "en": "🎬 <b>Publish channels</b>\n\n{lines}\n\n{note}",
    },
    "admin_channels_note": {
        "ar": (
            "تُضبط هنا قنوات نشر الأفلام والمسلسلات والأنمي، وتُحفظ في قاعدة "
            "البيانات. اضغط على أي قناة لتغيير معرّفها."
        ),
        "en": (
            "Set here the publishing channels for movies, series and anime — saved "
            "in the database. Tap a channel to change its id."
        ),
    },
    "admin_channel_line": {
        "ar": "• {label}: {value}",
        "en": "• {label}: {value}",
    },
    "admin_channel_not_set": {
        "ar": "غير مضبوطة",
        "en": "not set",
    },
    "admin_channel_prompt": {
        "ar": (
            "📡 أرسل معرّف <b>{label}</b>:\n"
            "• رقم القناة (مثل <code>-1001234567890</code>)\n"
            "• أو اسم المستخدم (مثل <code>@CinemaOne_Movies</code>)\n\n"
            "يجب أن يكون البوت مشرفاً في القناة."
        ),
        "en": (
            "📡 Send the id of <b>{label}</b>:\n"
            "• channel id (e.g. <code>-1001234567890</code>)\n"
            "• or username (e.g. <code>@CinemaOne_Movies</code>)\n\n"
            "The bot must be an admin of that channel."
        ),
    },
    "admin_channel_invalid": {
        "ar": (
            "⚠️ تعذّر التحقق من القناة — تأكد من المعرّف ومن أن البوت "
            "مشرف فيها."
        ),
        "en": (
            "⚠️ Could not verify the channel — check the id and make sure the "
            "bot is an admin there."
        ),
    },
    "admin_channel_not_admin": {
        "ar": (
            "⚠️ تنبيه: البوت ليس مشرفاً في هذه القناة — قد يفشل النشر فيها."
        ),
        "en": (
            "⚠️ Warning: the bot is not an admin of this channel — publishing "
            "there may fail."
        ),
    },
    "admin_channel_saved": {
        "ar": "✅ حُفظت {label}: <code>{channel}</code>",
        "en": "✅ Saved {label}: <code>{channel}</code>",
    },
    "admin_publish_target_movie": {
        "ar": "🎬 قناة الأفلام",
        "en": "🎬 Movies channel",
    },
    "admin_publish_target_series": {
        "ar": "📺 قناة المسلسلات",
        "en": "📺 Series channel",
    },
    "admin_publish_target_anime": {
        "ar": "🎌 قناة الأنمي",
        "en": "🎌 Anime channel",
    },
    "admin_publish_choose_channel": {
        "ar": (
            "📡 <b>اختر قناة نشر «{title}»</b>\n\n"
            "الزر يحدّد القناة ونوع العمل (فيلم / مسلسل / أنمي):"
        ),
        "en": (
            "📡 <b>Choose the channel for «{title}»</b>\n\n"
            "The button sets both the channel and the work type "
            "(movie / series / anime):"
        ),
    },
    "admin_publish_choose_channel_all": {
        "ar": (
            "📡 <b>اختر قناة نشر كل الأعمال الجاهزة ({count})</b>\n\n"
            "الزر يحدّد القناة ونوع العمل (فيلم / مسلسل / أنمي):"
        ),
        "en": (
            "📡 <b>Choose the channel for all ready works ({count})</b>\n\n"
            "The button sets both the channel and the work type "
            "(movie / series / anime):"
        ),
    },
    "admin_publish_channel_fallback": {
        "ar": (
            "⚠️ {label} غير مضبوطة — نُشر العمل في القناة الرئيسية. "
            "اضبطها من ⚙️ إعدادات النظام ← 🎬📺🎌 قنوات النشر."
        ),
        "en": (
            "⚠️ {label} is not set — the work was published to the main channel. "
            "Set it in ⚙️ System settings ← 🎬📺🎌 Publish channels."
        ),
    },
    "admin_channel_missing": {
        "ar": (
            "⚠️ لا توجد قناة نشر — اضبط القنوات من ⚙️ إعدادات النظام ← "
            "🎬📺🎌 قنوات النشر."
        ),
        "en": (
            "⚠️ No publishing channel — set them in ⚙️ System settings ← "
            "🎬📺🎌 Publish channels."
        ),
    },
    "admin_published_to": {
        "ar": "✅ نُشر «{title}» في {channel}",
        "en": "✅ «{title}» published to {channel}",
    },
    "admin_work_type_movie": {
        "ar": "فيلم",
        "en": "Movie",
    },
    "admin_work_type_series": {
        "ar": "مسلسل",
        "en": "Series",
    },
    "admin_work_type_anime": {
        "ar": "أنمي",
        "en": "Anime",
    },
    "admin_settings_title": {
        "ar": "⚙️ <b>إعدادات النظام</b>\n\n{lines}",
        "en": "⚙️ <b>System settings</b>\n\n{lines}",
    },
    "admin_settings_line_reports": {
        "ar": "⚠️ تفعيل بلاغات الأعطال: {state}",
        "en": "⚠️ Issue reports enabled: {state}",
    },
    "admin_settings_line_backup": {
        "ar": "💾 النسخ الاحتياطي التلقائي: {state}",
        "en": "💾 Automatic backup: {state}",
    },
    "admin_settings_line_channels": {
        "ar": "🎬📺🎌 قنوات النشر: {count} من 3 مضبوطة",
        "en": "🎬📺🎌 Publish channels: {count} of 3 set",
    },
    "admin_backup_role": {
        "ar": "ℹ️ هذا البوت في وضع الخدمة (backup). عملية النشر متاحة في البوت الأساسي فقط.",
        "en": "ℹ️ This bot runs in backup mode. Publishing is available on the primary bot only.",
    },
    "admin_import_prompt": {
        "ar": (
            "📥 <b>استيراد الحلقات من ملف CSV</b>\n\n"
            "ارفع ملف CSV يحتوي على هذه الأعمدة:\n"
            "<code>code,season,episode,quality,archive_message_id,title</code>\n\n"
            "<b>code</b>: رمز العمل كما هو في قاعدة البيانات\n"
            "<b>archive_message_id</b>: رقم الرسالة داخل قناة الأرشيف\n"
            "<b>season</b>: اختياري — الافتراضي 1\n"
            "<b>episode</b>: اختياري — يُرقَّم تلقائياً إن تُرك فارغاً\n"
            "<b>quality</b>: اختياري — الافتراضي 720p\n\n"
            "استخدم الأمر <b>/codes</b> لعرض رموز الأعمال المنشورة."
        ),
        "en": (
            "📥 <b>Import episodes from a CSV file</b>\n\n"
            "Upload a CSV with these columns:\n"
            "<code>code,season,episode,quality,archive_message_id,title</code>\n\n"
            "<b>code</b>: the work code stored in the database\n"
            "<b>archive_message_id</b>: the message id inside the archive channel\n"
            "<b>season</b>: optional — default 1\n"
            "<b>episode</b>: optional — numbered automatically when empty\n"
            "<b>quality</b>: optional — default 720p\n\n"
            "Use the <b>/codes</b> command to list the codes of published titles."
        ),
    },
    "admin_import_done": {
        "ar": (
            "✅ <b>اكتمل الاستيراد</b>\n\n"
            "أُضيفت {inserted} حلقة\n"
            "تُخطّي {skipped} (مكرّرة)\n"
            "فشل {failed}\n"
            "الأعمال المتأثرة: {movies}\n\n"
            "حدّثت منشورات القناة للأعمال المتأثرة."
        ),
        "en": (
            "✅ <b>Import finished</b>\n\n"
            "Added: {inserted}\n"
            "Skipped (duplicates): {skipped}\n"
            "Failed: {failed}\n"
            "Affected titles: {movies}\n\n"
            "The channel posts of the affected titles were updated."
        ),
    },
    "admin_import_need_file": {
        "ar": "📎 يُرجى إرسال ملف CSV جاهزاً.",
        "en": "📎 Please send a ready CSV file.",
    },
    "admin_codes_title": {
        "ar": "🔑 <b>رموز الأعمال المنشورة ({count})</b>\n\n{items}\n\nاستخدم الرمز مع <code>code</code> في ملف CSV للاستيراد.",
        "en": "🔑 <b>Codes of published titles ({count})</b>\n\n{items}\n\nUse the code in the <code>code</code> column of your CSV file.",
    },
    "admin_update_links_primary_only": {
        "ar": (
            "ℹ️ هذا الأمر يعمل في البوت الأساسي فقط — وهو البوت الذي ينشر "
            "في القنوات ويشير إليه زر المشاهدة."
        ),
        "en": (
            "ℹ️ This command runs on the primary bot only — the one that "
            "publishes to the channels and is linked by the watch button."
        ),
    },
    "admin_update_links_empty": {
        "ar": "📭 لا توجد منشورات محفوظة لتحديث روابطها.",
        "en": "📭 There are no saved posts to update.",
    },
    "admin_update_links_no_username": {
        "ar": "⚠️ تعذّر جلب اسم المستخدم الحالي من getMe.",
        "en": "⚠️ Could not fetch the current bot username via getMe.",
    },
    "admin_update_links_started": {
        "ar": (
            "🔄 <b>جارٍ تحديث روابط {count} منشوراً…</b>\n"
            "🔗 الروابط الجديدة تشير إلى <code>@{username}</code>\n"
            "⏳ قد يستغرق الأمر بعض الوقت (فاصل 0.7 ثانية بين كل منشور)."
        ),
        "en": (
            "🔄 <b>Updating links of {count} post(s)…</b>\n"
            "🔗 New links point to <code>@{username}</code>\n"
            "⏳ This may take a while (0.7s delay between posts)."
        ),
    },
    "admin_update_links_report": {
        "ar": (
            "📊 <b>تقرير تحديث الروابط</b>\n\n"
            "✅ نجح: {ok}\n"
            "❌ فشل: {failed}\n"
            "⏭️ بلا رابط عميق: {skipped}\n"
            "🧮 الإجمالي: {total}\n"
            "🔗 البوت الجديد: <code>@{username}</code>"
        ),
        "en": (
            "📊 <b>Links update report</b>\n\n"
            "✅ succeeded: {ok}\n"
            "❌ failed: {failed}\n"
            "⏭️ no deep link: {skipped}\n"
            "🧮 total: {total}\n"
            "🔗 New bot: <code>@{username}</code>"
        ),
    },
    "admin_update_links_old_bot": {
        "ar": "♻️ البوت القديم في الأزرار: <code>@{old}</code>",
        "en": "♻️ Old bot in the buttons: <code>@{old}</code>",
    },
    "admin_movie_code": {
        "ar": "🔑 رمز العمل: <code>{code}</code> — يُستخدم في ملف CSV للاستيراد.",
        "en": "🔑 Work code: <code>{code}</code> — used in the CSV import file.",
    },
    "admin_tv_notice": {
        "ar": "📺 مسلسل — يُنصح بإضافة الحلقات قبل النشر.",
        "en": "📺 Series — it is recommended to add the episodes before publishing.",
    },

    # =======================================================================
    # أخطاء عامة
    # =======================================================================
    "error_generic": {
        "ar": "⚠️ حدث خطأ غير متوقع. يرجى المحاولة مرة أخرى لاحقاً.",
        "en": "⚠️ An unexpected error occurred. Please try again later.",
    },
    "error_not_found": {
        "ar": "🔎 لم يُعثر على العنصر المطلوب.",
        "en": "🔎 The requested item was not found.",
    },
    "error_expired_session": {
        "ar": "⌛ انتهت صلاحية هذه العملية. يُرجى إعادة البدء.",
        "en": "⌛ This operation expired. Please start again.",
    },
    "error_media_only": {
        "ar": "📎 يُرجى إرسال الفيديو أو ملف الوسائط.",
        "en": "📎 Please send a video or a media file.",
    },
    # ----------------------------------------------------------------------
    # الحماية والحذف التلقائي
    # ----------------------------------------------------------------------
    "media_forward_note": {
        "ar": (
            "📌 ملاحظة: التحويل مسموح حالياً؛ قم بتحويل الفيلم أو الحلقة إلى "
            "رسائلك المحفوظة (Saved Messages) أو أي محادثة أخرى للاحتفاظ بها "
            "ومشاهدتها متى شئت 🎬"
        ),
        "en": (
            "📌 Note: forwarding is currently allowed — forward the movie or "
            "episode to your Saved Messages or any other chat to keep it and "
            "watch it whenever you like 🎬"
        ),
    },
    "media_protection_note": {
        "ar": (
            "🔒 ملاحظة: هذه النسخة محميّة — لا يمكن تحويلها أو حفظها، "
            "وسيُحذف الفيديو تلقائياً بعد {duration} لحماية القناة 🎬"
        ),
        "en": (
            "🔒 Note: this copy is protected — it cannot be forwarded or saved, "
            "and the video will be deleted automatically after {duration} to "
            "protect the channel 🎬"
        ),
    },
    "media_delete_warning": {
        "ar": (
            "⏳ تنبيه: سيُحذف هذا الفيديو تلقائياً من البوت بعد {duration} "
            "لحماية القناة من الحظر! قم بتحويله الآن إلى رسائلك المحفوظة "
            "(Saved Messages) لتتمكن من مشاهدته في أي وقت 🎬"
        ),
        "en": (
            "⏳ Notice: this video will be deleted automatically from the bot "
            "after {duration} to protect the channel from being banned! Please "
            "forward it now to your Saved Messages so you can watch it anytime 🎬"
        ),
    },
    "admin_btn_tgl_protection": {
        "ar": "🔒 الحماية والحذف التلقائي (تشغيل/إيقاف)",
        "en": "🔒 Protection & auto-delete (on/off)",
    },
    "admin_protection_state": {
        "ar": "🔒 الحماية والحذف التلقائي: {state}",
        "en": "🔒 Protection & auto-delete: {state}",
    },
    "admin_btn_delete_after": {
        "ar": "⏱ مدة حذف الفيديو بعد الإرسال",
        "en": "⏱ Video auto-delete duration",
    },
    "admin_delete_after_state": {
        "ar": "⏱ الحذف التلقائي للفيديو ورسالة التنبيه بعد: {duration}",
        "en": "⏱ Auto-delete of video & notice after: {duration}",
    },
    "admin_delete_after_title": {
        "ar": "⏱ <b>مدة حذف الفيديو بعد الإرسال</b>\n\n{lines}",
        "en": "⏱ <b>Video auto-delete duration</b>\n\n{lines}",
    },
    "admin_delete_after_option": {
        "ar": "{minutes} دقيقة",
        "en": "{minutes} min",
    },
    "admin_delete_after_current": {
        "ar": "• المدة الحالية: <b>{duration}</b>",
        "en": "• Current: <b>{duration}</b>",
    },
    "admin_delete_after_note": {
        "ar": (
            "تُحذف رسالة الفيديو ورسالة التنبيه من محادثة المستخدم بعد "
            "المدة المحدَّدة، مع بقاء التحويل إلى «رسائلك المحفوظة» متاحاً."
        ),
        "en": (
            "The video message and the notice message are deleted from the "
            "user's chat after the selected duration, while forwarding to "
            "Saved Messages stays available."
        ),
    },
    "admin_delete_after_saved": {
        "ar": "✅ تم ضبط مدة الحذف التلقائي على {duration}",
        "en": "✅ Auto-delete duration set to {duration}",
    },
    "reply_placeholder": {
        "ar": "اكتب رسالتك أو اختر من الأزرار…",
        "en": "Type a message or pick a button…",
    },
    "ai_suggest_header": {
        "ar": "🎬 <b>أعمال مقترحة من أرشيف القناة</b>",
        "en": "🎬 <b>Suggested titles from the channel archive</b>",
    },
    "error_banned": {
        "ar": "🚫 تم تقييد حسابك. يرجى التواصل مع الإدارة.",
        "en": "🚫 Your account has been restricted. Please contact the management.",
    },

    # =======================================================================
    # تصفّح المسلسلات: المواسم والتنقل بين الحلقات
    # =======================================================================
    "season_reply_title": {
        "ar": "🗂 الموسم {season}",
        "en": "🗂 Season {season}",
    },
    "btn_prev_episode": {
        "ar": "⬅️ الحلقة السابقة",
        "en": "⬅️ Previous episode",
    },
    "btn_next_episode": {
        "ar": "الحلقة التالية ➡️",
        "en": "Next episode ➡️",
    },
    "series_seasons_header": {
        "ar": "🗂 <b>مواسم «{title}»</b>\nاختر الموسم لبدء المشاهدة.",
        "en": "🗂 <b>Seasons of “{title}”</b>\nChoose a season to start watching.",
    },
    "series_seasons_empty": {
        "ar": "لا توجد مواسم متاحة لهذا المسلسل حتى الآن.",
        "en": "No seasons are available for this series yet.",
    },
    "series_episodes_header": {
        "ar": "🗂 <b>«{title}» — الموسم {season}</b>\nاختر الحلقة لبدء المشاهدة.",
        "en": "🗂 <b>“{title}” — Season {season}</b>\nChoose an episode to start watching.",
    },
    "series_info_header": {
        "ar": "ℹ️ <b>معلومات العمل</b>",
        "en": "ℹ️ <b>Work information</b>",
    },
    "admin_primary_only": {
        "ar": "🔒 لوحة الأدمن متاحة على البوت الرسمي فقط.",
        "en": "🔒 The admin panel is available on the primary bot only.",
    },
    "series_episode_now": {
        "ar": "🗂 {season} · ▶️ الحلقة {episode}",
        "en": "🗂 {season} · ▶️ Episode {episode}",
    },
    "series_episode_unavailable": {
        "ar": "⚠️ هذه الحلقة غير متاحة حالياً.",
        "en": "⚠️ This episode is not available right now.",
    },

    # =======================================================================
    # لوحة الأدمن: إضافة مسلسل جديد ورفع حلقاته بالترتيب
    # =======================================================================
    "admin_btn_add_series": {
        "ar": "📺 إضافة مسلسل جديد",
        "en": "📺 Add a new series",
    },
    "admin_series_search_prompt": {
        "ar": (
            "📺 <b>إضافة مسلسل جديد</b>\n"
            "اكتب اسم المسلسل (عربي أو إنجليزي أو IMDb) وسيُبحث عنه في TMDB، "
            "ثم اختر النتيجة الصحيحة لتبدأ برفع الحلقات بالترتيب."
        ),
        "en": (
            "📺 <b>Add a new series</b>\n"
            "Write the series name (Arabic, English, or IMDb) and it will be "
            "searched on TMDB, then pick the right result to start uploading "
            "episodes in order."
        ),
    },
    "admin_series_search_empty": {
        "ar": "🔍 لم يُعثر على مسلسل بهذا الاسم. جرّب اسماً آخر أو معرّف IMDb.",
        "en": "🔍 No series matched this name. Try another title or an IMDb id.",
    },
    "admin_series_search_results": {
        "ar": "🔍 <b>النتائج ({count})</b>\nاختر المسلسل الصحيح:",
        "en": "🔍 <b>Results ({count})</b>\nChoose the right series:",
    },
    "admin_series_picked": {
        "ar": (
            "📺 <b>{title}</b> ({year})\n"
            "🗂 الموسم الحالي: {season}\n"
            "أرسل حلقات المسلسل بالترتيب (فيديو أو إعادة توجيه)، "
            "وستُحفظ في قناة الأرشيف تلقائياً."
        ),
        "en": (
            "📺 <b>{title}</b> ({year})\n"
            "🗂 Current season: {season}\n"
            "Send the episodes in order (video or forward); they are copied "
            "to the archive channel automatically."
        ),
    },
    "admin_series_episode_saved": {
        "ar": "✅ تم حفظ الموسم {season} - الحلقة {episode} (أرسل التالية أو اضغط نشر)",
        "en": "✅ Season {season} - Episode {episode} saved (send the next one or press publish)",
    },
    "admin_series_season_now": {
        "ar": "🗂 الموسم الحالي: {season} — أرسل الحلقات بالترتيب.",
        "en": "🗂 Current season: {season} — send the episodes in order.",
    },
    "admin_series_next_season": {
        "ar": "➕ الانتقال للموسم التالي",
        "en": "➕ Next season",
    },
    "admin_series_prev_season": {
        "ar": "➖ العودة للموسم السابق",
        "en": "➖ Previous season",
    },
    "admin_series_finish_publish": {
        "ar": "✅ إنهاء ونشر المسلسل في القناة",
        "en": "✅ Finish and publish the series",
    },
    "admin_series_published": {
        "ar": "✅ تم نشر المسلسل «{title}» في القناة.",
        "en": "✅ The series “{title}” was published to the channel.",
    },
    "admin_series_no_episodes": {
        "ar": "⚠️ لم تُرفع أي حلقة بعد، فلا يمكن نشر المسلسل.",
        "en": "⚠️ No episode was uploaded yet, so the series cannot be published.",
    },
    "admin_series_media_only": {
        "ar": "⚠️ أرسل ملف فيديو (أو أعد توجيهه) لحفظه كحلقة.",
        "en": "⚠️ Send a video file (or forward one) to store it as an episode.",
    },

    # =======================================================================
    # وضع تجهيز الحلقات (معاينة واحدة تتحدّث + أزرار التحكّم)
    # =======================================================================
    "admin_prep_header": {
        "ar": "🎬 <b>{title}</b>",
        "en": "🎬 <b>{title}</b>",
    },
    "admin_prep_hint": {
        "ar": (
            "أرسل الحلقات بالترتيب (فيديو أو إعادة توجيه) — كل حلقة تُضاف "
            "إلى هذه المعاينة فوراً، والحلقات بلا أرقام تُرقَّم تلقائياً "
            "حسب ترتيب الإرسال."
        ),
        "en": (
            "Send the episodes in order (video or forward) — every episode "
            "shows up in this preview right away, and episodes without "
            "numbers are numbered automatically by send order."
        ),
    },
    "admin_prep_current_season_line": {
        "ar": "📂 الموسم الحالي: {season}",
        "en": "📂 Current season: {season}",
    },
    "admin_prep_empty": {
        "ar": "لم تُضف أي حلقة بعد.",
        "en": "No episode added yet.",
    },
    "admin_prep_season_line": {
        "ar": "🗂 الموسم {season}: {episodes}",
        "en": "🗂 Season {season}: {episodes}",
    },
    "admin_prep_episode_btn": {
        "ar": "الحلقة {number}",
        "en": "Episode {number}",
    },
    "admin_prep_episode_auto": {
        "ar": "✅ {number}",
        "en": "✅ {number}",
    },
    "admin_prep_episode_manual": {
        "ar": "✏️ {number}",
        "en": "✏️ {number}",
    },
    "admin_prep_total": {
        "ar": "📊 الإجمالي: {count} حلقة",
        "en": "📊 Total: {count} episodes",
    },
    "admin_prep_current_season_btn": {
        "ar": "📂 الموسم الحالي: {season} (تغيير)",
        "en": "📂 Current season: {season} (change)",
    },
    "admin_prep_season_btn": {
        "ar": "🗂 الموسم {season}",
        "en": "🗂 Season {season}",
    },
    "admin_prep_season_picker_title": {
        "ar": "🗂 <b>اختر الموسم</b> — الحلقات الجديدة ستُحفظ فيه.",
        "en": "🗂 <b>Pick a season</b> — new episodes will be saved in it.",
    },
    "admin_prep_delete_last_btn": {
        "ar": "🗑️ حذف آخر حلقة",
        "en": "🗑️ Delete the last episode",
    },
    "admin_prep_edit_number_btn": {
        "ar": "✏️ تعديل رقم حلقة",
        "en": "✏️ Edit an episode number",
    },
    "admin_prep_finish_publish_btn": {
        "ar": "✅ إنهاء ونشر",
        "en": "✅ Finish and publish",
    },
    "admin_prep_finish_save_btn": {
        "ar": "✅ حفظ الحلقات",
        "en": "✅ Save episodes",
    },
    "admin_prep_pick_episode_title": {
        "ar": "✏️ <b>اختر الحلقة</b> التي تريد تعديل رقمها:",
        "en": "✏️ <b>Pick the episode</b> whose number you want to change:",
    },
    "admin_prep_edit_prompt": {
        "ar": "✏️ أرسل رقم الحلقة الجديد (رقم أكبر من صفر).",
        "en": "✏️ Send the new episode number (a number greater than zero).",
    },
    "admin_prep_edit_done": {
        "ar": "✅ تم تعديل رقم الحلقة إلى {number}.",
        "en": "✅ The episode number was changed to {number}.",
    },
    "admin_prep_edit_conflict": {
        "ar": "⚠️ الحلقة {number} موجودة في هذا الموسم — اختر رقماً آخر.",
        "en": "⚠️ Episode {number} already exists in this season — pick another number.",
    },
    "admin_prep_edit_invalid": {
        "ar": "⚠️ أرسل رقماً صحيحاً (1 أو أكثر).",
        "en": "⚠️ Send a valid number (1 or more).",
    },
    "admin_prep_deleted": {
        "ar": "🗑️ تم حذف {title}.",
        "en": "🗑️ {title} was deleted.",
    },
    "admin_prep_delete_none": {
        "ar": "ℹ️ لا توجد حلقة لحذفها.",
        "en": "ℹ️ There is no episode to delete.",
    },
    "admin_prep_published": {
        "ar": (
            "✅ <b>تم نشر البوستر في القناة</b> — الحلقات مرتبطة بالمنشور.\n"
            "لن يُنشر بوستر جديد لهذا العمل إلا بطلب صريح."
        ),
        "en": (
            "✅ <b>The poster was published to the channel</b> — the episodes "
            "are linked to that post.\nNo new poster will be published for "
            "this title unless you ask for it."
        ),
    },
    "admin_prep_already_published": {
        "ar": (
            "ℹ️ هذا العمل منشور بالفعل — تم تحديث المنشور الأصلي بدل "
            "نشر بوستر جديد."
        ),
        "en": (
            "ℹ️ This title is already published — the original post was "
            "updated instead of publishing a new poster."
        ),
    },
    "admin_prep_saved": {
        "ar": "✅ تم حفظ {count} حلقة وتحديث المنشور الأصلي في القناة.",
        "en": "✅ {count} episode(s) saved and the original channel post updated.",
    },
    "admin_prep_cancel_btn": {
        "ar": "❌ إلغاء",
        "en": "❌ Cancel",
    },
    "admin_prep_back_btn": {
        "ar": "🔙 رجوع",
        "en": "🔙 Back",
    },

    # ==========================================================================
    # النشر التلقائي (اليوزربوت) وقائمة المراجعة اليدوية
    # ==========================================================================
    "auto_publish_published": {
        "ar": (
            "✅ <b>نُشر تلقائياً</b>\n"
            "🎬 {title} ({year})\n"
            "🔗 {link}"
        ),
        "en": (
            "✅ <b>Published automatically</b>\n"
            "🎬 {title} ({year})\n"
            "🔗 {link}"
        ),
    },
    "auto_publish_duplicate": {
        "ar": (
            "⚠️ <b>منشور مسبقاً — تم التخطّي</b>\n"
            "🎬 {title} ({year})\n"
            "أُضيف الملف كحلقة على العمل المنشور بلا منشور جديد.\n"
            "🔗 {link}"
        ),
        "en": (
            "⚠️ <b>Already published — skipped</b>\n"
            "🎬 {title} ({year})\n"
            "The file was attached as an episode to the published work; "
            "no new post was made.\n"
            "🔗 {link}"
        ),
    },
    "auto_publish_failed": {
        "ar": (
            "❌ <b>فشل النشر التلقائي</b>\n"
            "🎬 {title}\n"
            "الخطأ: {error}\n"
            "العمل محفوظ في القاعدة — يمكن نشره من لوحة الأدمن."
        ),
        "en": (
            "❌ <b>Auto-publish failed</b>\n"
            "🎬 {title}\n"
            "Error: {error}\n"
            "The work is saved in the database and can be published "
            "from the admin panel."
        ),
    },
    "auto_review_alert": {
        "ar": (
            "🕓 <b>مراجعة يدوية مطلوبة</b>\n"
            "لم يُعثر على تطابق تلقائي لهذا الملف:\n"
            "🎬 الاسم: <code>{title}</code>\n"
            "📅 السنة: {year}\n"
            "📁 الملف: <code>{file}</code>\n"
            "💾 الحجم: {size} MB\n"
            "ℹ️ السبب: {note}\n"
            "رقم العنصر: <code>{item}</code> — بانتظار المراجعة: {pending}\n"
            "للنشر اليدوي: <code>/autopublish {item} &lt;اسم الفيلم&gt;</code>"
        ),
        "en": (
            "🕓 <b>Manual review required</b>\n"
            "No automatic match was found for this file:\n"
            "🎬 Title: <code>{title}</code>\n"
            "📅 Year: {year}\n"
            "📁 File: <code>{file}</code>\n"
            "💾 Size: {size} MB\n"
            "ℹ️ Reason: {note}\n"
            "Item id: <code>{item}</code> — pending: {pending}\n"
            "Manual publish: <code>/autopublish {item} &lt;title&gt;</code>"
        ),
    },
    "autolist_title": {
        "ar": "🕓 <b>قائمة المراجعة اليدوية</b> — {count} عنصر",
        "en": "🕓 <b>Manual review queue</b> — {count} item(s)",
    },
    "autolist_item": {
        "ar": "• <code>#{id}</code> — {title} ({year})\n   📁 {file}",
        "en": "• <code>#{id}</code> — {title} ({year})\n   📁 {file}",
    },
    "autolist_empty": {
        "ar": "✅ لا توجد عناصر في قائمة المراجعة اليدوية.",
        "en": "✅ The manual review queue is empty.",
    },
    "autolist_hint": {
        "ar": "للنشر: <code>/autopublish &lt;الرقم&gt; &lt;اسم الفيلم&gt;</code>",
        "en": "To publish: <code>/autopublish &lt;id&gt; &lt;title&gt;</code>",
    },
    "auto_cmd_usage": {
        "ar": (
            "⚠️ الاستعمال: <code>/autopublish &lt;الرقم&gt; [اسم الفيلم]</code>\n"
            "مثال: <code>/autopublish 12 Interstellar</code>"
        ),
        "en": (
            "⚠️ Usage: <code>/autopublish &lt;id&gt; [title]</code>\n"
            "Example: <code>/autopublish 12 Interstellar</code>"
        ),
    },
    "auto_item_missing": {
        "ar": "⚠️ لا يوجد عنصر بهذا الرقم في قائمة المراجعة (أو نُشر مسبقاً).",
        "en": "⚠️ No such item in the review queue (or it was already published).",
    },
}


# ---------------------------------------------------------------------------
# صياغة المدد (تُستعمل في رسالة تنبيه الحذف ولوحة الأدمن)
# ---------------------------------------------------------------------------
def _arabic_count(count: int, one: str, two: str, few: str, many: str) -> str:
    """
    صياغة العدد العربي الصحيح (تثنية/جمع/تمييز مفرد منصوب).

        1      -> «واحدة»      (دقيقة واحدة)
        2      -> «اثنتان»     (دقيقتان)
        3 - 10 -> جمع          (3 دقائق)
        11+    -> مفرد منصوب   (15 دقيقة)
    """
    if count == 1:
        return one
    if count == 2:
        return two
    if 3 <= count <= 10:
        return f"{count} {few}"
    return f"{count} {many}"


def format_delete_duration(seconds: int, lang: str = DEFAULT_LANGUAGE) -> str:
    """
    صياغة مدة الحذف بصيغة سليمة («دقيقة واحدة»، «دقيقتان»، «5 دقائق»…).

    تُستعمل في رسالة التنبيه التي تُرسل للمستخدم بعد استلام الفيديو،
    وفي لوحة إعدادات النظام.
    """
    seconds = max(0, int(seconds or 0))
    if seconds == 0:
        return "فوراً" if normalize_language(lang) == "ar" else "immediately"

    minutes, remainder = divmod(seconds, 60)

    if minutes == 0 or remainder:
        # أقل من دقيقة، أو مدة غير منتهية بالدقيقة -> تُعرض بالثواني
        if normalize_language(lang) == "ar":
            return _arabic_count(seconds, "ثانية واحدة", "ثانيتان", "ثوانٍ", "ثانية")
        return "1 second" if seconds == 1 else f"{seconds} seconds"

    if minutes < 60:
        if normalize_language(lang) == "ar":
            return _arabic_count(minutes, "دقيقة واحدة", "دقيقتان", "دقائق", "دقيقة")
        return "1 minute" if minutes == 1 else f"{minutes} minutes"

    hours, rest = divmod(minutes, 60)
    if rest == 0:
        if normalize_language(lang) == "ar":
            return _arabic_count(hours, "ساعة واحدة", "ساعتان", "ساعات", "ساعة")
        return "1 hour" if hours == 1 else f"{hours} hours"

    if normalize_language(lang) == "ar":
        return _arabic_count(minutes, "دقيقة واحدة", "دقيقتان", "دقائق", "دقيقة")
    return "1 minute" if minutes == 1 else f"{minutes} minutes"


# ---------------------------------------------------------------------------
# دوال الترجمة
# ---------------------------------------------------------------------------
def normalize_language(lang: str | None) -> str:
    """توحيد رمز اللغة وإرجاع قيمة مدعومة (ar أو en)."""
    if not lang:
        return DEFAULT_LANGUAGE
    code = lang.strip().lower()[:2]
    return code if code in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


class _SafeDict(dict):
    """
    قاموس بديل آمن في دالة الترجمة.

    عند غياب مفتاح لا يرمي استثناءً بل يبقي العنصر كما هو ({name}).
    كما أنه لا يعيد معالجة الأقواس داخل القيم المستبدَلة — وهو ضروري لأن
    إجابات المساعد الذكي قد تحتوي على أقواس مثل {title}.
    """

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def escape_html(text: str) -> str:
    """
    تهريب رموز HTML في نص قادم من مصدر خارجي (إجابة المساعد الذكي).

    يمنع كسر تنسيق الرسالة أو حقن وسوم في تيليجرام.
    """
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def clean_ai_text(text: str) -> str:
    """
    تنظيف إجابة المساعد الذكي لتُعرض بشكل صحيح في تيليجرام.

    يزيل علامات Markdown (النجمة المزدوجة والنجمة والـ # والشرطات
    والعلامات الناعمة) ثم يهرّب رموز HTML، لأن تيليجرام لا يفهم
    Markdown ويكسر النص الخام عند وجود رموز HTML.
    """
    cleaned = (text or "").strip()
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", cleaned)
    cleaned = re.sub(r"^\s{0,3}#{1,6}\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*[-*]\s+", "• ", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.replace("`", "")
    return escape_html(cleaned)


def tr(key: str, lang: str | None = DEFAULT_LANGUAGE, **kwargs: Any) -> str:
    """
    جلب النص المترجَم حسب المفتاح واللغة، مع دعم الاستبدال النصي.

    المعاملات:
        key  — مفتاح النص داخل القاموس TEXT.
        lang — رمز اللغة ("ar" أو "en").
        **kwargs — قيم تُستبدل داخل النص عبر {name}.
    """
    entry = TEXT.get(key)
    if not entry:
        # نص احتياطي واضح بدل انهيار التطبيق
        return key
    text = entry.get(normalize_language(lang)) or entry.get(DEFAULT_LANGUAGE) or key
    if kwargs:
        try:
            text = text.format_map(_SafeDict(kwargs))
        except (KeyError, IndexError, ValueError):
            # لا يُسقط النص بسبب قيمة مفقودة
            pass
    return text


def channel_name(lang: str | None = DEFAULT_LANGUAGE) -> str:
    """اسم القناة بحسب لغة المستخدم."""
    return CHANNEL_NAME_AR if normalize_language(lang) == "ar" else CHANNEL_NAME_EN


def rank_name(watches: int, lang: str | None = DEFAULT_LANGUAGE) -> str:
    """تحديد رتبة المتابع وفق عدد المشاهدات."""
    if watches >= 25:
        key = "rank_ambassador"
    elif watches >= 10:
        key = "rank_critic"
    elif watches >= 3:
        key = "rank_lover"
    else:
        key = "rank_new"
    return tr(key, lang)


def rank_next_threshold(watches: int) -> int:
    """عدد المشاهدات المتبقية للترقية إلى الرتبة التالية (0 عند بلوغ القمة)."""
    if watches >= 25:
        return 0
    if watches >= 10:
        return 25 - watches
    if watches >= 3:
        return 10 - watches
    return 3 - watches
