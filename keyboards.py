"""
keyboards.py — طبقة بناء الواجهات (Presentation Layer)
=====================================================
كل الأزرار في المشروع تُبنى من هذه الوحدة، مما يضمن:

    * توحيد الشكل بين شاشات الأدمن وشاشات المستخدمين.
    * استخدام الألوان المدعومة في Bot API 7.0+ :
        style="danger"  -> أحمر
        style="success" -> أخضر
        style="primary" -> أزرق
    * فصل منطق العرض عن منطق المعالجة (المعالجات في user/admin_handlers).

ملاحظة توافق: خاصية style غير موجودة في إصدارات aiogram الأقدم من 3.7،
لذلك تمرَّر عبر مُساعد يتحقق من دعمها قبل الاستخدام.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from config import STYLE_DANGER, STYLE_PRIMARY, STYLE_SUCCESS
from locales import reply_text, tr
from services import primary_title

# ---------------------------------------------------------------------------
# مُساعد الأزرار الملوّنة
# ---------------------------------------------------------------------------
def styled_button(
    text: str,
    *,
    url: str | None = None,
    callback_data: str | None = None,
    style: str | None = None,
) -> InlineKeyboardButton:
    """
    إنشاء زر مضمّن مع لون اختياري.

    إذا كانت النسخة المُثبَّتة من aiogram لا تدعم حقل style، يُنشأ الزر
    دون لون بدل أن ينهار التطبيق.
    """
    kwargs: dict[str, Any] = {}
    if url is not None:
        kwargs["url"] = url
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if style:
        try:
            return InlineKeyboardButton(text=text, style=style, **kwargs)
        except TypeError:
            return InlineKeyboardButton(text=text, **kwargs)
    return InlineKeyboardButton(text=text, **kwargs)


def build_keyboard(rows: Sequence[Sequence[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    """تجميع الصفوف في لوحة أزرار مضمّنة."""
    return InlineKeyboardMarkup(inline_keyboard=[list(row) for row in rows if row])


# ---------------------------------------------------------------------------
# روابط المشاهدة (السيرفرات الثلاثة)
# ---------------------------------------------------------------------------
def deep_link(username: str, code: str) -> str:
    """رابط عميق لبدء محادثة مع بوت مع رمز العمل."""
    return f"https://t.me/{username.lstrip('@')}?start={code}"


def resolve_servers(configured: Sequence[str], fallback_username: str | None) -> list[str]:
    """
    تجهيز قائمة أسماء البوتات المستخدمة في أزرار المشاهدة.

    إن لم تُضبط SERVER_BOTS، يُستخدم اسم البوت الحالي وحده.
    """
    servers = [name.lstrip("@") for name in configured if name and name.strip()]
    if not servers and fallback_username:
        servers = [fallback_username.lstrip("@")]
    return servers


def channel_button_labels(lang: str, is_series: bool = False) -> list[str]:
    """
    نصوص أزرار منشور القناة بالترتيب:

        1) مشاهدة الفيلم/المسلسل
        2) تحميل السيرفر الرئيسي
        3) تحميل سيرفر احتياطي
    """
    return [
        tr("btn_watch_series" if is_series else "btn_watch_movie", lang),
        tr("btn_download_primary", lang),
        tr("btn_download_backup", lang),
    ]


def channel_watch_rows(
    code: str,
    servers: Sequence[str],
    lang: str = "ar",
    is_series: bool = False,
) -> list[list[InlineKeyboardButton]]:
    """
    صفوف أزرار المشاهدة الثلاثة — كل زر في سطر مستقل بعرض الشاشة.

    الترتيب (مطابقاً للقالب المعتمد):
        1) «🎬 مشاهدة الفيلم»    -> البوت الأساسي
        2) «📥 تحميل السيرفر الرئيسي» -> البوت الاحتياطي الأول
        3) «🔄 تحميل سيرفر احتياطي»  -> البوت الاحتياطي الثاني

    كل زر يفتح البوت الذي يخصّه مع رمز العمل، فيبدأ تشغيل البوت مباشرةً.
    """
    labels = channel_button_labels(lang, is_series)
    rows: list[list[InlineKeyboardButton]] = []
    for index, username in enumerate(list(servers)[:3]):
        label = labels[index] if index < len(labels) else labels[0]
        rows.append(
            [
                styled_button(
                    label,
                    url=deep_link(username, code),
                    style=STYLE_DANGER,
                )
            ]
        )
    return rows


def channel_post_keyboard(
    code: str,
    servers: Sequence[str],
    lang: str = "ar",
    is_series: bool = False,
) -> InlineKeyboardMarkup:
    """
    لوحة أزرار منشور القناة: ثلاثة أزرار حمراء، كل واحد في سطر مستقل.
    """
    return build_keyboard(channel_watch_rows(code, servers, lang, is_series))


# ---------------------------------------------------------------------------
# اختيار اللغة
# ---------------------------------------------------------------------------
def language_keyboard() -> InlineKeyboardMarkup:
    """أزرار اختيار اللغة عند أول دخول."""
    return build_keyboard(
        [
            [
                styled_button(tr("lang_ar", "ar"), callback_data="lang:ar", style=STYLE_PRIMARY),
                styled_button(tr("lang_en", "en"), callback_data="lang:en", style=STYLE_PRIMARY),
            ]
        ]
    )


def language_inline_keyboard() -> InlineKeyboardMarkup:
    """أزرار تغيير اللغة من داخل المحادثة."""
    return build_keyboard(
        [
            [
                styled_button(tr("lang_ar", "ar"), callback_data="lang:ar", style=STYLE_SUCCESS),
                styled_button(tr("lang_en", "en"), callback_data="lang:en", style=STYLE_SUCCESS),
            ]
        ]
    )


# ---------------------------------------------------------------------------
# القائمة الرئيسية للمستخدم
# ---------------------------------------------------------------------------
def main_menu_keyboard(lang: str) -> InlineKeyboardMarkup:
    """القائمة الرئيسية التي تظهر بعد /start."""
    return build_keyboard(
        [
            [
                styled_button(tr("btn_random", lang), callback_data="menu:random", style=STYLE_PRIMARY),
                styled_button(tr("btn_continue", lang), callback_data="menu:continue", style=STYLE_PRIMARY),
            ],
            [
                styled_button(tr("btn_catalog", lang), callback_data="menu:catalog", style=STYLE_PRIMARY),
                styled_button(tr("btn_search", lang), callback_data="menu:search", style=STYLE_PRIMARY),
            ],
            [
                styled_button(tr("btn_my_list", lang), callback_data="menu:list", style=STYLE_SUCCESS),
                styled_button(tr("btn_request", lang), callback_data="menu:request", style=STYLE_SUCCESS),
            ],
            [
                styled_button(tr("btn_profile", lang), callback_data="menu:profile", style=STYLE_DANGER),
                styled_button(tr("btn_share", lang), callback_data="menu:share", style=STYLE_DANGER),
            ],
            [
                styled_button(tr("btn_help", lang), callback_data="menu:help"),
                styled_button(tr("btn_change_lang", lang), callback_data="menu:lang"),
            ],
        ]
    )


def home_only_keyboard(lang: str) -> InlineKeyboardMarkup:
    """زر العودة إلى القائمة الرئيسية فقط."""
    return build_keyboard(
        [[styled_button(tr("btn_home", lang), callback_data="menu:home", style=STYLE_PRIMARY)]]
    )


# ---------------------------------------------------------------------------
# بطاقة العمل
# ---------------------------------------------------------------------------
def movie_keyboard(
    movie_id: int,
    lang: str,
    *,
    in_watchlist: bool = False,
    has_episodes: bool = True,
    is_series: bool = False,
) -> InlineKeyboardMarkup:
    """
    لوحة بطاقة العمل داخل البوت.

    * الأفلام: زر واحد «▶️ مشاهدة الفيلم الآن» يُسلّم الملف الفعلي
      مباشرةً دون فتح قائمة حلقات.
    * المسلسلات: زر «▶️ مشاهدة المسلسل الآن» يفتح قائمة المواسم.

    ثم تأتي أزرار التقييم والقائمة والبلاغ والعودة.
    """
    rows: list[list[InlineKeyboardButton]] = []

    if has_episodes:
        if is_series:
            rows.append(
                [
                    styled_button(
                        tr("btn_watch_now_series", lang),
                        callback_data=f"mv:{movie_id}:seasons",
                        style=STYLE_DANGER,
                    )
                ]
            )
        else:
            rows.append(
                [
                    styled_button(
                        tr("btn_watch_now", lang),
                        callback_data=f"mv:{movie_id}:play",
                        style=STYLE_DANGER,
                    )
                ]
            )

    rows.append(
        [
            styled_button(tr("btn_rate", lang), callback_data=f"mv:{movie_id}:rate", style=STYLE_SUCCESS),
        ]
    )
    rows.append(
        [
            styled_button(
                tr("btn_remove_list" if in_watchlist else "btn_add_list", lang),
                callback_data=f"lst:{movie_id}",
                style=STYLE_SUCCESS if in_watchlist else STYLE_PRIMARY,
            )
        ]
    )
    rows.append(
        [
            styled_button(tr("btn_report", lang), callback_data=f"rep:{movie_id}", style=STYLE_DANGER)
        ]
    )
    rows.append(
        [
            styled_button(tr("btn_home", lang), callback_data="menu:home"),
            styled_button(tr("btn_close", lang), callback_data="menu:home"),
        ]
    )
    return build_keyboard(rows)


def seasons_keyboard(movie_id: int, seasons: Sequence[int], lang: str) -> InlineKeyboardMarkup:
    """أزرار المواسم (تُعرض ثلاثة في كل صف)."""
    buttons = [
        styled_button(
            f"{tr('season_title', lang, season=season)}",
            callback_data=f"mv:{movie_id}:season:{season}",
            style=STYLE_PRIMARY,
        )
        for season in seasons
    ]
    rows = [buttons[index:index + 3] for index in range(0, len(buttons), 3)]
    rows.append([styled_button(tr("btn_back", lang), callback_data=f"mv:{movie_id}")])
    return build_keyboard(rows)


def episodes_keyboard(
    movie_id: int,
    season: int,
    episodes: Sequence[dict[str, Any]],
    lang: str,
) -> InlineKeyboardMarkup:
    """
    أزرار حلقات الموسم.

    إذا كانت الحلقة متاحة بجودتين فائتين، يفتح الزر قائمة الجودات،
    وإلا يُرسل الملف مباشرةً.
    """
    buttons: list[InlineKeyboardButton] = []
    for episode in episodes:
        number = int(episode.get("episode") or 0)
        quality = str(episode.get("quality") or "720p")
        label = f"{tr('episode_button', lang, episode=number)} · {quality}"
        buttons.append(
            styled_button(
                label,
                callback_data=f"mv:{movie_id}:ep:{episode['id']}",
                style=STYLE_PRIMARY,
            )
        )
    rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    rows.append([styled_button(tr("btn_back", lang), callback_data=f"mv:{movie_id}")])
    return build_keyboard(rows)


def qualities_keyboard(
    movie_id: int,
    episode_id: int,
    qualities: Sequence[str],
    lang: str,
) -> InlineKeyboardMarkup:
    """أزرار اختيار الجودة عند تعدّد نسخ الحلقة."""
    buttons = [
        styled_button(
            quality,
            callback_data=f"mv:{movie_id}:q:{episode_id}:{index}",
            style=STYLE_PRIMARY,
        )
        for index, quality in enumerate(qualities)
    ]
    rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    rows.append([styled_button(tr("btn_back", lang), callback_data=f"mv:{movie_id}")])
    return build_keyboard(rows)


def rating_keyboard(movie_id: int, lang: str) -> InlineKeyboardMarkup:
    """أزرار التقييم الثلاثة: 🔥 / 👍 / 👎."""
    return build_keyboard(
        [
            [
                styled_button("🔥", callback_data=f"rate:{movie_id}:f", style=STYLE_DANGER),
                styled_button("👍", callback_data=f"rate:{movie_id}:l", style=STYLE_SUCCESS),
                styled_button("👎", callback_data=f"rate:{movie_id}:d", style=STYLE_PRIMARY),
            ],
            [styled_button(tr("btn_back", lang), callback_data=f"mv:{movie_id}")],
        ]
    )


def catalog_keyboard(
    movies: Sequence[dict[str, Any]],
    page: int,
    total_pages: int,
    lang: str,
) -> InlineKeyboardMarkup:
    """صفحة تصفح الأعمال مع أزرار الصفحة التالية/السابقة."""
    buttons = [
        styled_button(
            f"🎬 {(movie.get('title_ar') or movie.get('title_en') or '')}"
            f" ({movie.get('year') or '—'})",
            callback_data=f"mv:{movie['id']}",
            style=STYLE_PRIMARY,
        )
        for movie in movies
    ]
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(styled_button("◀️", callback_data=f"cat:{page - 1}"))
    if page + 1 < total_pages:
        nav.append(styled_button("▶️", callback_data=f"cat:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([styled_button(tr("btn_home", lang), callback_data="menu:home")])
    return build_keyboard(rows)


def watchlist_keyboard(movies: Sequence[dict[str, Any]], lang: str) -> InlineKeyboardMarkup:
    """أزرار قائمة المستخدم."""
    buttons = [
        styled_button(
            f"🔖 {(movie.get('title_ar') or movie.get('title_en') or '')}",
            callback_data=f"mv:{movie['id']}",
            style=STYLE_SUCCESS,
        )
        for movie in movies
    ]
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    rows.append([styled_button(tr("btn_home", lang), callback_data="menu:home")])
    return build_keyboard(rows)


# ---------------------------------------------------------------------------
# نظام التصاريح والنقاط
# ---------------------------------------------------------------------------
def pass_keyboard(
    lang: str,
    points_needed: int,
    has_link: bool,
) -> InlineKeyboardMarkup:
    """
    لوحة اختيار طريقة الحصول على تصريح المشاهدة:
    رابط الاختصار (بلا مقابل) أو نقاط المستخدم.
    """
    rows: list[list[InlineKeyboardButton]] = []
    if has_link:
        rows.append(
            [
                styled_button(
                    tr("pass_option_link", lang),
                    callback_data="pass:link",
                    style=STYLE_SUCCESS,
                )
            ]
        )
    rows.append(
        [
            styled_button(
                tr("pass_option_points", lang, points=points_needed),
                callback_data="pass:points",
                style=STYLE_DANGER,
            )
        ]
    )
    rows.append([styled_button(tr("btn_cancel", lang), callback_data="menu:home")])
    return build_keyboard(rows)


# ==========================================================================
# لوحة الأدمن
# ==========================================================================
def admin_menu_keyboard(lang: str) -> InlineKeyboardMarkup:
    """القائمة الرئيسية للوحة الأدمن."""
    return build_keyboard(
        [
            [
                styled_button(tr("admin_btn_add", lang), callback_data="adm:add", style=STYLE_PRIMARY),
            ],
            [
                styled_button(
                    tr("admin_btn_add_episodes", lang),
                    callback_data="adm:episodes",
                    style=STYLE_PRIMARY,
                ),
            ],
            [
                styled_button(tr("admin_btn_custom", lang), callback_data="adm:custom", style=STYLE_SUCCESS),
            ],
            [
                styled_button(tr("admin_btn_requests", lang), callback_data="adm:reqs", style=STYLE_SUCCESS),
                styled_button(tr("admin_btn_reports", lang), callback_data="adm:reps", style=STYLE_DANGER),
            ],
            [
                styled_button(tr("admin_btn_stats", lang), callback_data="adm:stats", style=STYLE_PRIMARY),
                styled_button(tr("admin_btn_settings", lang), callback_data="adm:settings", style=STYLE_PRIMARY),
            ],
            [
                styled_button(tr("admin_btn_vip", lang), callback_data="adm:vip", style=STYLE_DANGER),
                styled_button(tr("admin_btn_backup", lang), callback_data="adm:backup", style=STYLE_SUCCESS),
            ],
            [
                styled_button(
                    tr("admin_btn_money", lang),
                    callback_data="adm:money",
                    style=STYLE_SUCCESS,
                ),
            ],
        ]
    )


def admin_search_results_keyboard(results: Sequence[dict[str, Any]]) -> InlineKeyboardMarkup:
    """
    أزرار نتائج بحث TMDB: أقرب 5 نتائج باسمها وسنة الإنتاج.

    كل زر يحمل الوصف المختصر (العنوان + السنة + النوع) في البيانات
    ليُعرض على الأدمن، بينما يُحفظ الوصف الكامل في FSM.
    """
    buttons: list[InlineKeyboardButton] = []
    for index, result in enumerate(results):
        title = result.get("title") or result.get("original_title") or "—"
        year = result.get("year") or "—"
        kind = "🎬" if result.get("media_type") == "movie" else "📺"
        buttons.append(
            styled_button(
                f"{kind} {title} ({year})",
                callback_data=f"adm:pick:{index}",
                style=STYLE_PRIMARY,
            )
        )
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    rows.append([styled_button(tr("btn_cancel", lang="ar"), callback_data="adm:menu")])
    return build_keyboard(rows)


def admin_movie_actions_keyboard(movie_id: int, lang: str) -> InlineKeyboardMarkup:
    """إجراءات الأدمن بعد اختيار العمل من نتائج البحث."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_btn_add_episodes", lang),
                    callback_data=f"adm:eps:{movie_id}",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    tr("admin_btn_confirm_publish", lang),
                    callback_data=f"adm:pub:{movie_id}",
                    style=STYLE_SUCCESS,
                )
            ],
            [
                styled_button(tr("btn_cancel", lang), callback_data="adm:menu"),
            ],
        ]
    )


