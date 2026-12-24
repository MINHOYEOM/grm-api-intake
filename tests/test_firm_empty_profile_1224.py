"""[2026-12-24] 공개 지적 문서가 없는 업체(빈 프로필)도 실사·이력·국내 기록이 있으면 업체 화면을 그린다.

실제 web/assets/firm.js 를 node 가짜 DOM(test_firm_history_1223 · test_firm_mfds_screen_203 의 것) 위에 돌린다:
- 기록이 하나라도 있으면 content, 이름은 실사 → 이력 사업장 → 업체 키 순.
- 세 요청이 모두 성공했는데 비었을 때만 '없는 업체'.
- 비었는데 실패가 섞이면 '준비 중'(error) — '없는 업체'로 단정하지 않는다.
- 세 요청이 끝나기 전에는 '없는 업체'를 띄우지 않는다(로딩 유지).
- 지적 통계(총 지적·분류·연도)는 접는다 — 0 으로 그리지 않는다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import test_firm_history_1223 as base
from tests import test_firm_mfds_screen_203 as kr

ROOT = Path(__file__).resolve().parents[1]
FIRM_JS = ROOT / "web" / "assets" / "firm.js"

H = kr.HARNESS
_INSP = "  if (u.endsWith('/rpc/fda_inspection_firm')) return resp(200, sc.insp);"
assert H.count(_INSP) == 1
H = H.replace(_INSP, "  if (u.endsWith('/rpc/fda_inspection_firm')) return sc.inspFail ? resp(500, {}) : "
              "sc.inspNull ? resp(200, null) : new Promise(r => setTimeout(() => r(resp(200, sc.insp)), sc.inspDelay || 0)).then(x => x);", 1)
# 상태 기록: 일정 시점(10ms)의 상태와 마지막 상태를 함께 낸다.
_STATES = "const docs = ids['fp-docs'];"
assert H.count(_STATES) == 1
H = H.replace(_STATES, "const docs = ids['fp-docs']; const st = () => ['fp-loading','fp-error','fp-notfound','fp-content']"
              ".filter(i => !ids[i].hidden);", 1)
_OUT = "clicked: !!sc.clickCat }));"
assert H.count(_OUT) == 1
H = H.replace(_OUT, "clicked: !!sc.clickCat, state: st(), early: early, name: ids['fp-firm-name'].textContent, "
              "statsDisplay: ids['fp-stats'].style.display || '' }));", 1)
_TIMER = "setTimeout(() => {\n  if (sc.clickCat) {"
assert H.count(_TIMER) == 1
H = H.replace(_TIMER, "let early = null; setTimeout(() => { early = ['fp-loading','fp-error','fp-notfound','fp-content']"
              ".filter(i => !ids[i].hidden); }, 10);\nsetTimeout(() => {\n  if (sc.clickCat) {", 1)
H = H.replace("}, 50);\n", "}, 120);\n")

EMPTY = {"display_name": "", "totals": {}, "by_category": [], "repeats": [], "by_year": [], "by_source": [],
         "documents": []}
INSP = {"totals": {"inspections": 1}, "inspections": [
    {"fei_number": "1", "legal_name": "Amgen, Inc.", "city": "Thousand Oaks", "state": "California",
     "country_name": "United States", "inspection_end_date": "2025-03-13", "classification_code": "VAI",
     "project_area": "Drugs", "posted_citations": False}]}
NO_INSP = {"totals": {}, "inspections": []}
NO_KR = {"firm_key": "x", "events": [], "certs": []}
CERT_KR = {"firm_key": "(주)원풍약품상사", "events": [], "certs": [
    {"valid_until": "2027-08-13", "product_kind": "완제의약품", "dosage_group": "정제", "address": "경기도 화성시"}]}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class FirmEmptyProfileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="firm_empty_"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.n = 0

    def run_case(self, *, key="amgen", insp=NO_INSP, events=None, mfds=NO_KR, profile=EMPTY, **extra):
        sc = {"lang": "ko", "key": key, "profile": profile, "insp": insp, "events": events, "mfds": mfds,
              "clickCat": False, "i18n": None}
        sc.update(extra)
        type(self).n += 1
        p = self.tmp / f"sc_{self.n}.json"
        p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        return json.loads(subprocess.check_output(["node", "-e", H, str(FIRM_JS), str(p)], encoding="utf-8",
                                                  timeout=60))

    def test_inspections_only_draws_page_with_inspection_name(self):
        r = self.run_case(insp=INSP, events={"events": []})
        self.assertEqual(r["state"], ["fp-content"])
        self.assertEqual(r["name"], "Amgen, Inc.")
        self.assertIn("실사 1건", r["sub"])
        self.assertIn("2025-03-13", r["text"])
        self.assertEqual(r["statsDisplay"], "none")

    def test_cert_only_draws_page_with_key_as_name(self):
        r = self.run_case(key="(주)원풍약품상사", mfds=CERT_KR, events={"events": []})
        self.assertEqual(r["state"], ["fp-content"])
        self.assertEqual(r["name"], "(주)원풍약품상사")
        self.assertIn("2027-08-13", r["text"])
        self.assertIn("적합판정 1곳", r["sub"])

    def test_null_inspection_answer_with_domestic_records_draws_page(self):
        # 실사 요청은 성공했는데 값이 null(실사 없는 국내 업체) — '준비 중'으로 떨어지지 않는다.
        r = self.run_case(key="(주)원풍약품상사", insp=None, mfds=CERT_KR, events={"events": []}, inspNull=True)
        self.assertEqual(r["state"], ["fp-content"])
        self.assertIn("2027-08-13", r["text"])

    def test_inspection_failure_is_silent_like_documented_firms(self):
        # 문서가 있는 업체에서도 실사 실패는 알리지 않고 실사 줄만 빠진다(종전 동작) — 같은 방식.
        r = self.run_case(key="(주)원풍약품상사", mfds=CERT_KR, events={"events": []}, inspFail=True)
        self.assertEqual(r["state"], ["fp-content"])
        self.assertEqual(r["note"], "")
        src = FIRM_JS.read_text(encoding="utf-8")
        self.assertIn(".catch(function () { /* 조용히 숨김 유지 */ });", src)

    def test_all_three_empty_is_not_found(self):
        r = self.run_case(events={"events": []})
        self.assertEqual(r["state"], ["fp-notfound"])

    def test_empty_with_a_failed_request_is_error_not_not_found(self):
        r = self.run_case(events={"events": []}, inspFail=True)
        self.assertEqual(r["state"], ["fp-error"])
        # 202 미적용(404)도 실패다 — 비었다고 단정하지 않는다.
        r = self.run_case(events=None)
        self.assertEqual(r["state"], ["fp-error"])

    def test_no_not_found_flash_before_all_three_answer(self):
        r = self.run_case(insp=INSP, events={"events": []}, inspDelay=40)
        self.assertEqual(r["early"], ["fp-loading"])
        self.assertEqual(r["state"], ["fp-content"])

    def test_profile_with_documents_unchanged(self):
        r = self.run_case(profile=base._profile([kr.DOC_OTHER]), insp=INSP, events={"events": []})
        self.assertEqual(r["state"], ["fp-content"])
        self.assertNotEqual(r["statsDisplay"], "none")
        self.assertNotEqual(r["name"], "Amgen, Inc.")


if __name__ == "__main__":
    unittest.main()
