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
WORD_JS = ROOT / "web" / "assets" / "word-match.js"   # 두 검색이 함께 쓰는 말 맞추기
LOAD = "const window={};new Function('window'," + json.dumps(WORD_JS.read_text(encoding="utf-8")) + ")(window);const W=window.GRM_WORDS;"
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
        prog = (
            LOAD +
            "const lk=W.open(" + json.dumps(self.LOOKUP, ensure_ascii=False) + ",null,null).lk;"
            "const out={};for(const q of " + json.dumps(queries, ensure_ascii=False) + ")"
            "out[q]={alts:W.phrases(lk,q).alts,narrow:(W.narrow(lk,q)||{q:''}).q};"
            "process.stdout.write(JSON.stringify(out));"
        )
        r = subprocess.run(["node", "-"], input=prog, capture_output=True, text=True, encoding="utf-8", check=True)
        return json.loads(r.stdout)

    def test_narrow_and_fragments(self):
        out = self.run_js(["컴퓨터 시스템 밸리데이션", "수기 기록", "데이터 위변조", "내독소", "시정", "컴퓨터 시스템"])
        self.assertEqual(out["컴퓨터 시스템 밸리데이션"]["narrow"], "컴퓨터 시스템")
        self.assertEqual(out["수기 기록"]["narrow"], "")       # '기록'(4,300건)처럼 넓은 용어로는 좁히지 않는다
        self.assertEqual(out["데이터 위변조"]["narrow"], "")    # 사전에 없는 부분으로는 좁히지 않는다
        self.assertEqual(out["컴퓨터 시스템"]["narrow"], "")     # 낱말 하나씩(컴퓨터·시스템)은 용어가 아니다
        self.assertIn("Endotoxin", out["내독소"]["alts"])
        self.assertEqual(out["시정"]["alts"], [])              # 2글자 조각('시정·예방조치')으로는 펼치지 않는다

    def suggest(self, q, counts, **state):
        """suggestWords 를 돌린다. counts = 말 → 건수, 없는 말은 0건, 'fail' 이면 불러오기 실패."""
        src = JS.read_text(encoding="utf-8")
        a, b = src.index("var RANKED_OFF"), src.index("  function fetchSearch(page) {")
        lk = {"schema": "grm-lookup/v1", "terms": [{"id": "cv", "n": "세척 밸리데이션", "m": "cleaning validation", "c": 500},
                        {"id": "endo", "n": "엔도톡신·내독소", "m": "endotoxin", "c": 90},
                        {"id": "mf", "n": "배지충전", "m": "media fill", "c": 280},
                        {"id": "oot", "n": "경향이탈", "m": "", "c": 96},
                        {"id": "rec", "n": "기록", "m": "", "c": 4300}],
              "firms": [{"n": "(주)셀트리온", "f": 18}]}
        prog = (
            LOAD + "const counts=" + json.dumps(counts, ensure_ascii=False) + ",sent=[];"
            "const fr=(p,lk,w)=>{const q=W.phrases(lk,w).q;sent.push(q);return counts[q]==='fail'?Promise.reject(new Error('x')):Promise.resolve({totals:{findings:counts[q]||0}})};"
            "const f=new Function('askRanked','state','assetRoot','root','_isEn','window'," + json.dumps(src[a:b] + ";return suggestWords;") + ")"
            "(fr," + json.dumps(state) + ",'','',false,window);"
            "f(W.open(" + json.dumps(lk, ensure_ascii=False) + ",null,null).lk," + json.dumps(q, ensure_ascii=False) + ")"
            ".then(r=>process.stdout.write(JSON.stringify({r:r.map(x=>[x.q,x.n]),sent})));"
        )
        r = subprocess.run(["node", "-"], input=prog, capture_output=True, text=True, encoding="utf-8", check=True)
        return json.loads(r.stdout)

    def test_suggest_words(self):
        n = {"세척 밸리데이션": 581, "엔도톡신": 90, "배지충전": 284, "경향이탈": 96, "셀트리온": 18, "기록": 4300}
        for q, want in (("세척밸리데이션기준", [["세척 밸리데이션", 581]]), ("엔도톡씬", [["엔도톡신", 90]]),
                        ("엔도톡씬 우주선", [["엔도톡신", 90]]), ("셀트리온 우주선", [["셀트리온", 18]]), ("기록 우주선", []), ("우주선", [])):
            self.assertEqual(self.suggest(q, n)["r"], want, q)
        out = self.suggest("배지충전 경향이탈 셀트리온 엔도톡신", n)["r"]
        self.assertEqual(len(out), 3)                                            # 최대 3개
        self.assertEqual(self.suggest("배지충전 경향이탈", {"경향이탈": 96})["r"], [["경향이탈", 96]])  # 0건은 뺀다
        self.assertEqual(self.suggest("배지충전 우주선", {"배지충전": "fail"})["r"], [])   # 실패하면 빈 목록
        self.assertEqual(self.suggest("배지충전 우주선", n, text_only=True), {"r": [], "sent": []})

    def test_zero_screen_offers_words(self):
        """0건 화면을 그린 뒤 권할 말을 더하고, 누르면 그 말로 찾는다. 늦게 온 답은 버린다."""
        src = JS.read_text(encoding="utf-8")
        a, b = src.index("  var offerEl = null;"), src.index("  function goToPage(n) {")
        prog = """
const el=t=>({t,kids:[],on:{},appendChild(c){c.parentNode=this;this.kids.push(c)},removeChild(c){this.kids=this.kids.filter(x=>x!==c)},addEventListener(k,f){this.on[k]=f}});
const run=async(words,late)=>{const emptyEl=el('div'),state={q:' 엔도톡씬 '},qInput={value:''},went=[];
const document={createElement:el,createTextNode:t=>({text:t})};
const f=new Function('emptyEl','state','qInput','document','loadLookup','suggestWords','_t','goToPage','navToken','debounceTimer','currentPage',CODE+';return offerWords;')
(emptyEl,state,qInput,document,()=>Promise.resolve({}),(lk,q)=>q==='엔도톡씬'?Promise.resolve(words):Promise.reject(),(s,v)=>v?s.replace('{n}',v.n):s,n=>went.push(n),1,0,3);
f(late?0:1);await new Promise(r=>setTimeout(r,5));
const box=emptyEl.kids[0];if(!box)return null;const btn=box.kids[1];btn.on.click();
return [box.kids.length,btn.kids[0].textContent,btn.kids[1].text,state.q,qInput.value,went]};
(async()=>process.stdout.write(JSON.stringify([await run([{q:'엔도톡신',n:90},{q:'배지충전',n:284}]),await run([]),await run([{q:'엔도톡신',n:90}],true)])))();
""".replace("CODE", json.dumps(src[a:b]))
        r = subprocess.run(["node", "-"], input=prog, capture_output=True, text=True, encoding="utf-8", check=True)
        self.assertEqual(json.loads(r.stdout), [[3, "엔도톡신", " · 지적 90건", "엔도톡신", "엔도톡신", [1]], None, None])
        self.assertIn("lookNear(myToken);", src)
        self.assertIn('if (deepLinkStatus !== "found") lookNear(initToken);', src)   # 주소로 바로 들어온 첫 화면
        self.assertIn("(none ? offerWords(token) : Promise.resolve())", src)         # 0건이면 권할 말부터

    def test_narrow_prefers_the_rare_term(self):
        """고른 말이 흔하면 겹치지 않는 드문 용어로. 드문 말이 사전에 없거나 사례가 없으면 종전대로."""
        terms = [{"id": n, "n": n, "m": "", "c": c} for n, c in (("PUPSIT", 1), ("risk assessment", 588), ("risk", 50), ("new word", 0), ("smoke study", 120), ("cleanroom", 40), ("gowning", 300))]
        lk = {"schema": "grm-lookup/v1", "lang": "en", "terms": terms, "firms": [], "clauses": []}
        want = {"pupsit risk assessment": "pupsit", "gowning pupsit": "pupsit", "risk assessment report": "risk assessment", "new word risk assessment": "risk assessment", "cleanroom smoke study": "smoke study"}
        code = LOAD + ("const lk=W.open(" + json.dumps(lk) + ",null,null).lk;process.stdout.write(JSON.stringify("
                       + json.dumps(list(want)) + ".map(q=>(W.narrow(lk,q)||{q:''}).q)))")
        out = json.loads(subprocess.check_output(["node", "-"], input=code, encoding="utf-8", timeout=60))
        self.assertEqual(dict(zip(want, out)), want)

    def test_fetch_search_uses_narrow_only_after_zero(self):
        src = JS.read_text(encoding="utf-8")
        self.assertIn('var fixed = !d.totals.findings && lk ? W.repair(lk, q) : "";', src)
        self.assertIn("var to = fixTerm(lk, q), part = to ? null : narrow(lk, q);", WORD_JS.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
