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

import json
from typing import Any, Iterable, Sequence

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from config import STYLE_DANGER, STYLE_PRIMARY, STYLE_SUCCESS
from database import episode_number_of
from locales import format_delete_duration, reply_text, tr
from services import primary_title

# ---------------------------------------------------------------------------
# سياق زر «🖼 تغيير البوستر»
# ---------------------------------------------------------------------------
# «pv» : الزر على بطاقة معاينة (فيلم/مسلسل أو مسودة أرشيف) — فتُحدَّث
#         المعاينة نفسها في مكانها فوراً بعد رفع الصورة.
# «mg» : الزر على شاشة إدارة/تفاصيل — فلا تُمسّ الشاشة، بل يُحدَّث منشور
#         القناة إن كان العمل منشوراً.
POSTER_CTX_PREVIEW = "pv"
POSTER_CTX_MANAGE = "mg"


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
# لوحة الأزرار: حفظها واستعادتها وتبديل رابطها
# ---------------------------------------------------------------------------
def markup_to_json(markup: InlineKeyboardMarkup | None) -> str | None:
    """
    تحويل لوحة الأزرار المضمّنة إلى JSON لحفظها في قاعدة البيانات.

    تُحفظ كما هي (نص كل زر ورابطه) فيبقى شكل الأزرار كما نُشر تماماً،
    فيستطيع الأمر /update_links إعادة بناءها وتغيير رابط زر واحد فقط.
    """
    if markup is None:
        return None
    try:
        data = markup.model_dump(mode="json")
    except Exception:  # pragma: no cover - حماية
        return None
    try:
        return json.dumps(data, ensure_ascii=False)
    except (TypeError, ValueError):  # pragma: no cover - حماية
        return None


def markup_from_json(raw: str | None) -> InlineKeyboardMarkup | None:
    """إعادة بناء لوحة الأزرار من JSON المحفوظ."""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    fields = set(InlineKeyboardButton.model_fields)
    rows: list[list[InlineKeyboardButton]] = []
    for row in data.get("inline_keyboard") or []:
        built: list[InlineKeyboardButton] = []
        for item in row or []:
            if not isinstance(item, dict):
                continue
            try:
                built.append(
                    InlineKeyboardButton(
                        **{key: value for key, value in item.items() if key in fields}
                    )
                )
            except Exception:  # pragma: no cover - حماية
                continue
        if built:
            rows.append(built)
    return build_keyboard(rows) if rows else None


def extract_start_param(url: str | None) -> str | None:
    """استخراج رمز التشغيل (start param) من رابط عميق (t.me/user?start=CODE)."""
    if not url:
        return None
    if "?start=" not in url:
        return None
    tail = url.split("?start=", 1)[1]
    for sep in ("&", "#", " "):
        tail = tail.split(sep, 1)[0]
    return tail.strip() or None


def link_button(
    markup: InlineKeyboardMarkup | None,
    start_param: str | None = None,
    username: str | None = None,
) -> InlineKeyboardButton | None:
    """
    اختيار زر الرابط العميق داخل لوحة الأزرار.

    الأسبقية للزر الذي يشير إلى البوت الناشر (username) ويحمل رمز
    التشغيل، ثم لأي زر يحمل رمز التشغيل، ثم لأول زر برابط.
    """
    if markup is None:
        return None

    buttons = [button for row in markup.inline_keyboard for button in row]
    if not buttons:
        return None

    if username:
        wanted = username.lstrip("@").lower()
        for button in buttons:
            url = (button.url or "").lower()
            if f"t.me/{wanted}" in url:
                if not start_param or f"start={start_param}" in url:
                    return button

    if start_param:
        for button in buttons:
            if f"start={start_param}" in (button.url or ""):
                return button

    for button in buttons:
        if button.url:
            return button
    return None


