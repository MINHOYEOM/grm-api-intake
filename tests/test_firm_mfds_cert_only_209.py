"""[209 2026-12-24] 식약처 적합판정만 있는 업체 — 화면과 업체 찾기, migration 경계.

SQL 동작은 tests/sql/firm_mfds_cert_only.sql 이 빈 PostgreSQL 에서 돌려 본다. 여기서는 firm.js 를 node 로 돌린다:
- 국내 기록까지 비었을 때만 firm_mfds_cert_only 를 부르고, 적합판정이 있으면 업체 화면을 그린다.
- 미적용(404)이면 종전대로 '없는 업체', 그 밖의 실패는 '준비 중'.
- 업체 찾기는 두 검색을 합치고, 같은 업체를 두 번 적지 않으며, 새 검색이 실패해도 종전 결과를 보인다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import test_firm_empty_profile_1224 as empty

ROOT = Path(__file__).resolve().parents[1]
FIRM_JS = ROOT / "web" / "assets" / "firm.js"
SQL = (ROOT / "web/migrations/209_firm_mfds_cert_only.sql").read_text(encoding="utf-8")
DOWN = (ROOT / "web/migrations/rollback/209_firm_mfds_cert_only_down.sql").read_text(encoding="utf-8")


def _once(text, old, new):
    assert text.count(old) == 1, (text.count(old), old)
    return text.replace(old, new, 1)


_ROUTE = "  if (u.endsWith('/rpc/firm_mfds_timeline'))"
H = _once(empty.H, _ROUTE, """  calls.push(u.split('/rpc/')[1] || u);
  if (u.endsWith('/rpc/firm_mfds_cert_only')) return sc.certOnly ? resp(200, sc.certOnly) : resp(sc.certOnlyStatus || 404, {});
  if (u.endsWith('/rpc/findings_firm_search')) return sc.search ? resp(200, sc.search) : resp(500, {});
  if (u.endsWith('/rpc/mfds_cert_firm_search')) return sc.certSearch ? resp(200, sc.certSearch) : resp(sc.certSearchStatus || 404, {});
""" + _ROUTE)
H = _once(H, "function fetch(u) {", "const calls = [];\nfunction fetch(u) {")
H = _once(H, "clicked: !!sc.clickCat, state: st()",
          "calls, look: (ids['fp-look-res'] ? ids['fp-look-res'].children : []).map(c => ({ href: c.href || '', "
          "parts: c.children.map(x => x.textContent), text: c.textContent })), clicked: !!sc.clickCat, state: st()")
H = _once(H, "let early = null;", "if (sc.q) { ids['fp-look-input'].value = sc.q; "
          "ids['fp-look-form'].listeners.submit.forEach(f => f({ preventDefault() {} })); }\nlet early = null;")

FIRM = "에어리퀴드코리아(주)"
CERTS = {"firm_key": FIRM, "events": [], "certs": [
    {"valid_until": "2029-02-21", "product_kind": "완제의약품", "dosage_group": "가스제(의료용 고압가스)",
     "address": "경기도 파주시", "firm_name": FIRM},
    {"valid_until": "2028-08-18", "product_kind": "완제의약품", "dosage_group": "가스제(의료용 고압가스)",
     "address": "경기도 안산시", "firm_name": FIRM}]}
FOUND = {"items": [{"firm_key": "hugel", "firm_name": "Hugel, Inc.", "documents": 2, "findings": 9}]}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class FirmCertOnlyScreenTest(unittest.TestCase):
    def run_case(self, **extra):
        sc = {"lang": "ko", "key": FIRM, "profile": empty.EMPTY, "insp": empty.NO_INSP, "events": {"events": []},
              "mfds": empty.NO_KR, "clickCat": False, "i18n": None}
        sc.update(extra)
        with tempfile.TemporaryDirectory(prefix="firm_209_") as d:
            p = Path(d) / "sc.json"
            p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
            return json.loads(subprocess.check_output(["node", "-e", H, str(FIRM_JS), str(p)], encoding="utf-8",
                                                      timeout=60))

    def test_cert_only_firm_opens(self):
        r = self.run_case(certOnly=CERTS)
        self.assertEqual(r["state"], ["fp-content"])
        self.assertEqual(r["name"], FIRM)
        self.assertIn("적합판정 2곳", r["sub"])
        self.assertIn("2029-02-21", r["text"])
        self.assertIn("경기도 안산시", r["text"])
        self.assertNotIn("현재 이름", r["text"])
        self.assertEqual(r["statsDisplay"], "none")

    def test_not_applied_yet_stays_not_found(self):
        self.assertEqual(self.run_case()["state"], ["fp-notfound"])

    def test_held_firm_is_not_found(self):
        self.assertEqual(self.run_case(certOnly=empty.NO_KR)["state"], ["fp-notfound"])

    def test_failure_is_error_not_not_found(self):
        self.assertEqual(self.run_case(certOnlyStatus=500)["state"], ["fp-error"])

    def test_not_called_when_domestic_records_exist(self):
        r = self.run_case(mfds=empty.CERT_KR, certOnly=CERTS)
        self.assertNotIn("firm_mfds_cert_only", r["calls"])
        self.assertIn("2027-08-13", r["text"])

    def test_search_merges_without_duplicates(self):
        r = self.run_case(q="휴젤", search=FOUND, certSearch={"items": [
            {"firm_key": "hugel", "firm_name": "휴젤주식회사", "certs": 2},
            {"firm_key": FIRM, "firm_name": FIRM, "certs": 5}]})
        rows = [x for x in r["look"] if x["href"]]
        self.assertEqual([x["parts"] for x in rows],
                         [["Hugel, Inc.", "문서 2건 · 지적 9건"], [FIRM, "적합판정 5곳"]])
        self.assertIn("2곳", r["look"][0]["text"])

    def test_search_falls_back_when_cert_search_missing(self):
        for status in (404, 500):
            r = self.run_case(q="hugel", search=FOUND, certSearchStatus=status)
            self.assertEqual(len([x for x in r["look"] if x["href"]]), 1)

    def test_search_failure_unchanged(self):
        r = self.run_case(q="hugel", certSearch={"items": []})
        self.assertEqual(r["look"][0]["text"], "업체 검색을 불러오지 못했습니다.")


class Migration209Test(unittest.TestCase):
    def test_no_business_number_in_public_files(self):
        for text in (SQL, DOWN):
            self.assertNotRegex(text, r"(?<!\d)\d{10}(?!\d)")
            self.assertNotRegex(text, r"\d{3}-\d{2}-\d{5}")

    def test_business_number_is_never_a_returned_key(self):
        self.assertNotIn("'bizrno'", SQL)
        self.assertNotIn("bizrno", SQL.split("returns table (", 1)[1].split(")\nlanguage", 1)[0])

    def test_does_not_redefine_functions_owned_by_205_and_206(self):
        self.assertEqual(set(re.findall(r"create or replace function public\.(\w+)", SQL)),
                         {"grm_mfds_cert_only_rows", "firm_mfds_cert_only", "mfds_cert_firm_search"})


if __name__ == "__main__":
    unittest.main()
