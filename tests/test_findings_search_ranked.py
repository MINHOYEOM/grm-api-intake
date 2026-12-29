"""[12-03 한국어 검색 품질] 175 findings_search_ranked 가산 계약 + findings.js 검색어 펼치기.

- 175 는 **새 함수 하나**만 만든다 — 기존 findings_search(086 래퍼)·findings_search_compute(153)·캐시를
  다시 정의하지 않는다(반환 shape·동작 불변, 배포 창 장애 방지).
- findings.js 의 같은 뜻 표기 펼치기는 /search/ 와 같은 원천(assets/lookup*.json)을 쓰고,
  완전 일치(공백·기호 무시)일 때만 펼친다. 오타 고치기는 0건일 때만.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIG = ROOT / "web" / "migrations" / "175_findings_search_ranked.sql"
JS = ROOT / "web" / "assets" / "findings.js"
FIRMS_KO = ROOT / "web" / "data" / "firm_names_ko.json"

SIG = "text, text, text, text, text, text, text, text, integer, integer, text, text, boolean, text[]"


class RankedMigrationContract(unittest.TestCase):
    def setUp(self):
        self.sql = MIG.read_text(encoding="utf-8")
        self.code = "\n".join(l for l in self.sql.splitlines() if not l.lstrip().startswith("--"))

    def test_additive_only(self):
        defs = re.findall(r"create\s+(?:or\s+replace\s+)?function\s+public\.(\w+)\s*\(", self.code, re.I)
        self.assertEqual(defs, ["findings_search_ranked"])
        self.assertNotRegex(self.code, r"(?i)\b(drop|alter)\s+(function|table|index)")
        self.assertNotRegex(self.code, r"(?i)create\s+(unique\s+)?index")

    def test_grants_and_timeout(self):
        self.assertIn(f"grant execute on function public.findings_search_ranked(\n  {SIG})\n  to anon, authenticated, service_role", self.code)
        self.assertIn("set statement_timeout to '8s'", self.code)
        self.assertIn("security invoker", self.code)

    def test_no_per_row_whitespace_regex_on_body(self):
        # 12-03 실측: 본문 공백 제거 정규식(행마다)은 4초 — 띄어쓰기 변형은 검색어 쪽에서 만든다.
        self.assertNotRegex(self.code, r"regexp_replace\(\s*lower\(\s*coalesce\(f\.finding_text")
        self.assertIn("offset 0", self.code)

    def test_firm_match_ranks_above_body(self):
        # 12-03 대표: '삼성바이오로직스'를 치면 그 업체 문서가 먼저 — 업체명 일치 4 > 본문 3.
        i_firm = self.code.index("then 4")
        i_body = self.code.index("then 3")
        self.assertLess(i_firm, i_body)
        self.assertIn("lower(coalesce(f.firm_name, '')) like any (nd.likes)", self.code[:i_firm])

    def test_returns_existing_keys_plus_additions(self):
        for k in ("'documents'", "'totals'", "'facets'", "'dash'", "'page'", "'docs_per_page'",
                  "'pages'", "'sort'", "'needles'", "'match_score'"):
            self.assertIn(k, self.code)


class FirmNamesKo(unittest.TestCase):
    def test_shape_and_no_substring_traps(self):
        d = json.loads(FIRMS_KO.read_text(encoding="utf-8"))
        self.assertEqual(d["schema"], "grm-firm-names-ko/v1")
        seen = set()
        for r in d["names"]:
            self.assertTrue(r["ko"] and r["q"])
            for k in r["ko"]:
                self.assertNotIn(k, seen, k)
                seen.add(k)
            for q in r["q"]:
                self.assertEqual(q, q.lower())
                self.assertGreaterEqual(len(q), 4, q)   # 4자 이하 영숫자는 서버가 낱말 경계로 찾는다(teva)
        qs = {q for r in d["names"] for q in r["q"]}
        self.assertNotIn("roche", qs)   # 'troche' 가 걸린다


@unittest.skipUnless(shutil.which("node"), "node 없음")
class ExpandQueryJs(unittest.TestCase):
    LOOKUP = {
        "schema": "grm-lookup/v1", "lang": "ko",
        "terms": [
            {"id": "data-integrity", "n": "데이터 완전성", "s": "Data Integrity",
             "m": "데이터 완전성 | data integrity | 데이터 무결성", "q": "데이터 완전성", "c": 219},
            {"id": "oos", "n": "규격이탈 결과", "s": "Out-of-Specification (OOS) Result",
             "m": "규격이탈 결과 | out-of-specification (oos) result | out of specification | 기준일탈",
             "q": "Out-of-Specification", "c": 530},
            {"id": "capa", "n": "시정 및 예방조치", "s": "Corrective and Preventive Action (CAPA)",
             "m": "시정 및 예방조치 | corrective and preventive action (capa) | 시정·예방조치", "q": "CAPA", "c": 1067},
            {"id": "validation", "n": "밸리데이션", "s": "Validation", "m": "밸리데이션 | validation",
             "q": "Validation", "c": 900},
        ],
        "firms": [{"slug": "pfizer", "n": "Pfizer Inc", "m": "pfizer inc"}],
        "clauses": [],
        "firm_ko": [{"k": ["화이자"], "q": ["pfizer"]}],
    }

    def run_js(self, queries):
        src = JS.read_text(encoding="utf-8")
        a, b = src.index("var RANKED_OFF"), src.index("  function fetchSearch(page) {")
        prog = (
            "const code=" + json.dumps(src[a:b] + ";module.exports={expandQuery,fixTypos};") + ";"
            "const m={exports:{}};new Function('module','assetRoot','root','_isEn',code)(m,'','',false);"
            "const lk=" + json.dumps(self.LOOKUP, ensure_ascii=False) + ";"
            "const out={};for(const q of " + json.dumps(queries, ensure_ascii=False) + ")"
            "out[q]={alts:m.exports.expandQuery(lk,q),fix:m.exports.fixTypos(lk,q)};"
            "process.stdout.write(JSON.stringify(out));"
        )
        r = subprocess.run(["node", "-e", prog], capture_output=True, text=True, encoding="utf-8", check=True)
        return json.loads(r.stdout)

    def test_expansion(self):
        out = self.run_js(["데이터 무결성", "데이터무결성", "OOS", "CAPA", "시정", "화이자",
                           "data intergrity", "validaton", "validation"])
        self.assertIn("데이터 완전성", out["데이터 무결성"]["alts"])
        self.assertEqual(out["데이터무결성"]["alts"], out["데이터 무결성"]["alts"])
        self.assertIn("OOS", out["OOS"]["alts"])
        self.assertIn("Out-of-Specification", out["OOS"]["alts"])
        self.assertIn("시정 및 예방조치", out["CAPA"]["alts"])
        self.assertEqual(out["시정"]["alts"], [])          # 부분 일치로는 펼치지 않는다
        self.assertEqual(out["화이자"]["alts"], ["pfizer"])
        self.assertEqual(out["data intergrity"]["fix"], "data integrity")
        self.assertEqual(out["validaton"]["fix"], "validation")
        self.assertEqual(out["validation"]["fix"], "")       # 사전에 있는 낱말은 그대로


if __name__ == "__main__":
    unittest.main()
