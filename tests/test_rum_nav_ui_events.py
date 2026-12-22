"""[155 · 2026-11-13] 이동·클릭 익명 카운터.

  · migration: 표 둘·bump 둘(anon 실행)·_clean 보기 둘(139 봇 날 제외)·판독 함수는 _clean 만 읽음.
  · 개인정보 0: 표 열에 경로·쿼리·값 자리가 없고, 형식 위반은 'other' 로 접는다.
  · base.html: env 게이트 안 · 운영자/자동화/프리뷰/admin 제외 · 고른 값·화면 글자를 싣지 않음 ·
    영문 페이지 한글 0(스크립트 본문에 한글 없음).
"""
from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SQL = (ROOT / "web" / "migrations" / "155_rum_nav_ui_events.sql").read_text(encoding="utf-8")
CODE = "\n".join(l for l in SQL.splitlines() if not l.strip().startswith("--"))
BASE = (ROOT / "web" / "templates" / "base.html").read_text(encoding="utf-8")


def _block() -> str:
    i = BASE.index("{% if reactions_enabled %}\n{#- [155 · 2026-11-13]")
    return BASE[i:BASE.index("{% endif %}\n", i)]


def _script() -> str:
    b = _block()
    return b[b.index("<script>"):b.index("</script>")]


class MigrationTest(unittest.TestCase):
    def test_no_crlf(self):
        self.assertNotIn(b"\r\n", (ROOT / "web" / "migrations" / "155_rum_nav_ui_events.sql").read_bytes())

    def test_columns_have_no_path_or_value_slot(self):
        for table in ("rum_nav_daily", "rum_ui_daily"):
            body = CODE[CODE.index(f"create table if not exists public.{table} ("):]
            body = body[:body.index(");")]
            for bad in ("path", "query", "value", "session", "user", "firm", "text_q"):
                self.assertNotRegex(body, rf"\n\s+{bad}\w*\s", f"{table}: {bad}")

    def test_bumps_fold_bad_shapes_and_cap_rows(self):
        for fn, cap in (("rum_nav_bump", 600), ("rum_ui_bump", 800)):
            body = CODE[CODE.index(f"function public.{fn}("):]
            body = body[:body.index("$$;")]
            self.assertIn("security definer", body)
            self.assertIn(f"cap constant integer := {cap};", body)
            self.assertIn(":= 'other'", body)
            self.assertIn("(now() at time zone 'Asia/Seoul')::date", body)
        self.assertIn("raise exception 'rum_ui_bump: unknown ui kind %'", CODE)

    def test_grants(self):
        self.assertIn("grant execute on function public.rum_nav_bump(text, text, text) to anon, authenticated;", CODE)
        self.assertIn("grant execute on function public.rum_ui_bump(text, text, text, text, text) to anon, authenticated;", CODE)
        self.assertIn("grant execute on function public.rum_ui_report(date, date) to authenticated, service_role;", CODE)
        self.assertIn("revoke all on public.rum_nav_daily, public.rum_ui_daily from public, anon, authenticated;", CODE)
        self.assertNotRegex(CODE, r"grant [^;]*on (table )?public\.rum_(nav|ui)_daily[^;]* to [^;]*anon")

    def test_clean_views_exclude_anomaly_days_and_report_reads_only_clean(self):
        for v in ("rum_nav_daily_clean", "rum_ui_daily_clean"):
            body = CODE[CODE.index(f"view public.{v}"):]
            body = body[:body.index(";")]
            self.assertIn("security_invoker = true", body)
            self.assertIn("public.rum_anomaly_days", body)
        rep = CODE[CODE.index("function public.rum_ui_report("):]
        rep = rep[:rep.index("$$;")]
        self.assertNotRegex(rep, r"from public\.rum_(nav|ui)_daily\s+where", "판독은 _clean 만")
        self.assertIn("ctx = 'fda-483'", rep)   # ⑥

    def test_additive_only(self):
        self.assertNotRegex(CODE.lower(), r"drop (table|function|view)")
        self.assertNotRegex(CODE, r"function public\.(funnel_|rum_anomaly|growth_)")