def replace_deep_link(
    markup: InlineKeyboardMarkup | None,
    start_param: str,
    new_username: str,
    button_text: str | None = None,
) -> tuple[InlineKeyboardMarkup | None, str | None]:
    """
    تبديل رابط زر واحد في لوحة الأزرار (نصه كما هو) ليشير إلى البوت الجديد.

    يُرجع (اللوحة الجديدة، اسم البوت القديم) أو (None, None) إن لم
    يكن في اللوحة زر يطابق. وبقية الأزرار (نصوصها وروابطها) لا تُمسّ.
    """
    if markup is None or not start_param or not new_username:
        return None, None

    target: InlineKeyboardButton | None = None
    if button_text:
        for row in markup.inline_keyboard:
            for button in row:
                if button.text == button_text and button.url:
                    target = button
                    break
            if target is not None:
                break

    if target is None:
        target = link_button(markup, start_param)
    if target is None:
        return None, None

    old_username: str | None = None
    url = target.url or ""
    if "t.me/" in url:
        old_username = url.split("t.me/", 1)[1].split("?", 1)[0].split("/", 1)[0]
        old_username = old_username.lstrip("@") or None

    new_url = deep_link(new_username, start_param)
    rows: list[list[InlineKeyboardButton]] = []
    for row in markup.inline_keyboard:
        rebuilt: list[InlineKeyboardButton] = []
        for button in row:
            if button is target:
                rebuilt.append(
                    styled_button(
                        button.text,
                        url=new_url,
                        style=getattr(button, "style", None),
                    )
                )
            else:
                rebuilt.append(button)
        rows.append(rebuilt)

    return build_keyboard(rows), old_username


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
    """
    القائمة الرئيسية التي تظهر بعد /start.

    تسعة أزرار فقط: بحث، أحدث الإضافات، الأعلى تقييماً، اقتراح،
    قائمتي، متابعة المشاهدة، اطلب عملاً، حسابي، القائمة الرئيسية.

    أزرار «عرض كل الأفلام/المسلسلات» حُذفت نهائياً — والوصول إلى
    المكتبة كاملةً يتم عبر «🆕 أحدث الإضافات» و«🔥 الأعلى تقييماً»
    والبحث.
    """
    return build_keyboard(
        [
            [
                styled_button(tr("btn_search", lang), callback_data="menu:search", style=STYLE_PRIMARY),
                styled_button(tr("btn_latest", lang), callback_data="menu:latest", style=STYLE_PRIMARY),
            ],
            [
                styled_button(tr("btn_top", lang), callback_data="menu:top", style=STYLE_PRIMARY),
                styled_button(tr("btn_random", lang), callback_data="menu:random", style=STYLE_PRIMARY),
            ],
            [
                styled_button(tr("btn_my_list", lang), callback_data="menu:list", style=STYLE_SUCCESS),
                styled_button(tr("btn_continue", lang), callback_data="menu:continue", style=STYLE_SUCCESS),
            ],
            [
                styled_button(tr("btn_request", lang), callback_data="menu:request", style=STYLE_SUCCESS),
                styled_button(tr("btn_profile", lang), callback_data="menu:profile", style=STYLE_DANGER),
            ],
            [
                styled_button(tr("btn_main_menu", lang), callback_data="menu:home", style=STYLE_PRIMARY),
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

    الرقم المعروض هو الرقم الحقيقي للحلقة المحفوظ (عمود episode_number).
    """
    buttons: list[InlineKeyboardButton] = []
    for episode in episodes:
        number = episode_number_of(episode)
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


def seasons_reply_keyboard(
    seasons: Sequence[int],
    lang: str,
) -> ReplyKeyboardMarkup:
    """
    الكيبورد السفلي الديناميكي لشاشة المواسم.

    يعرض أزرار المواسم المتاحة («🗂 الموسم 1» …) وفي الأسفل زرّا
    «🔙 رجوع» و«🏠 القائمة الرئيسية».

    زر الموسم يُنشأ نصاً متغيّراً، لذلك يُقرأ رقمه عبر
    locales.season_reply_number (يدعم العربية والإنجليزية).
    """
    buttons = [
        KeyboardButton(text=tr("season_reply_title", lang, season=season))
        for season in seasons
    ]
    rows = [buttons[index:index + 3] for index in range(0, len(buttons), 3)]
    rows.append(
        [
            KeyboardButton(text=reply_text("back", lang)),
            KeyboardButton(text=reply_text("home_full", lang)),
        ]
    )
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        input_field_placeholder=tr("reply_placeholder", lang),
    )


def episodes_reply_keyboard(lang: str) -> ReplyKeyboardMarkup:
    """
    الكيبورد السفلي أثناء مشاهدة حلقات موسم معيّن.

    زرا «🔙 رجوع للمواسم» (يعيد قائمة مواسم المسلسل) و
    «🏠 القائمة الرئيسية» (يعيد القائمة الكاملة).
    """
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=reply_text("back_seasons", lang))],
            [KeyboardButton(text=reply_text("home_full", lang))],
        ],
        resize_keyboard=True,
        input_field_placeholder=tr("reply_placeholder", lang),
    )


def episode_nav_keyboard(
    movie_id: int,
    prev_episode_id: int | None,
    next_episode_id: int | None,
    lang: str,
) -> InlineKeyboardMarkup:
    """
    أزرار التنقل الذكي بين الحلقات (تحت فيديو الحلقة).

        * أول حلقة  -> «الحلقة التالية ➡️» فقط (بلا زر السابق).
        * حلقة وسطى -> «⬅️ الحلقة السابقة» و«الحلقة التالية ➡️».
        * آخر حلقة  -> «⬅️ الحلقة السابقة» فقط (بلا زر التالي).
    """
    row: list[InlineKeyboardButton] = []
    if prev_episode_id:
        row.append(
            styled_button(
                tr("btn_prev_episode", lang),
                callback_data=f"snav:{movie_id}:{prev_episode_id}",
                style=STYLE_PRIMARY,
            )
        )
    if next_episode_id:
        row.append(
            styled_button(
                tr("btn_next_episode", lang),
                callback_data=f"snav:{movie_id}:{next_episode_id}",
                style=STYLE_DANGER,
            )
        )
    # زر «ℹ️ معلومات العمل» بجانب أزرار التنقل — يفتح بطاقة المسلسل
    row.append(
        styled_button(
            tr("btn_work_info", lang),
            callback_data=f"mv:{movie_id}:info",
            style=STYLE_SUCCESS,
        )
    )
    if not row:
        row.append(styled_button(tr("btn_home", lang), callback_data="menu:home"))
    return build_keyboard([row])


def series_seasons_card_keyboard(
    movie_id: int,
    seasons: Sequence[int],
    lang: str,
    *,
    in_watchlist: bool = False,
) -> InlineKeyboardMarkup:
    """
    بطاقة المسلسل/الأنمي: أزرار المواسم + الإضافة للقائمة + الرجوع.

    بطاقة المعلومات نفسها (البوستر والقصة والتقييم وعدد المواسم) تظهر
    فوق هذه الأزرار في نص الرسالة، ومعها زر «⭐ إضافة لقائمتي».
    """
    buttons = [
        styled_button(
            tr("season_title", lang, season=season),
            callback_data=f"mv:{movie_id}:season:{season}",
            style=STYLE_PRIMARY,
        )
        for season in seasons
    ]
    rows = [buttons[index:index + 3] for index in range(0, len(buttons), 3)]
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
            styled_button(
                tr("btn_rate", lang),
                callback_data=f"mv:{movie_id}:rate",
                style=STYLE_SUCCESS,
            )
        ]
    )
    rows.append(
        [
            styled_button(tr("btn_back", lang), callback_data=f"mv:{movie_id}"),
            styled_button(tr("btn_main_menu", lang), callback_data="menu:home"),
        ]
    )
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


def movies_list_keyboard(
    movies: Sequence[dict[str, Any]],
    lang: str,
    *,
    icon: str = "🎬",
    show_rating: bool = False,
) -> InlineKeyboardMarkup:
    """
    قائمة أعمال مختصرة بلا تصفّح صفحات.

    تُستعمل في «🆕 أحدث الإضافات» و«🔥 الأعلى تقييماً» — كل زر يفتح
    بطاقة العمل مباشرةً.
    """
    buttons: list[InlineKeyboardButton] = []
    for movie in movies:
        title = movie.get("title_en") or movie.get("title_ar") or ""
        label = f"{icon} {title} ({movie.get('year') or '—'})"
        if show_rating:
            label += f" · ⭐ {float(movie.get('rating') or 0):.1f}"
        buttons.append(
            styled_button(label, callback_data=f"mv:{movie['id']}", style=STYLE_PRIMARY)
        )
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    rows.append([styled_button(tr("btn_main_menu", lang), callback_data="menu:home")])
    return build_keyboard(rows)


def watchlist_keyboard(movies: Sequence[dict[str, Any]], lang: str) -> InlineKeyboardMarkup:
    """أزرار قائمة المستخدم."""
    buttons = [
        styled_button(
            f"🔖 {(movie.get('title_en') or movie.get('title_ar') or '')}",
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
# ==========================================================================
# لوحة الأدمن
# ==========================================================================
# ---------------------------------------------------------------------------
# إدارة وحذف الأعمال المنشورة
# ---------------------------------------------------------------------------
# ملاحظة: نصوص هذه الشاشة ثابتة داخل keyboards.py لأن التعديل كان مقصوراً
# على (admin_handlers.py / keyboards.py / database.py) دون المساس بملف
# النصوص locales.py.
ADMIN_BTN_MANAGE_DELETE = "🗑️ إدارة وحذف الأعمال"
ADMIN_BTN_PUBLISHED_SERIES = "📺 المسلسلات المنشورة"
ADMIN_BTN_PUBLISHED_MOVIES = "🎬 الأفلام المنشورة"
ADMIN_BTN_DELETE_CONFIRM = "🗑️ تأكيد حذف العمل نهائياً"
ADMIN_BTN_CANCEL = "↩️ إلغاء"
ADMIN_BTN_BACK = "🔙 رجوع"
ADMIN_BTN_PREV_PAGE = "◀️ السابق"
ADMIN_BTN_NEXT_PAGE = "التالي ▶️"

#: عدد الأعمال في كل صفحة من قائمة الأعمال المنشورة
ADMIN_PUBLISHED_PAGE_SIZE = 10


def admin_menu_keyboard(lang: str, drafts_count: int = 0) -> InlineKeyboardMarkup:
    """القائمة الرئيسية للوحة الأدمن.

    drafts_count يعرض عدد المسودات الجاهزة من قناة الأرشيف بجوار الزر.
    """
    drafts_label = tr("admin_btn_archive_drafts", lang)
    if drafts_count > 0:
        drafts_label = f"{drafts_label} ({int(drafts_count)})"

    return build_keyboard(
        [
            [
                styled_button(tr("admin_btn_add", lang), callback_data="adm:add", style=STYLE_PRIMARY),
            ],
            [
                styled_button(
                    tr("admin_btn_add_series", lang),
                    callback_data="adm:add_series",
                    style=STYLE_PRIMARY,
                ),
            ],
            [
                styled_button(
                    ADMIN_BTN_MANAGE_DELETE,
                    callback_data="adm:manage_delete",
                    style=STYLE_DANGER,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_add_episodes", lang),
                    callback_data="adm:episodes",
                    style=STYLE_PRIMARY,
                ),
            ],
            [
                styled_button(
                    drafts_label,
                    callback_data="adm:adr:list",
                    style=STYLE_SUCCESS,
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
                styled_button(tr("admin_btn_backup", lang), callback_data="adm:backup", style=STYLE_SUCCESS),
            ],
        ]
    )


def admin_manage_delete_keyboard() -> InlineKeyboardMarkup:
    """خياران: المسلسلات المنشورة أو الأفلام المنشورة."""
    return build_keyboard(
        [
            [
                styled_button(
                    ADMIN_BTN_PUBLISHED_SERIES,
                    callback_data="adm:del:list:tv:0",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    ADMIN_BTN_PUBLISHED_MOVIES,
                    callback_data="adm:del:list:movie:0",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(ADMIN_BTN_BACK, callback_data="adm:menu"),
            ],
        ]
    )


def admin_published_works_keyboard(
    movies: Sequence[dict[str, Any]],
    media_type: str,
    page: int,
    total_pages: int,
    lang: str = "ar",
) -> InlineKeyboardMarkup:
    """
    قائمة الأعمال المنشورة (10 أعمال في كل صفحة).

    كل عمل له زر «🗑️ <العنوان> (<السنة>)» يفتح شاشة التأكيد، وتحتها
    أزرار التنقل بين الصفحات (عند وجود أكثر من صفحة) وزر الرجوع.
    """
    rows: list[list[InlineKeyboardButton]] = []

    for movie in movies:
        title = movie.get("title_en") or movie.get("title_ar") or "—"
        year = movie.get("year") or "—"
        rows.append(
            [
                styled_button(
                    f"🗑️ {title} ({year})",
                    callback_data=f"adm:del:confirm:{movie['id']}",
                    style=STYLE_DANGER,
                )
            ]
        )
        rows.append(
            [
                styled_button(
                    tr("admin_btn_change_poster", lang),
                    callback_data=f"adm:poster:{int(movie['id'])}:{POSTER_CTX_MANAGE}",
                    style=STYLE_PRIMARY,
                )
            ]
        )

    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(
            styled_button(
                ADMIN_BTN_PREV_PAGE,
                callback_data=f"adm:del:list:{media_type}:{page - 1}",
            )
        )
    if page + 1 < total_pages:
        nav.append(
            styled_button(
                ADMIN_BTN_NEXT_PAGE,
                callback_data=f"adm:del:list:{media_type}:{page + 1}",
            )
        )
    if nav:
        rows.append(nav)

    rows.append(
        [styled_button(ADMIN_BTN_BACK, callback_data="adm:manage_delete")]
    )
    return build_keyboard(rows)


def admin_delete_confirm_keyboard(movie_id: int, lang: str = "ar") -> InlineKeyboardMarkup:
    """زر «🗑️ تأكيد حذف العمل نهائياً» مع زر تغيير البوستر وزر الإلغاء."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_btn_change_poster", lang),
                    callback_data=f"adm:poster:{int(movie_id)}:{POSTER_CTX_MANAGE}",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    ADMIN_BTN_DELETE_CONFIRM,
                    callback_data=f"adm:del:do:{movie_id}",
                    style=STYLE_DANGER,
                )
            ],
            [
                styled_button(ADMIN_BTN_CANCEL, callback_data="adm:manage_delete"),
            ],
        ]
    )


