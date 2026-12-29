"""[2026-12-29] 업체 화면 40곳 점검에서 나온 줄 고침 — 캐나다 줄의 도시, 두 번 적힌 번호, 기간 이름표, 비어 있던 식약처 결과.

SQL 동작은 tests/sql/firm_hc_sites.sql 이 빈 PostgreSQL 에서 돌려 본다. 여기서는 실제 firm.js 를 node 로 돌린다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import test_firm_history_1223 as hist

HARNESS = hist.HARNESS.replace(
    "  return resp(404, {});",
    "  if (u.endsWith('/rpc/firm_hc_sites')) { asked.push(JSON.parse(o.body).p_refs); return sc.hc ? resp(200, sc.hc) : resp(404, {}); }\n"
    "  if (u.endsWith('/rpc/firm_site_records') && sc.site) return resp(200, sc.site);\n  return resp(404, {});"
).replace("function fetch(u) {", "const asked = [];\nfunction fetch(u, o) {"
).replace("clicked: !!sc.clickCat", "clicked: !!sc.clickCat, asked, stats: ids['fp-stats'].textContent")
CITIES = ["Sydney", "Nepean", "London"]
HC = [{"raw_signal_id": f"hc-{c}", "published_date": "2023-12-04", "source": "Health Canada Inspection",
       "obs_cnt": 5, "public_obs_cnt": 5, "categories": []} for c in CITIES]
HC_SITES = {f"hc-{c}": {"name": "Air Liquide Canada Inc.", "city": c, "state": "Ontario"} for c in CITIES}


def _site(fei, name, city):
    return {"event_id": f"fdainsp|{fei}", "kind": "fda_inspection", "at": "2020-01-02", "occurred_on": "2020-01-02",
            "published_on": "2020-01-02", "fei": fei, "verdict": "NAI", "same_inspection_as": None, "source_ref": fei,
            "site": {"name": name, "city": city, "state": "", "country": "India" if city else ""}}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class FirmRowsTest(unittest.TestCase):
    def draw(self, docs=(hist.DOC_483,), events=hist.EVENTS, lang="ko", **kw):
        profile = hist._profile(list(docs))
        profile["totals"].update(first_seen="2026-06-23", last_seen="2026-11-12")
        sc = {"lang": lang, "key": "huons", "profile": profile, "insp": hist.INSP, "events": events,
              "i18n": json.loads(hist.EN_JSON.read_text(encoding="utf-8")) if lang == "en" else None, **kw}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sc.json"
            p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
            return json.loads(subprocess.check_output(["node", "-e", HARNESS, str(hist.FIRM_JS), str(p)],
                                                      encoding="utf-8", timeout=60))

    @staticmethod
    def own(out, cls):
        return [n["own"] for n in out["tree"] if n["cls"] == cls]

    def test_canadian_rows_carry_the_city(self):
        got = self.draw(HC, hc=HC_SITES)
        self.assertEqual(got["asked"], [[d["raw_signal_id"] for d in HC]])
        self.assertEqual([x for x in self.own(got, "loc") if "Ontario" in x], [f"{c}, Ontario" for c in CITIES])

    def test_firm_with_only_canadian_reports_shows_the_city_too(self):
        # 실사·식약처 사건이 하나도 없는 업체는 옛 목록으로 그린다(863곳 가운데 687곳이 이 꼴이다).
        for lang in ("ko", "en"):
            got = self.draw(HC, events={"firm_key": "huons", "sites": 0, "events": []}, lang=lang, hc=HC_SITES)
            self.assertEqual([x for x in self.own(got, "loc") if "Ontario" in x], [f"{c}, Ontario" for c in CITIES])
        self.assertNotIn("Ontario", self.draw(HC, events={"firm_key": "huons", "sites": 0, "events": []})["text"])

    def test_without_the_function_the_old_screen_stays(self):
        got = self.draw(HC)
        self.assertEqual(sum(n["text"] == "캐나다 실사 보고서" and n["d"] == 4 for n in got["tree"] if n["cls"] == "#text"), 3)
        self.assertNotIn("Ontario", got["text"])

    def test_not_asked_when_there_is_no_canadian_report(self):
        self.assertEqual(self.draw()["asked"], [])

    def test_plant_without_a_place_shows_its_number_once(self):
        ev = {"firm_key": "huons", "sites": 2, "events": [_site("2242985", "", ""), _site("3000000009", "Demo Ltd.", "Pune")]}
        got = self.draw(events=ev)
        self.assertEqual(sorted(self.own(got, "fh-site-n"))[:2], ["FEI 2242985", "Pune, India"])
        self.assertEqual(self.own(got, "fh-site-s"), ["Demo Ltd. · FEI 3000000009"])

    def test_period_label_says_which_date(self):
        self.assertIn("2026-06-23 ~ 2026-11-12공개 기간", self.draw()["stats"])
        self.assertIn("Published", self.draw(lang="en")["stats"])

    def gmp(self, lang="ko", **kw):
        doc = {"raw_signal_id": "g1", "published_date": "2024-11-01", "source": "MFDS", "obs_cnt": None, "public_obs_cnt": 1}
        rec = {"kind": "mfds_gmp_inspection", "fei": "3007163376", "source_ref": "g1", "only_site": False, "at": "2024-10-25",
               "inspected_on": "2024-10-25", "published_on": "2024-11-01", "name": "Huons", "no_findings": False, "passed": False,
               "pdf": None, "doc": doc, **kw}
        return self.draw(lang=lang, site={"records": [rec]})

    def test_uncounted_mfds_findings_are_not_left_blank(self):
        self.assertIn("지적 있음", self.own(self.gmp(), "fh-kr-r"))
        en = self.gmp("en")
        self.assertIn("Findings recorded", self.own(en, "fh-kr-r"))
        self.assertIsNone(re.search("[가-힣]", en["text"]))

    def test_other_results_are_unchanged(self):
        self.assertNotIn("지적 있음", self.gmp(no_findings=True, doc=None)["text"])
        self.assertNotIn("지적 있음", self.gmp(doc=None)["text"])   # 결과를 모르면 비운다


if __name__ == "__main__":
    unittest.main()
