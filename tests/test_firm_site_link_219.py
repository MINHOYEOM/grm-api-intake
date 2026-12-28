"""[219·220 2026-12-28] 같은 공장의 다른 기관 기록 — 잇는 규칙, 매일 작업, 업체 화면.

SQL 동작은 tests/sql/firm_site_link.sql · wl_fei_inspection_statement.sql 이 빈 PostgreSQL 에서 돌려 본다.
"""
from __future__ import annotations

import json
import re
import shutil
import unittest
from unittest import mock

import firm_site_link as fsl
import firm_site_match as fsm
from tests import test_firm_history_1223 as hist

MIG = hist.WEB / "migrations"
FEI = "3007163376"
ADDR = "Plot No. 12, Demo Industrial Estate, Baddi, Solan 173205"


def site(fei="3000000001", city="Baddi", addresses=(ADDR,), country="IN", name="Demo Pharma Ltd"):
    return fsm.Site(fei, country, {name}, {city}, list(addresses), set())


class MatchRuleTest(unittest.TestCase):
    def test_street_address_confirms_and_name_alone_does_not(self):
        d = fsm.match("Demo Pharmaceuticals Limited", "Plot No 12, Demo Industrial Estate, Baddi 173205", "IN", [site()])
        self.assertEqual((d.status, d.fei, d.basis), ("confirmed", "3000000001", "name_address"))
        d = fsm.match("Demo Pharma Ltd", "", "IN", [site()])
        self.assertNotEqual(d.status, "confirmed")

    def test_other_plant_of_same_company_is_not_joined(self):
        d = fsm.match("Demo Pharma Ltd", "Survey 99, Other Village, Hyderabad 500001", "IN", [site()])
        self.assertNotEqual(d.status, "confirmed")

    def test_two_plants_in_one_city_stay_candidates(self):
        a, b = site("3000000001", "Milan", (), "IT"), site("3000000002", "Milan", (), "IT")
        self.assertNotEqual(fsm.match("Demo Pharma Ltd", "Via Roma 1, Milan", "IT", [a, b]).status, "confirmed")
        self.assertEqual(fsm.match("Demo Pharma Ltd", "Via Roma 1, Milan", "IT", [a]).basis, "name_city")
        # 수입경보는 도시만으로는 잇지 않는다.
        self.assertNotEqual(fsm.match("Demo Pharma Ltd", "Via Roma 1, Milan", "IT", [a], city_only_ok=False).status, "confirmed")


def _fake(parts, applied):
    def call(name, body):
        if name == "grm_firm_site_inputs":
            return sorted((r for r in parts[body["p_part"]] if r["id"] > body["p_after"]), key=lambda r: r["id"])[:body["p_limit"]]
        applied.append(body)
        return {"rows": len(body["p_rows"]), "rows_before": 0, "skipped": False}
    return call