def admin_archive_drafts_button(lang: str) -> InlineKeyboardMarkup:
    """زر واحد يفتح قائمة مسودات الأرشيف (يُستعمل في إشعار الأدمن)."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_btn_archive_drafts", lang),
                    callback_data="adm:adr:list",
                    style=STYLE_SUCCESS,
                ),
            ]
        ]
    )


def admin_archive_drafts_keyboard(
    drafts: Sequence[dict[str, Any]],
    lang: str,
) -> InlineKeyboardMarkup:
    """
    قائمة المسودات الجاهزة من قناة الأرشيف.

    في أعلى القائمة زر «🔄 إعادة فحص المسودات غير المطابقة» ثم زر
    «🚀 نشر الكل تلقائياً»، وتحتهما زر لكل مسودة «👁️ معاينة ونشر»
    يحمل اسم العمل وسنته.
    """
    rows: list[list[InlineKeyboardButton]] = []

    # إعادة فحص المسودات التي لم يجد لها المحلل نتيجة (أعلى القائمة)
    rows.append(
        [
            styled_button(
                tr("admin_archive_rescan", lang),
                callback_data="adm:adr:rescan",
                style=STYLE_PRIMARY,
            )
        ]
    )

    if drafts:
        rows.append(
            [
                styled_button(
                    tr("admin_archive_publish_all", lang),
                    callback_data="adm:adr:all",
                    style=STYLE_SUCCESS,
                )
            ]
        )

    for draft in drafts:
        title = draft.get("title") or "—"
        year = draft.get("year")
        suffix = f" ({year})" if year else ""
        kind = "📺" if draft.get("media_type") == "tv" else "🎬"
        mark = "" if draft.get("tmdb_id") else " ⚠️"
        rows.append(
            [
                styled_button(
                    f"👁️ معاينة ونشر — {kind} {title}{suffix}{mark}",
                    callback_data=f"adm:adr:view:{int(draft['id'])}",
                    style=STYLE_PRIMARY,
                )
            ]
        )

    rows.append(
        [
            styled_button(
                tr("btn_back", lang),
                callback_data="adm:menu",
                style=STYLE_PRIMARY,
            )
        ]
    )
    return build_keyboard(rows)


def admin_archive_draft_preview_keyboard(
    draft_id: int,
    lang: str,
) -> InlineKeyboardMarkup:
    """أزرار معاينة مسودة الأرشيف: نشر / تعديل النص / تغيير TMDB / حذف."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_archive_confirm_publish", lang),
                    callback_data=f"adm:adr:pub:{int(draft_id)}",
                    style=STYLE_SUCCESS,
                )
            ],
            [
                styled_button(
                    tr("admin_archive_edit_text", lang),
                    callback_data=f"adm:adr:edit:{int(draft_id)}",
                    style=STYLE_PRIMARY,
                ),
                styled_button(
                    tr("admin_archive_change_tmdb", lang),
                    callback_data=f"adm:adr:tmdb:{int(draft_id)}",
                    style=STYLE_PRIMARY,
                ),
            ],
            [
                styled_button(
                    tr("admin_btn_change_poster", lang),
                    callback_data=f"adm:adr:poster:{int(draft_id)}:{POSTER_CTX_PREVIEW}",
                    style=STYLE_PRIMARY,
                ),
            ],
            [
                styled_button(
                    tr("admin_archive_delete", lang),
                    callback_data=f"adm:adr:del:{int(draft_id)}",
                    style=STYLE_DANGER,
                )
            ],
            [
                styled_button(
                    tr("admin_archive_back_list", lang),
                    callback_data="adm:adr:list",
                    style=STYLE_PRIMARY,
                )
            ],
        ]
    )


