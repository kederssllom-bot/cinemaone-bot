"""فحص أزرار تنقل الحلقات (السابقة/التالية) — يعتمد على episode_number الحقيقي."""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from user_handlers import episode_nav_targets, season_episodes

PASSED, FAILED = [], []


def check(cond, label):
    (PASSED if cond else FAILED).append(label)
    print(("  OK   " if cond else "  FAIL ") + "| " + label)


async def main():
    path = tempfile.mktemp(suffix=".db")
    db = Database(path)
    try:
        await db.connect()
        await db.init()
        mid = await db.create_movie(code="NAVTEST", media_type="tv", title_ar="مسلسل")
        ids = {}
        for season, count in ((1, 3), (2, 2)):
            for number in range(1, count + 1):
                eid = await db.add_episode(mid, season=season, episode=number, quality="720p")
                ids[(season, number)] = eid
        episodes = await db.get_episodes(mid)

        s1 = [e["episode_number"] for e in season_episodes(episodes, 1)]
        s2 = [e["episode_number"] for e in season_episodes(episodes, 2)]
        check(s1 == [1, 2, 3], "ترتيب الموسم 1 بالأرقام الحقيقية %s" % s1)
        check(s2 == [1, 2], "ترتيب الموسم 2 بالأرقام الحقيقية %s" % s2)

        prev, nxt = episode_nav_targets(episodes, 1, ids[(1, 1)])
        check(prev is None, "أول حلقة: بلا زر السابقة")
        check(nxt == ids[(1, 2)], "أول حلقة: التالي هو الحلقة 2")

        prev, nxt = episode_nav_targets(episodes, 1, ids[(1, 2)])
        check(prev == ids[(1, 1)], "حلقة وسطى: السابق صحيح")
        check(nxt == ids[(1, 3)], "حلقة وسطى: التالي صحيح")

        prev, nxt = episode_nav_targets(episodes, 1, ids[(1, 3)])
        check(prev == ids[(1, 2)], "آخر حلقة في الموسم: السابق صحيح")
        check(nxt == ids[(2, 1)], "آخر حلقة في الموسم: التالي = أول حلقة في الموسم التالي")

        prev, nxt = episode_nav_targets(episodes, 2, ids[(2, 1)])
        check(prev is None, "أول حلقة في الموسم الثاني: بلا زر السابق")
        check(nxt == ids[(2, 2)], "أول حلقة في الموسم الثاني: التالي صحيح")

        prev, nxt = episode_nav_targets(episodes, 2, ids[(2, 2)])
        check(prev == ids[(2, 1)], "آخر حلقة: السابق صحيح")
        check(nxt is None, "آخر حلقة في آخر موسم: بلا زر التالي")

        prev, nxt = episode_nav_targets(episodes, 1, 999999)
        check(prev is None and nxt is None, "حلقة غير موجودة: بلا أزرار")

        from keyboards import episode_nav_keyboard
        from locales import tr

        kb = episode_nav_keyboard(mid, ids[(1, 2)], ids[(1, 3)], "ar")
        labels = [b.text for row in kb.inline_keyboard for b in row]
        datas = [b.callback_data for row in kb.inline_keyboard for b in row]
        check(tr("btn_prev_episode", "ar") in labels, "زر الحلقة السابقة موجود")
        check(tr("btn_next_episode", "ar") in labels, "زر الحلقة التالية موجود")
        check(("snav:%d:%d" % (mid, ids[(1, 3)])) in datas, "callback_data التالي صحيح")

        kb1 = episode_nav_keyboard(mid, None, ids[(1, 2)], "ar")
        labels1 = [b.text for row in kb1.inline_keyboard for b in row]
        check(tr("btn_prev_episode", "ar") not in labels1, "أول حلقة: بلا زر السابق في الكيبورد")

        kb_last = episode_nav_keyboard(mid, ids[(1, 3)], ids[(2, 1)], "ar")
        datas_last = [b.callback_data for row in kb_last.inline_keyboard for b in row]
        check(("snav:%d:%d" % (mid, ids[(2, 1)])) in datas_last, "زر التالي ينقل لأول حلقة في الموسم التالي")
    finally:
        await db.close()
        if os.path.exists(path):
            os.remove(path)

    print("\nنجح: %d | فشل: %d" % (len(PASSED), len(FAILED)))
    if FAILED:
        print("الفاشلة:")
        for item in FAILED:
            print("  -", item)
        sys.exit(1)


asyncio.run(main())
