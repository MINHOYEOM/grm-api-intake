"""238 위탁 제조소 처분 — 처분문 읽기, 매일 작업의 표 바꾸기, 이슈, 되돌리기. 연결 규칙은 tests/sql/member_signal_consign_cert_reexam.sql.

처분문은 식약처가 쓰는 모양만 따르고 업체·날짜는 지어냈다.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import link_mfds_signal_products as link  # noqa: E402
import mfds_consign_stop as mcs  # noqa: E402
import product_change_auto as auto  # noqa: E402
import test_mfds_signal_products_1228 as base  # noqa: E402

MIG = ROOT / "web" / "migrations"
UP = (MIG / "238_member_signal_consign_cert_reexam.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "238_member_signal_consign_cert_reexam_down.sql").read_text(encoding="utf-8")


def short(text):
    return [(r["label"], r["stop_from"], r["stop_to"], r["forms"], r["unread"]) for r in mcs.read(text)]


class Read(unittest.TestCase):
    def test_form_suspension(self):
        self.assertEqual(short("○ 해당 제형(정제) 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)"),
                         [("정제 제조업무정지", "2027-01-11", "2027-02-10", ["tab"], None)])

    def test_end_date_without_a_year(self):
        self.assertEqual(short("해당제형(캡슐제) 제조업무정지 15일(2027. 1. 11. ~ 1. 25.)")[0][1:3], ("2027-01-11", "2027-01-25"))

    def test_whole_site(self):
        self.assertEqual(short("전 제조업무정지 1개월(2027.1.11.~2027.2.10.)"), [("전 제조업무정지", "2027-01-11", "2027-02-10", None, None)])

    def test_circled_numbers_are_separate_actions(self):
        got = short("① 해당 제형(정제) 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)\n② 해당 품목 제조업무정지 3개월(2027. 1. 11. ~ 2027. 4. 10.)")
        self.assertEqual([x[0] for x in got], ["정제 제조업무정지"])

    def test_what_does_not_stop_the_site_is_not_read(self):
        for t in ("해당 품목 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)", "수입업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)",
                  "해당 품목 판매업무정지 1개월", "해당 제형(정제) 제조업무정지 1개월에 갈음한 과징금 100만원", ""):
            self.assertEqual(mcs.read(t), [], t)

    def test_unknown_words_are_not_guessed(self):
        for t, why in (("해당 제형(가나다제) 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)", "모르는 제형 이름"),
                       ("해당 제형(정제) 제조업무정지 1개월", "기간을 읽지 못했다"), ("전 제조업무정지 1개월", "기간을 읽지 못했다")):
            self.assertIn(why, mcs.read(t)[0]["unread"], t)

    def test_wide_action_that_could_not_be_read_leaves_one_row(self):
        raw = {"ENTP_NAME": "예시제조(주)", "ADM_DISPS_NAME": "제조 관련 처분 1개월"}
        got = mcs.rows("r1", raw, ["firm"])
        self.assertEqual([(r["ordinal"], r["unread"]) for r in got], [(1, "제조가 멈추는 범위를 읽지 못했다")])
        self.assertEqual(mcs.rows("r1", raw, ["items"]), [])
        self.assertEqual(mcs.rows("r1", dict(raw, ENTP_NAME=""), ["firm"]), [])

    def test_form_codes_exist_in_the_shared_function(self):
        # 제형 판정은 236 의 mfds_item_form 한 벌만 쓴다 — 여기 적은 코드는 모두 그 함수가 내는 것이어야 한다
        sql = (MIG / "236_member_signal_other_firm_cases.sql").read_text(encoding="utf-8")
        body = sql[sql.index("function public.mfds_item_form("):]
        known = set(re.findall(r"'([a-z]+(?:-[a-z]+)*)'", body[:body.index("$$;")]))
        self.assertEqual({c for same, near, _ in mcs.FORMS.values() for c in same + near} - known, set())


class Names(unittest.TestCase):
    """240 처분 사유에 따옴표로 적힌 제품 이름."""
    BODY = ("○ 수탁자는 기준서를 지켜야 하나\n ① 자사 기준서 ‘품질관리 업무규정(문서번호: AA-01)’에 따라 기록하지 않고\n"
            "  - 동 업체는 ‘가나정’의 시험 때 기록하지 않았고 ‘다라캡슐10/5밀리그램’(제조번호: 1)[위탁자: 가상제약(주)]을 수탁 제조하면서\n"
            "  - ‘마바탕산(단미엑스혼합제)‘의 기록서를 작성하지 않은 사실이 있음")

    def test_names_with_and_without_the_consignor(self):
        got = mcs.rows("r1", {"ENTP_NAME": "예시제조(주)", "ADM_DISPS_NAME": "전 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)", "EXPOSE_CONT": self.BODY}, ["firm"])
        names = got[0]["names"]
        self.assertIn({"name": "가나정"}, names)
        self.assertIn({"name": "다라캡슐10/5밀리그램", "firm": "가상제약(주)"}, names)
        self.assertIn({"name": "마바탕산(단미엑스혼합제)"}, names)
        self.assertFalse([n for n in names if "업무규정" in n["name"]])

    def test_nothing_quoted(self):
        self.assertEqual(mcs.rows("r1", {"ENTP_NAME": "예시제조(주)", "ADM_DISPS_NAME": "전 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)"}, ["firm"])[0]["names"], [])


class Daily(unittest.TestCase):
    def go(self, save=None, **kw):
        db = base.FakeDb()
        db.t["raw_signals"].append(db.sig("s9", "admin-action", ENTP_NAME="예시제조(주)", ADM_DISPS_NAME="전 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)"))
        calls = []
        def keep(rows, seen):
            calls.append((rows, seen))
            return save(rows, seen) if save else {"rows": len(rows)}
        return calls, link.run(db, **{"apply": True, "sleep": lambda s: None, "save_stops": keep, **kw})

    def test_every_run_replaces_the_table(self):
        calls, rep = self.go()
        self.assertEqual(([(r["raw_signal_id"], r["label"]) for r in calls[0][0]], calls[0][1]), ([("s9", "전 제조업무정지")], 3))
        self.assertEqual(rep["stops"], {"dispositions": 1, "unread_all": 0, "saved": {"rows": 1}})

    def test_partial_and_preview_runs_do_not_touch_it(self):
        for kw in ({"apply": False}, {"limit": 1}, {"lookups_only": True}):
            self.assertEqual(self.go(**kw)[0], [], kw)

    def test_before_238_it_is_skipped_and_said(self):
        self.assertEqual(self.go(save=lambda r, s: None)[1]["stops"]["saved"], "238 없음")

    def test_public_log_has_counts_and_ids_only(self):
        db = link.Db.__new__(link.Db)
        answers = {"mfds_signal_stop_replace": {"rows": 1, "written": 1, "removed": 0},
                   "mfds_consign_report": {"products": 2, "held": {"noform": 1}, "unread": [{"id": "s9", "title": "예시제조(주)", "why": "x"}]}}
        db._call = lambda name, body: dict(answers[name])
        self.assertEqual(db.save_stops([], 1), {"rows": 1, "written": 1, "removed": 0, "products": 2, "held": {"noform": 1}, "unread": ["s9"]})


class Issue(unittest.TestCase):
    def test_unread_actions_become_issue_rows(self):
        class Http:
            code = 200
            def post(self, url, **k):
                self.url = url
                body = {"unread": [{"id": "s9", "date": "2027-01-05", "title": "[행정처분] 예시", "url": "https://example.test/s9", "why": "기간을 읽지 못했다"}]}
                return type("R", (), {"status_code": self.code, "json": lambda s: body})()
        db = auto.Db.__new__(auto.Db)
        db.http, db.base, db.h = Http(), "https://db.test/rest/v1/", {}
        (doc, res), = db.consign_unread()
        self.assertEqual((doc.id, res.why), ("s9", "위탁 제조소 처분: 기간을 읽지 못했다"))
        db.http.code = 404                       # 238 을 올리기 전
        self.assertEqual(db.consign_unread(), [])
        db.http.code = 500
        with self.assertRaises(auto.ReadFail):
            db.consign_unread()


class Migration(unittest.TestCase):
    def test_everything_made_is_undone(self):
        made = set(re.findall(r"create or replace function public\.(\w+)", UP))
        self.assertEqual(made - set(re.findall(r"drop function if exists public\.(\w+)", DOWN)), set())
        self.assertIn("drop table if exists public.mfds_signal_stop", DOWN)

    def test_nothing_is_open_to_visitors(self):
        shut = re.search(r"revoke all on function ([^;]*?)\s+from public, anon, authenticated, service_role;", UP).group(1)
        self.assertEqual(set(re.findall(r"public\.(\w+)\(", shut)), set(re.findall(r"create or replace function public\.(\w+)", UP)))
        self.assertIn("alter table public.mfds_signal_stop enable row level security", UP)
        self.assertNotRegex(UP, r"grant [^;]*\bto\b[^;]*\b(anon|authenticated)\b")

    def test_screen_words_do_not_claim_production_stops(self):
        code = re.sub(r"--[^\n]*", "", UP)
        for w in ("생산이 멈", "생산 중단", "생산할 수 없"):
            self.assertNotIn(w, code)


class Migration240(unittest.TestCase):
    UP = (MIG / "240_member_signal_consign_names.sql").read_text(encoding="utf-8")
    DOWN = (MIG / "rollback" / "240_member_signal_consign_names_down.sql").read_text(encoding="utf-8")

    def test_rollback_puts_the_238_functions_back_word_for_word(self):
        for name in ("mfds_signal_stop_replace", "member_consign_links"):
            start = UP.index(f"create or replace function public.{name}(")
            self.assertIn(UP[start:UP.index("$$;", start) + 3], self.DOWN, name)

    def test_what_is_new_is_closed_and_undone(self):
        new = set(re.findall(r"create or replace function public\.(\w+)", self.UP)) - set(re.findall(r"create or replace function public\.(\w+)", UP))
        self.assertEqual(new, set(re.findall(r"drop function if exists public\.(\w+)", self.DOWN)))
        shut = re.search(r"revoke all on function ([^;]*?)\s+from public, anon, authenticated, service_role;", self.UP).group(1)
        self.assertEqual(new, set(re.findall(r"public\.(\w+)\(", shut)))
        self.assertEqual(set(re.findall(r"add column if not exists (\w+)", self.UP)), set(re.findall(r"drop column if exists (\w+)", self.DOWN)))


if __name__ == "__main__":
    unittest.main()