def admin_archive_publish_all_keyboard(
    lang: str,
    target: str = "movie",
) -> InlineKeyboardMarkup:
    """أزرار تأكيد النشر الجماعي (أو الإلغاء) — مع القناة المختارة."""
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_archive_publish_all_yes", lang),
                    callback_data=f"adm:adr:allyes:{target}",
                    style=STYLE_SUCCESS,
                )
            ],
            [
                styled_button(
                    tr("admin_archive_publish_all_no", lang),
                    callback_data="adm:adr:list",
                    style=STYLE_PRIMARY,
                )
            ],
        ]
    )


def admin_archive_draft_search_keyboard(
    draft_id: int,
    results: Sequence[dict[str, Any]],
    lang: str,
) -> InlineKeyboardMarkup:
    """نتائج بحث TMDB لاختيار نتيجة بديلة لمسودة الأرشيف."""
    rows: list[list[InlineKeyboardButton]] = []
    for index, result in enumerate(results):
        title = result.get("title") or result.get("original_title") or "—"
        year = result.get("year") or "—"
        kind = "🎬" if result.get("media_type") == "movie" else "📺"
        rows.append(
            [
                styled_button(
                    f"{kind} {title} ({year})",
                    callback_data=f"adm:adr:pick:{int(draft_id)}:{index}",
                    style=STYLE_PRIMARY,
                )
            ]
        )

    rows.append(
        [
            styled_button(
                tr("btn_cancel", lang),
                callback_data="adm:adr:list",
                style=STYLE_PRIMARY,
            )
        ]
    )
    return build_keyboard(rows)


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
                    tr("admin_btn_change_poster", lang),
                    callback_data=f"adm:poster:{movie_id}:{POSTER_CTX_MANAGE}",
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
                tr("admin_btn_change_poster", lang),
                callback_data=f"adm:poster:{movie_id}:{POSTER_CTX_PREVIEW}",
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
            f"🎬 {(movie.get('title_en') or movie.get('title_ar') or '')}"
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
    protection_on: bool = False,
    delete_after_label: str = "",
) -> InlineKeyboardMarkup:
    """
    أزرار إعدادات النظام.

    `delete_after_label` نص المدة الحالية (مثال: «دقيقة واحدة») فيُعرض
    بجوار زر التحكم بمدة الحذف التلقائي.
    """
    delete_text = tr("admin_btn_delete_after", lang)
    if delete_after_label:
        delete_text = f"{delete_text}: {delete_after_label}"
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_btn_force_sub", lang),
                    callback_data="adm:force_sub",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    tr("admin_btn_channels", lang),
                    callback_data="adm:channels",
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
                styled_button(
                    delete_text,
                    callback_data="adm:delete_after",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(tr("btn_back", lang), callback_data="adm:menu"),
            ],
        ]
    )