def admin_publish_preview_keyboard(movie_id: int, lang: str) -> InlineKeyboardMarkup:
    """أزرار المعاينة قبل النشر."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_btn_edit_text", lang),
                    callback_data=f"adm:edit:{movie_id}",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    tr("admin_btn_confirm_publish", lang),
                    callback_data=f"adm:publish:{movie_id}",
                    style=STYLE_SUCCESS,
                )
            ],
            [
                styled_button(tr("admin_btn_add_episodes", lang), callback_data=f"adm:eps:{movie_id}"),
            ],
            [
                styled_button(tr("btn_cancel", lang), callback_data="adm:menu"),
            ],
        ]
    )


def admin_preview_full_keyboard(
    movie_id: int,
    code: str,
    servers: Sequence[str],
    lang: str,
    is_series: bool = False,
) -> InlineKeyboardMarkup:
    """
    لوحة المعاينة الكاملة قبل النشر: أزرار المشاهدة الحمراء الثلاثة
    (كما ستظهر في القناة تماماً، كل زر في سطر مستقل) مع أزرار التعديل
    والتأكيد.
    """
    rows: list[list[InlineKeyboardButton]] = list(
        channel_watch_rows(code, servers, lang, is_series)
    )

    rows.append(
        [
            styled_button(
                tr("admin_btn_edit_text", lang),
                callback_data=f"adm:edit:{movie_id}",
                style=STYLE_PRIMARY,
            )
        ]
    )
    rows.append(
        [
            styled_button(
                tr("admin_btn_confirm_publish", lang),
                callback_data=f"adm:publish:{movie_id}",
                style=STYLE_SUCCESS,
            )
        ]
    )
    rows.append(
        [
            styled_button(
                tr("admin_btn_add_episodes", lang),
                callback_data=f"adm:eps:{movie_id}",
            )
        ]
    )
    rows.append([styled_button(tr("btn_cancel", lang), callback_data="adm:menu")])
    return build_keyboard(rows)


def admin_movies_picker_keyboard(movies: Sequence[dict[str, Any]], lang: str) -> InlineKeyboardMarkup:
    """اختيار عمل منشور لإضافة حلقات إليه."""
    buttons = [
        styled_button(
            f"🎬 {(movie.get('title_ar') or movie.get('title_en') or '')}"
            f" ({movie.get('year') or '—'})",
            callback_data=f"adm:selmovie:{movie['id']}",
            style=STYLE_PRIMARY,
        )
        for movie in movies
    ]
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    rows.append([styled_button(tr("btn_cancel", lang), callback_data="adm:menu")])
    return build_keyboard(rows)


def admin_custom_buttons_keyboard(
    buttons_spec: Sequence[tuple[str, str, str]],
    lang: str,
) -> InlineKeyboardMarkup:
    """
    معاينة صانع المنشورات مع الأزرار التي حدّدها الأدمن.

    كل عنصر في buttons_spec بالشكل: (النص، الرابط، اللون).
    """
    style_map = {"red": STYLE_DANGER, "green": STYLE_SUCCESS, "blue": STYLE_PRIMARY}
    rows: list[list[InlineKeyboardButton]] = []
    for label, url, color in buttons_spec:
        rows.append(
            [
                styled_button(
                    label,
                    url=url,
                    style=style_map.get(color.lower(), STYLE_PRIMARY),
                )
            ]
        )
    rows.append(
        [
            styled_button(
                tr("admin_custom_edit_btn", lang),
                callback_data="adm:custom_edit",
                style=STYLE_PRIMARY,
            ),
            styled_button(
                tr("admin_custom_publish_btn", lang),
                callback_data="adm:custom_publish",
                style=STYLE_SUCCESS,
            ),
        ]
    )
    rows.append([styled_button(tr("btn_cancel", lang), callback_data="adm:menu")])
    return build_keyboard(rows)


def admin_settings_keyboard(
    lang: str,
    shortener_on: bool,
    protection_on: bool = False,
) -> InlineKeyboardMarkup:
    """أزرار إعدادات النظام."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_btn_shortener", lang, state=tr(
                        "admin_state_on" if shortener_on else "admin_state_off", lang)),
                    callback_data="adm:tgl_shortener",
                    style=STYLE_DANGER if shortener_on else STYLE_SUCCESS,
                )
            ],
            [
                styled_button(
                    tr("admin_btn_force_sub", lang),
                    callback_data="adm:force_sub",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    tr("admin_btn_tgl_protection", lang, state=tr(
                        "admin_state_on" if protection_on else "admin_state_off", lang)),
                    callback_data="adm:tgl_protection",
                    style=STYLE_DANGER if protection_on else STYLE_SUCCESS,
                )
            ],
            [
                styled_button(tr("btn_back", lang), callback_data="adm:menu"),
            ],
        ]
    )