class BaseScriptTest(unittest.TestCase):
    def test_env_gated_and_same_gates_as_rum(self):
        b = _block()
        js = _script()
        self.assertTrue(b.startswith("{% if reactions_enabled %}"))
        self.assertIn("hn!=='{{ site_host }}'&&hn!=='www.{{ site_host }}'", js)
        self.assertIn("|\\bHeadless|\\bClaude\\//i;", js)   # 자동화 UA 표식은 BOT_RE 안에 그대로 남는다
        self.assertIn("navigator.webdriver===true||BOT_RE.test(", js)
        self.assertIn("p0.indexOf('/admin/')===0", js)
        self.assertIn("localStorage.getItem('grm-op')==='1'", js)
        self.assertIn("if(sent>=60)return;", js)

    def test_sends_only_vocabulary_not_values(self):
        js = _script()
        self.assertIn("send('rum_nav_bump',{p_lang:lang,p_from:from,p_to:page});", js)
        self.assertIn("p_kind:kind,p_id:id||nameOf(el),p_ctx:ctxOf(el)", js)
        for bad in ("location.search", "location.href", ".value", "textContent", "innerText"):
            self.assertNotIn(bad, js, bad)
        self.assertIn("kindOf(r.pathname)", js)   # 리퍼러는 종류로만

    def test_no_hangul_in_emitted_script(self):
        self.assertIsNone(re.search("[가-힣]", _script()))

    def test_483_card_type_maps_to_fda_483(self):
        js = _script()
        key = "".join("\\u%04x" % ord(c) if ord(c) > 127 else c for c in "FDA 483 실사 관찰")
        self.assertIn(f"'{key}':'fda-483'", js)
        self.assertIn("d.tagName==='DETAILS'&&d.open", js)