# ---------------------------------------------------------------------------
# قنوات النشر (أفلام / مسلسلات / أنمي)
# ---------------------------------------------------------------------------
PUBLISH_TARGET_ORDER: tuple[str, ...] = ("movie", "series", "anime")


def admin_channels_keyboard(
    lang: str,
    channels: dict[str, str] | None = None,
) -> InlineKeyboardMarkup:
    """
    لوحة قنوات النشر الثلاث — يعرض كل زر القناة الحالية أو «غير مضبوطة».

    الضغط على زر قناة يفتح انتظار إدخال معرّفها (تُحفظ في قاعدة البيانات).
    """
    values = channels or {}
    rows: list[list[InlineKeyboardButton]] = []
    for target in PUBLISH_TARGET_ORDER:
        label = tr(f"admin_publish_target_{target}", lang)
        channel = (values.get(target) or "").strip()
        text = (
            f"{label}: {channel}"
            if channel
            else f"{label}: {tr('admin_channel_not_set', lang)}"
        )
        rows.append(
            [
                styled_button(
                    text,
                    callback_data=f"adm:ch:{target}",
                    style=STYLE_PRIMARY,
                )
            ]
        )
    rows.append(
        [styled_button(tr("btn_back", lang), callback_data="adm:settings")]
    )
    return build_keyboard(rows)


