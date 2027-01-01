"""사람이 확인을 끝낸 '못 이은 줄'(product_change_closed): 이슈에서 빼고, 달라지면 다시 올린다."""
from __future__ import annotations

import copy
import datetime as dt
import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import product_change_auto as a
import product_change_candidates as pcc
import product_change_closed as c
import product_change_rules as r
from tests import test_product_change_auto as base

TODAY = base.TODAY
URL = "https://www.mfds.go.kr/brd/m_76/view.do?seq=1"
NOTICE = base.doc("2026년 2월 대조약 선정 및 변경 공고", "(2026.2.26. 기준)\n연번\t업체명\t제품명\t비고\n1\t가상제약\t가상클로바잠정10밀리그램\t대조약 취소\n2\t다른제약\t없는정\n3\t다른제약\t모르는정",
                  id="ntc0004-1", date="2026-02-26", url=URL)
ITEMS = [r.Item("300000001", "없는정(나정)", "옛제약", True, ("Z1",), (), "흰색의 정제"), r.Item("300000002", "없는정100밀리그램", "옛제약", True, ("Z1",), (), "흰색의 정제")]


def permits(*more, drop=(), **change):
    """시험 허가 자료에 품목을 더한다. change = {품목: Item 의 칸 값}."""
    items = [*base.PERMITS.items.values(), *(replace(i, **change.get("s" + i.seq, {})) for i in (*ITEMS, *more) if i.seq not in drop)]
    return r.Permits(items, {**base.PERMITS.codes, "Z1": "없는 성분염산염"})


def shut(kind="other", rows=("없는정 / 다른제약",), watch=None, seen=ITEMS[:1], checked_on="2026-12-31"):
    watch = {"main": ["없는성분"], "form": "정제", "amount": "20mg"} if watch is None else watch
    return [c.Closed("ntc0004-1", NOTICE.title, NOTICE.date, URL, "a" * 12, [c.Row(x, kind, "까닭", checked_on, watch, {i.seq: c.item_print(i) for i in seen}) for x in rows])]


class Again(unittest.TestCase):
    """닫은 줄을 다시 올리는 때."""
    def go(self, pm, s=None, page="a" * 12):
        return c.reopened(s or shut(), pm, {"ntc0004-1": page}).get("ntc0004-1", {})

    def test_same_data_stays_closed(self):
        self.assertEqual(self.go(permits()), {})                                          # 100밀리그램은 이 줄의 함량이 아니다
        self.assertEqual(self.go(permits(drop=("300000001",))), {})                       # 없어진 것은 올리지 않는다
        self.assertEqual(c.reopened(shut(), permits(), {}), {})                           # 화면을 받지 못한 날

    def test_new_product_or_changed_product_or_changed_page(self):
        new = r.Item("300000003", "새없는정20밀리그램", "새제약", True, ("Z1",), (), "")
        for pm, page, want in ((permits(new), "a" * 12, "새 품목 300000003 " + c.item_print(new)),
                               (permits(replace(new, name="새없는제")), "a" * 12, "새 품목 300000003"),           # 제형도 함량도 읽히지 않으면 사람이 본다
                               (permits(s300000001={"chart": "흰색의 캡슐제"}), "a" * 12, "허가 내용이 바뀌었다 300000001"),
                               (permits(s300000001={"name": "없는정50밀리그램"}), "a" * 12, "허가 내용이 바뀌었다 300000001"),
                               (permits(), "b" * 12, "원문 화면이 바뀌었다 bbbbbbbbbbbb")):
            self.assertIn(want, self.go(pm, page=page).get("없는정 / 다른제약", ""), want)
        for other in (dict(active=False), dict(name="새없는정20밀리그램(수출용)"), dict(name="새없는정100밀리그램"), dict(name="새없는캡슐20밀리그램"), dict(main=("M1",))):
            self.assertEqual(self.go(permits(replace(new, **other))), {}, other)

    def test_no_product_row_wakes_up_with_the_first_product(self):
        s = shut("none", watch={"generic": "신선액상혈장"}, seen=())
        blood = lambda n: r.Item("300000009", f"가상혈액원({n})", "가상", True, (), (), "")          # noqa: E731
        self.assertEqual(self.go(permits(blood("신선동결혈장")), s), {})
        self.assertIn("300000009", self.go(permits(blood("신선 액상 혈장")), s)["없는정 / 다른제약"])

    def test_text_row_only_watches_the_page(self):
        s = shut("text", watch={}, seen=())
        self.assertEqual((self.go(permits(), s), list(self.go(permits(), s, "b" * 12))), ({}, ["없는정 / 다른제약"]))