def admin_force_sub_keyboard(
    lang: str,
    extra_channels: Sequence[str],
    enabled: bool,
) -> InlineKeyboardMarkup:
    """
    لوحة إدارة قنوات الاشتراك الإجباري.

    تعرض القناة الرئيسية (لا تُزال) ثم القنوات الإضافية مع زر إزالة لكل
    منها، وزر إضافة قناة جديدة، ومفتاح تفعيل/تعطيل الميزة.
    """
    rows: list[list[InlineKeyboardButton]] = [
        [
            styled_button(
                tr("admin_btn_force_sub", lang)
                + ": "
                + tr("admin_state_on" if enabled else "admin_state_off", lang),
                callback_data="adm:tgl_force_sub",
                style=STYLE_SUCCESS if enabled else STYLE_DANGER,
            )
        ]
    ]

    for index, channel in enumerate(extra_channels):
        link = None
        name = channel.lstrip("@")
        if not name.lstrip("-").isdigit():
            link = f"https://t.me/{name}"
        rows.append(
            [
                styled_button(
                    f"📢 {name}",
                    url=link,
                    style=STYLE_PRIMARY,
                ),
                styled_button(
                    tr("admin_force_sub_remove_btn", lang),
                    callback_data=f"adm:force_sub_remove:{index}",
                    style=STYLE_DANGER,
                ),
            ]
        )

    rows.append(
        [
            styled_button(
                tr("admin_force_sub_add_btn", lang),
                callback_data="adm:force_sub_add",
                style=STYLE_SUCCESS,
            )
        ]
    )
    rows.append([styled_button(tr("btn_back", lang), callback_data="adm:settings")])
    return build_keyboard(rows)


