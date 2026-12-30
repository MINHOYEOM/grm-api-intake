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

    def test_words_are_split_for_the_finding_search(self) -> None:
        o = self.words("process.stdout.write(JSON.stringify(['장갑 손상','청정실차압','Glove Damage','한올바이오파마 세척','한올바이오파마 지적',"
                       "'장갑','감사추적','211.192 OOS','세척 밸리데이션','한올바이오파마'].map(q=>W.splitWords(lk,q))))")
        self.assertEqual([len(x["rx"]) if x else None for x in o], [2, 2, 2, 1, 0, None, None, None, None, None])
        self.assertEqual([x["firms"] for x in o[:5]], [[], [], [], ["한올바이오파마(주)"], ["한올바이오파마(주)"]])
        self.assertRegex("작업자 장갑이 있다", o[0]["rx"][0])
        self.assertNotRegex("protective apparel", o[2]["rx"][0])
        self.assertTrue(all(r == r.lower() for x in o[:4] for r in x["rx"]))   # 서버는 소문자로 바꾼 글과 견준다

    def finding_js(self, first: str, last: str) -> str:
        src = (A / "findings.js").read_text(encoding="utf-8")
        return src[src.index(first):src.index(last)]

    def test_split_words_go_to_the_server_and_fall_back(self) -> None:
        """232 가 아직 없으면(404) 나눈 말을 빼고 다시 묻고, 그다음부터는 보내지 않는다. 다른 실패는 그대로 알린다."""
        body = self.finding_js("  function askRanked(page, lk, q)", "  function fetchRanked(page, q, alts, split)")
        o = node("""
const run = async (status, sp) => { const sent = [];
  const W = { phrases: (lk, q) => ({ q, alts: [], show: [] }), splitWords: () => sp };
  const ask = new Function('W', 'fetchRanked', 'var SPLIT_OFF = false;' + BODY + ';return askRanked;')(W, (p, q, alts, split) => {
    sent.push([q, split ? split.firms : null]);
    return split && status ? Promise.reject({ status }) : Promise.resolve({ totals: { findings: 1 } }); });
  try { const a = await ask(1, {}, 'Q'), b = await ask(1, {}, 'R'); return [sent, a._rx, b._rx]; } catch (e) { return [sent, e.status]; } };
(async () => process.stdout.write(JSON.stringify([await run(0, { rx: ['a', 'b'], firms: [] }), await run(404, { rx: ['a', 'b'], firms: [] }),
  await run(500, { rx: ['a', 'b'], firms: [] }), await run(0, { rx: [], firms: ['k'] })])))();""".replace("BODY", json.dumps(body)))
        self.assertEqual(o[0], [[["Q", []], ["R", []]], ["a", "b"], ["a", "b"]])
        self.assertEqual(o[1], [[["Q", []], ["Q", None], ["R", None]], [], []])
        self.assertEqual(o[2], [[["Q", []]], 500])
        self.assertEqual(o[3][0][0], ["", ["k"]])   # '휴온스 지적' — 그 업체의 글 전부

    def test_split_words_are_marked_where_they_gather(self) -> None:
        body = self.finding_js("  function hlExec(re, hay, from)", "  function appendHighlighted(")
        o = node("const f=new Function('HL_RX','HL_EXTRA'," + json.dumps(body + ";return {find:_hlFind,at:gatherAt};") + ")"
                 "([/(^|[^a-z0-9])(gloves?($|[^a-z0-9]))/g,/(^|[^a-z0-9])(torn($|[^a-z0-9]))/g],[]);"
                 "const t='gloves were changed. '+'x '.repeat(200)+'the gloves, torn at the tip';"
                 "process.stdout.write(JSON.stringify([f.find(t,'glove damage',0),f.at(t)===t.lastIndexOf('gloves'),f.at('none')]))")
        self.assertEqual(o, [[0, 6], True, -1])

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
