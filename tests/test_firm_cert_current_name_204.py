"""[2026-12-24] 적합판정 줄의 '현재 이름'(204 가 certs[].firm_name 을 더한 뒤).

이름 변경으로 보이는 것만 적는다 — 법인 표기·띄어쓰기만 다른 것, 사업장명·지역이 붙은 업체 이름,
영문 업체 이름에는 붙지 않는다. 표본은 운영 12-24 의 '화면 이름과 원천 이름이 글자로 다른' 쌍 전부(13쌍) —
같은 글자인 나머지 쌍은 규칙상 붙을 수 없다(한쪽이 다른 쪽을 품는다).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from tests import test_firm_empty_profile_1224 as ep

ROOT = Path(__file__).resolve().parents[1]
FIRM_JS = ROOT / "web" / "assets" / "firm.js"

PAIRS = [
    ("주식회사삼현제약", "주식회사삼현제약"),
    ("(주)삼흥에너지", "주)삼흥에너지"),
    ("화순전남대학병원", "화순전남대학병원 화순군"),
    ("(주)원풍약품상사", "(주)원풍약품상사"),
    ("동방에프티엘(주)", "동방에프티엘(주)"),
    ("대봉엘에스(주)", "대봉엘에스(주)"),
    ("덕산약품공업(주)", "덕산약품공업(주)"),
    ("아이엠씨디코리아주식회사", "아이엠씨디코리아주식회사"),
    ("부광유니파마(주)", "한국유니온제약(주)"),
    ("주식회사에어가스코리아", "에어가스코리아"),
    ("지에이치(주)", "지에이치(주) 응봉공장"),
    ("휴젤주식회사", "Hugel, Inc."),
    ("휴젤주식회사", "Hugel Inc."),
]

EVAL = r"""
const fs = require('fs'); const src = fs.readFileSync(process.argv[1], 'utf8');
const a = src.indexOf('  function normFirm(s) {'), b = src.indexOf('  function buildCertRow(c) {');
eval(src.slice(a, b));
const pairs = JSON.parse(process.argv[2]);
process.stdout.write(JSON.stringify(pairs.map(p => renamedTo(p[0], p[1]))));
"""

UNION_KR = {"firm_key": "한국유니온제약(주)", "events": [], "certs": [
    {"valid_until": "2028-11-22", "product_kind": "완제의약품", "dosage_group": "내용고형제(정제, 캡슐제)",
     "address": "강원특별자치도 원주시 문막읍 문막공단길 247", "firm_name": "부광유니파마(주)"}]}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class CertCurrentNameTest(unittest.TestCase):
    def test_only_real_rename_gets_label(self):
        out = json.loads(subprocess.check_output(
            ["node", "-e", EVAL, str(FIRM_JS), json.dumps(PAIRS, ensure_ascii=False)], encoding="utf-8", timeout=60))
        labelled = [p for p, o in zip(PAIRS, out) if o]
        self.assertEqual(labelled, [("부광유니파마(주)", "한국유니온제약(주)")])

    def test_line_on_screen_under_cert(self):
        t = ep.FirmEmptyProfileTest("test_all_three_empty_is_not_found")
        type(t).setUpClass()
        r = t.run_case(key="한국유니온제약(주)", mfds=UNION_KR, events={"events": []})
        self.assertEqual(r["state"], ["fp-content"])
        self.assertIn("현재 이름 부광유니파마(주)", r["text"])
        # 이름이 같으면(또는 firm_name 이 없으면 — 204 적용 전) 줄이 없다.
        same = json.loads(json.dumps(UNION_KR))
        same["certs"][0]["firm_name"] = "한국유니온제약(주)"
        self.assertNotIn("현재 이름", t.run_case(key="한국유니온제약(주)", mfds=same, events={"events": []})["text"])
        del same["certs"][0]["firm_name"]
        self.assertNotIn("현재 이름", t.run_case(key="한국유니온제약(주)", mfds=same, events={"events": []})["text"])

    def test_english_page_has_no_label(self):
        src = FIRM_JS.read_text(encoding="utf-8")
        fn = src[src.index("  function buildCertRow(c) {"):src.index("  function renderHistory() {")]
        guard = fn.index("if (!_isEn) {")
        self.assertGreater(fn.index('"현재 이름 "'), guard)


if __name__ == "__main__":
    unittest.main()