def admin_requests_keyboard(requests: Sequence[dict[str, Any]], lang: str) -> InlineKeyboardMarkup:
    """أزرار الطلبات الواردة."""
    buttons = [
        styled_button(
            f"📩 {item.get('text', '')[:40]}",
            callback_data=f"adm:reqdone:{item['id']}",
            style=STYLE_PRIMARY,
        )
        for item in requests
    ]
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    rows.append([styled_button(tr("btn_back", lang), callback_data="adm:menu")])
    return build_keyboard(rows)


def admin_reports_keyboard(reports: Sequence[dict[str, Any]], lang: str) -> InlineKeyboardMarkup:
    """أزرار بلاغات الأعطال."""
    buttons = [
        styled_button(
            f"⚠️ بلاغ #{item['id']}",
            callback_data=f"adm:repdone:{item['id']}",
            style=STYLE_DANGER,
        )
        for item in reports
    ]
    rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    rows.append([styled_button(tr("btn_back", lang), callback_data="adm:menu")])
    return build_keyboard(rows)


def admin_episodes_staging_keyboard(count: int, lang: str) -> InlineKeyboardMarkup:
    """أزرار أثناء استلام الحلقات."""
    return build_keyboard(
        [
            [
                styled_button(
                    f"{tr('admin_episodes_finish_btn', lang)} ({count})",
                    callback_data="adm:finish_eps",
                    style=STYLE_SUCCESS,
                )
            ],
            [
                styled_button(tr("btn_cancel", lang), callback_data="adm:menu"),
            ],
        ]
    )


