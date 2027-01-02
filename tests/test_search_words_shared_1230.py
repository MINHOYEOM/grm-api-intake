"""[2026-12-30] 통합 검색과 지적 문장 검색이 같은 말 맞추기(web/assets/word-match.js)를 쓴다 · 옛 업체 주소 잇기."""
from __future__ import annotations

import json
import re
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

    def test_asking_words_are_not_searched(self) -> None:
        """'oos 뜻'·'차압 영어로' 는 앞의 말을 찾는다(실제 방문자 검색어 2027-01-01). 낱말 속이나 가운데의 같은 글자는 그대로 둔다."""
        q = {"oos 뜻": "oos", "차압 영어로": "차압", "pest control meaning": "pest control", "mpcr full form": "mpcr", "ae 의학용어": "ae",
             "what is aseptic processing": "aseptic processing", "contemporaneous meaning in pharma": "contemporaneous",
             "뜻": "뜻", "의미": "의미", "장갑 손상": "장갑 손상", "영어로 쓴 기록": "영어로 쓴 기록", "용어 정의 없음": "용어 정의 없음", "meaningful review": "meaningful review"}
        o = self.words("process.stdout.write(JSON.stringify(" + json.dumps(list(q)) + ".map(W.plain)))")
        self.assertEqual(dict(zip(q, o)), q)

    def test_firm_with_document_type_is_split(self) -> None:
        """업체 이름 + 문서 종류는 그 업체의 그 문서만 묻는다. 업체가 없으면 종전대로 나누지 않는다."""
        o = self.words("process.stdout.write(JSON.stringify(['한올바이오파마 483','한올바이오파마 warning letter','장갑 손상 483','한올바이오파마 장갑'].map(q=>W.splitWords(lk,q))))")
        self.assertEqual([x and x["source"] for x in o], ["FDA 483", "FDA Warning Letter", None, ""])
        self.assertEqual(o[0]["firms"], ["한올바이오파마(주)"])

    def test_media_fill_interventions(self) -> None:
        o = self.words("process.stdout.write(JSON.stringify(W.splitWords(lk,'배지충전 중재 작업 누락')))")
        for text in ("무균공정 모의시험이 통상적 개입을 포괄하지 않았다", "the media fill does not represent routine interventions"):
            self.assertTrue(all(re.search(r, text) for r in o["rx"]), text)

    # ── 비슷한 지적(결과가 적을 때 이어 보이는 칸) ──
    def test_near_words_drop_common_words(self) -> None:
        """흔한 말(작업·시험·기록)은 빼고 핵심 낱말로 찾는다. 셋 이상이면 하나까지 빠져도 된다."""
        q = ["작업자가 장갑을 소독하지 않고 작업", "장갑 손상 교체 기록", "일탈 조사를 하지 않음", "장갑", "장갑 손상", "시험 기록 절차",
             "한올바이오파마 장갑", "211.192 장갑 손상"]
        o = self.words("process.stdout.write(JSON.stringify(" + json.dumps(q) + ".map(q=>{const n=W.nearWords(lk,q);"
                       "return n&&{g:n.groups,core:n.core.length,all:n.all.length,need:n.need}})))")
        self.assertEqual([x and (x["core"], x["need"], len(x["g"])) for x in o], [(2, 2, 2), (3, 2, 3), (1, 1, 2), None, None, None, None, None])
        self.assertRegex("손을 소독한다", o[0]["g"][1])          # '소독하지' 가 아니라 '소독'
        for g in o[1]["g"]:                                      # 셋 중 둘이면 모든 짝에 걸린다
            self.assertRegex("장갑을 교체한다", g)
        self.assertEqual([bool(re.search(g, "장갑을 본다")) for g in o[1]["g"]].count(False), 1)   # 하나만으로는 안 된다
        self.assertRegex("조사한다", o[2]["g"][1])

    def test_near_score_needs_words_close_in_one_sentence(self) -> None:
        o = self.words("const n=W.nearWords(lk,'장갑 손상 교체 기록');process.stdout.write(JSON.stringify(["
                       "'손상된 장갑을 교체한 기록이 없다.','장갑을 교체하지 않았다.','장갑을 꼈다. 필터를 교체했다.',"
                       "'장갑'+'가'.repeat(80)+' 교체','벽을 청소했다.',''].map(t=>W.nearScore(t,n))))")
        self.assertEqual(o, [4, 2, 0, 0, 0, 0])

    def pick(self, q: str, texts: list[str]) -> list[int]:
        return self.words("const n=W.nearWords(lk," + json.dumps(q) + "),t=" + json.dumps(texts) +
                          ";process.stdout.write(JSON.stringify(W.nearPick(t.map((_,i)=>i),n,i=>t[i])))")

    def test_near_puts_the_thing_asked_about_first(self) -> None:
        """'공조기 필터 교체 주기': 낱말이 더 많이 맞아도 공조기가 빠진 글은 공조기 글 뒤에 온다."""
        t = ["조제액 여과필터의 교체 주기를 정할 것.", "필터 교체를 하지 않았다.", "공조기 필터를 점검하지 않았다.", "공조기 배기 필터의 교체 기록이 없다."]
        self.assertEqual(self.pick("공조기 필터 교체 주기", t), [3, 2, 0, 1])

    def test_near_pick_drops_the_same_sentence_and_limits_long_ones(self) -> None:
        t = ["장갑을 교체하지 않았다", "장갑을 교체하지 않았다.", "벽을 청소했다."]
        self.assertEqual(self.pick("장갑 손상 교체 기록", t), [0])
        long = ["장갑을 교체하지 않았다. " + chr(0xAC00 + 50 * i) * 3 + "".join(chr(0xAC00 + (i * 977 + j * 131) % 11000) for j in range(420)) for i in range(6)]
        self.assertEqual(self.pick("장갑 손상 교체 기록", long), [0, 1, 2, 3])

    def near(self, **kw) -> dict:
        """lookNear 를 실제로 돌린다: 무엇을 물었고 무엇을 그렸나."""
        js = self.finding_js("  var NEAR_UNDER = 12", "  function renderNear(rows, near, q)")
        opt = {"docs": [{"findings": [{"finding_id": "a", "t": "손상된 장갑을 교체한 기록"}]}], "findings": 1, "documents": 1, "page": 1,
               "textOnly": False, "off": False, "late": False, "fail": False, "q": "장갑 손상 교체 기록",
               "got": ["a|손상된 장갑을 교체한 기록", "b|장갑을 교체하지 않았다", "c|벽을 청소했다", "d|손상된 장갑의 교체 기록이 없었다", "e|장갑을 교체하지 않았다."]}
        opt.update(kw)
        return self.words("const o=" + json.dumps(opt) + ",log=[];const f=new Function('W','lk','o','log','setTimeout',"
                          "'var navToken=1,state={q:o.q,text_only:o.textOnly},currentPage=o.page,RANKED_OFF=o.off,SPLIT_OFF=false,"
                          "LAST={documents:o.docs,totals:{findings:o.findings,documents:o.documents}};"
                          "function offerWords(){log.push(\"offer\");return Promise.resolve()}function loadLookup(){return Promise.resolve(lk)}"
                          "function _bodyText(r){return r.t}"
                          "function fetchRanked(p,q,a,s,ov){log.push([p,a.length,s.rx.length,ov]);if(o.late)navToken=2;if(o.fail)return Promise.reject(new Error(\"x\"));"
                          "return Promise.resolve({documents:o.got.map(function(x){x=x.split(\"|\");return {findings:[{finding_id:x[0],t:x[1]}]}})})}"
                          "function renderNear(rows){log.push(rows.map(function(r){return r.finding_id}))}'+" + json.dumps(js) +
                          "+';lookNear(1);');f(W,lk,o,log,(g)=>setTimeout(g,0));setTimeout(()=>process.stdout.write(JSON.stringify(log)),400);")

    def test_near_shows_only_new_matching_findings(self) -> None:
        ask = [1, 0, 3, {"p_text_only": True, "p_sort": "relevance"}]
        self.assertEqual(self.near(), [ask, ["d", "b"]])                                  # 위에 나온 a · 무관한 c · 같은 문장 e 는 빠진다
        self.assertEqual(self.near(docs=[], findings=0, documents=0)[0], "offer")         # 0건이면 권할 말이 먼저
        self.assertEqual(self.near(got=["c|벽을 청소했다"]), [ask, []])                    # 맞는 글이 없으면 빈 목록(칸 없음)
        self.assertEqual(self.near(fail=True), [ask])
        self.assertEqual(self.near(late=True), [ask])                                     # 그사이 다른 검색을 했으면 버린다

    def test_near_is_not_asked_when_not_needed(self) -> None:
        for kw in ({"documents": 12}, {"page": 2}, {"textOnly": True}, {"off": True}, {"q": ""}, {"q": "장갑"}):
            self.assertEqual(self.near(**kw), [], kw)

    def test_near_box_is_not_drawn_when_empty(self) -> None:
        js = self.finding_js("  function renderNear(rows, near, q)", "  function goToPage(n) {")
        self.assertIn("clearNear();\n    if (!rows.length) return;", js.replace("\r\n", "\n"))
        src = (A / "findings.js").read_text(encoding="utf-8")
        for gone in ("similarMode", "fnd-similar-toggle", "유사 문구 검색", 'rpc/findings_similar"'):
            self.assertNotIn(gone, src)

    def test_near_box_goes_before_the_subscribe_box_when_few(self) -> None:
        """3문서 미만이면 구독 칸 앞, 아니면(또는 구독 칸이 없으면) 목록 아래. 구독 칸은 떼지 않고, 새로 찾으면 이어 보인 칸만 사라진다."""
        code = (self.finding_js("  function clearResults() {", "  function showState(which) {") +
                "var nearEl=null;" + self.finding_js("  function clearNear() {", "  function lookNear(token) {") +
                self.finding_js("  function renderNear(rows, near, q)", "  function goToPage(n) {"))
        o = node("""
let taken = [];
class N { constructor(n) { this.n = n; this.childNodes = []; this.parentNode = null; }
  get nextSibling() { const k = this.parentNode.childNodes; return k[k.indexOf(this) + 1] || null; }
  insertBefore(x, y) { if (x.parentNode) x.parentNode.removeChild(x); const k = this.childNodes, i = y ? k.indexOf(y) : k.length;
    if (i < 0) throw new Error('not a child'); k.splice(i, 0, x); x.parentNode = this; }
  appendChild(x) { this.insertBefore(x, null); }
  removeChild(x) { taken.push(x.n); this.childNodes.splice(this.childNodes.indexOf(x), 1); x.parentNode = null; }
  set textContent(v) { this.childNodes.slice().forEach(x => this.removeChild(x)); } }
const run = (docs, sub) => { taken = [];
  const wrap = new N('wrap'), list = new N('list'), pager = new N('pager'), box = sub ? new N('sub') : null;
  wrap.appendChild(list); wrap.appendChild(pager); if (box) list.appendChild(box);
  const names = x => x.childNodes.map(y => y.n);
  const f = new Function('resultsEl', 'subBox', 'pagerBottomEl', 'LAST', 'el', '_t', 'buildDocCard', 'settleMore',
    'var HL_RX=[];' + CODE + ';return { clearResults, fillResults, renderNear };')(list, box, pager, { totals: { documents: docs } },
    (t, c) => new N(c), x => x, () => ({ card: new N('c'), built: [] }), () => {});
  const fill = () => { f.clearResults(); f.fillResults(Array.from({ length: docs }, (_, i) => new N('d' + i))); };
  fill(); f.renderNear([{ raw_signal_id: 1 }], { all: [] }, 'q'); const shown = [names(list), names(wrap)];
  fill(); return [...shown, names(list), names(wrap), taken.includes('sub')]; };
process.stdout.write(JSON.stringify([run(0, true), run(2, true), run(3, true), run(4, true), run(1, false)]));
""".replace("CODE", json.dumps(code)))
        flat = ["list", "pager"]
        self.assertEqual(o[0], [["fnd-near", "sub"], flat, ["sub"], flat, False])
        self.assertEqual(o[1], [["d0", "d1", "fnd-near", "sub"], flat, ["d0", "d1", "sub"], flat, False])
        self.assertEqual(o[2], [["d0", "d1", "d2", "sub"], flat + ["fnd-near"], ["d0", "d1", "d2", "sub"], flat, False])
        self.assertEqual(o[3], [["d0", "d1", "d2", "sub", "d3"], flat + ["fnd-near"], ["d0", "d1", "d2", "sub", "d3"], flat, False])
        self.assertEqual(o[4], [["d0"], flat + ["fnd-near"], ["d0"], flat, False])

    def finding_js(self, first: str, last: str) -> str:
        src = (A / "findings.js").read_text(encoding="utf-8")
        return src[src.index(first):src.index(last)]

    def test_split_words_go_to_the_server_and_fall_back(self) -> None:
        """232 가 아직 없으면(404) 나눈 말을 빼고 다시 묻고, 그다음부터는 보내지 않는다. 다른 실패는 그대로 알린다."""
        body = self.finding_js("  function askRanked(page, lk, q)", "  function fetchRanked(page, q, alts, split, over)")
        o = node("""
const run = async (status, sp) => { const sent = [];
  const W = { phrases: (lk, q) => ({ q, alts: [], show: [] }), splitWords: () => sp, plain: q => q };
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