class Line(unittest.TestCase):
    HEAD = f"- [공고 [정정] (2월)]({URL}) 2026-02-26: "

    def test_only_the_closed_row_leaves(self):
        rows = ("가 주사제 (6%, 10%) (신규): 제형을 읽지 못했다", "성분 채혈 혈소판: 없다", "복합제 31품목: 알 수 없다")
        s = shut(rows=rows)[0]
        for text, want in ((", ".join(rows), ""), (f"{rows[0]}, 남는 줄", "남는 줄"), (f"남는 줄, {rows[1]}, 다른 줄", "남는 줄, 다른 줄"), (f"남는 줄, {rows[2]}", "남는 줄"),
                           ("백혈구 제거 성분 채혈 혈소판: 없다", "백혈구 제거 성분 채혈 혈소판: 없다"), ("성분 채혈 혈소판: 없다고 한다", "성분 채혈 혈소판: 없다고 한다"),
                           ("복합제 30품목: 알 수 없다", ""), (c.mark(rows[0], "새 품목 300000003 0123456789") + ", 남는 줄", "남는 줄"), (f"{rows[1]} 외 3줄", " 외 3줄")):
            self.assertEqual(c.strip(self.HEAD + text, s), self.HEAD + want if want else "", text)

    def test_reread_rows(self):
        s = shut(rows=("복합제 31품목: 알 수 없다",))[0]
        self.assertEqual(c.left(["복합제 30품목: 알 수 없다", "남는 줄"], s, {}), ["남는 줄"])
        self.assertEqual(c.left(["복합제 32품목: 알 수 없다"], s, {s.rows[0].row: "새 품목 1"}), ["복합제 32품목: 알 수 없다 (다시 봄: 새 품목 1)"])
        self.assertEqual(c.left(["줄"], None, {}), ["줄"])


class Run(unittest.TestCase):
    """이슈 본문까지. 워크플로가 닫는 조건은 '표의 글도 뺀 줄도 없는 본문'이다."""
    CLOSES = staticmethod(lambda body: bool(body) and not re.search(r"(?m)^(\| `|- \[)", body))

    def go(self, s, told, *, board=(), pages=None, pm=None, loaded=("ntc0004-1",), late="", **k):
        db = base.FakeDb({"rules": a.rules_print()}, loaded=loaded)
        db.permits = lambda: pm or permits()
        rd = {"board": lambda since, t, skip: ([d for d in board if not skip(d)], []), "fr": lambda *x: [], "stored": lambda *x: [],
              "closed": lambda x, t: ({"ntc0004-1": "a" * 12} if pages is None else pages, late)}
        with mock.patch.object(a, "screen_ready", lambda *x: True), mock.patch.object(c, "load", return_value=s):
            return a.run(db, today=TODAY, readers=rd, apply=True, intake=base.INTAKE, told=told, **k)

    def setUp(self):
        self.told = a.markdown([], {}, [(NOTICE, r.Result("auto", unlinked=["없는정 / 다른제약", "모르는정 / 다른제약"]))])

    def test_closed_rows_leave_and_the_last_one_closes_the_issue(self):
        one = self.go(shut(), self.told)
        self.assertNotIn("없는정", one["issue"])
        self.assertIn("모르는정 / 다른제약", one["issue"])
        self.assertEqual((one["markdown"], self.CLOSES(one["issue"]), one["closed"]["other"]), ("", False, 1))
        self.assertIn("없는정 / 다른제약 → 까닭 (2026-12-31)", one["summary"])
        both = self.go(shut(rows=("없는정 / 다른제약", "모르는정 / 다른제약")), self.told)
        self.assertEqual((both["markdown"], both["late"], self.CLOSES(both["issue"])), ("", {}, True))
        self.assertIn("남은 0건", both["issue"])
        self.assertEqual(self.go(shut(rows=("없는정 / 다른제약", "모르는정 / 다른제약")), "")["issue"], "")          # 닫힌 뒤에는 새로 열 것이 없다

    def test_reading_the_notice_again_gives_the_same_answer(self):
        for told in (self.told, ""):
            out = self.go(shut(), told, board=[NOTICE], loaded=(), backfill=True, days=400)
            self.assertNotIn("없는정", out["issue"])
            self.assertIn("모르는정 / 다른제약", out["issue"])
        self.assertEqual(self.go(shut(), self.told, board=[NOTICE], loaded=(), backfill=True, days=400)["markdown"], "")          # 줄이 줄어든 것은 새 소식이 아니다

    def test_a_reopened_row_is_told_once_and_leaves_when_checked_again(self):
        new = r.Item("300000003", "새없는정20밀리그램", "새제약", True, ("Z1",), (), "")
        rows = ("없는정 / 다른제약", "모르는정 / 다른제약")
        for told in ("", self.told):                                                      # 이슈가 닫혀 있어도, 다른 줄이 남아 있어도
            s = shut(rows=rows[:1] if told else rows)
            first = self.go(s, told, pm=permits(new))
            for text in (first["markdown"], first["issue"]):
                self.assertIn(f"없는정 / 다른제약 (다시 봄: 새 품목 300000003 {c.item_print(new)})", text)
            self.assertEqual(first["reopened"], {"ntc0004-1": len(s[0].rows)})
            again = self.go(s, first["issue"] + "\n" + first["markdown"], pm=permits(new))
            self.assertEqual((again["markdown"], again["issue"]), ("", first["issue"]))
            done = shut(rows=rows, seen=(ITEMS[0], new))
            self.assertTrue(self.CLOSES(self.go(done, first["issue"], pm=permits(new))["issue"]))
            linked = self.go([], first["issue"], pm=permits(new))                          # 닫은 기록을 지우면 줄은 그대로 남는다
            self.assertIn("없는정", linked["issue"])

    def test_reread_and_reopened_on_the_same_day_is_one_row(self):
        out = self.go(shut(), self.told, board=[NOTICE], loaded=(), backfill=True, days=400, pages={"ntc0004-1": "b" * 12})
        self.assertEqual((out["issue"].count("다시 봄"), out["issue"].count("없는정"), out["markdown"].count("다시 봄")), (1, 1, 1))

    def test_changed_page_and_unread_page(self):
        out = self.go(shut(), "", pages={"ntc0004-1": "b" * 12})
        self.assertIn("원문 화면이 바뀌었다", out["markdown"])
        out = self.go(shut(rows=("없는정 / 다른제약", "모르는정 / 다른제약")), self.told, pages={}, late="ntc0004-1 화면을 받지 못했다")
        self.assertEqual((out["markdown"] and "다시 봄" in out["markdown"], out["late"]), ("", {"closed": "ntc0004-1 화면을 받지 못했다"}))     # 종료 1 이라 닫지 않는다