# ==========================================================================
# نظام الاشتراكات والربح — أزرار المستخدم
# ==========================================================================
def premium_plans_keyboard(lang: str) -> InlineKeyboardMarkup:
    """أزرار اختيار باقة VIP (أسبوعية / شهرية)."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("premium_plan_weekly", lang, days=7),
                    callback_data="vip:plan:weekly",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    tr("premium_plan_monthly", lang, days=30),
                    callback_data="vip:plan:monthly",
                    style=STYLE_SUCCESS,
                )
            ],
            [
                styled_button(tr("btn_cancel", lang), callback_data="menu:home"),
            ],
        ]
    )


def premium_methods_keyboard(
    lang: str,
    methods: Sequence[str],
    plan: str,
) -> InlineKeyboardMarkup:
    """
    أزرار اختيار طريقة الدفع.

    methods: قائمة معرّفات الطرق المتاحة فعلياً (starp / shamcash / usdt).
    """
    labels = {
        "stars": ("premium_method_stars", STYLE_PRIMARY),
        "shamcash": ("premium_method_shamcash", STYLE_SUCCESS),
        "usdt": ("premium_method_usdt", STYLE_SUCCESS),
    }
    rows: list[list[InlineKeyboardButton]] = []
    for method in methods:
        label_key, style = labels.get(method, ("premium_method_stars", STYLE_PRIMARY))
        rows.append(
            [
                styled_button(
                    tr(label_key, lang),
                    callback_data=f"vip:pay:{plan}:{method}",
                    style=style,
                )
            ]
        )
    rows.append([styled_button(tr("btn_cancel", lang), callback_data="vip:plans")])
    return build_keyboard(rows)


def premium_exhausted_keyboard(lang: str) -> InlineKeyboardMarkup:
    """
    أزرار خيارات نفاد المشاهدات اليومية.

    ثلاثة مخارج: شراء VIP، استبدال النقاط، أو دعوة الأصدقاء.
    """
    return build_keyboard(
        [
            [
                styled_button(
                    tr("btn_buy_vip", lang),
                    callback_data="vip:plans",
                    style=STYLE_DANGER,
                )
            ],
            [
                styled_button(
                    tr("btn_use_points", lang),
                    callback_data="pass:points",
                    style=STYLE_SUCCESS,
                )
            ],
            [
                styled_button(
                    tr("btn_invite_friends", lang),
                    callback_data="vip:invite",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(tr("btn_cancel", lang), callback_data="menu:home"),
            ],
        ]
    )


def profile_keyboard(lang: str, is_vip: bool) -> InlineKeyboardMarkup:
    """أزرار بطاقة الحساب — مع زر العضوية عند عدم وجودها."""
    rows: list[list[InlineKeyboardButton]] = []
    if not is_vip:
        rows.append(
            [
                styled_button(
                    tr("btn_buy_vip", lang),
                    callback_data="vip:plans",
                    style=STYLE_DANGER,
                )
            ]
        )
    rows.append(
        [styled_button(tr("btn_home", lang), callback_data="menu:home", style=STYLE_PRIMARY)]
    )
    return build_keyboard(rows)


# ==========================================================================
# نظام الاشتراكات والربح — أزرار الأدمن
# ==========================================================================
def admin_money_keyboard(lang: str, system_on: bool) -> InlineKeyboardMarkup:
    """لوحة إعدادات الاشتراكات والربح."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_btn_tgl_system", lang, state=tr(
                        "admin_state_on" if system_on else "admin_state_off", lang)),
                    callback_data="adm:money_tgl_system",
                    style=STYLE_SUCCESS if system_on else STYLE_DANGER,
                )
            ],
            [
                styled_button(
                    tr("admin_btn_set_views", lang),
                    callback_data="adm:money_set:views",
                    style=STYLE_PRIMARY,
                ),
                styled_button(
                    tr("admin_btn_set_renew", lang),
                    callback_data="adm:money_set:renew",
                    style=STYLE_PRIMARY,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_set_price_weekly_usd", lang),
                    callback_data="adm:money_set:weekly_usd",
                    style=STYLE_SUCCESS,
                ),
                styled_button(
                    tr("admin_btn_set_price_monthly_usd", lang),
                    callback_data="adm:money_set:monthly_usd",
                    style=STYLE_SUCCESS,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_set_stars", lang),
                    callback_data="adm:money_set:stars",
                    style=STYLE_PRIMARY,
                ),
                styled_button(
                    tr("admin_btn_tgl_stars", lang),
                    callback_data="adm:money_tgl:stars",
                    style=STYLE_DANGER,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_set_shamcash", lang),
                    callback_data="adm:money_set:shamcash",
                    style=STYLE_SUCCESS,
                ),
                styled_button(
                    tr("admin_btn_tgl_shamcash", lang),
                    callback_data="adm:money_tgl:shamcash",
                    style=STYLE_DANGER,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_set_usdt", lang),
                    callback_data="adm:money_set:usdt",
                    style=STYLE_SUCCESS,
                ),
                styled_button(
                    tr("admin_btn_tgl_usdt", lang),
                    callback_data="adm:money_tgl:usdt",
                    style=STYLE_DANGER,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_set_shortener", lang),
                    callback_data="adm:money_set:shortener",
                    style=STYLE_PRIMARY,
                ),
                styled_button(
                    tr("admin_btn_tgl_shortener", lang),
                    callback_data="adm:money_tgl:shortener",
                    style=STYLE_DANGER,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_set_shortener_key", lang),
                    callback_data="adm:money_set:shortener_key",
                    style=STYLE_PRIMARY,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_payments", lang),
                    callback_data="adm:payments",
                    style=STYLE_DANGER,
                ),
            ],
            [
                styled_button(tr("btn_back", lang), callback_data="adm:menu"),
            ],
        ]
    )
