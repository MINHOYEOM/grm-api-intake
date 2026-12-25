"""[213] 사이트 안 검색어 모으기 — 화면이 무엇을 언제 보내는지 node 로 돌려 본다.

SQL 동작(거르기·상한·권한·보관)은 tests/sql/search_term_daily.sql 이 격리 PostgreSQL 에서 본다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
PARTIAL = (WEB / "templates" / "partials" / "search_log_js.html").read_text(encoding="utf-8")
JS = PARTIAL[PARTIAL.index("-#}") + 3:]
SQL = (WEB / "migrations" / "213_search_term_daily.sql").read_text(encoding="utf-8")
RENDER = (WEB / "render.py").read_text(encoding="utf-8")

HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const [js, sc] = [fs.readFileSync(process.argv[2], 'utf8'), JSON.parse(fs.readFileSync(process.argv[3], 'utf8'))];
const out = [], on = {}, box = { f: null, addEventListener(t, f) { this.f = f; } };
const store = Object.assign({}, sc.store), timers = [];
const add = (t, f) => { (on[t] = on[t] || []).push(f); };
const ctx = { page: sc.page, lang: sc.lang || 'ko', send: (fn, b) => out.push([fn, b]),
  sessionStorage: { getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = v; }, removeItem: k => { delete store[k]; } },
  document: { addEventListener: add, getElementById: id => id === 'fnd-q' ? box : null },
  setTimeout: (f, ms) => { timers.push({ f, ms, on: true }); return timers.length; },
  clearTimeout: i => { if (timers[i - 1]) timers[i - 1].on = false; } };
ctx.window = { addEventListener: add };
vm.runInNewContext(js, ctx);
const left = JSON.stringify(store);
for (const [k, a, b] of sc.steps) {
  if (k === 'type') box.f && box.f({});
  if (k === 'result') ctx.window.GRM_TERM.result(a, b);
  if (k === 'wait') timers.forEach(t => { if (t.on && t.ms <= a) { t.on = false; t.f(); } });
  if (k === 'leave') on.pagehide.forEach(f => f());
  if (k === 'click') on.click.forEach(f => f({ target: { closest: s => a && s.includes(a) ? { closest: () => null } : null } }));
  if (k === 'submit') on.submit.forEach(f => f({ target: { getAttribute: () => a, querySelector: () => ({ value: b }) } }));
}
process.stdout.write(JSON.stringify({ out, store, left }));
"""