class Pages(unittest.TestCase):
    PAGE = '<div class="bv_cont"><p>공고 본문</p></div>'

    def test_page_print_and_failures(self):
        import mfds_attachment as ma
        with mock.patch.object(ma, "parse_board_page", return_value=("본문\n 글", [{"name": "가.pdf", "url": "u1"}])):
            self.assertEqual(a.read_page(URL, lambda u: b""), c.page_print("본문 글", [{"name": "가.pdf", "url": "u1"}]))
            self.assertNotEqual(a.read_page(URL, lambda u: b""), c.page_print("본문 글", [{"name": "가.pdf", "url": "u2"}]))
        with mock.patch.object(ma, "parse_board_page", return_value=("", [])), self.assertRaises(a.ReadFail):
            a.read_page(URL, lambda u: b"")
        two = [*shut(), replace(shut()[0], doc="ntc0004-2")]
        with mock.patch.object(a.time, "sleep"), mock.patch.object(a, "board_get"):
            for error, n in (("화면을 받지 못했다", 2), ("식약처가 요청을 막음", 1)):              # 막히면 더 묻지 않는다
                with mock.patch.object(a, "read_page", side_effect=a.ReadFail(error)) as read:
                    got, bad = a.closed_pages(two, TODAY)
                    self.assertEqual((got, read.call_count, bad.count(error)), ({}, n, n))
            with mock.patch.object(a, "read_page", return_value="x") as read:
                self.assertEqual(a.closed_pages(shut(checked_on="2025-01-01"), TODAY), ({}, ""))     # 오래된 글은 허가 자료만 견준다
                read.assert_not_called()


class File(unittest.TestCase):
    def test_the_file(self):
        docs = c.load()
        rows = [x for d in docs for x in d.rows]
        self.assertTrue(rows)
        for d in docs:
            linked = [n for it in pcc.load_reviews()["items"] if it.get("link", {}).get("doc") == d.doc for n in it["link"].get("rows", [])]
            for x in d.rows:
                self.assertLessEqual(dt.date.fromisoformat(d.date).isoformat(), x.checked_on)
                self.assertFalse([n for n in linked if x.row.startswith(n)], x.row)                # 이은 줄을 닫지 않는다
                self.assertNotRegex(x.row + x.why, r"[\w.]+@|\d{3}-\d{2}-\d{5}")

    def test_what_a_row_needs(self):
        good = {"doc": "ntc0004-1", "title": "공고", "date": "2026-02-26", "url": URL, "page": "a" * 12,
                "rows": [{"row": "없는정", "kind": "other", "why": "까닭", "checked_on": "2026-12-31", "watch": {"main": ["가"]}, "seen": ["300000001 0123456789"]}]}

        def load(change_row=None, twice=False, **change):
            x = {**copy.deepcopy(good), **change}
            for k, v in (change_row or {}).items():
                x["rows"][0].pop(k) if v is None else x["rows"][0].__setitem__(k, v)
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / "c.json"
                p.write_text(json.dumps({"docs": [x] * (1 + twice)}, ensure_ascii=False), encoding="utf-8")
                return c.load(p)
        load()
        load({"kind": "none", "seen": None})
        load({"kind": "text", "seen": None, "watch": None})
        for bad in ({"kind": "none", "seen": None, "watch": None}, {"kind": "other", "seen": None}, {"kind": "unsure", "seen": None}, {"kind": "text"}, {"kind": "몰라"}, {"why": ""},
                    {"watch": {"form": "정제"}}, {"watch": {"main": ["가"], "mian": ["나"]}}, {"seen": ["300000001 xyz"]}, {"checked_on": "어제"}):
            with self.subTest(bad), self.assertRaises(ValueError):
                load(bad)
        for bad in ({"url": "https://example.com/1"}, {"page": ""}, {"rows": []}, {"twice": True}):
            with self.subTest(bad), self.assertRaises(ValueError):
                load(**bad)


if __name__ == "__main__":
    unittest.main()
