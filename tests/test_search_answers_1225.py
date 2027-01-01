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
HARNESS = HARNESS[:HARNESS.index("let seen = false;")] + r"""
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
                self.assertIn(fixed, o["end"]["fix"])
                self.assertIn(q, o["end"]["fix"])
                self.assertTrue(o["end"]["best"])

    def test_no_match_stops_after_one_retry(self):
        self.assertLessEqual(len(self.go("부속서 1")["sent"]), 3)
        self.assertIsNone(self.go("없는말없는말")["end"]["best"])

    def test_old_lookup_without_new_columns_still_works(self):
        old = {k: v for k, v in LOOKUP.items() if k not in ("docs", "agencies", "firm_ko")}
        self.assertIn("규격이탈", self.go("OOS", ["OOS"], old)["end"]["best"])


WORD_JS = ROOT / "web" / "assets" / "word-match.js"
LOAD = "const window={};new Function('window'," + json.dumps(WORD_JS.read_text(encoding="utf-8")) + ")(window);const W=window.GRM_WORDS;"


@unittest.skipUnless(shutil.which("node"), "node 없음")
class FindingsRename(unittest.TestCase):
    """지적 검색(findings.js)도 0건일 때 같은 이름을 알아본다."""

    def test_rename_only_when_one_clear_name(self):
        lk = dict(LOOKUP, firms=LOOKUP["firms"] + [{"n": "Land O'Lakes Laboratories Ltd.", "f": 90}])
        names = {"schema": "grm-firm-names/v1", "common": [], "ko": [], "pairs": [],
                 "alias": [{"k": ["한올제약"], "q": ["한올바이오파마"], "o": 1}],
                 "firms": [["Land O'Lakes Laboratories Ltd.", ["land o'lakes laboratories"], 90], ["(주)셀트리온", ["(주)셀트리온"], 2],
                           ["한올바이오파마(주)", ["한올바이오파마(주)"], 10], ["한솔제약(주)", ["한솔제약(주)"], 6]]}
        code = (LOAD + "const lk=W.open(" + json.dumps(lk) + "," + json.dumps(names) + ",null).lk;const out={};"
                "['21CFR211.100','부속서 1','Land OLakes','셀트리옹','데이타 무결성','없는말없는말','EMA','한올제약','APR'].forEach(q=>{"
                "const p=W.phrases(lk,q);out[q]=[[p.q].concat(p.alts),W.repair(lk,q)];});process.stdout.write(JSON.stringify(out));")
        o = json.loads(subprocess.check_output(["node", "-"], input=code, encoding="utf-8", timeout=60))
        self.assertIn("Product Quality Review", " ".join(o["APR"][0]).title())
        # 문장에 없는 꼴로 적힌 이름은 처음부터 문장에 있는 꼴로 찾는다
        self.assertEqual(o["21CFR211.100"][0], ["211.100"])
        self.assertIn("annex 1", o["부속서 1"][0])
        self.assertIn("Land O'Lakes Laboratories", o["Land OLakes"][0])
        self.assertEqual(o["한올제약"][0], ["한올제약", "한올바이오파마"])   # 옛 이름 — 글자가 비슷한 한솔제약이 아니다
        # 오타는 0건일 때만
        self.assertEqual({q: o[q][1] for q in ("셀트리옹", "데이타 무결성", "없는말없는말", "EMA")},
                         {"셀트리옹": "셀트리온", "데이타 무결성": "데이터 무결성", "없는말없는말": "", "EMA": ""})

    def test_rename_typo_and_narrow_run_only_after_zero(self):
        """fetchSearch 를 실제로 돌린다 — 결과가 있으면 이름 바꾸기·오타·좁혀 찾기를 하나도 부르지 않는다."""
        src = (ROOT / "web/assets/findings.js").read_text(encoding="utf-8")
        body = (src[src.index("  var ALT_PARAM ="):src.index("  // [M15] 전면 재설계")]   # fetchSearch 가 부르는 caseAlts
                + src[src.index("  function fetchSearch(page)"):src.index("  function fetchRanked(page, q, alts, split, over)")])
        code = """
const run = async (n, fixed, then = 5) => { const used = [], asked = [];
  const W = { phrases: (lk, q) => ({ q, alts: ['a' + q], show: ['s' + q] }), repair: () => { used.push('repair'); return fixed; }, splitWords: () => null, plain: x => x };
  const f = new Function('state','loadLookup','fetchRanked','fetchSearchPlain','W',
    'var RANKED_OFF = false, SPLIT_OFF = false;' + BODY + ';return fetchSearch;')(
    { q: 'Q', text_only: false }, () => Promise.resolve({}),
    (p, q, alts) => { asked.push([q, alts]); return Promise.resolve({ totals: { findings: asked.length === 1 ? n : then } }); },
    () => { throw new Error('plain'); }, W);
  const d = await f(1); return { used, asked, info: d._info, n: d.totals.findings }; };
