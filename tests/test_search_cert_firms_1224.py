"""[2026-12-24] 통합 검색(/search/)이 식약처 적합판정 업체도 찾는다 — search.js 를 node 로 돌린다.

- lookup.json 에 없는 업체(적합판정만 있는 업체, 한글 이름으로만 찾히는 업체)는 209 의 mfds_cert_firm_search 로 찾는다.
- 이미 찾은 업체와 업체 키가 같으면 한 번만 보인다.
- 늦거나 실패해도 나머지 결과는 먼저 나오고, '0건' 안내는 그 답을 본 뒤에만 나온다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_firm_history_1223 import EN_JSON, HARNESS

SEARCH_JS = Path(__file__).resolve().parents[1] / "web" / "assets" / "search.js"

# 가짜 DOM(class E)은 업체 화면 시험의 것을 그대로 쓰고, 화면 부품과 응답만 검색 화면에 맞춘다.
H = HARNESS[:HARNESS.index("const ids = {};")] + r"""
Object.defineProperty(E.prototype, 'childNodes', { get() { return this.children; } });
E.prototype.removeEventListener = function () {};
const ids = {};
const cfg = new E('div');
cfg.attrs = { 'data-url': 'https://db.example', 'data-key': 'anon', 'data-root': '../', 'data-asset-root': '../', 'data-lookup': 'lookup.json' };
ids['grm-search-cfg'] = cfg;
const document = { documentElement: { lang: sc.lang }, title: '', body: new E('body'), activeElement: null,
  getElementById(id) { if (!(id in ids)) { ids[id] = new E('div'); } return ids[id]; },
  createElement(t) { return new E(t); },
  createTextNode(t) { const n = new E('#text'); n._text = String(t); return n; },
  createDocumentFragment() { return new E('#frag'); },
  querySelector() { return null; }, querySelectorAll() { return []; }, addEventListener() {} };
const calls = [];
function resp(status, body, ms) {
  return new Promise(ok => setTimeout(() => ok({ ok: status < 300, status, json: () => Promise.resolve(body) }), ms || 0));
}
function fetch(u, o) {
  u = String(u); calls.push(u.split('/rpc/')[1] || u);
  if (u === 'lookup.json') return sc.lookup ? resp(200, sc.lookup) : resp(404, {});
  if (u.endsWith('/rpc/findings_search')) return resp(200, sc.findings);
  if (u.endsWith('/rpc/mfds_cert_firm_search')) return resp(sc.certStatus || 200, sc.cert || { items: [] }, sc.certMs);
  return resp(404, {});
}
// hold: 적합판정 답을 붙들어 두고, 지적 글의 답이 온 뒤에 첫 화면을 본다(시각이 아니라 순서로 견준다).
let answered, release;
const got = new Promise(ok => { answered = ok; }), held = new Promise(ok => { release = ok; });
function gate(u, o) {
  const cert = String(u).endsWith('/rpc/mfds_cert_firm_search'), list = String(u).endsWith('/rpc/findings_search');
  return fetch(u, o).then(r => { if (list) answered(); return cert && sc.hold ? held.then(() => r) : r; });
}
const window = { GRM_I18N: sc.i18n || undefined, addEventListener() {} };
const ctx = { window, document, fetch: gate, URLSearchParams, setTimeout, clearTimeout, console, AbortController,
  location: { search: '?q=' + encodeURIComponent(sc.q), pathname: '/search/' }, history: { replaceState() {} } };
vm.createContext(ctx);
// 화면과 같은 차례로 싣는다: 두 검색이 함께 쓰는 word-match.js → search.js
vm.runInContext(fs.readFileSync(require('path').join(require('path').dirname(src), 'word-match.js'), 'utf8'), ctx);
vm.runInContext(fs.readFileSync(src, 'utf8'), ctx);
function links(n) { let r = n.tagName === 'A' ? [{ text: n.textContent, href: n.href }] : [];
  n.children.forEach(c => { r = r.concat(links(c)); }); return r; }
function snap() { const $ = id => document.getElementById(id);
  return { best: $('sr-best').hidden ? null : $('sr-best').textContent, bestLinks: $('sr-best').hidden ? [] : links($('sr-best')),
    pills: links($('sr-pills')), fix: $('sr-fix').hidden ? '' : $('sr-fix').textContent, note: $('sr-note').hidden ? '' : $('sr-note').textContent,
    hits: $('sr-hits').children.filter(c => c.className === 'sr-hit').length, head: $('sr-hits-h').textContent }; }
let seen = false;
function look() { if (seen) return; seen = true; const early = snap(); release();
  setTimeout(() => process.stdout.write(JSON.stringify({ early, end: snap(), calls })), (sc.certMs || 0) + 1500); }