def admin_publish_target_keyboard(
    lang: str,
    action: str,
    action_id: int = 0,
) -> InlineKeyboardMarkup:
    """
    أزرار اختيار قناة النشر قبل نشر أي عمل.

    `action` نوع العملية (mv / sr / ad / all) و`action_id` معرّف العمل
    أو المسودة — ويُمرَّران في callback_data لتنفيذ النشر لاحقاً.
    """
    rows: list[list[InlineKeyboardButton]] = [
        [
            styled_button(
                tr("admin_publish_target_movie", lang),
                callback_data=f"adm:pt:{action}:{int(action_id)}:movie",
                style=STYLE_PRIMARY,
            ),
            styled_button(
                tr("admin_publish_target_series", lang),
                callback_data=f"adm:pt:{action}:{int(action_id)}:series",
                style=STYLE_PRIMARY,
            ),
            styled_button(
                tr("admin_publish_target_anime", lang),
                callback_data=f"adm:pt:{action}:{int(action_id)}:anime",
                style=STYLE_PRIMARY,
            ),
        ],
        [styled_button(tr("btn_cancel", lang), callback_data="adm:menu")],
    ]
    return build_keyboard(rows)


def admin_delete_after_keyboard(
    lang: str,
    current_seconds: int = 60,
) -> InlineKeyboardMarkup:
    """
    لوحة اختيار مدة الحذف التلقائي للفيديو (بالدقائق).

    الخيار المُفعَّل حالياً يحمل علامة ✅.
    """
    options = (1, 2, 5, 10, 30, 60)
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for minutes in options:
        seconds = minutes * 60
        active = int(current_seconds) == seconds
        label = format_delete_duration(seconds, lang)
        if active:
            label = "✅ " + label
        row.append(
            styled_button(
                label,
                callback_data=f"adm:set_delete_after:{seconds}",
                style=STYLE_SUCCESS if active else STYLE_PRIMARY,
            )
        )
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(
        [styled_button(tr("btn_back", lang), callback_data="adm:settings")]
    )
    return build_keyboard(rows)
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