(async () => process.stdout.write(JSON.stringify([await run(3, 'T'), await run(0, 'T'), await run(0, ''), await run(0, 'T', 0)])))();
""".replace("BODY", json.dumps(body))
        has, typo, none, still = json.loads(subprocess.check_output(["node", "-"], input=code, encoding="utf-8", timeout=60))
        self.assertEqual(has, {"used": [], "asked": [["Q", ["aQ"]]], "info": {"alts": ["sQ"]}, "n": 3})
        self.assertEqual((typo["asked"], typo["info"]), ([["Q", ["aQ"]], ["T", ["aT"]]], {"fixed": "T", "from": "Q", "alts": ["sT"]}))
        self.assertEqual((len(none["asked"]), none["info"]), (1, {"alts": ["sQ"]}))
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
    def test_sentences_stay_and_typos_are_fixed(self):
        code = (LOAD + "const lk=" + json.dumps(TYPO_LOOKUP) + ";process.stdout.write(JSON.stringify(" +
                json.dumps(SENTENCES + list(TYPOS)) + ".map(q=>W.fixLatin(lk,q))));")
        got = json.loads(subprocess.check_output(["node", "-"], input=code, encoding="utf-8", timeout=60))
        self.assertEqual(got[:9], [""] * 9)
        self.assertEqual(dict(zip(TYPOS, got[9:])), TYPOS)

    def test_two_screens_share_the_same_rule(self):
        """말 맞추기 규칙은 word-match.js 한 벌뿐이다 — 두 화면에 사본이 없고, 둘 다 먼저 싣는다."""
        words = WORD_JS.read_text(encoding="utf-8")
        rules = ("COMMON =", "var TOO_WIDE =", "CORP_EN =", "RR1 =", "function dist(", "function fixLatin(", "function fixHangul(",
                 "function readFirms(", "function aliasOf(", "function buildPlan(", "function suggest(")
        for name in ("search.js", "findings.js"):
            src = (ROOT / "web/assets" / name).read_text(encoding="utf-8")
            page = (ROOT / "web/templates" / name.replace(".js", ".html")).read_text(encoding="utf-8")
            self.assertIn("window.GRM_WORDS", src)
            self.assertLess(page.index("assets/word-match.js"), page.index("assets/" + name))
            for r in rules:
                self.assertNotIn(r, src, (name, r))
        for r in rules:
            self.assertEqual(words.count(r), 1, r)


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

    LIBRARY = [("WHO", "TRS 1044 Annex 2"), ("WHO", "TRS 1044 Annex 10"), ("WHO", "TRS 1044 Annex 3"), ("WHO", "TRS 1010 Annex 1"), ("WHO", "Handbook"),
               ("PICS", "PE 009-17 (Part II)"), ("PICS", "PE 009-18 (Part I)"), ("PICS", "PE 009-18 (Part II)"), ("PICS", "PE 009-18 (Annexes)"),
               ("PICS", "PI 041-1"), ("PICS", "PI 006-3"), ("PICS", "PI 006-4")]

    def test_library_rows_are_real(self):
        """WHO·PIC/S 문서는 자료실의 실제 줄로 간다. 싣는 것은 번호·제목·주소뿐이다."""
        import render
        rows = {f"library/{s}/#lib-{i['id']}" for s in ("who", "pics")
                for i in json.loads((ROOT / f"web/data/library/{s}.json").read_text(encoding="utf-8"))["items"]}
        docs = render.lookup_library_docs(render.load_library())
        self.assertLessEqual({d["p"] for d in docs}, rows)
        self.assertGreater(len(docs), len(rows) * 0.9)   # 번호 꼴이 바뀌어 통째로 빠지는 것을 잡는다
        self.assertEqual(set().union(*docs), {"p", "n", "t", "m", "c", "w"})

    @unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
    def test_numbers_find_the_library_document(self):
        import render
        cats = [{"slug": s, "items_by_id": {c: {"id": c, "code": c, "title": "t " + c, "title_en": "t " + c}
                                            for k, c in self.LIBRARY if k == s.upper()}} for s in ("who", "pics", "ich")]
        lk = render.build_lookup_index(None, [], [], [], "ko", library=cats)
        trs = [f"WHO TRS 1044 Annex {n}" for n in (2, 3, 10)]
        guide = ["PIC/S PE 009-18 (Part I)", "PIC/S PE 009-18 (Part II)"]
        want = {"trs 1044 annex 2": trs[:1], "WHO TRS No. 1044, Annex 2": trs[:1], "trs 1044": trs, "trs 9999 annex 2": [], "annex 2": [], "pic/s": [],
                "pic/s gmp guide part 2": guide[1:], "PE 009-18 part II": guide[1:], "PE 009-17 part 2": ["PIC/S PE 009-17 (Part II)"], "pic/s gmp guide": guide,
                "PIC/S PI 041": ["PIC/S PI 041-1"], "pi 041-1": ["PIC/S PI 041-1"], "PI 006": ["PIC/S PI 006-4"], "PI 006-3": ["PIC/S PI 006-3"]}
        code = LOAD + ("const lk=W.open(" + json.dumps(lk) + ",null,null).lk;process.stdout.write(JSON.stringify("
                       + json.dumps(list(want)) + ".map(q=>W.read(lk,q).ranked.map(e=>e.item.n))))")
        out = json.loads(subprocess.check_output(["node", "-"], input=code, encoding="utf-8", timeout=60))
        self.assertEqual(dict(zip(want, out)), want)


if __name__ == "__main__":
    unittest.main()