class DailyJobTest(unittest.TestCase):
    PARTS = {
        "inspection": [{"id": "3000000001", "n": ["Demo Pharma Ltd"], "city": ["Milan"], "c": ["IT"], "z": None}],
        "f483": [{"id": "f", "fei": "bad", "n": "x", "c": "Italy", "b": ""}],
        "letter": [{"id": "w", "fei": "3000000001", "n": "Demo Pharma Ltd", "c": "IT", "b": ""}],
        "mfds": [{"id": "m1", "source": "MFDS", "n": "Demo Pharma Ltd", "a": "Via Roma 1, Milan", "c": "이탈리아"},
                 {"id": "m2", "source": "MFDS", "n": "(주)없는회사", "a": "서울", "c": "대한민국"}],
        "ncr": [{"id": "n1", "source": "EU GMP", "n": "Demo Pharma Ltd", "a": "Elsewhere", "c": "Nowhereland"}],
        "alert": [{"id": "a1", "n": "Demo Pharma Ltd", "a": json.dumps([{"address": "Via Roma 1, Milan"}, {"address": "B"}]), "c": "ITALY"}],
    }

    def test_only_confirmed_rows_are_sent(self):
        applied = []
        lines, rc = fsl.run(_fake(self.PARTS, applied), apply=False)
        self.assertEqual(rc, 0)
        self.assertTrue(applied[0]["p_dry_run"])
        self.assertEqual([(r["source_ref"], r["fei"], r["basis"]) for r in applied[0]["p_rows"]], [("m1", "3000000001", "name_city")])
        self.assertIn("Nowhereland 1", "\n".join(lines))

    def test_missing_function_is_skipped_and_empty_source_stops(self):
        self.assertEqual(fsl.run(lambda *_: None, apply=True)[1], 0)
        applied = []
        lines, rc = fsl.run(_fake(dict(self.PARTS, inspection=[]), applied), apply=True)
        self.assertEqual((rc, applied), (1, []))

    def test_short_fei_is_held_and_does_not_promote_the_other_plant(self):
        # 2026-12-28 첫 실행: 실사 자료의 '405' 가 그대로 넘어가 표의 check(23514)에 걸려 전부 되돌아갔다.
        def insp(fei, name="Demo Pharma Ltd"):
            return {"id": fei, "n": [name], "city": ["Milan"], "c": ["IT"], "z": None}
        other = insp("3000000009", "Elsewhere Chem Ltd")
        letter = [{"id": "w", "fei": "3000000009", "n": "Elsewhere Chem Ltd", "c": "IT", "b": ""}]
        for plants, held in (([insp("405"), other], 1), ([insp("405"), insp("3000000001")], 0)):
            applied = []
            lines, rc = fsl.run(_fake(dict(self.PARTS, inspection=plants, letter=letter), applied), apply=True)
            self.assertEqual((rc, applied[0]["p_rows"]), (0, []))      # 둘째: 짧은 번호가 있어도 '하나뿐'이 되지 않는다
            text = "\n".join(lines)
            self.assertIn("형식이 다른 번호라 보류: 실사 자료 1곳 (405)", text)
            self.assertEqual("mfds_gmp_inspection held_fei_format: 1" in text, bool(held))

    def test_bad_row_stops_before_sending(self):
        good = dict(source_ref="m1", fei=FEI, kind="mfds_gmp_inspection", basis="name_city", evidence="", only_site=True)
        self.assertEqual(fsl.bad_rows([good]), [])
        for field, value in (("fei", "405"), ("kind", "other"), ("basis", "guess")):
            self.assertIn("m1: " + field, fsl.bad_rows([dict(good, **{field: value})])[0])
        self.assertEqual(len(fsl.bad_rows([good, good])), 1)
        applied = []
        with mock.patch.object(fsl, "link", return_value=([dict(good, fei="405")], {}, {})):
            lines, rc = fsl.run(_fake(self.PARTS, applied), apply=True)
        self.assertEqual((rc, applied), (1, []))
        self.assertIn("m1: fei='405'", "\n".join(lines))

    def test_row_rules_match_the_table(self):
        sql = (MIG / "219_firm_site_link.sql").read_text(encoding="utf-8")
        self.assertIn("check (fei ~ '^([0-9]{7}|[0-9]{10})$')", sql)
        for field, values in (("kind", fsl.ROW_KINDS), ("basis", fsl.ROW_BASES)):
            listed = re.search(rf"check \({field} in \(([^)]*)\)", sql).group(1)
            self.assertEqual(set(re.findall(r"'([^']+)'", listed)), set(values))

    def test_domestic_match_needs_whole_name_and_street_number(self):
        plants = fsl.load_domestic()
        self.assertEqual(fsl.domestic_match("(주)휴온스", "충청북도 제천시  바이오밸리로 100", plants), ("3007163376", "address"))
        for name, where in (("(주)휴온스메디텍", "제천시 바이오밸리로 100"), ("(주)휴온스", "제천시 바이오밸리로 1005"),
                            ("(주)휴온스", "제천시 바이오밸리로 137"), ("(주)휴온스바이오파마", "제천시 바이오밸리2로 50")):
            self.assertIsNone(fsl.domestic_match(name, where, plants), name + where)
        self.assertEqual(fsl.domestic_match("한미약품(주)", "경기도 평택시 팽성읍 추팔산단로 114", plants)[1], "city")

    def test_ko_en_file(self):
        data = json.loads(fsl.KO_EN_FILE.read_text(encoding="utf-8"))
        firms = data["firms"]
        for field in ("ko", "ko_keys", "en_keys", "alerts"):       # 한 이름이 두 업체에 걸리지 않는다
            values = [v for f in firms for v in ([f[field]] if isinstance(f[field], str) else f[field])]
            self.assertEqual(len(values), len(set(values)), field)
        feis = [p["fei"] for f in firms for p in f["plants"] if p["fei"]]
        self.assertEqual(len(feis), len(set(feis)))
        for f in firms:
            self.assertNotIn(f["ko"], f["related"])
            self.assertEqual(f["evidence"], "address" if any(p["evidence"] == "address" for p in f["plants"]) else "city", f["ko"])
            for p in f["plants"]:
                self.assertEqual(bool(p["en_address"]), p["evidence"] == "address", f["ko"])
                if p["en_address"]:     # 번지 숫자가 양쪽에 모두 있다
                    number = re.search(r"([0-9][0-9-]*)$", p["ko_address"]).group(1)
                    self.assertRegex(p["en_address"], rf"(?<![0-9-]){number}(?![0-9-])", f["ko"])
        by = {f["ko"]: f for f in firms}
        self.assertIn("휴온스메디텍", by["휴온스"]["related"])
        self.assertEqual(by["휴온스"]["ko_keys"], ["(주)휴온스"])

    def test_alert_addresses(self):
        self.assertEqual(fsl.alert_addresses('[{"address": "A"}, {"address": "A"}, {"address": "B"}]'), ["A", "B"])
        self.assertEqual(fsl.alert_addresses("Plain, address"), ["Plain, address"])