# ---------------------------------------------------------------------------
# وضع «تجهيز الحلقات» — معاينة واحدة تتحدّث مع كل حلقة جديدة
# ---------------------------------------------------------------------------
def admin_prep_keyboard(
    season: int,
    lang: str,
    *,
    can_publish: bool = True,
) -> InlineKeyboardMarkup:
    """
    أزرار وضع تجهيز الحلقات.

        * «📂 الموسم الحالي: N (تغيير)» — يعرض الموسم الجاري ويتيح تغييره.
        * «🗑️ حذف آخر حلقة» و«✏️ تعديل رقم حلقة».
        * «✅ إنهاء ونشر» لعمل جديد، أو «✅ حفظ الحلقات» لعمل منشور
          (تُحدَّث حلقاته دون إعادة نشر البوستر).
    """
    finish_key = "admin_prep_finish_publish_btn" if can_publish else "admin_prep_finish_save_btn"
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_prep_current_season_btn", lang, season=int(season)),
                    callback_data="adm:prep:season",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    tr("admin_prep_delete_last_btn", lang),
                    callback_data="adm:prep:del_last",
                    style=STYLE_DANGER,
                ),
                styled_button(
                    tr("admin_prep_edit_number_btn", lang),
                    callback_data="adm:prep:edit",
                    style=STYLE_PRIMARY,
                ),
            ],
            [
                styled_button(
                    tr(finish_key, lang),
                    callback_data="adm:prep:finish",
                    style=STYLE_SUCCESS,
                )
            ],
            [
                styled_button(
                    tr("admin_prep_cancel_btn", lang),
                    callback_data="adm:prep:cancel",
                    style=STYLE_DANGER,
                )
            ],
        ]
    )


def admin_prep_season_keyboard(
    seasons: Sequence[int],
    current: int,
    lang: str,
) -> InlineKeyboardMarkup:
    """
    لوحة اختيار الموسم داخل وضع تجهيز الحلقات.

    الموسم الجاري يحمل علامة ✅، وكل موسم زرٌّ يغيّر الموسم الحالي
    (الحلقات الجديدة تُحفظ فيه).
    """
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for season in seasons:
        label = tr("admin_prep_season_btn", lang, season=int(season))
        if int(season) == int(current):
            label = "✅ " + label
        row.append(
            styled_button(
                label,
                callback_data=f"adm:prep:season:{int(season)}",
                style=STYLE_PRIMARY,
            )
        )
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(
        [styled_button(tr("admin_prep_back_btn", lang), callback_data="adm:prep:refresh", style=STYLE_DANGER)]
    )
    return build_keyboard(rows)


