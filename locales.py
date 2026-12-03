"""
locales.py — طبقة النصوص والترجمة (Localization Layer)
=======================================================
جميع النصوص والأزرار وكلمات واجهة المستخدم موجودة في هذا الملف فقط،
ولا يُثبَّت أي نص داخل أي وحدة أخرى. دعم لغتين:

    * "ar" — العربية الفصحى الرسمية (خالية تماماً من العامية)
    * "en" — English

طريقة الاستخدام:

    from locales import tr
    tr("btn_random", lang)          # -> "🎲 ماذا أشاهد اليوم؟"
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
    "catalog": ("🎬 تصفح الأفلام", "🎬 Browse movies"),
    "series": ("📺 المسلسلات", "📺 TV series"),
    "search": ("🔍 البحث", "🔍 Search"),
    "vip": ("💎 باقات VIP", "💎 VIP plans"),
    "invite": ("👥 ادعُ أصدقاءك", "👥 Invite friends"),
    "profile": ("👤 حسابي", "👤 My account"),
    "home": ("🏠 الرئيسية", "🏠 Home"),
    "help": ("❓ المساعدة", "❓ Help"),
    "lang": ("🌐 اللغة", "🌐 Language"),
}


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
            "لجمع النقاط والحصول على تصريح مشاهدة مجاني!"
        ),
        "en": (
            "🎁 You joined through a friend's invite! Your friend was credited "
            "{points} bonus points for inviting you. You can also invite your own "
            "friends from the (Invite your friends) section to collect points "
            "and get a free watch pass!"
        ),
    },
    "welcome_back": {
        "ar": "👋 مرحباً بعودتك إلى {channel}.",
        "en": "👋 Welcome back to {channel}.",
    },
    "btn_random": {
        "ar": "🎲 ماذا أشاهد اليوم؟",
        "en": "🎲 What should I watch today?",
    },
    "btn_continue": {
        "ar": "▶️ أكمل المشاهدة",
        "en": "▶️ Continue watching",
    },
    "btn_catalog": {
        "ar": "🎬 تصفح الأعمال",
        "en": "🎬 Browse catalog",
    },
    "btn_search": {
        "ar": "🔍 بحث فوري",
        "en": "🔍 Instant search",
    },
    "btn_my_list": {
        "ar": "🔖 قائمتي",
        "en": "🔖 My list",
    },
    "btn_request": {
        "ar": "📩 اطلب فيلم أو مسلسل",
        "en": "📩 Request a movie or series",
    },
    "btn_profile": {
        "ar": "👤 حسابي",
        "en": "👤 My account",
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
    "btn_add_list": {"ar": "🔖 أضف لقائمتي", "en": "🔖 Add to my list"},
    "btn_remove_list": {"ar": "✅ في قائمتك", "en": "✅ In your list"},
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
            "👥 عدد الدعوات: {referrals}\n"
            "🔐 تصريح المشاهدة: {pass_status}\n"
            "👑 العضوية VIP: {vip_status}"
        ),
        "en": (
            "👤 <b>Your account on {channel}</b>\n\n"
            "🆔 ID: <code>{user_id}</code>\n"
            "🌍 Language: {language}\n"
            "💎 Balance: {points} points\n"
            "🎞 Watches: {watches}\n"
            "🏅 Rank: {rank}\n"
            "👥 Invites: {referrals}\n"
            "🔐 Watch pass: {pass_status}\n"
            "👑 VIP status: {vip_status}"
        ),
    },
    "pass_status_active": {
        "ar": "فعّال حتى {date}",
        "en": "Active until {date}",
    },
    "pass_status_none": {
        "ar": "غير فعّال",
        "en": "Not active",
    },
    "vip_status_active": {
        "ar": "عضو VIP حتى {date}",
        "en": "VIP member until {date}",
    },
    "vip_status_none": {
        "ar": "غير مشترك",
        "en": "Not subscribed",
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
            "تُضاف {points} نقطة إلى رصيدك، ويمكنك تحويل النقاط إلى تصريح "
            "مشاهدة.\n\n"
            "<code>{link}</code>"
        ),
        "en": (
            "📤 <b>Invite your friends</b>\n\n"
            "Share this link with your friends. Every friend who signs up "
            "through it adds {points} points to your balance, and points can "
            "be exchanged for a watch pass.\n\n"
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
    "pass_title": {
        "ar": "🔐 تصريح مشاهدة مطلوب",
        "en": "🔐 A watch pass is required",
    },
    "pass_body": {
        "ar": (
            "هذا العمل يتطلّب المرور برابط الاختصار المربح أو استبدال نقاطك. "
            "اختر طريقة واحدة:\n\n"
            "• <b>الرابط:</b> افتح رابط الاختصار مرة واحدة لتحصل على المشاهدة "
            "(تُحتسب من مشاهداتك المجانية اليومية).\n"
            "• <b>النقاط:</b> استبدل {points} نقطة من رصيدك مقابل تصريح "
            "مشاهدة مدتها {hours} ساعة."
        ),
        "en": (
            "This title requires passing the monetized short link or spending "
            "points. Choose one method:\n\n"
            "• <b>Link:</b> open the shortened link once to unlock the view "
            "(counted from your daily free views).\n"
            "• <b>Points:</b> exchange {points} points from your balance for a "
            "watch pass valid for {hours} hours."
        ),
    },
    "pass_option_link": {
        "ar": "🔗 فتح رابط الاختصار (مجاناً)",
        "en": "🔗 Open the shortened link (free)",
    },
    "pass_option_points": {
        "ar": "💎 استخدم {points} نقطة",
        "en": "💎 Spend {points} points",
    },
    "pass_granted": {
        "ar": "✅ تم منحك تصريح مشاهدة صالح لمدة {hours} ساعة. يُرجى المتابعة الآن.",
        "en": "✅ A watch pass was granted for {hours} hours. Please continue now.",
    },
    "not_enough_points": {
        "ar": "💎 رصيدك {balance} نقطة، والمطلوب {needed} نقطة. ادعُ أصدقاءك لزيادة رصيدك.",
        "en": "💎 Your balance is {balance} points and {needed} are required. Invite friends to increase your balance.",
    },
    "link_visited": {
        "ar": "✅ شكراً لك، تم تسجيل فتح الرابط. اضغط «المتابعة» للمشاهدة.",
        "en": "✅ Thank you, the link visit was recorded. Press “Continue” to watch.",
    },
    "link_missing": {
        "ar": "⚠️ لم يُضبط رابط الاختصار بعد. يرجى مراجعة الإدارة.",
        "en": "⚠️ The shortened link is not configured yet. Please contact the management.",
    },
    "btn_continue_watch": {
        "ar": "▶️ المتابعة",
        "en": "▶️ Continue",
    },
    "vip_pass_active": {
        "ar": "👑 أنت عضو VIP؛ لا يلزم تصريح مشاهدة.",
        "en": "👑 You are a VIP member; no watch pass is required.",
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
        "ar": "📥 إضافة حلقات لعمل منشور",
        "en": "📥 Add episodes to a published title",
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
    "admin_btn_vip": {
        "ar": "👑 منح عضوية VIP",
        "en": "👑 Grant VIP membership",
    },
    "admin_btn_backup": {
        "ar": "💾 نسخة احتياطية الآن",
        "en": "💾 Backup now",
    },
    "admin_btn_shortener": {
        "ar": "🔗 اختصار الروابط: {state}",
        "en": "🔗 Link shortener: {state}",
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
            "👑 أعضاء VIP: {vips}\n"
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
            "👑 VIP members: {vips}\n"
            "💎 Total points: {points}"
        ),
    },
    "admin_vip_prompt": {
        "ar": "👑 أرسل رقم المستخدم ومدة العضوية بالأيام (مثال: <code>123456789 30</code>):",
        "en": "👑 Send the user id and the membership duration in days (example: <code>123456789 30</code>):",
    },
    "admin_vip_done": {
        "ar": "👑 تم منح عضوية VIP للمستخدم {user_id} حتى {date}.",
        "en": "👑 VIP membership was granted to user {user_id} until {date}.",
    },
    "admin_vip_user_not_found": {
        "ar": "🔎 لم يُعثر على مستخدم بهذا المعرّف.",
        "en": "🔎 No user was found with this id.",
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
    "admin_settings_title": {
        "ar": "⚙️ <b>إعدادات النظام</b>\n\n{lines}",
        "en": "⚙️ <b>System settings</b>\n\n{lines}",
    },
    "admin_settings_line_shortener": {
        "ar": "🔗 نظام اختصار الروابط: {state}",
        "en": "🔗 Link shortener system: {state}",
    },
    "admin_settings_line_reports": {
        "ar": "⚠️ تفعيل بلاغات الأعطال: {state}",
        "en": "⚠️ Issue reports enabled: {state}",
    },
    "admin_settings_line_backup": {
        "ar": "💾 النسخ الاحتياطي التلقائي: {state}",
        "en": "💾 Automatic backup: {state}",
    },
    "admin_settings_line_pass_hours": {
        "ar": "⏳ مدة تصريح المشاهدة: {hours} ساعة",
        "en": "⏳ Watch pass duration: {hours} hours",
    },
    "admin_settings_line_points": {
        "ar": "💎 نقاط فتح التصريح: {points}",
        "en": "💎 Points to unlock a pass: {points}",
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
    "admin_btn_tgl_protection": {
        "ar": "🔒 الحماية والحذف التلقائي (تشغيل/إيقاف)",
        "en": "🔒 Protection & auto-delete (on/off)",
    },
    "admin_protection_state": {
        "ar": "🔒 الحماية والحذف التلقائي: {state}",
        "en": "🔒 Protection & auto-delete: {state}",
    },
    "reply_placeholder": {
        "ar": "اكتب رسالتك أو اختر من الأزرار…",
        "en": "Type a message or pick a button…",
    },
    "premium_price_usd": {
        "ar": "💵 \u0024{amount}",
        "en": "💵 \u0024{amount}",
    },
    "admin_btn_set_price_weekly_usd": {
        "ar": "💵 سعر الباقة الأسبوعي بالدولار",
        "en": "💵 Weekly price (USD)",
    },
    "admin_btn_set_price_monthly_usd": {
        "ar": "💵 سعر الباقة الشهري بالدولار",
        "en": "💵 Monthly price (USD)",
    },
    "admin_btn_set_price_usd": {
        "ar": "💵 سعر الباقة بالدولار",
        "en": "💵 Plan price in USD",
    },
    "admin_money_prompt_usd": {
        "ar": (
            "أرسل السعر بالدولار كرقم واحد "
            "(مثال: <code>1</code> للأسبوعي أو <code>3</code> للشهري)."
        ),
        "en": (
            "Send the price in USD as a single number "
            "(e.g. <code>1</code> for the weekly plan or <code>3</code> for monthly)."
        ),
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
    # نظام الاشتراكات والربح (Freemium + VIP)
    # =======================================================================
    "premium_title": {
        "ar": "💎 <b>عضوية VIP</b> | Cinema One",
        "en": "💎 <b>VIP membership</b> | Cinema One",
    },
    "premium_vip_active": {
        "ar": "✅ عضويتك VIP سارية حتى <b>{date}</b>.",
        "en": "✅ Your VIP membership is active until <b>{date}</b>.",
    },
    "premium_vip_features": {
        "ar": (
            "⭐ مشاهدة وتحميل فوري بضغطة واحدة\n"
            "🚫 بلا روابط مختصرة\n"
            "♾️ بلا حدود يومية للمشاهدات\n"
            "⚡ أولوية في طلب الأفلام"
        ),
        "en": (
            "⭐ Instant one-tap watching and downloading\n"
            "🚫 No shortened links\n"
            "♾️ No daily viewing limits\n"
            "⚡ Priority in movie requests"
        ),
    },
    "premium_plans_title": {
        "ar": "🎬 <b>اختر الباقة</b>",
        "en": "🎬 <b>Choose a plan</b>",
    },
    "premium_plan_weekly": {
        "ar": "أسبوعي — {days} أيام",
        "en": "Weekly — {days} days",
    },
    "premium_plan_monthly": {
        "ar": "شهري — {days} يوماً",
        "en": "Monthly — {days} days",
    },
    "premium_price_line": {
        "ar": "💰 {old} ل.س قديمة ({new} ل.س جديدة)",
        "en": "💰 {old} old SYP ({new} new SYP)",
    },
    "premium_stars_line": {
        "ar": "⭐ {amount} نجمة",
        "en": "⭐ {amount} Stars",
    },
    "premium_choose_method": {
        "ar": "💳 <b>اختر طريقة الدفع</b>",
        "en": "💳 <b>Choose a payment method</b>",
    },
    "premium_method_stars": {
        "ar": "⭐ Telegram Stars",
        "en": "⭐ Telegram Stars",
    },
    "premium_method_shamcash": {
        "ar": "💵 شام كاش (ShamCash)",
        "en": "💵 ShamCash",
    },
    "premium_method_usdt": {
        "ar": "🪙 USDT",
        "en": "🪙 USDT",
    },
    "premium_invoice_title": {
        "ar": "عضوية VIP — {plan}",
        "en": "VIP membership — {plan}",
    },
    "premium_invoice_desc": {
        "ar": "عضوية VIP لمدة {days} أيام — تفعيل فوري بعد إتمام الدفع.",
        "en": "VIP membership for {days} days — activated instantly after payment.",
    },
    "premium_pay_success": {
        "ar": "✅ تم الدفع بنجاح! فُعّلت عضوية VIP حتى <b>{date}</b>.",
        "en": "✅ Payment successful! VIP membership activated until <b>{date}</b>.",
    },
    "premium_pay_failed": {
        "ar": "❌ لم تكتمل عملية الدفع. يُرجى المحاولة مرة أخرى.",
        "en": "❌ The payment was not completed. Please try again.",
    },
    "premium_pay_pending": {
        "ar": "⏳ طلبك قيد المراجعة، وسيصلك إشعار فور اعتماد الدفع.",
        "en": "⏳ Your request is under review; you will be notified once approved.",
    },
    "premium_request_number": {
        "ar": "رقم الطلب: <code>#{request_id}</code>",
        "en": "Request number: <code>#{request_id}</code>",
    },
    "premium_shamcash_instructions": {
        "ar": (
            "💵 <b>الدفع عبر شام كاش</b>\n\n"
            "حوّل المبلغ إلى المحفظة:\n<code>{account}</code>\n\n"
            "اسم المحفظة: {holder}\n"
            "المبلغ المطلوب: <b>{amount}</b>\n"
            "{note}\n\n"
            "بعد إتمام التحويل أرسل صورة إثبات الدفع، وسيراجعها المالك."
        ),
        "en": (
            "💵 <b>Pay with ShamCash</b>\n\n"
            "Transfer the amount to:\n<code>{account}</code>\n\n"
            "Wallet holder: {holder}\n"
            "Amount due: <b>{amount}</b>\n"
            "{note}\n\n"
            "Once the transfer is done, send the payment proof for review."
        ),
    },
    "premium_usdt_instructions": {
        "ar": (
            "🪙 <b>الدفع عبر USDT</b>\n\n"
            "عنوان المحفظة:\n<code>{address}</code>\n\n"
            "الشبكة: <b>{network}</b>\n"
            "المبلغ المطلوب: <b>{amount}</b>\n\n"
            "بعد إتمام التحويل أرسل صورة إثبات الدفع، وسيراجعها المالك."
        ),
        "en": (
            "🪙 <b>Pay with USDT</b>\n\n"
            "Wallet address:\n<code>{address}</code>\n\n"
            "Network: <b>{network}</b>\n"
            "Amount due: <b>{amount}</b>\n\n"
            "Once the transfer is done, send the payment proof for review."
        ),
    },
    "premium_proof_prompt": {
        "ar": "📸 أرسل الآن صورة إثبات الدفع (لقطة شاشة عملية التحويل).",
        "en": "📸 Send the payment proof now (a screenshot of the transfer).",
    },
    "premium_proof_received": {
        "ar": "✅ تم استلام إثبات الدفع وإرساله إلى المالك للمراجعة.",
        "en": "✅ Payment proof received and sent to the owner for review.",
    },
    "premium_approved": {
        "ar": "✅ تم قبول الدفع! فُعّلت عضوية VIP حتى <b>{date}</b>.",
        "en": "✅ Payment approved! VIP membership activated until <b>{date}</b>.",
    },
    "premium_rejected": {
        "ar": "❌ تم رفض طلب الدفع. تواصل مع الإدارة إن كنت تعتقد أن ذلك خطأ.",
        "en": "❌ Your payment request was rejected. Contact the management if you believe this is a mistake.",
    },
    "premium_quota_title": {
        "ar": "🎁 <b>مشاهداتك المجانية</b>",
        "en": "🎁 <b>Your free views</b>",
    },
    "premium_quota_line": {
        "ar": "المشاهدات المتبقية اليوم: <b>{remaining}</b> من <b>{limit}</b>",
        "en": "Remaining views today: <b>{remaining}</b> of <b>{limit}</b>",
    },
    "premium_quota_renew": {
        "ar": "🔄 تتجدد تلقائياً كل {hours} ساعة.",
        "en": "🔄 Renews automatically every {hours} hours.",
    },
    "premium_quota_used": {
        "ar": "♻️ مشاهدة مجانية رقم {index} من {limit}.",
        "en": "♻️ Free view #{index} of {limit}.",
    },
    "premium_exhausted_title": {
        "ar": "⛔ <b>انتهت مشاهداتك المجانية اليوم</b>",
        "en": "⛔ <b>Your free views for today are over</b>",
    },
    "premium_exhausted_body": {
        "ar": (
            "يمكنك المتابعة بإحدى الطرق التالية:\n\n"
            "💎 اشترك في VIP — مشاهدة بلا حدود وبلا روابط\n"
            "🎁 استبدل نقاطك بتصريح مشاهدة\n"
            "👥 ادعُ أصدقاءك واكسب نقاطاً"
        ),
        "en": (
            "You can continue in one of these ways:\n\n"
            "💎 Subscribe to VIP — unlimited watching, no links\n"
            "🎁 Redeem your points for a viewing pass\n"
            "👥 Invite friends and earn points"
        ),
    },
    "premium_exhausted_renew": {
        "ar": "🕒 تتجدد مشاهداتك مجاناً خلال {hours} ساعة.",
        "en": "🕒 Your free views renew in {hours} hours.",
    },
    "btn_buy_vip": {
        "ar": "💎 اشترك في VIP",
        "en": "💎 Subscribe to VIP",
    },
    "btn_use_points": {
        "ar": "🎁 استبدل نقاطك",
        "en": "🎁 Redeem points",
    },
    "btn_invite_friends": {
        "ar": "👥 ادعُ أصدقاءك",
        "en": "👥 Invite friends",
    },
    "btn_pay_stars": {
        "ar": "⭐ الدفع بالنجوم",
        "en": "⭐ Pay with Stars",
    },
    "btn_pay_shamcash": {
        "ar": "💵 الدفع بشام كاش",
        "en": "💵 Pay with ShamCash",
    },
    "btn_pay_usdt": {
        "ar": "🪙 الدفع بـ USDT",
        "en": "🪙 Pay with USDT",
    },
    "premium_points_balance": {
        "ar": "🎁 رصيدك الحالي: <b>{points}</b> نقطة",
        "en": "🎁 Your balance: <b>{points}</b> points",
    },
    "premium_points_needed": {
        "ar": "تحتاج <b>{needed}</b> نقطة مقابل تصريح مشاهدة مدته {hours} ساعة.",
        "en": "You need <b>{needed}</b> points for a {hours}-hour viewing pass.",
    },
    "premium_invite_body": {
        "ar": (
            "👥 <b>ادعُ أصدقاءك</b>\n\n"
            "رابط الدعوة الخاص بك:\n<code>{link}</code>\n\n"
            "ربح <b>{points}</b> نقطة عن كل صديق ينضم،\n"
            "رصيدك الآن: <b>{balance}</b>\n\n"
            "ثم استبدل نقاطك بتصريح مشاهدة من زر «استبدل نقاطك»."
        ),
        "en": (
            "👥 <b>Invite your friends</b>\n\n"
            "Your referral link:\n<code>{link}</code>\n\n"
            "Earn <b>{points}</b> points for every friend who joins,\n"
            "your balance: <b>{balance}</b>\n\n"
            "Then redeem your points for a viewing pass."
        ),
    },
    "profile_quota_line": {
        "ar": "🎬 مشاهدات مجانية اليوم: {remaining} من {limit}",
        "en": "🎬 Free views today: {remaining} of {limit}",
    },
    "premium_link_note": {
        "ar": "💡 مرّ عبر الرابط المختصر لفتح المحتوى — كل مشاهدة مجانية تُحتسب من رصيدك اليومي.",
        "en": "💡 Pass through the short link to unlock the content.",
    },

    # =======================================================================
    # لوحة الأدمن: الاشتراكات والربح
    # =======================================================================
    "admin_btn_money": {
        "ar": "💰 الاشتراكات والربح",
        "en": "💰 Subscriptions & revenue",
    },
    "admin_money_title": {
        "ar": "💰 <b>إعدادات الاشتراكات والربح</b>\n\n{lines}",
        "en": "💰 <b>Subscriptions & revenue settings</b>\n\n{lines}",
    },
    "admin_money_line_system": {
        "ar": "🔁 نظام المشاهدات المجانية: {state}",
        "en": "🔁 Free views system: {state}",
    },
    "admin_money_line_views": {
        "ar": "🎁 المشاهدات المجانية يومياً: <b>{value}</b>",
        "en": "🎁 Free views per day: <b>{value}</b>",
    },
    "admin_money_line_renew": {
        "ar": "🔄 تجديد المشاهدات كل <b>{value}</b> ساعة",
        "en": "🔄 Views renew every <b>{value}</b> hours",
    },
    "admin_money_line_weekly": {
        "ar": "📅 الباقة الأسبوعية: <b>{value}</b>",
        "en": "📅 Weekly plan: <b>{value}</b>",
    },
    "admin_money_line_monthly": {
        "ar": "📅 الباقة الشهرية: <b>{value}</b>",
        "en": "📅 Monthly plan: <b>{value}</b>",
    },
    "admin_money_line_stars": {
        "ar": "⭐ النجوم: أسبوعي <b>{weekly}</b> / شهري <b>{monthly}</b>",
        "en": "⭐ Stars: weekly <b>{weekly}</b> / monthly <b>{monthly}</b>",
    },
    "admin_money_line_shamcash": {
        "ar": "💵 شام كاش: {state}",
        "en": "💵 ShamCash: {state}",
    },
    "admin_money_line_usdt": {
        "ar": "🪙 USDT: {state}",
        "en": "🪙 USDT: {state}",
    },
    "admin_money_line_shortener": {
        "ar": "🔗 رابط الاختصار: {state}",
        "en": "🔗 Shortener: {state}",
    },
    "admin_btn_tgl_system": {
        "ar": "🔁 تفعيل نظام المشاهدات المجانية: {state}",
        "en": "🔁 Free views system: {state}",
    },
    "admin_btn_set_views": {
        "ar": "🎁 عدد المشاهدات المجانية يومياً",
        "en": "🎁 Free views per day",
    },
    "admin_btn_set_renew": {
        "ar": "🔄 مدة تجديد المشاهدات (ساعات)",
        "en": "🔄 Renew window (hours)",
    },
    "admin_btn_set_weekly": {
        "ar": "📅 سعر الباقة الأسبوعية",
        "en": "📅 Weekly plan price",
    },
    "admin_btn_set_monthly": {
        "ar": "📅 سعر الباقة الشهرية",
        "en": "📅 Monthly plan price",
    },
    "admin_btn_set_stars": {
        "ar": "⭐ أسعار النجوم",
        "en": "⭐ Stars prices",
    },
    "admin_btn_set_shamcash": {
        "ar": "💵 بيانات شام كاش",
        "en": "💵 ShamCash details",
    },
    "admin_btn_set_usdt": {
        "ar": "🪙 بيانات USDT",
        "en": "🪙 USDT details",
    },
    "admin_btn_set_shortener": {
        "ar": "🔗 رابط الاختصار",
        "en": "🔗 Shortener link",
    },
    "admin_btn_set_shortener_key": {
        "ar": "🔑 مفتاح API للمختصر",
        "en": "🔑 Shortener API key",
    },
    "admin_btn_tgl_stars": {
        "ar": "⭐ تفعيل/تعطيل النجوم",
        "en": "⭐ Toggle Stars",
    },
    "admin_btn_tgl_shamcash": {
        "ar": "💵 تفعيل/تعطيل شام كاش",
        "en": "💵 Toggle ShamCash",
    },
    "admin_btn_tgl_usdt": {
        "ar": "🪙 تفعيل/تعطيل USDT",
        "en": "🪙 Toggle USDT",
    },
    "admin_btn_tgl_shortener": {
        "ar": "🔗 تفعيل/تعطيل الاختصار",
        "en": "🔗 Toggle shortener",
    },
    "admin_btn_payments": {
        "ar": "💳 طلبات الدفع",
        "en": "💳 Payment requests",
    },
    "admin_money_prompt_int": {
        "ar": "أرسل قيمة رقمية ({hint}).",
        "en": "Send a numeric value ({hint}).",
    },
    "admin_money_prompt_price": {
        "ar": "أرسل السعر بالشكل: <code>القديمة,الجديدة</code> (مثال: <code>10000,100</code>).",
        "en": "Send the price as: <code>old,new</code> (e.g. <code>10000,100</code>).",
    },
    "admin_money_prompt_stars": {
        "ar": "أرسل سعرَي النجوم بالشكل: <code>أسبوعي,شهري</code> (مثال: <code>100,300</code>).",
        "en": "Send the Stars prices as: <code>weekly,monthly</code> (e.g. <code>100,300</code>).",
    },
    "admin_money_prompt_shamcash": {
        "ar": "أرسل بيانات شام كاش بالشكل: <code>رقم المحفظة,اسم المالك,ملاحظة</code>.",
        "en": "Send the ShamCash details as: <code>wallet,holder,note</code>.",
    },
    "admin_money_prompt_usdt": {
        "ar": "أرسل بيانات USDT بالشكل: <code>عنوان المحفظة,الشبكة</code>.",
        "en": "Send the USDT details as: <code>wallet address,network</code>.",
    },
    "admin_money_prompt_text": {
        "ar": "أرسل النص المطلوب:",
        "en": "Send the required text:",
    },
    "admin_money_saved": {
        "ar": "✅ تم الحفظ: <b>{field}</b>",
        "en": "✅ Saved: <b>{field}</b>",
    },
    "admin_money_invalid": {
        "ar": "⚠️ قيمة غير صالحة — أعد الإرسال.",
        "en": "⚠️ Invalid value — please send it again.",
    },
    "admin_payments_title": {
        "ar": "💳 <b>طلبات الدفع</b>\n\n{lines}",
        "en": "💳 <b>Payment requests</b>\n\n{lines}",
    },
    "admin_payments_empty": {
        "ar": "لا توجد طلبات دفع بانتظار المراجعة.",
        "en": "There are no payment requests awaiting review.",
    },
    "admin_payment_line": {
        "ar": "#{id} — المستخدم <code>{user}</code> — {method} — <b>{amount}</b>",
        "en": "#{id} — user <code>{user}</code> — {method} — <b>{amount}</b>",
    },
    "admin_payment_approve": {
        "ar": "✅ قبول وتفعيل VIP",
        "en": "✅ Approve & activate VIP",
    },
    "admin_payment_reject": {
        "ar": "❌ رفض",
        "en": "❌ Reject",
    },
    "admin_payment_approved": {
        "ar": "✅ تم قبول الطلب #{id} وتفعيل VIP للمستخدم {user}.",
        "en": "✅ Request #{id} approved and VIP activated for {user}.",
    },
    "admin_payment_rejected": {
        "ar": "❌ تم رفض الطلب #{id}.",
        "en": "❌ Request #{id} rejected.",
    },
    "admin_requests_vip_badge": {
        "ar": "💎 VIP",
        "en": "💎 VIP",
    },
    "admin_requests_priority_note": {
        "ar": "💎 طلبات أعضاء VIP تظهر أولاً في القائمة.",
        "en": "💎 VIP member requests are listed first.",
    },
}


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
