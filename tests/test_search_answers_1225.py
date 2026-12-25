"""[2026-12-25] 통합 검색이 검색어 104개 점검에서 찾은 막힘 — search.js 를 node 로 돌린다.

문서 이름(Annex 1·부속서 1·Part 211) · 기관 이름 · 짧은 약어(EMA 가 Freeman 에 걸림) · 한글 해외 업체명 · 오타.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))

from tests.test_search_cert_firms_1224 import H, SEARCH_JS  # noqa: E402

HARNESS = H.replace(
    "if (u.endsWith('/rpc/findings_search')) return resp(200, sc.findings);",
    "if (/findings_search(_ranked)?$/.test(u)) { const b = JSON.parse(o.body); sent.push([u.split('/rpc/')[1], b.p_q, b.p_alts || null, b.p_agency || '']);"
    " const hit = (sc.hit || []).some(w => [b.p_q].concat(b.p_alts || []).indexOf(w) >= 0);"
    " return resp(200, { totals: { findings: hit ? 3 : 0, documents: hit ? 1 : 0 }, documents: hit ? [{ document_id: 'd1', source: 'FDA 483', firm_name: 'X', published_date: '2026-01-01', findings: [{ finding_text: 'text' }] }] : [], docs_per_page: 24 }); }",
).replace("const calls = [];", "const calls = [], sent = [];").replace("end: snap(), calls", "end: snap(), sent, calls")
# 정해진 시간 대신 결과가 0.3초 동안 그대로일 때 끝낸다(느린 PC·CI 에서 흔들리지 않게).
HARNESS = HARNESS[:HARNESS.index("setTimeout(() => { const early")] + r"""
let prev = '', same = 0, tick = setInterval(() => { const end = snap(), now = JSON.stringify([end, sent.length]);
  same = now === prev && !/검색 중/.test(end.note) ? same + 1 : 0; prev = now;
  if (same >= 6) { clearInterval(tick); process.stdout.write(JSON.stringify({ end, sent, calls })); } }, 50);