if (sc.hold) { const stuck = setTimeout(look, 5000); got.then(() => { clearTimeout(stuck); setTimeout(look, 100); }); }
else setTimeout(look, 150);
"""

AIR = "에어리퀴드코리아(주)"
ZERO = "이 검색어로 찾은 글이 없습니다"
HUGEL = {"slug": "hugel-4ae5806d", "n": "Hugel, Inc.", "d": 2, "f": 7, "a": ["FDA"], "l": "2024-09-23",
         "m": "hugel, inc. | hugel"}
HUGEL_CA = {"slug": "hugel-canada-76ae29d1", "n": "Hugel Canada Inc.", "d": 2, "f": 7, "a": ["HC"], "l": "2023-08-22",
            "m": "hugel canada inc. | hugel canada"}
LOOKUP = {"schema": "grm-lookup/v1", "lang": "ko", "terms": [], "clauses": [], "firms": [HUGEL, HUGEL_CA]}
CERT_AIR = {"items": [{"firm_key": AIR, "firm_name": AIR, "certs": 5}]}
CERT_HUGEL = {"items": [{"firm_key": "hugel", "firm_name": "휴젤주식회사", "certs": 2}]}
NONE = {"totals": {"findings": 0}, "documents": [], "facets": {}}
SOME = {"totals": {"findings": 1}, "facets": {}, "documents": [
    {"document_id": "d1", "source": "FDA 483", "firm_name": "X", "published_date": "2026-01-01",
     "findings": [{"finding_text": "Cleaning was not documented."}]}]}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run search.js")
class SearchCertFirmsTest(unittest.TestCase):
    def run_case(self, q, **extra):
        sc = {"lang": "ko", "q": q, "lookup": LOOKUP, "findings": NONE}
        sc.update(extra)
        with tempfile.TemporaryDirectory(prefix="search_cert_") as d:
            p = Path(d) / "sc.json"
            p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
            return json.loads(subprocess.check_output(["node", "-e", H, str(SEARCH_JS), str(p)],
                                                      encoding="utf-8", timeout=60))

    def test_cert_only_firm_is_the_answer(self):
        r = self.run_case("에어리퀴드", cert=CERT_AIR)["end"]
        self.assertIn("적합판정 5곳", r["best"])
        self.assertEqual(r["bestLinks"][0]["text"], AIR)
        self.assertTrue(r["bestLinks"][0]["href"].startswith("../findings/firm/index.html?key=%EC%97%90"))
        self.assertEqual((r["note"], r["head"]), ("", "지적 문장 0건"))

    def test_korean_name_leads_to_the_english_key(self):
        r = self.run_case("휴젤", cert=CERT_HUGEL)["end"]
        self.assertEqual(r["bestLinks"], [{"text": "휴젤주식회사", "href": "../findings/firm/index.html?key=hugel"}])

    def test_same_firm_is_shown_once(self):
        r = self.run_case("hugel", cert=CERT_HUGEL, findings=SOME)["end"]
        self.assertEqual(r["bestLinks"][0]["href"], "../findings/firm/hugel-4ae5806d/")
        self.assertEqual([x["href"] for x in r["pills"]], ["../findings/firm/hugel-canada-76ae29d1/"])

    def test_similar_key_is_not_the_same_firm(self):
        r = self.run_case("hugel canada", cert=CERT_HUGEL, findings=SOME)["end"]
        self.assertIn("hugel-canada", r["bestLinks"][0]["href"])
        self.assertEqual([x["href"] for x in r["pills"]], ["../findings/firm/index.html?key=hugel"])

    def test_ten_existing_answers_stay_and_cert_firm_is_added(self):
        firms = [{"slug": f"a{i}", "n": f"Abc {i:02}", "d": 2, "f": 1, "a": [], "l": "", "m": f"abc {i:02} | abc {i:02}"}
                 for i in range(14)]
        r = self.run_case("abc", lookup={**LOOKUP, "firms": firms}, cert=CERT_AIR, hold=True, findings=SOME)
        self.assertEqual(len(r["early"]["pills"]), 10)
        self.assertEqual(r["end"]["pills"][:10], r["early"]["pills"])
        self.assertEqual(len(r["end"]["pills"]), 11)
        self.assertEqual(r["end"]["best"], r["early"]["best"])

    def test_late_answer_never_flashes_zero(self):
        r = self.run_case("에어리퀴드", cert=CERT_AIR, hold=True)
        self.assertNotIn(ZERO, r["early"]["note"])
        self.assertIn("검색 중", r["early"]["note"])
        self.assertIn(AIR, r["end"]["best"])

    def test_late_answer_does_not_hold_back_results(self):
        r = self.run_case("hugel", cert=CERT_HUGEL, hold=True, findings=SOME)
        self.assertEqual((r["early"]["hits"], r["end"]["hits"]), (1, 1))
        self.assertIn("Hugel, Inc.", r["early"]["best"])

    def test_unknown_name_and_failures_keep_the_old_screen(self):
        for extra in ({}, {"certStatus": 404}, {"certStatus": 500}, {"cert": {"message": "x"}}):
            with self.subTest(extra=extra):
                r = self.run_case("없는이름", **extra)["end"]
                self.assertIsNone(r["best"])
                self.assertIn(ZERO, r["note"])

    def test_called_once_and_not_for_short_or_initials(self):
        self.assertEqual(self.run_case("에어리퀴드", cert=CERT_AIR)["calls"].count("mfds_cert_firm_search"), 1)
        for q in ("휴", "ㅎㅈ"):
            self.assertNotIn("mfds_cert_firm_search", self.run_case(q)["calls"])

    def test_english_screen(self):
        en = json.loads(EN_JSON.read_text(encoding="utf-8"))
        r = self.run_case("휴젤", lang="en", i18n=en, cert=CERT_HUGEL)["end"]
        self.assertEqual(r["bestLinks"][0], {"text": "Hugel, Inc.", "href": "../findings/firm/index.html?key=hugel"})
        self.assertIn("2 GMP certificates", r["best"])


if __name__ == "__main__":
    unittest.main()
