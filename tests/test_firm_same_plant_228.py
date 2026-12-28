"""[228 2026-12-28] 업체 화면 — 시설번호가 같으면 등록 이름이 달라도 FDA 실사를 모두 보인다.

SQL 동작은 tests/sql/firm_event_same_plant.sql 이 빈 PostgreSQL 에서 돌려 본다. 여기서는 실제 firm.js 를 node 로 돌려
이름 기준·요약 건수·짝 링크를 보고, migration 이 211 에서 무엇만 바꿨는지 본다. 업체 이름은 FDA 공개 자료의 것이다.
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "web")]
import import_alerts_page as iap  # noqa: E402
import render  # noqa: E402
from tests import test_firm_history_1223 as hist  # noqa: E402

MIG = ROOT / "web" / "migrations"
HARNESS = hist.HARNESS.replace(
    "  return resp(404, {});",
    "  if (u.endsWith('/assets/firm-alerts.json') && sc.alerts) return resp(200, sc.alerts);\n  return resp(404, {});"
).replace("const window =", "const head = new E('div'); ids['fp-watch'] = new E('div'); head.appendChild(ids['fp-watch']);\nconst window ="
).replace("clicked: !!sc.clickCat", "clicked: !!sc.clickCat, filter: ids['fp-filter'].textContent, "
          "links: head.children.filter(c => c.tagName === 'A').map(c => [c.textContent, c.href])")

SAME = [("Samchundang Pharma Co., Ltd.", "Samchundang Pharm Co., Ltd."), ("Dr. Reddy’s Laboratories CTO Unit VI", "DR. REDDY'S LABORATORIES LIMITED"),
        ("Lupin Limited Unit-3", "Lupin Limited"), ("Persōn &amp; Covey, Inc.", "Person & Covey Inc"),
        ("Excelvision - Fareva", "Excel Vision"), ("OraLabs, Inc.", "OraLabs LLC"),
        ("Prescription Labs, Inc. dba Greenpark Compounding Pharmacy", "Prescription Labs Inc"),
        ("Huangshi Hygenic Material Medicine Co.", "Huangshi Hygienic Material Medicine Co., Ltd.")]
OTHER = [("Baxter Oncology GmbH", "Simtra Deutschland GmbH"), ("Pfizer, Inc.", "King Pharmaceuticals LLC"),
         ("Aurobindo Pharma Ltd. Unit 8", "Apitoria Pharma Private Limited"), ("Suven Life Sciences Ltd.", "Cohance Lifesciences Limited"),
         ("Mylan Pharmaceuticals Inc.", "Viatris Inc."), ("Pharma Labs Inc.", "Pharmaceutical Laboratories LLC"),
         ("First Cah Co., Ltd.", "FirstCham Co., Ltd."),
         # 같은 공장으로 보이지만 같은 회사인지 근거를 못 찾은 세 곳 — 이름을 꼭 적는다.
         ("Ambient Healthcare of Central Florida", "Avenue Pharmacy"),
         ("Compounded Solutions in Pharmacy LLC", "Reliant Compounded Solutions Monroe LLC"),
         ("Jacobus Pharmaceutical Company, Inc.", "Everest Life Sciences LLC")]


def _insp(n, at, verdict, name, other):
    return {"event_id": f"fdainsp|{n}", "kind": "fda_inspection", "at": at, "occurred_on": at, "published_on": at,
            "fei": "3000000001", "verdict": verdict, "same_inspection_as": None, "source_ref": str(n),
            "other_name": other, "site": {"name": name, "city": "Halle", "state": "", "country": "Germany"}}


def _events(doc_name, insp_name):
    f483 = {"event_id": "fda483|rawsig-483", "kind": "fda_483", "at": "2025-09-26", "occurred_on": "2025-09-26",
            "published_on": "2026-11-12", "fei": "3000000001", "verdict": "OAI", "same_inspection_as": "fdainsp|1",
            "source_ref": "rawsig-483", "other_name": None, "site": {"name": insp_name}}
    return {"firm_key": "huons", "sites": 1, "names": [doc_name], "events": [
        f483, _insp(1, "2025-09-26", "OAI", insp_name, True), _insp(2, "2019-10-25", "OAI", insp_name, True)]}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class SamePlantScreenTest(unittest.TestCase):
    def draw(self, events, lang="ko", **kw):
        profile = {**hist._profile([hist.DOC_483]), "display_name": events["names"][0] if events.get("names") else "Huons Co., Ltd."}
        sc = {"lang": lang, "key": "huons", "profile": profile, "insp": {"inspections": [], "totals": {}}, "events": events,
              "i18n": json.loads(hist.EN_JSON.read_text(encoding="utf-8")) if lang == "en" else None, **kw}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sc.json"
            p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
            return json.loads(subprocess.check_output(["node", "-e", HARNESS, str(hist.FIRM_JS), str(p)],
                                                      encoding="utf-8", timeout=60))

    def test_name_rule(self):
        for doc, reg in SAME:
            self.assertNotIn("FDA 등록 이름", self.draw(_events(doc, reg))["text"], (doc, reg))
        for doc, reg in OTHER:
            self.assertEqual(self.draw(_events(doc, reg))["text"].count("FDA 등록 이름: " + reg), 2, (doc, reg))

    def test_any_document_name_counts(self):
        ev = _events("Baxter Oncology GmbH", "Simtra Deutschland GmbH")
        ev["names"].append("Simtra Deutschland")
        self.assertNotIn("FDA 등록 이름", self.draw(ev)["text"])

    def test_a_483_without_its_inspection_uses_the_same_label(self):
        ev = _events("Baxter Oncology GmbH", "Simtra Deutschland GmbH")
        ev["events"] = [{**ev["events"][0], "same_inspection_as": None}]
        self.assertIn("FDA 등록 이름: Simtra Deutschland GmbH", self.draw(ev)["text"])
        letter = {**ev["events"][0], "kind": "fda_warning_letter", "doc": hist.DOC_WL}      # 받는 회사 이름
        self.assertNotIn("FDA 등록 이름", self.draw({**ev, "events": [letter]})["text"])

    def test_summary_counts_every_inspection_of_the_plant(self):
        ev = _events("Baxter Oncology GmbH", "Simtra Deutschland GmbH")
        self.assertTrue(self.draw(ev)["sub"].startswith("실사 2건 · 중대 지적(OAI) 2건"))
        picked = self.draw(ev, clickCat=True)      # 분류로 좁혀도 같은 수
        self.assertTrue(picked["sub"].startswith("실사 2건 · 중대 지적(OAI) 2건"), picked["sub"])
        self.assertIn("실사 2건은 분류가 없어", picked["filter"])

    def test_the_483_sits_inside_its_inspection(self):
        text = self.draw(_events("Samchundang Pharma Co., Ltd.", "Samchundang Pharm Co., Ltd."))["text"]
        self.assertEqual((text.count("FDA 실사"), text.count("483 · 2026-11-12 공개")), (2, 1))

    def test_english(self):
        res = self.draw(_events("Baxter Oncology GmbH", "Simtra Deutschland GmbH"), lang="en",
                        alerts={"schema": "grm-firm-alerts/v1", "pairs": {"huons": {"key": "(주)휴온스", "to": "mfds"}}})
        self.assertIn("FDA-registered name: Simtra Deutschland GmbH", res["text"])
        self.assertIsNone(re.search(r"[가-힣]", res["text"] + res["sub"]))
        self.assertEqual(res["links"][0][0], "MFDS records")

    def test_before_the_migration_nothing_changes(self):
        ev = json.loads(json.dumps(hist.EVENTS))
        self.assertNotIn("FDA 등록 이름", self.draw(ev)["text"])

    def test_pair_link(self):
        ev = _events("Samchundang Pharma Co., Ltd.", "Samchundang Pharm Co., Ltd.")
        a = {"schema": "grm-firm-alerts/v1", "pairs": {"huons": {"key": "(주)휴온스", "to": "mfds"}}}
        self.assertEqual(self.draw(ev, alerts=a)["links"], [["식약처 기록", "?key=(%EC%A3%BC)%ED%9C%B4%EC%98%A8%EC%8A%A4"]])
        self.assertEqual(self.draw(ev, alerts={**a, "pairs": {"huons": {"key": "huons", "to": "fda"}}})["links"][0][0], "FDA 기록")
        self.assertEqual(self.draw(ev, alerts={**a, "pairs": {"huons global": {"key": "x", "to": "mfds"}}})["links"], [])
        self.assertEqual(self.draw(ev)["links"], [])


class PairTest(unittest.TestCase):
    def test_only_address_checked_pairs(self):
        rows = json.loads(render.FIRM_KO_EN_FILE.read_text(encoding="utf-8"))["firms"]
        pairs = render.firm_record_pairs(lambda k: 0)
        weak = {k for r in rows if r["evidence"] != "address" for k in r["ko_keys"] + r["en_keys"]}
        self.assertFalse(weak & set(pairs))
        for ko, en in (("(주)대웅제약", "daewoong pharmaceutical"), ("(주)휴온스", "huons"), ("(주)셀트리온", "celltrion"),
                       ("삼천당제약(주)", "samchundang pharma"), ("한림제약(주)", "hanlim pharm")):
            self.assertEqual(pairs[en], {"key": ko, "to": "mfds"})
            self.assertEqual(pairs[ko]["to"], "fda")

    def test_goes_to_the_page_with_documents(self):
        pairs = render.firm_record_pairs(lambda k: 3 if k == "samchundang pharma" else 0)
        self.assertEqual(pairs["삼천당제약(주)"]["key"], "samchundang pharma")
        self.assertEqual(render.firm_record_pairs(lambda k: 0, Path("없는 파일")), {})

    def test_asset_carries_pairs(self):
        a = iap.firm_alerts_asset({"measured_on": "2026-12-28", "listings": []}, {}, {}, {"b": {"key": "a", "to": "fda"}})
        self.assertEqual(a["pairs"], {"b": {"key": "a", "to": "fda"}})


class MigrationTest(unittest.TestCase):
    @staticmethod
    def body(name):
        sql = (MIG / name).read_text(encoding="utf-8")
        sql = sql[sql.index("create or replace function public.firm_event_timeline("):]
        return sql[:sql.index("\n$$;")]

    def test_only_one_line_of_211_changes(self):
        old, new = self.body("211_firm_event_wl_link.sql"), self.body("228_firm_event_same_plant.sql")
        lost = [l[2:].strip() for l in difflib.ndiff(old.splitlines(), new.splitlines()) if l.startswith("- ")]
        self.assertEqual(lost, ["and e.firm_key in (select firm_key from ekeys)"])
        self.assertEqual(self.body("rollback/228_firm_event_same_plant_down.sql"), old)

    def test_documents_with_a_wrong_number_stay_out(self):
        sql = (MIG / "228_firm_event_same_plant.sql").read_text(encoding="utf-8")
        listed = re.search(r"a\.source_ref not in \(([^)]*)\)", sql).group(1)
        self.assertEqual(set(re.findall(r"'([^']+)'", listed)),
                         {"rawsig-8867b417bdd44afb3eea0171", "rawsig-a63800a99116c97a768b093e"})
        self.assertRegex(sql, r"i\.country_key <> a\.country_key\s+and split_part")

    def test_no_alias_or_data_change(self):
        sql = re.sub(r"--[^\n]*", "", (MIG / "228_firm_event_same_plant.sql").read_text(encoding="utf-8")).lower()
        for word in ("insert ", "update ", "delete ", "firm_alias", "create table", "cron."):
            self.assertNotIn(word, sql)


if __name__ == "__main__":
    unittest.main()