def admin_payments_keyboard(
    requests: Sequence[dict[str, Any]],
    lang: str,
) -> InlineKeyboardMarkup:
    """أزرار مراجعة طلبات الدفع (قبول / رفض)."""
    rows: list[list[InlineKeyboardButton]] = []
    for item in requests:
        rows.append(
            [
                styled_button(
                    tr("admin_payment_approve", lang),
                    callback_data=f"adm:pay_ok:{item['id']}",
                    style=STYLE_SUCCESS,
                ),
                styled_button(
                    tr("admin_payment_reject", lang),
                    callback_data=f"adm:pay_no:{item['id']}",
                    style=STYLE_DANGER,
                ),
            ]
        )
    rows.append([styled_button(tr("btn_back", lang), callback_data="adm:money")])
    return build_keyboard(rows)


# ---------------------------------------------------------------------------
# الكيبورد السفلي الدائم (ReplyKeyboard)
# ---------------------------------------------------------------------------
def main_menu_reply_keyboard(lang: str) -> ReplyKeyboardMarkup:
    """
    الكيبورد السفلي الدائم الذي يحمل أزرار القائمة الرئيسية.

    يبقى ظاهراً أسفل الشاشة في كل الأوقات (لا يصعد مع الرسائل)،
    فيكون في متناول يد المستخدم دائماً.
    """
    def btn(action: str) -> KeyboardButton:
        return KeyboardButton(text=reply_text(action, lang))

    return ReplyKeyboardMarkup(
        keyboard=[
            [btn("catalog"), btn("series")],
            [btn("random"), btn("continue")],
            [btn("search"), btn("vip")],
            [btn("my_list"), btn("request")],
            [btn("invite"), btn("profile")],
            [btn("home"), btn("help"), btn("lang")],
        ],
        resize_keyboard=True,
        input_field_placeholder=tr("reply_placeholder", lang),
    )