MFDS_REC = {"kind": "mfds_gmp_inspection", "fei": FEI, "source_ref": "rawsig-kr", "only_site": True, "at": "2025-10-23", "inspected_on": "2025-10-23",
            "published_on": "2026-04-14", "name": "Huons", "no_findings": True, "pdf": "https://nedrug.mfds.go.kr/cmn/edms/down/x", "doc": None}
EU_REC = {"kind": "eu_ncr", "fei": FEI, "source_ref": "rawsig-eu", "only_site": True, "at": "2024-02-02", "inspected_on": "2024-02-02",
          "published_on": "2024-03-02", "name": "Huons", "no_findings": None, "pdf": None,
          "doc": {"raw_signal_id": "rawsig-eu", "published_date": "2024-03-02", "source": "EU GMP", "obs_cnt": 2, "public_obs_cnt": 2}}


def alert_rec(only):
    return {"kind": "fda_import_alert", "fei": FEI, "source_ref": "66-40|KR|HUONS", "only_site": only, "at": "2026-04-03",
            "published_on": "2026-04-03", "name": "Huons", "alert_no": "66-40", "active": True, "listed_as_of": "2026-12-23"}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class ScreenTest(hist.FirmHistoryRenderTest):
    # 물려받은 시험은 원래 파일에서 돈다 — 여기서는 도구만 쓴다.
    for _n in [n for n in dir(hist.FirmHistoryRenderTest) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    def show(self, records, **kw):
        old = "  return resp(404, {});\n}"
        assert old in hist.HARNESS
        reply = json.dumps({"records": records}, ensure_ascii=False)
        saved = hist.HARNESS
        hist.HARNESS = saved.replace(old, f"  if (u.endsWith('/rpc/firm_site_records')) return resp(200, {reply});\n" + old)
        try:
            return self.run_case(**kw)
        finally:
            hist.HARNESS = saved

    def test_mfds_inspection_sits_in_date_order(self):
        base = self.run_case()
        res = self.show([MFDS_REC, EU_REC])
        text = res["text"]
        self.assertNotIn("식약처 GMP 실사", base["text"])
        self.assertEqual(text.count("식약처 GMP 실사"), 1)
        self.assertLess(text.index("2025-11-21"), text.index("2025-10-23"))
        self.assertLess(text.index("2025-10-23"), text.index("2024-02-02"))
        self.assertLess(text.index("2024-02-02"), text.index("2019-10-18"))
        for s in ("지적 없음", "PDF 원문", "EU GMP 비준수"):
            self.assertIn(s, text)

    def test_no_claim_when_result_is_not_none(self):
        self.assertNotIn("지적 없음", self.show([dict(MFDS_REC, no_findings=False)])["text"])

    def test_passed_is_not_called_no_findings(self):
        rec = dict(MFDS_REC, no_findings=False, passed=True)
        ko, base = self.show([rec])["text"], self.show([dict(rec, passed=False)])["text"]
        self.assertNotIn("지적 없음", ko)
        self.assertEqual(ko.count("적합"), base.count("적합") + 1)
        en = self.show([rec], lang="en")["text"]
        self.assertIn("Compliant", en)

    def test_unsure_count_is_left_blank(self):
        doc = {"raw_signal_id": "rawsig-kr", "published_date": "2026-04-14", "source": "MFDS", "obs_cnt": 5, "public_obs_cnt": 5}
        rec = dict(MFDS_REC, no_findings=False, doc=doc)
        self.assertIn("지적 5건", self.show([rec])["text"])
        blank = dict(rec, doc=dict(doc, obs_cnt=None))
        self.assertNotIn("지적 5건", self.show([blank])["text"])
        # 프로파일이 같은 문서를 건수와 함께 주더라도 비운다.
        self.assertNotIn("지적 5건", self.show([blank], docs=(hist.DOC_WL, hist.DOC_483, doc))["text"])

    def test_known_record_is_not_doubled(self):
        for only in (True, False):
            self.assertEqual(self.show([alert_rec(only)])["text"].count("FDA 수입경보 66-40"), 1)

    def test_alert_with_several_plants_is_not_given_to_one(self):
        ev = json.loads(json.dumps(hist.EVENTS))
        ev["sites"] = 2
        before = self.run_case(events=ev)["text"].count("제조소 확인 안 됨")
        self.assertEqual(self.show([alert_rec(False)], events=ev)["text"].count("제조소 확인 안 됨"), before)
        self.assertEqual(self.show([alert_rec(True)], events=ev)["text"].count("제조소 확인 안 됨"), before - 1)

    def test_nothing_returned_keeps_the_screen(self):
        self.assertEqual(self.show([]), self.run_case())

    def test_english(self):
        res = self.show([MFDS_REC, EU_REC], lang="en")
        self.assertIn("No findings", res["text"])
        self.assertIsNone(re.search(r"[가-힣]", res["text"] + res["sub"]), res["text"])


class MigrationContractTest(unittest.TestCase):
    def test_only_the_marked_lines_differ_from_211_and_217(self):
        def body(name, fn):
            t = (MIG / name).read_text(encoding="utf-8")
            t = t[t.index(f"create or replace function public.{fn}("):]
            return t[:t.index("\n$$;")].splitlines()
        new, old = body("220_wl_fei_inspection_statement.sql", "grm_firm_event_wl_links"), body("211_firm_event_wl_link.sql", "grm_firm_event_wl_links")
        self.assertLessEqual(len([x for x in new if x not in old]), 7)
        self.assertLessEqual(len([x for x in old if x not in new]), 5)
        down = (MIG / "rollback" / "220_wl_fei_inspection_statement_down.sql").read_text(encoding="utf-8")
        self.assertIn("\n".join(old), down)
        self.assertIn("\n".join(body("217_wl_fei_recipient_rule.sql", "grm_backfill_wl_fei_since")), down)

    def test_statement_seed_has_no_salutation_and_only_fda_links(self):
        sql = (MIG / "220_wl_fei_inspection_statement.sql").read_text(encoding="utf-8")
        rows = re.findall(r"^  \('(rawsig-\w+)', (?:'(\d+)'|null), '\{([-\d,]+)\}', '((?:[^']|'')*)', '([^']+)'\)", sql, re.M)
        self.assertEqual(len(rows), 162)
        self.assertEqual(len({r[0] for r in rows}), 162)
        for ref, fei, _days, sentence, url in rows:
            self.assertTrue(url.startswith("https://www.fda.gov/"), ref)
            self.assertNotRegex(sentence, r"Dear |@")
            if fei:
                self.assertIn(fei, sentence)


if __name__ == "__main__":
    unittest.main()
