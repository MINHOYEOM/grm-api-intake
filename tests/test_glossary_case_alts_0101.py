"""함께 찾는 표기(alts) — 세는 쪽이 보낸 것과 링크를 눌렀을 때 화면이 보내는 것이 같아야 수가 맞는다.

2027-01-01: 국문을 다듬으며 괄호 속 영문("연기 시험(smoke study)")이 빠져 사례 수가 107 → 59 로 줄었다.
"""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "web")]
import glossary_cases_refresh as gcr  # noqa: E402
import glossary_lint  # noqa: E402
import render  # noqa: E402

SCREEN = """
const o=JSON.parse(require('fs').readFileSync(0,'utf8')),sent=[];let addr=o.href;
const location={get search(){return addr.slice(addr.indexOf('?'))},pathname:'/findings/',hash:''};
const history={replaceState:(a,b,u)=>{addr=u}};
const f=new Function('location','history','_fetchT','o','sent','done',
"var URL_KEYS={q:'q',sort:'sort'},SORT_VALUES=[],DEFAULT_STATE={q:'',sort:'relevance'},deepLinkParam=null,DEEP_LINK_PARAM='finding_id',currentPage=1,DOCS_PER_PAGE=24;"+
"var state={q:'',agency:'',category_code:'',source:'',evidence_level:'',review_status:'',month:'',country:'',sort:'relevance',orig_lang:'all',text_only:false};"+
"var RANKED_OFF=false,url='base',key='k';function searchAttemptMs(){return 9000}"+
o.code+"readStateFromUrl();if(o.typed)state.q=o.typed;syncStateToUrl();fetchSearch(1).then(function(d){done(d._info,urlWithoutTextOnly())});");
f(location,history,(u,x)=>{const fn=u.split('/').pop();sent.push([fn,JSON.parse(x.body)]);
  const bad=fn==='findings_search_ranked'&&o.status!==200;
  return Promise.resolve({ok:!bad,status:bad?o.status:200,json:()=>Promise.resolve({documents:[],totals:{}})})},o,sent,
  (info,wide)=>{process.stdout.write(JSON.stringify({sent,info,wide,addr}),()=>process.exit(0))});"""


@unittest.skipUnless(shutil.which("node"), "node 없음")
class CaseAltsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = [i for i in json.loads((ROOT / gcr.DEFAULT_PATH).read_text(encoding="utf-8"))["items"] if i.get("alts")]
        view = render.build_glossary_view(render.load_glossary(), None, render.load_glossary_cases())
        cls.href = {t["id"]: t["case_href"] for g in view["groups"] for t in g["terms"]}
        cls.js = (ROOT / "web/assets/findings.js").read_text(encoding="utf-8")

    def cut(self, start, end):
        i = self.js.index(start)
        return self.js[i:self.js.index(end, i)]

    def screen(self, href, typed=None, status=200):
        """링크를 연 화면이 보내는 요청들과 그 뒤의 주소. typed = 그 자리에서 고쳐 친 검색어."""
        code = (self.cut('  var TEXT_ONLY_PARAM = "text";', "  // [M15] 전면 재설계")
                + self.cut("  function syncStateToUrl() {", "  // URL→state(초기 로드 1회)")
                + self.cut("  function readStateFromUrl() {", "  // [문서 단위 페이지네이션] URL ?page=")
                + self.cut("  function urlWithoutTextOnly() {", "  // 결과 영역(#fnd-loading 위)")
                + self.cut("  function fetchSearch(page) {", "  // 검색어 하나를 묻는다.")
                + self.cut("  function fetchRanked(page, q, alts, split, over) {", "  // [157 · 2026-11-13"))
        out = subprocess.run(["node", "-e", SCREEN], capture_output=True, text=True, encoding="utf-8", timeout=30,
                             input=json.dumps({"href": href, "typed": typed, "status": status, "code": code}))
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_screen_asks_what_was_counted(self):
        self.assertTrue(self.items)
        for it in self.items:
            reply = mock.Mock(status_code=200, json=lambda: {"totals": {"findings": 5, "documents": 3}})
            with mock.patch.object(gcr.requests, "post", return_value=reply) as posted:
                self.assertEqual(gcr.fetch_counts("base", "k", it["q"], it["alts"]), (5, 3, ""))
            counted = posted.call_args.kwargs["json"]
            got = self.screen("/" + self.href[it["id"]])
            self.assertEqual(len(got["sent"]), 1, it["id"])
            fn, body = got["sent"][0]
            self.assertTrue(posted.call_args[0][0].endswith("/" + fn), fn)
            for key in counted.keys() - {"p_docs_per_page"}:
                self.assertEqual(body[key], counted[key], (it["id"], key))
            extra = {k: v for k, v in body.items() if k not in counted and k != "p_sort" and v}
            self.assertEqual(extra, {})                                          # 세지 않은 거르개를 더 걸지 않는다
            self.assertEqual(got["info"], {"alts": it["alts"]})
            self.assertEqual(self.screen(got["addr"])["sent"], got["sent"])      # 주소를 다시 열어도 같다
            self.assertNotIn("alt=", got["wide"])

    def test_typing_another_word_drops_the_link_words(self):
        got = self.screen("/" + self.href[self.items[0]["id"]], typed="세척")
        self.assertEqual([x[0] for x in got["sent"]], ["findings_search"])
        self.assertNotIn("alt=", got["addr"])

    def test_missing_function_falls_back_to_plain_search(self):
        got = self.screen("/" + self.href[self.items[0]["id"]], status=404)
        self.assertEqual([x[0] for x in got["sent"]], ["findings_search_ranked", "findings_search"])


class RefreshAndLintTest(unittest.TestCase):
    def test_refresh_counts_with_alts_and_keeps_them(self):
        asked = []

        def fetch(*args):
            asked.append(args)
            return 9, 8, ""
        payload = {"items": [{"id": "a", "q": "A", "alts": ["가", "나"], "findings": 8, "documents": 8},
                             {"id": "b", "q": "B", "findings": 9, "documents": 8}]}
        new, _report = gcr.run_refresh(payload, gcr.gentle(fetch, sleep=lambda _s: None))
        self.assertEqual(asked, [("A", ["가", "나"]), ("B",)])
        self.assertEqual(new["items"][0], {"id": "a", "q": "A", "alts": ["가", "나"], "findings": 9, "documents": 8})

    def test_lint_rejects_broken_alts(self):
        import tempfile
        for alts, ok in ((["연기 시험"], True), ("연기 시험", False), ([" 앞공백"], False), ([""], False), (["가"] * 16, False)):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "cases.json"
                path.write_text(json.dumps({"excluded": [], "items": [
                    {"id": "a", "q": "A", "alts": alts, "findings": 1, "documents": 1}]}), encoding="utf-8")
                report = glossary_lint.LintReport(glossary=path, glossary_cases=path, verbose=False)
                added = []
                with mock.patch.object(glossary_lint.LintReport, "add", lambda _s, code, *_a: added.append(code)):
                    glossary_lint._validate_cases(path, report, {"a"})
                self.assertEqual(added, [] if ok else ["CASES_ITEM_ALTS"], alts)


if __name__ == "__main__":
    unittest.main()