def ai_suggestions_keyboard(
    movies: Sequence[dict[str, Any]],
    lang: str,
) -> InlineKeyboardMarkup:
    """
    أزرار الأعمال التي اقترحها المساعد الذكي.

    كل زر يفتح بطاقة العمل داخل البوت (وفيها أزرار المشاهدة الثلاثة).
    """
    rows: list[list[InlineKeyboardButton]] = []
    for movie in list(movies)[:6]:
        title = primary_title(movie)
        year = movie.get("year") or "—"
        rows.append(
            [
                styled_button(
                    f"🎬 {title} ({year})",
                    callback_data=f"mv:{movie['id']}",
                    style=STYLE_PRIMARY,
                )
            ]
        )
    if rows:
        rows.append([styled_button(tr("btn_home", lang), callback_data="menu:home")])
    return build_keyboard(rows)


# ---------------------------------------------------------------------------
# أدوات تجميع
# ---------------------------------------------------------------------------
def group_episodes_by_season(
    episodes: Sequence[dict[str, Any]],
) -> dict[int, list[dict[str, Any]]]:
    """تجميع الحلقات حسب الموسم."""
    grouped: dict[int, list[dict[str, Any]]] = {}
    for episode in episodes:
        season = int(episode.get("season") or 1)
        grouped.setdefault(season, []).append(episode)
    return grouped


def collect_qualities(episodes: Sequence[dict[str, Any]]) -> list[str]:
    """قائمة الجودات المتوفّرة موزّعة بلا تكرار."""
    seen: list[str] = []
    for episode in episodes:
        quality = str(episode.get("quality") or "").strip()
        if quality and quality not in seen:
            seen.append(quality)
    return seen
