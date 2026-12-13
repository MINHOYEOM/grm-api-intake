"""[12-13 현장 검색어 점검] 186 findings_search_ranked v2 + findings.js 0건 좁히기·조각 일치.

- 186 은 175 와 **같은 서명**의 create or replace 하나 — 인자·반환 키·권한·8초 제한 불변.
  일치 규칙 세 곳만: 분류 이름도 같은 뜻·띄어쓰기 변형으로(띄어쓰기에 따라 건수 2~3배 차이),
  업체명 4점에 쓰는 짧은 약어는 사용자가 친 검색어만('배지충전' → APS 약국 업체), 약어 낱말 경계는 ASCII
  ('OOS가'·'CAPA를').
- findings.js: 여러 낱말 검색어가 0건이면 사전 표제어·동의어와 같은 가장 긴 부분으로 한 번 더 찾는다
  ('컴퓨터 시스템 밸리데이션' → '컴퓨터 시스템'). 사례 1,000건 이상인 넓은 용어로는 좁히지 않는다.
  가운뎃점 표제어 조각은 3글자부터('내독소' → 엔도톡신, '시정' 은 여전히 펼치지 않음).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIG175 = ROOT / "web" / "migrations" / "175_findings_search_ranked.sql"
MIG = ROOT / "web" / "migrations" / "186_findings_search_ranked_v2.sql"
JS = ROOT / "web" / "assets" / "findings.js"
GLOSSARY = ROOT / "web" / "data" / "glossary.json"

SIG = "text, text, text, text, text, text, text, text, integer, integer, text, text, boolean, text[]"


def _code(path: Path) -> str:
    return "\n".join(l for l in path.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("--"))


def _header(sql: str) -> str:
    """create or replace … ( 인자 ) returns … as $function$ 까지 — 서명·설정 비교용."""
    return sql[sql.index("create or replace function"):sql.index("as $function$")]


class RankedV2MigrationContract(unittest.TestCase):
    def setUp(self):
        self.code = _code(MIG)
        self.old = _code(MIG175)

    def test_same_signature_settings_and_grants(self):
        self.assertEqual(_header(self.code), _header(self.old))
        defs = re.findall(r"create\s+(?:or\s+replace\s+)?function\s+public\.(\w+)\s*\(", self.code, re.I)
        self.assertEqual(defs, ["findings_search_ranked"])
        self.assertNotRegex(self.code, r"(?i)\b(drop|alter)\s+(function|table|index)")
        self.assertNotRegex(self.code, r"(?i)create\s+(unique\s+)?index")
        self.assertIn(f"grant execute on function public.findings_search_ranked(\n  {SIG})\n  to anon, authenticated, service_role", self.code)
        self.assertIn("notify pgrst, 'reload schema'", self.code)

    def test_return_keys_unchanged(self):
        tail = lambda s: s[s.index("select jsonb_build_object(\n  'documents'"):]
        self.assertEqual(tail(self.code), tail(self.old))

    def test_ascii_word_boundary(self):
        # '\m…\M' 은 한글을 낱말 글자로 봐서 'oos가' 를 놓친다(운영 DB 확인).
        self.assertNotIn(r"'\m('", self.code)
        self.assertIn("'(^|[^a-z0-9])(' || string_agg(n, '|') || ')s?($|[^a-z0-9])'", self.code)

    def test_firm_short_match_uses_query_only(self):
        i_firm = self.code.index("then 4")
        firm = self.code[self.code.rindex("when not p.f_text_only", 0, i_firm):i_firm]
        self.assertIn("nd.qword", firm)
        self.assertNotIn("nd.words", firm)
        qword = self.code[self.code.index("as words,"):self.code.index("as qword,")]
        # 사용자 검색어 자체 + 펼친 표기가 모두 짧을 때(한글 업체명 '테바' → 'teva')만 — 용어사전 약어(APS)는 빠진다.
        self.assertIn("s.n = regexp_replace(lower(btrim(coalesce(p_q, ''))), '\\s+', ' ', 'g')", qword)
        self.assertIn("or not exists (select 1 from needles l", qword)
        self.assertIn("where not l.short", qword)

    def test_category_label_uses_variants_below_body(self):
        i_body = self.code.index("then 3")
        i_cat = self.code.index("when lower(coalesce(f.category_label_ko, '')) like any (nd.likes) then 1")
        self.assertLess(i_body, i_cat)
        self.assertLess(self.code.index("when p.f_text_only then -1"), i_cat)   # 본문 전용(?text=1)엔 안 섞인다


class GlossaryAliases(unittest.TestCase):
    def test_field_aliases(self):
        terms = {t["id"]: t for t in json.loads(GLOSSARY.read_text(encoding="utf-8"))}
        self.assertIn("데이터 완결성", terms["data-integrity"]["aliases"])
        self.assertIn("컴퓨터 시스템", terms["computerised-system"]["aliases"])
        self.assertIn("전산 시스템", terms["computerised-system"]["aliases"])
        self.assertIn("연간 품질평가", terms["product-quality-review"]["aliases"])


@unittest.skipUnless(shutil.which("node"), "node 없음")
class NarrowAndFragmentJs(unittest.TestCase):
    LOOKUP = {
        "schema": "grm-lookup/v1", "lang": "ko",
        "terms": [
            {"id": "computerised-system", "n": "컴퓨터화 시스템", "s": "Computerised System",
             "m": "컴퓨터화 시스템 | computerised system | 컴퓨터 시스템", "q": "computerized system", "c": 562},
            {"id": "record", "n": "기록", "s": "Record", "m": "기록 | record", "q": "Record", "c": 4300},
            {"id": "endotoxin", "n": "엔도톡신·내독소", "s": "Endotoxin",
             "m": "엔도톡신·내독소 | endotoxin | bacterial endotoxin", "q": "Endotoxin", "c": 87},
            {"id": "capa", "n": "시정 및 예방조치", "s": "Corrective and Preventive Action (CAPA)",
             "m": "시정 및 예방조치 | corrective and preventive action (capa) | 시정·예방조치", "q": "CAPA", "c": 1067},
        ],
        "firms": [], "clauses": [], "firm_ko": [],
    }

    def run_js(self, queries):
        src = JS.read_text(encoding="utf-8")
        a, b = src.index("var RANKED_OFF"), src.index("  function fetchSearch(page) {")
        prog = (
            "const code=" + json.dumps(src[a:b] + ";module.exports={expandQuery,narrowQuery};") + ";"
            "const m={exports:{}};new Function('module','assetRoot','root','_isEn',code)(m,'','',false);"
            "const lk=" + json.dumps(self.LOOKUP, ensure_ascii=False) + ";"
            "const out={};for(const q of " + json.dumps(queries, ensure_ascii=False) + ")"
            "out[q]={alts:m.exports.expandQuery(lk,q),narrow:m.exports.narrowQuery(lk,q)};"
            "process.stdout.write(JSON.stringify(out));"
        )
        r = subprocess.run(["node", "-e", prog], capture_output=True, text=True, encoding="utf-8", check=True)
        return json.loads(r.stdout)

    def test_narrow_and_fragments(self):
        out = self.run_js(["컴퓨터 시스템 밸리데이션", "수기 기록", "데이터 위변조", "내독소", "시정", "컴퓨터 시스템"])
        self.assertEqual(out["컴퓨터 시스템 밸리데이션"]["narrow"], "컴퓨터 시스템")
        self.assertEqual(out["수기 기록"]["narrow"], "")       # '기록'(4,300건)처럼 넓은 용어로는 좁히지 않는다
        self.assertEqual(out["데이터 위변조"]["narrow"], "")    # 사전에 없는 부분으로는 좁히지 않는다
        self.assertEqual(out["컴퓨터 시스템"]["narrow"], "")     # 낱말 하나씩(컴퓨터·시스템)은 용어가 아니다
        self.assertIn("Endotoxin", out["내독소"]["alts"])
        self.assertEqual(out["시정"]["alts"], [])              # 2글자 조각('시정·예방조치')으로는 펼치지 않는다

    def test_fetch_search_uses_narrow_only_after_zero(self):
        src = JS.read_text(encoding="utf-8")
        self.assertIn("(!d.totals.findings) ? (fixTypos(lk, q) || narrowQuery(lk, q)) : \"\"", src)


if __name__ == "__main__":
    unittest.main()