def run(page, steps, store=None, lang="ko"):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        (p / "h.js").write_text(HARNESS, encoding="utf-8")
        (p / "s.js").write_text(JS, encoding="utf-8")
        (p / "c.json").write_text(json.dumps({"page": page, "steps": steps, "store": store or {}, "lang": lang}), encoding="utf-8")
        r = subprocess.run(["node", str(p / "h.js"), str(p / "s.js"), str(p / "c.json")],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def sent(res):
    return [(b["p_term"], b["p_lang"], b["p_results"], b["p_kind"]) for _fn, b in res["out"]]


TYPED = {"grm-typed": "1"}


@unittest.skipUnless(shutil.which("node"), "node 없음")
class SenderTest(unittest.TestCase):
    def test_search_page_counts_only_a_submitted_search_once(self):
        steps = [["result", "  청정실  Airlock ", 12], ["result", "청정실 airlock", 3], ["leave"]]
        res = run("search", steps, TYPED)
        self.assertEqual(sent(res), [("청정실 airlock", "ko", 12, "search")])
        self.assertEqual(set(res["out"][0][1]), {"p_term", "p_lang", "p_results", "p_kind"})
        self.assertEqual(res["left"], "{}")                      # 표식은 한 번 쓰고 지운다(새로고침은 세지 않는다)
        self.assertEqual(sent(run("search", steps)), [])          # 예시 링크·바깥 링크로 열린 검색

    def test_marker_holds_no_term(self):
        res = run("home", [["submit", "search", "비밀 검색어"]])
        self.assertEqual(res["store"], {"grm-typed": "1"})
        self.assertEqual(run("home", [["submit", "search", "  "], ["submit", "form", "x"]])["store"], {})

    def test_findings_waits_until_typing_stops(self):
        res = run("findings", [["type"], ["result", "데이", 90], ["wait", 1000], ["type"], ["result", "데이터 무결성", 40], ["wait", 4000], ["leave"]])
        self.assertEqual(sent(res), [("데이터 무결성", "ko", 40, "search")])

    def test_findings_link_arrival_is_not_counted(self):
        self.assertEqual(sent(run("findings", [["result", "capa", 185], ["wait", 4000], ["leave"]])), [])

    def test_click_once_and_combined_when_not_sent_yet(self):
        early = run("findings", [["type"], ["result", "capa", 5], ["click", "#fnd-results a"], ["click", "#fnd-results a"], ["wait", 4000]])
        self.assertEqual(sent(early), [("capa", "ko", 5, "both")])
        late = run("search", [["result", "capa", 5], ["click", None], ["click", "#sr-hits a"], ["click", "#sr-hits a"]], TYPED, "en")
        self.assertEqual(sent(late), [("capa", "en", 5, "search"), ("capa", "en", 5, "click")])

    def test_filtered_count_is_not_sent(self):
        self.assertEqual(sent(run("findings", [["type"], ["result", "capa", None], ["leave"]])), [("capa", "ko", None, "search")])

    def test_personal_shapes_never_leave_the_browser(self):
        bad = ["hong@example.com", "010-1234-5678", "01012345678", "010 1234 5678", "+82 10 1234 5678", "02)123-4567",
               "900101-1234567", "900101-1", "123-45-67890", "1588-1234", "김철수 010.1234.5678 연락", "1234 5678 9012 3456",
               "www.example.com", "https://a.b/c", "example.co.kr", "a", "", "日本語", "０１０１２３４５６７８", "가" * 101, "a" * 5000]
        for q in bad:
            self.assertEqual(sent(run("search", [["result", q, 1], ["click", "#sr-hits a"], ["leave"]], TYPED)), [], q)

    def test_ordinary_terms_pass(self):
        for q in ("21 cfr 211.192", "fda 483 2024", "ㅊㅈㅅ", "annex 1", "320-26-12", "오염관리전략(ccs)", "l'oréal",
                  "원료 여러 통 중 한 통에서만 검체를 채취했다", "no written procedure for cleaning validation"):
            self.assertEqual([t[0] for t in sent(run("search", [["result", q, 1]], TYPED))], [q])


class ContractTest(unittest.TestCase):
    def test_client_and_server_filters_are_the_same(self):
        """화면과 DB 의 거르기 규칙이 갈라지면 깨진다."""
        def ranges(s):
            return re.sub(r"\\u([0-9a-f]{4})", lambda m: chr(int(m[1], 16)), s).replace("\\/", "/")
        js = [ranges(x) for x in re.findall(r"if\(!?/(.+?)/\.test\(s\)\)return '';", JS)]
        db = [x.replace("''", "'") for x in re.findall(r"if t !?~ '(.+)' then return; end if;", SQL)]
        self.assertEqual(len(js), 5)
        self.assertEqual(set(js[0]), set(db[0]))        # 허용 글자(적은 순서만 다르다)
        self.assertEqual(js[1:], db[1:])

    def test_table_has_no_identifying_column(self):
        body = SQL[SQL.index("create table if not exists public.search_term_daily ("):]
        cols = re.findall(r"^  (\w+)\s+(?:date|text|integer)", body[:body.index("\n);")], re.M)
        self.assertEqual(cols, ["snap_date", "lang", "term", "searches", "clicks", "results"])

    def test_off_until_the_privacy_policy_says_so(self):
        """켜려면 처리방침(국·영)에 검색어 항목이 먼저 있어야 한다."""
        self.assertEqual(len(re.findall(r"^SEARCH_LOG_ENABLED = (?:True|False)$", RENDER, re.M)), 1)
        if re.search(r"^SEARCH_LOG_ENABLED = True$", RENDER, re.M):
            legal = WEB / "data" / "legal"
            self.assertIn("검색어", (legal / "privacy_ko.md").read_text(encoding="utf-8"))
            self.assertIn("search terms", (legal / "privacy_en.md").read_text(encoding="utf-8"))

    def test_wired_inside_the_shared_gates(self):
        base = (WEB / "templates" / "base.html").read_text(encoding="utf-8")
        inc = '{% if search_log_enabled %}{% include "partials/search_log_js.html" %}{% endif %}'
        self.assertEqual(base.count(inc), 1)
        i = base.index("{#- [155 · 2026-11-13]")
        self.assertTrue(i < base.index("function send(fn,body){", i) < base.index(inc) < base.index("</script>", i))
        self.assertNotRegex(JS, "[가-힣]")                # 영문 화면에도 실린다
        self.assertNotIn("fetch(", JS)                    # 보내기는 send() 하나
        for name in ("search.js", "findings.js"):
            src = (WEB / "assets" / name).read_text(encoding="utf-8")
            self.assertEqual(src.count("window.GRM_TERM.result("), 1, name)
            self.assertRegex(src, r"if \(window\.GRM_TERM\b", name)   # 꺼진 빌드에서는 아무 일도 없다

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_rendered_script_parses_on_and_is_unchanged_off(self):
        import jinja2
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(WEB / "templates")), trim_blocks=True, lstrip_blocks=True)
        base = (WEB / "templates" / "base.html").read_text(encoding="utf-8")
        i = base.index("<script>", base.index("{#- [155 · 2026-11-13]")) + 8
        src = base[i:base.index("</script>", i)]
        off = env.from_string(src).render(site_host="x", search_log_enabled=False)
        on = env.from_string(src).render(site_host="x", search_log_enabled=True)
        self.assertNotIn("GRM_TERM", off)
        self.assertEqual(on.count("window.GRM_TERM="), 1)
        self.assertNotRegex(on, "[가-힣]")
        for js in (off, on):
            r = subprocess.run(["node", "--check", "-"], input=js, capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_admin_reads_only_through_the_report(self):
        admin = (WEB / "assets" / "admin.js").read_text(encoding="utf-8")
        self.assertIn('rpc("search_term_report"', admin)
        self.assertNotIn('from("search_term_daily")', admin)
        self.assertIn("esc(r.term)", admin)


if __name__ == "__main__":
    unittest.main()