class SubscribeSlotKindsTest(unittest.TestCase):
    """[184 · 2026-12-11] 문맥 자리 구독 칸의 노출·제출은 155 의 rum_ui 파이프에 'view'·'submit' 두 종류만 더해 센다."""

    SQL184 = (ROOT / "web" / "migrations" / "184_rum_ui_view_submit_kinds.sql")

    def test_migration_adds_only_two_kinds_and_keeps_grants(self):
        raw = self.SQL184.read_bytes()
        self.assertNotIn(b"\r\n", raw)
        code = "\n".join(l for l in raw.decode("utf-8").splitlines() if not l.strip().startswith("--"))
        self.assertIn("ui_kind in ('expand', 'tab', 'chip', 'toggle', 'filter', 'view', 'submit')", code)
        self.assertIn("if k not in ('expand', 'tab', 'chip', 'toggle', 'filter', 'view', 'submit') then", code)
        self.assertIn("cap constant integer := 800;", code)
        self.assertIn("grant execute on function public.rum_ui_bump(text, text, text, text, text) to anon, authenticated;", code)
        self.assertNotRegex(code.lower(), r"drop (table|function|view)")

    def test_script_counts_view_and_submit_with_fixed_id(self):
        js = _script()
        self.assertIn("ui('view',sb,'sub-after-findings')", js)
        self.assertIn("ui('submit',sb,'sub-after-findings')", js)
        self.assertIn("data-sub-slot=\"after-findings\"", js)
        self.assertIn("if(s[0]==='clauses')return", js)   # 조항 원문 면 종류(other 로 접히지 않게)

    def test_view_fires_once_per_load_and_only_for_after_findings_slot(self):
        """노출 이벤트는 관찰자 1개 · 첫 교차에서 disconnect · 칸 선택자는 after-findings 한 자리 · 제출·공유는 1핸들러."""
        js = _script()
        self.assertEqual(js.count("ui('view',"), 1)
        self.assertEqual(js.count("ui('submit',"), 1)
        self.assertEqual(js.count("ui('share',"), 1)
        i = js.index("var sb=document.querySelector(")
        seg = js[i:js.index("// [185]", i)]
        self.assertIn('querySelector(\'.grm-inl[data-sub-slot="after-findings"]\')', seg)
        self.assertNotIn("querySelectorAll", seg)
        self.assertEqual(seg.count("new IntersectionObserver"), 1)
        self.assertRegex(seg, r"if\(en\.isIntersecting\)\{ui\('view',sb,'sub-after-findings'\);sio\.disconnect\(\);\}")
        self.assertEqual(seg.count("addEventListener('submit'"), 1)
        # 문서 수준 클릭 위임은 공유 1개 — 같은 클릭을 두 번 세는 두 번째 핸들러가 없어야 한다.
        self.assertEqual(js.count("closest('button[data-share]')"), 1)
        # 이 스크립트 블록 자체가 base.html 에 한 번만 실린다.
        self.assertEqual(BASE.count("[184] in-context subscribe box"), 1)

    def test_crawler_guard_is_one_function_used_by_the_shared_sender(self):
        """rum_nav/rum_ui 는 send() 하나로만 나가고, send() 와 스크립트 입구가 같은 isBot() 을 거친다."""
        js = _script()
        self.assertEqual(js.count("function isBot()"), 1)
        self.assertEqual(js.count("var BOT_RE="), 1)
        self.assertIn("navigator.webdriver===true||BOT_RE.test(navigator.userAgent||'')", js)
        for tok in ("googlebot", "bingbot", "google-inspectiontool", "bingpreview", "headlesschrome", "lighthouse",
                    "gptbot", "chatgpt-user", "oai-searchbot", "claudebot", "perplexitybot", "bytespider", "petalbot",
                    "yandex", "baiduspider", "duckduckbot", "applebot", "facebookexternalhit", "semrush", "ahrefs",
                    "mj12bot", "yeti\\/", "bot|crawl|spider|slurp"):
            self.assertIn(tok, js)
        self.assertEqual(js.count("if(isBot())return;"), 2)       # 입구 + send()
        i = js.index("function send(fn,body){")
        self.assertIn("if(isBot())return;", js[i:js.index("fetch(", i)])
        # 이 스크립트의 네트워크 호출은 send() 안 fetch 하나 — 우회 경로 없음.
        self.assertEqual(js.count("fetch("), 1)                    # send() 안 하나뿐
        self.assertEqual(js.count("fetch(u+'/rest/v1/rpc/'+fn"), 1)
        self.assertNotIn("sendBeacon", js)
        self.assertNotIn("XMLHttpRequest", js)

    def test_every_counter_uses_the_same_declared_bot_pattern(self):
        """도착·구독 깔때기(base)와 브리프 행동(brief)도 같은 식으로 스스로 밝힌 봇을 뺀다 — 셋이 갈라지면 깨진다."""
        pat = re.search(r"var BOT_RE=(/.+/i);", _script()).group(1)
        gate = f"if(navigator.webdriver===true||{pat}.test(navigator.userAgent||''))"
        brief = (ROOT / "web" / "templates" / "brief.html").read_text(encoding="utf-8")
        for name, src, first in (("base", BASE, "rpc/arrival_bump"), ("brief", brief, "rpc/brief_event_bump")):
            self.assertEqual(src.count(gate), 1, name)
            self.assertLess(src.index(gate), src.index(first), name)
        rx = re.compile(pat[1:-2], re.I)
        for ua in ("Mozilla/5.0 (compatible; Yeti/1.1; +https://naver.me/spd) Chrome/153.0.0.0 Safari/537.36",
                   "Mozilla/5.0 Chrome/156.0.0.0 (compatible; meta-webindexer/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler))",
                   "Mozilla/5.0 (compatible; Reflectionbot/1.0; +https://reflection.ai/bot)"):
            self.assertRegex(ua, rx)
        for ua in ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0",
                   "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 KAKAOTALK 11.0",
                   "Mozilla/5.0 (Linux; Android 15; SM-S928N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0 Mobile Safari/537.36 NAVER(inapp; search; 1200)",
                   "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 LinkedInApp"):
            self.assertNotRegex(ua, rx)


if __name__ == "__main__":
    unittest.main()