"""

LOOKUP = {
    "schema": "grm-lookup/v1",
    "terms": [
        {"id": "oos", "n": "규격이탈 결과", "s": "Out-of-Specification (OOS) Result", "m": "out-of-specification (oos) result", "d": "", "c": 800},
        {"id": "pqr", "n": "제품품질평가", "s": "PQR", "m": "product quality review (pqr)", "x": "apr", "d": "", "c": 40},
        {"id": "di", "n": "데이터 완전성", "s": "Data Integrity", "m": "data integrity | 데이터 무결성", "d": "", "c": 200},
    ],
    "firms": [
        {"k": "freeman", "n": "J.L. Freeman", "m": "", "f": 9, "a": ["FDA"], "p": "", "c": 1},
        {"k": "capricor", "n": "Capricor Inc.", "m": "", "f": 9, "a": ["FDA"], "p": "", "c": 1},
        {"k": "pfizer", "n": "Pfizer, Inc.", "m": "", "f": 6, "a": ["FDA"], "p": "", "c": 1},
        {"k": "celltrion", "n": "(주)셀트리온", "m": "", "f": 2, "a": ["MFDS"], "p": "", "c": 1},
    ],
    "clauses": [],
    "firm_ko": [{"k": ["화이자"], "q": ["pfizer"]}],
    "docs": [
        {"p": "clauses/eu-gmp/annex1/", "n": "EU GMP Annex 1", "t": "Sterile", "m": "eu gmp annex 1 | annex 1 | 부속서 1", "c": "1 8-35"},
        {"p": "clauses/eu-gmp/annex11/", "n": "EU GMP Annex 11", "t": "Computerised", "m": "eu gmp annex 11 | annex 11 | 부속서 11", "c": "1 2"},
        {"p": "clauses/cfr21/211/", "n": "21 CFR Part 211", "t": "cGMP", "m": "21 cfr part 211 | part 211 | 21 cfr 211", "c": "211-22 211-204"},
    ],
    "agencies": [{"v": "EMA", "n": "유럽 EMA", "p": "findings/agency/ema/", "m": "유럽 ema | ema"}],
}


@unittest.skipUnless(shutil.which("node"), "node 없음")
class SearchAnswers(unittest.TestCase):
    def go(self, q, hit=(), lookup=LOOKUP):
        with tempfile.TemporaryDirectory() as d:
            s = Path(d) / "s.json"
            s.write_text(json.dumps({"lang": "ko", "q": q, "lookup": lookup, "hit": list(hit)}), encoding="utf-8")
            r = subprocess.run(["node", "-e", HARNESS, str(SEARCH_JS), str(s)], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        return json.loads(r.stdout.decode("utf-8"))

    def href(self, o):
        links = o["end"]["bestLinks"]
        return links[0]["href"] if links else ""

    def test_document_names_open_the_clause_text(self):
        for q, want in (("Annex 1", "clauses/eu-gmp/annex1/"), ("부속서 1", "clauses/eu-gmp/annex1/"),
                        ("annex11", "clauses/eu-gmp/annex11/"), ("21 CFR Part 211", "clauses/cfr21/211/"),
                        ("Annex 1 8.35", "clauses/eu-gmp/annex1/8-35/"), ("211.204", "clauses/cfr21/211/211-204/")):
            with self.subTest(q):
                self.assertTrue(self.href(self.go(q, [q])).endswith("/" + want), q)

    def test_clause_page_with_findings_comes_before_the_text(self):
        lk = dict(LOOKUP, clauses=[{"slug": "211-22", "n": "21 CFR 211.22", "t": "", "m": "21 cfr 211.22 | 211.22", "d": 5, "f": 9}])
        for q in ("211.22", "CFR 211.22", "211.22(d)"):
            with self.subTest(q):
                self.assertIn("findings/clause/211-22/", self.href(self.go(q, ["211.22", q], lk)))

    def test_missing_clause_number_is_not_linked(self):
        self.assertEqual(self.href(self.go("Annex 1 99.9", ["Annex 1 99.9"])), "")

    def test_short_abbreviation_does_not_match_inside_a_word(self):
        o = self.go("EMA", [""])
        self.assertTrue(self.href(o).endswith("findings/agency/ema/"))
        self.assertNotIn("Freeman", json.dumps(o["end"], ensure_ascii=False))
        self.assertEqual(o["sent"][0][3], "EMA")
        self.assertIn("제품품질평가", self.go("APR", ["APR"])["end"]["best"])

    def test_korean_name_of_foreign_firm(self):
        o = self.go("화이자", ["pfizer"])
        self.assertIn("Pfizer", o["end"]["best"])
        self.assertEqual(o["sent"][0][1], "pfizer")

    def test_typo_is_fixed_once_and_said(self):
        for q, fixed in (("Pfzier", "pfizer"), ("셀트리옹", "셀트리온"), ("데이타 무결성", "데이터 무결성")):
            with self.subTest(q):
                o = self.go(q, [fixed])
                self.assertIn(fixed, o["end"]["note"])
                self.assertIn(q, o["end"]["note"])
                self.assertTrue(o["end"]["best"])

    def test_no_match_stops_after_one_retry(self):
        self.assertLessEqual(len(self.go("부속서 1")["sent"]), 3)
        self.assertIsNone(self.go("없는말없는말")["end"]["best"])

    def test_old_lookup_without_new_columns_still_works(self):
        old = {k: v for k, v in LOOKUP.items() if k not in ("docs", "agencies", "firm_ko")}
        self.assertIn("규격이탈", self.go("OOS", ["OOS"], old)["end"]["best"])


@unittest.skipUnless(shutil.which("node"), "node 없음")
class FindingsRename(unittest.TestCase):
    """지적 검색(findings.js)도 0건일 때 같은 이름을 알아본다."""

    def test_rename_only_when_one_clear_name(self):
        src = (ROOT / "web/assets/findings.js").read_text(encoding="utf-8")
        cut = [src.index(x) for x in ("  function _cmp(s)", "  function loadLookup", "  function _forms(name)", "  function fetchSearch(page)")]
        lk = dict(LOOKUP, firms=LOOKUP["firms"] + [{"n": "Dr. Reddy's Laboratories Ltd.", "f": 90}])
        code = (src[cut[0]:cut[1]] + src[cut[2]:cut[3]] + "\nconst lk=" + json.dumps(lk) + ";const out={};"
                "['21CFR211.100','부속서 1','Dr Reddys','셀트리옹','데이타 무결성','없는말없는말','EMA'].forEach(q=>{const r=renameQuery(lk,q);out[q]=r&&r.q;});"
                "out.apr=expandQuery(lk,'APR');process.stdout.write(JSON.stringify(out));")
        o = json.loads(subprocess.check_output(["node", "-e", code], encoding="utf-8", timeout=60))
        self.assertIn("Product Quality Review", " ".join(o.pop("apr")).title())
        self.assertEqual(o, {"21CFR211.100": "211.100", "부속서 1": "EU GMP Annex 1", "Dr Reddys": "Dr. Reddy's Laboratories",
                             "셀트리옹": "셀트리온", "데이타 무결성": "데이터 무결성", "없는말없는말": None, "EMA": None})

    def test_rename_typo_and_narrow_run_only_after_zero(self):
        """fetchSearch 를 실제로 돌린다 — 결과가 있으면 이름 바꾸기·오타·좁혀 찾기를 하나도 부르지 않는다."""
        src = (ROOT / "web/assets/findings.js").read_text(encoding="utf-8")
        body = src[src.index("  function fetchSearch(page)"):src.index("  function fetchRanked(page, q, alts)")]
        code = """
