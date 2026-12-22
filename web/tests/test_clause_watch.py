#!/usr/bin/env python3
"""조항 알림 시범(1단계, 2026-12-22) 가드 — 시범 조항의 지적 뒤 구독 칸이 알림 상자가 된다.

CI 는 `tests/test_web_clause_watch.py` shim 으로 순회. 직접: python web/tests/test_clause_watch.py

고정하는 성질
  (1) 시범 목록 web/data/clause_watch_pilot.json 은 20개 이하·조항 상세 경로 꼴·중복 없음.
  (2) 조항 키 = 경로에서 'clauses/' 와 끝 '/' 를 뗀 값. env 게이트(GRM_CLAUSE_WATCH)가 꺼져 있거나
      목록 밖 조항이면 빈 문자열 — 상자 없음.
  (3) 상자는 같은 sibforms 폼에 숨은 칸 CLAUSE_WATCH(조항 키)만 더한다. EMAIL·허니팟·locale 불변,
      동의 범위 문장 유지. 키가 없으면 종전 칸과 바이트 동일.
  (4) 코드 입력 창구(sub_api) 빌드에서도 상자는 같다 — 숨은 칸 대신 신청 slot 이 'clause-watch' 가 된다.
  (5) 한·영 문안은 en.json 키에서 온다(템플릿이 언어를 고르지 않는다). '모든 기관' 같은 범위 약속 없음.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import tempfile
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
import render  # noqa: E402

ACTION = "https://sibforms.example.com/serve/ko"
KEY = "eu-gmp/annex1/9-30"


def _env(lang: str):
    if lang == "en":
        tr = render.Translator("en")
        env = render._make_env("en", tr)
        env.globals["_"] = tr.template_gettext()
    else:
        env = render._make_env("ko")
    env.globals["newsletter_form_action"] = ACTION
    env.globals["sub_api"] = ""
    env.globals["signup_path_fields"] = False
    return env


def _box(lang: str, **ctx) -> str:
    base = dict(sub_kind="clause", sub_clause="Annex 1 9.30", sub_slot="after-findings",
                sub_anchor=True, rel_root="../../../../")
    base.update(ctx)
    return _env(lang).get_template("partials/sub_inline.html").render(**base)


class ClauseWatchPilotListTest(unittest.TestCase):
    def test_pilot_list_shape(self):
        data = json.loads(render.CLAUSE_WATCH_FILE.read_text(encoding="utf-8"))
        hrefs = data["hrefs"]
        self.assertEqual(data["schema_version"], 1)
        self.assertLessEqual(len(hrefs), render.CLAUSE_WATCH_CAP)
        self.assertEqual(len(hrefs), len(set(hrefs)))
        self.assertEqual(render.load_clause_watch(), frozenset(hrefs))

    def test_every_pilot_clause_can_fire(self):
        # 알림은 이 조항을 직접 인용한 지적만 센다 — 커밋 정본에 인용 지적이 있는 조항만 시범에 둔다.
        import clause_text_page as ctp
        view = ctp.build(ctp.load_sources())
        hrefs = {c["href"] for _d, c in ctp.pages(view)}
        docs = (render.load_findings_docs() or {}).get("documents") or []
        cites = ctp.citing_findings(docs, view, lambda f: render.finding_body(f, "ko"), max_samples=1)
        for h in render.load_clause_watch():
            self.assertIn(h, hrefs, f"{h}: 조항 페이지가 없다")
            self.assertIn(h, cites, f"{h}: 이 조항을 인용한 지적이 없다")

    def test_loader_rejects_bad_shapes(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "w.json"
            self.assertEqual(render.load_clause_watch(p), frozenset())
            p.write_text("{not json", encoding="utf-8")
            self.assertEqual(render.load_clause_watch(p), frozenset())
            p.write_text(json.dumps({"schema_version": 2, "hrefs": ["clauses/a/b/c/"]}), encoding="utf-8")
            self.assertEqual(render.load_clause_watch(p), frozenset())
            p.write_text(json.dumps({"schema_version": 1, "hrefs": [
                "clauses/eu-gmp/annex1/9-30/", "clauses/eu-gmp/annex1/", "/clauses/x/y/z/",
                "clauses/a/b/c/\"><script>", 7]}), encoding="utf-8")
            self.assertEqual(render.load_clause_watch(p), frozenset({"clauses/eu-gmp/annex1/9-30/"}))

    def test_key_and_gate(self):
        pilot = frozenset({"clauses/eu-gmp/annex1/9-30/"})
        self.assertEqual(render.clause_watch_key("clauses/eu-gmp/annex1/9-30/", pilot, True), KEY)
        self.assertEqual(render.clause_watch_key("clauses/eu-gmp/annex1/9-30/", pilot, False), "")
        self.assertEqual(render.clause_watch_key("clauses/eu-gmp/annex1/4-32/", pilot, True), "")

    def test_gate_is_off_by_default(self):
        # 테스트·CI 환경에는 GRM_CLAUSE_WATCH 가 없다 — 머지만으로 라이브 폼이 바뀌지 않는다.
        self.assertFalse(render.CLAUSE_WATCH_FIELD)


class ClauseWatchBoxTest(unittest.TestCase):
    def test_no_key_is_byte_identical_to_plain_clause_box(self):
        for lang in ("ko", "en"):
            self.assertEqual(_box(lang), _box(lang, clause_watch=""), lang)
            self.assertNotIn("CLAUSE_WATCH", _box(lang), lang)
            self.assertNotIn("clause-watch", _box(lang), lang)  # 게이트가 꺼지면 창구로 가는 slot 도 바뀌지 않는다

    def test_gate_off_render_passes_no_key(self):
        # 실제 렌더 경로: env 게이트가 꺼져 있으면 시범 조항이어도 뷰가 키를 넘기지 않는다.
        pilot = render.load_clause_watch()
        self.assertTrue(pilot)
        for h in pilot:
            self.assertEqual(render.clause_watch_key(h, pilot, False), "")

    def test_box_adds_only_the_hidden_key(self):
        html = _box("ko", clause_watch=KEY)
        self.assertIn(f'<input type="hidden" name="CLAUSE_WATCH" value="{KEY}" />', html)
        self.assertIn('data-sub-zone="clause-watch"', html)
        self.assertIn(f'action="{ACTION}"', html)
        for field in ('name="EMAIL"', 'name="email_address_check"', 'name="locale" value="en"'):
            self.assertIn(field, html)
        self.assertIn('id="subscribe"', html)
        self.assertIn('data-sub-slot="after-findings"', html)
        self.assertEqual(html.count("<form"), 1)

    def test_ko_copy(self):
        html = _box("ko", clause_watch=KEY)
        for s in ("이 조항에 새 지적이 생기면 알려드립니다",
                  "이 조항을 인용한 새 지적이 공개되면, 그 주에 알림 메일을 한 통 보냅니다.",
                  "구독 확인 메일이 발송됩니다. 주간 메일 아래 수신거부 링크로 모든 메일이 한 번에 해지됩니다.",
                  "알림 받기", "메일의 버튼을 눌러야 알림이 시작됩니다.",
                  "사이트에 새로운 기능이 생기면 함께 안내드립니다."):
            self.assertIn(s, html)
        self.assertNotIn("무료 구독", html)

    def test_en_copy_from_catalog(self):
        html = _box("en", clause_watch=KEY)
        for s in ("Get an email when this clause gets new findings",
                  "When a new finding cites this clause, we'll send you one alert email that week.",
                  "Alert me", "Click the button in it to start alerts."):
            self.assertIn(s, html)
        self.assertIsNone(re.search(r"[가-힣]", html), "영문 상자에 한국어가 남았다")

    def test_no_all_agencies_promise(self):
        for lang in ("ko", "en"):
            html = _box(lang, clause_watch=KEY)
            self.assertNotIn("모든 기관", html)
            self.assertNotIn("all agencies", html.lower())

    def test_sub_api_build_shows_box_and_tags_slot(self):
        # 코드 입력 창구 빌드: 상자 문안은 같고, CLAUSE_WATCH 숨은 칸 대신 slot 'clause-watch' 로 남긴다.
        env = _env("ko")
        env.globals["sub_api"] = "https://example.com/functions/v1/newsletter-subscribe"
        html = env.get_template("partials/sub_inline.html").render(
            sub_kind="clause", sub_clause="x", sub_slot="after-findings", clause_watch=KEY,
            rel_root="../")
        self.assertIn("이 조항에 새 지적이 생기면 알려드립니다", html)
        self.assertIn('data-sub-zone="clause-watch"', html)
        self.assertIn('data-sub-api="1"', html)
        self.assertNotIn("CLAUSE_WATCH", html)
        self.assertIn("구독이 완료되었습니다", html)  # 창구 경로 완료 문구는 종전 그대로
        base = (WEB_DIR / "templates" / "base.html").read_text(encoding="utf-8")
        i = base.index("function slotOf(f){")
        body = base[i:base.index("}", base.index("return 'inline-'", i))]
        self.assertIn("==='clause-watch')return 'clause-watch';", body)
        self.assertLess(body.index("clause-watch"), body.index("return 'inline-'"))

    def test_other_kinds_ignore_key(self):
        env = _env("ko")
        html = env.get_template("partials/sub_inline.html").render(
            sub_kind="doc", sub_slot="after-findings", clause_watch=KEY, rel_root="../")
        self.assertNotIn("CLAUSE_WATCH", html)


if __name__ == "__main__":
    unittest.main()