def admin_prep_episodes_keyboard(
    episodes: Sequence[dict[str, Any]],
    lang: str,
) -> InlineKeyboardMarkup:
    """
    قائمة حلقات الموسم الجاري — لاختيار الحلقة التي يُعدَّل رقمها.
    """
    buttons: list[InlineKeyboardButton] = []
    for episode in episodes:
        number = episode_number_of(episode)
        buttons.append(
            styled_button(
                tr("admin_prep_episode_btn", lang, number=number),
                callback_data=f"adm:prep:pick:{int(episode['id'])}",
                style=STYLE_PRIMARY,
            )
        )
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    rows.append(
        [styled_button(tr("admin_prep_back_btn", lang), callback_data="adm:prep:refresh", style=STYLE_DANGER)]
    )
    return build_keyboard(rows)


def admin_prep_published_keyboard(
    movie_id: int,
    lang: str,
) -> InlineKeyboardMarkup:
    """
    لوحة ما بعد النشر: زر «➕ إضافة حلقات لعمل منشور» فقط.

    لا تُنشر بوستر جديد — الحلقات الجديدة تُضاف إلى المنشور الأصلي
    فتُحدَّث فقرة الحلقات في المنشور فقط.
    """
    return build_keyboard(
        [
            [
                styled_button(
                    tr("admin_btn_add_episodes", lang),
                    callback_data="adm:episodes",
                    style=STYLE_PRIMARY,
                )
            ],
            [
                styled_button(
                    tr("admin_prep_back_btn", lang),
                    callback_data="adm:menu",
                    style=STYLE_DANGER,
                )
            ],
        ]
    )


def admin_series_results_keyboard(
    results: Sequence[dict[str, Any]],
    lang: str,
) -> InlineKeyboardMarkup:
    """
    نتائج TMDB للمسلسل الجديد: زر لكل نتيجة باسمها وسنة الإنتاج.

    البيانات مختلفة عن مسار الأفلام (adm:spick بدل adm:pick) لأن
    المسار ينتهي برفع الحلقات بالترتيب بدل مسودة عامة.
    """
    buttons: list[InlineKeyboardButton] = []
    for index, result in enumerate(results):
        title = result.get("title") or result.get("original_title") or "—"
        year = result.get("year") or "—"
        buttons.append(
            styled_button(
                f"📺 {title} ({year})",
                callback_data=f"adm:spick:{index}",
                style=STYLE_PRIMARY,
            )
        )
    rows = [buttons[index:index + 1] for index in range(0, len(buttons), 1)]
    rows.append([styled_button(tr("btn_cancel", lang), callback_data="adm:menu")])
    return build_keyboard(rows)


def profile_keyboard(lang: str) -> InlineKeyboardMarkup:
    """
    أزرار بطاقة الحساب.

    منها اللغة والمساعدة ودعوة الأصدقاء — فلم تعد في القائمة الرئيسية
    (تسعة أزرار فقط) فبقيت تصل منها.
    """
    rows: list[list[InlineKeyboardButton]] = []
    rows.append(
        [
            styled_button(tr("btn_change_lang", lang), callback_data="menu:lang", style=STYLE_PRIMARY),
            styled_button(tr("btn_help", lang), callback_data="menu:help", style=STYLE_PRIMARY),
        ]
    )
    rows.append(
        [
            styled_button(tr("btn_share", lang), callback_data="menu:share", style=STYLE_SUCCESS),
        ]
    )
    rows.append(
        [styled_button(tr("btn_main_menu", lang), callback_data="menu:home", style=STYLE_PRIMARY)]
    )
    return build_keyboard(rows)


def main_menu_reply_keyboard(lang: str) -> ReplyKeyboardMarkup:
    """
    الكيبورد السفلي الدائم الذي يحمل أزرار القائمة الرئيسية.

    يبقى ظاهراً أسفل الشاشة في كل الأوقات (لا يصعد مع الرسائل)،
    فيكون في متناول يد المستخدم دائماً.

    أزرار «عرض كل الأفلام/المسلسلات» حُذفت نهائياً، فبقي تسعة أزرار:
    بحث، أحدث الإضافات، الأعلى تقييماً، اقتراح، قائمتي، متابعة
    المشاهدة، اطلب عملاً، حسابي، القائمة الرئيسية.
    """
    def btn(action: str) -> KeyboardButton:
        return KeyboardButton(text=reply_text(action, lang))

    return ReplyKeyboardMarkup(
        keyboard=[
            [btn("search"), btn("latest")],
            [btn("top"), btn("random")],
            [btn("my_list"), btn("continue")],
            [btn("request"), btn("profile")],
            [btn("home")],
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