const run = async (n, named, typo, narrow, then = 5) => { const used = [], asked = [];
  const f = new Function('state','loadLookup','expandQuery','fetchRanked','fetchSearchPlain','renameQuery','fixTypos','narrowQuery',
    'var RANKED_OFF = false;' + BODY + ';return fetchSearch;')(
    { q: 'Q', text_only: false }, () => Promise.resolve({}), () => [],
    (p, q, alts) => { asked.push([q, alts]); return Promise.resolve({ totals: { findings: asked.length === 1 ? n : then } }); },
    () => { throw new Error('plain'); },
    () => { used.push('named'); return named; }, () => { used.push('typo'); return typo; }, () => { used.push('narrow'); return narrow; });
  const d = await f(1); return { used, asked, info: d._info && d._info.fixed || null, n: d.totals.findings }; };
(async () => process.stdout.write(JSON.stringify([
  await run(3, { q: 'N', alts: ['a'] }, 'T', 'W'), await run(0, { q: 'N', alts: ['a'] }, 'T', 'W'),
  await run(0, null, 'T', 'W'), await run(0, null, '', 'W'), await run(0, null, '', ''), await run(0, null, 'T', '', 0)])))();
""".replace("BODY", json.dumps(body))
        has, named, typo, narrow, none, still = json.loads(
            subprocess.check_output(["node", "-e", code], encoding="utf-8", timeout=60))
        self.assertEqual(has, {"used": [], "asked": [["Q", []]], "info": None, "n": 3})
        self.assertEqual((named["asked"], named["info"]), ([["Q", []], ["N", ["a"]]], "N"))
        self.assertEqual((typo["asked"][1:], typo["info"]), ([["T", []]], "T"))
        self.assertEqual((narrow["asked"][1:], narrow["info"]), ([["W", []]], "W"))
        self.assertEqual((len(none["asked"]), none["info"]), (1, None))
        self.assertEqual((len(still["asked"]), still["info"], still["n"]), (2, None, 0))   # 바꿔도 0건 → 안내 없음


# 문장 50개 점검에서 멀쩡한 낱말이 바뀌던 9문장. 사전에는 바뀐 쪽 낱말(release·point·thera …)만 있다.
SENTENCES = [
    "Batch was released after retesting without finding the root cause of the failing result",
    "Residue was observed on equipment after cleaning was documented as complete",
    "Operators did not sanitize gloves before touching sterile components",
    "Analysts could delete electronic data and the audit trail was turned off",
    "Complaints about broken tablets were closed without an investigation",
    "There is no stability data to support the expiration date on the label",
    "Peeling paint and rust were seen above the open product filling line",
    "Autoclave load pattern was changed without requalification",
    "Batch records were discarded and rewritten by production staff",
]
TYPO_LOOKUP = {
    "schema": "grm-lookup/v1", "clauses": [],
    "terms": [{"id": "x", "n": n, "s": "", "m": "", "d": "", "c": 1} for n in (
        "batch release", "root cause", "document", "operator", "sterile component", "root cause analysis", "complaint",
        "melting point", "change control", "qualification", "written procedure", "process validation", "data integrity",
        "audit trail", "equipment cleaning", "stability", "aseptic process simulation", "media fill", "study")],
    "firms": [{"k": "thera", "n": "Thera Pharma", "m": "", "f": 1, "a": ["FDA"], "p": "", "c": 1}] + LOOKUP["firms"],
}
TYPOS = {"Pfzier": "pfizer", "data intergrity": "data integrity", "proces validaton": "process validation",
         "aseptic process simulaton media study": "aseptic process simulation media study"}


@unittest.skipUnless(shutil.which("node"), "node 없음")
class TypoGuard(unittest.TestCase):
    def fix(self, name, head, tail, fn, queries):
        src = (ROOT / "web/assets" / name).read_text(encoding="utf-8")
        cut = src[src.index(head):src.index(tail)] + (";return %s;" % fn)
        if name == "findings.js":
            cut = src[src.index("  function _cmp(s)"):src.index("  function loadLookup")] + cut
        code = ("const f=()=>new Function(" + json.dumps(cut) + ")();const lk=" + json.dumps(TYPO_LOOKUP) +
                ";process.stdout.write(JSON.stringify(" + json.dumps(queries) + ".map(q=>f()(lk,q))));")
        return json.loads(subprocess.check_output(["node", "-e", code], encoding="utf-8", timeout=60))

    def test_sentences_stay_and_typos_are_fixed(self):
        for args in (("findings.js", "  function _forms(name)", "  function fetchSearch(page)", "fixTypos"),
                     ("search.js", "  function dist(a, b, max)", "  function jamo(s)", "fixLatin")):
            with self.subTest(args[0]):
                got = self.fix(*args, SENTENCES + list(TYPOS))
                self.assertEqual(got[:9], [""] * 9)
                self.assertEqual(dict(zip(TYPOS, got[9:])), TYPOS)

    def test_two_screens_share_the_same_rule(self):
        """두 파일의 '아는 낱말' 규칙은 이름만 다르고 글자가 같다."""
        out = []
        for name, fn, end in (("findings.js", "_knownWord", "  function fixTypos"), ("search.js", "knownWord", "  function fixLatin")):
            src = (ROOT / "web/assets" / name).read_text(encoding="utf-8")
            i = src.index("  var COMMON = ")
            out.append(src[i:src.index(end, i)].replace(fn, "KNOWN"))
        self.assertEqual(*out)


class LookupColumns(unittest.TestCase):
    def test_docs_agencies_and_aliases_point_at_real_things(self):
        import clause_text_page
        import render
        aliases = render._load_search_aliases()
        ids = {t["id"] for t in json.loads((ROOT / "web/data/glossary.json").read_text(encoding="utf-8"))}
        self.assertEqual([k for k in aliases["terms"] if k not in ids], [])
        view = clause_text_page.build(clause_text_page.load_sources())
        lk = render.build_lookup_index(None, [], [], [], "ko", clause_docs=view,
                                       agencies=render.lookup_agencies(render.load_findings_facets()), aliases=aliases)
        paths = {d["path"] for s in view["sources"] for d in s["docs"]}
        self.assertEqual({d["p"] for d in lk["docs"]}, paths)
        self.assertEqual({a["v"] for a in lk["agencies"]}, set(aliases["agencies"]))
        names = [n for d in lk["docs"] for n in set(d["m"].split(" | ")) - {d["t"].lower()}]   # 제목은 겹칠 수 있다(ICH Q10 · EU 1장)
        self.assertEqual(len(names), len(set(names)), "두 문서가 같은 이름을 쓴다")


if __name__ == "__main__":
    unittest.main()
