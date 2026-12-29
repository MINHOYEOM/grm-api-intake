"""[2026-12-30] 통합 검색과 지적 문장 검색이 같은 말 맞추기(web/assets/word-match.js)를 쓴다 · 옛 업체 주소 잇기."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))

import grm_i18n  # noqa: E402
import render  # noqa: E402

A = ROOT / "web" / "assets"
WORDS = json.loads((ROOT / "web/data/search_synonyms.json").read_text(encoding="utf-8"))
LOOKUP = {"schema": "grm-lookup/v1", "firms": [], "clauses": [], "terms": [
    {"id": "audit", "n": "감사추적기록", "s": "Audit Trail", "m": "감사추적기록 | audit trail | 감사추적", "c": 90},
    {"id": "endo", "n": "엔도톡신·내독소", "s": "Endotoxin", "m": "엔도톡신·내독소 | endotoxin", "c": 90}]}
NAMES = {"schema": "grm-firm-names/v1", "common": [], "pairs": [], "ko": [], "alias": render._load_firm_aliases(),
         "firms": [["한올바이오파마(주)", ["한올바이오파마(주)"], 10], ["한솔제약(주)", ["한솔제약(주)"], 6]]}


def node(code: str) -> object:
    r = subprocess.run(["node", "-"], input=code, capture_output=True, encoding="utf-8", timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr[-2000:])
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
class SharedWords(unittest.TestCase):
    def words(self, body: str) -> object:
        return node("const window={};new Function('window'," + json.dumps((A / "word-match.js").read_text(encoding="utf-8")) +
                    ")(window);const W=window.GRM_WORDS,lk=W.open(" + ",".join(map(json.dumps, (LOOKUP, NAMES, WORDS))) + ").lk;" + body)

    def test_queries_that_found_nothing(self) -> None:
        o = self.words("process.stdout.write(JSON.stringify(['위수탁','감사증적','한올제약'].map(q=>W.phrases(lk,q).alts)))")
        self.assertTrue({"위탁", "수탁"} <= set(o[0]), o[0])
        self.assertIn("audit trail", [a.lower() for a in o[1]])
        self.assertIn("한올바이오파마", o[2])
        self.assertFalse([a for a in o[2] if "한솔" in a])

    def test_short_words_inside_other_words_are_not_sent(self) -> None:
        """'리콜' 은 글리콜 속에도 있다 — 낱말 첫머리를 가리지 못하는 서버에는 보내지 않는다."""
        inner = WORDS["inner"].split("|")
        self.assertEqual(len(inner), len(set(inner)))
        self.assertIn("리콜", inner)
        o = self.words("process.stdout.write(JSON.stringify(W.phrases(lk,'회수').alts))")
        self.assertNotIn("리콜", o)

    def test_offers_do_not_depend_on_the_screen(self) -> None:
        o = self.words("W.offers(lk,'엔도톡씬 우주선',w=>Promise.resolve(w==='엔도톡신'?99:0))"
                       ".then(r=>process.stdout.write(JSON.stringify(r)))")
        self.assertEqual([x["q"] for x in o], ["엔도톡신"])
        for name in ("search.js", "findings.js"):
            src = (A / name).read_text(encoding="utf-8")
            self.assertIn("W.offers(", src)
            self.assertIn('_t("비슷한 검색어")', src)

    def test_shared_file_has_no_screen_text(self) -> None:
        """번역 검사에서 빠진 파일이라 화면 문구·DOM·서버 호출이 들어오면 여기서 막는다."""
        src = (A / "word-match.js").read_text(encoding="utf-8")
        self.assertEqual(grm_i18n.find_bare_hangul_js(A / "word-match.js"), [])
        for bad in ("_t(", "document.", "fetch(", "textContent", "innerHTML"):
            self.assertNotIn(bad, src)

    def test_old_firm_addresses(self) -> None:
        src = (A / "firm.js").read_text(encoding="utf-8")
        cut = src[src.index("  var MOVED_KEYS = {"):src.index("\n  }\n", src.index("  function getFirmKeyParam()")) + 4]
        o = node("const run=k=>{const seen=[],location={search:'?key='+encodeURIComponent(k)+'&x=1',pathname:'/findings/firm/',hash:''};"
                 "const f=new Function('location','history'," + json.dumps(cut + ";return getFirmKeyParam;") +
                 ")(location,{replaceState:(a,b,u)=>seen.push(u)});return [f(),seen];};"
                 "process.stdout.write(JSON.stringify(['1021343','1950222','&quot;&quot;imprimisrx pharmacy','pfizer','constructor'].map(run)))")
        self.assertEqual([x[0] for x in o], ["hospira", "meridian medical technologies a pfizer", "imprimisrx pharmacy", "pfizer", "constructor"])
        self.assertEqual(o[0][1], ["/findings/firm/?key=hospira&x=1"])
        self.assertEqual(o[3][1], [])


if __name__ == "__main__":
    unittest.main()
