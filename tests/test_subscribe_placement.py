"""구독 칸 문맥 자리 가드 (2026-12-11 · 대표 확정).

조항 원문(/clauses/…/<조항>/, /en/clauses/…)과 지적사항 문서(/findings/doc/…, /en/findings/doc/…)에는
검색·챗봇으로 곧장 들어온다. 구독 칸을 첫 화면·맨 아래 띠가 아니라 **지적 목록 바로 뒤**(문맥 자리,
data-sub-slot="after-findings") 하나로 둔다.

지키는 것(켠 빌드를 실제로 지어 렌더된 모든 면을 센다 — env 게이트 뒤라 골든이 못 보는 자리)
1. 이 면들(ko+en)에는 구독 폼이 **정확히 하나**다 — 첫 화면 칸(top)·하단 밴드(section.subscribe) 없음.
2. 지적 문서: 칸은 지적 목록 **뒤**, 비슷한 문서·조항 링크 **앞**.
   [조항 읽기 순서 2026-12-22 · 대표 승인] 조항 원문: 칸은 지적(직접 인용·같은 주제)·경고서한 통계·용어를 **모두 지난 뒤**,
   공식 원문 링크·앞뒤 조항 **앞**에 선다(본문 → 지적 → 통계 → 용어 → 구독).
3. 폼은 같은 접수 폼(허니팟·locale·SIGNUP_PATH/LANG 숨은 칸)이고 영문 면에는 한글이 없다.
4. 노출·제출 계측(rum_ui 'view'·'submit', 요소 id sub-after-findings)이 이 면들에 실린다.
5. [구독 칸 정비 2026-12-15] 영어 지적 문서 면은 지적이 3건보다 많으면 칸이 **지적 3건 바로 뒤**(4번째 지적 앞)에 선다.
   영문 483 문서는 본문이 수만 자라 목록 끝 칸은 거의 보이지 않았다. 한국어 면·짧은 문서는 종전 자리.
   (조항 원문은 사례가 3건이라 2026-12-22 부터 앞당김 없이 끝 자리 하나.)
"""
from __future__ import annotations

import pathlib
import re
import shutil
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
WEB = REPO / "web"
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))
sys.path.insert(0, str(REPO))
import render  # noqa: E402
import site_tmp  # noqa: E402,F401  (임시 폴더를 프로세스 끝에 지운다)

SINGLE_FIXTURES = WEB / "tests" / "fixtures" / "single"
BOX = '<aside class="grm-inl'


def _form_count(html: str) -> int:
    return html.count('class="grm-inl-form"')


class SubscribePlacementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_subplace_"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.out = cls.tmp / "site"
        saved = (render.NEWSLETTER_FORM_ACTION, render.NEWSLETTER_FORM_ACTION_EN,
                 render.SIGNUP_PATH_FIELDS, render.SUPABASE_URL, render.SUPABASE_ANON_KEY)
        try:
            render.NEWSLETTER_FORM_ACTION = "https://ko.example.com/subscribe"
            render.NEWSLETTER_FORM_ACTION_EN = "https://en.example.com/subscribe"
            render.SIGNUP_PATH_FIELDS = True
            render.SUPABASE_URL = "https://supabase.example.com"
            render.SUPABASE_ANON_KEY = "anon-test-key"
            render.render_site(SINGLE_FIXTURES, cls.out, render_doc_pages=True)
        finally:
            (render.NEWSLETTER_FORM_ACTION, render.NEWSLETTER_FORM_ACTION_EN,
             render.SIGNUP_PATH_FIELDS, render.SUPABASE_URL, render.SUPABASE_ANON_KEY) = saved

    def _pages(self):
        """(종류, 상대경로, html) — 렌더된 지적 문서·조항 원문 면 전부(ko + en)."""
        for p in sorted(self.out.rglob("index.html")):
            rel = p.relative_to(self.out).as_posix()
            parts = rel.split("/")
            if parts[0] == "en":
                parts = parts[1:]
            # findings/doc/<slug>/index.html · clauses/<원천>/<문서>/<조항>/index.html (목차 면 clauses/<원천>/<문서> 제외)
            if parts[:2] == ["findings", "doc"] and len(parts) == 4:
                yield "doc", rel, p.read_text(encoding="utf-8")
            elif parts[0] == "clauses" and len(parts) == 5:
                yield "clause", rel, p.read_text(encoding="utf-8")

    def test_exactly_one_form_after_findings(self):
        seen = {("doc", "ko"): 0, ("doc", "en"): 0, ("clause", "ko"): 0, ("clause", "en"): 0}
        early = {"doc": 0, "clause": 0}
        for kind, rel, html in self._pages():
            lang = "en" if rel.startswith("en/") else "ko"
            seen[(kind, lang)] += 1
            self.assertEqual(html.count(BOX), 1, f"{rel}: 구독 칸이 하나가 아니다")
            self.assertEqual(_form_count(html), 1, f"{rel}: 구독 폼이 하나가 아니다")
            self.assertNotIn('<section class="subscribe"', html, f"{rel}: 하단 밴드가 남았다")
            self.assertEqual(len(re.findall(r'<aside class="grm-inl[^>]*data-sub-slot="after-findings"', html)), 1, rel)
            self.assertNotIn('data-sub-slot="top"', html, f"{rel}: 첫 화면 칸이 남았다")
            self.assertEqual(html.count('id="subscribe"'), 1, f"{rel}: #subscribe 도착점")
            i = html.index(BOX)
            if kind == "clause":
                if 'class="ct-cite"' in html:
                    self.assertGreater(i, html.rindex('class="ct-cite"'), f"{rel}: 칸이 지적보다 앞이다")
                for h in ("이 조항 지적 뒤 1년 안의 경고서한", "Warning letters within one year",
                          "이 조항의 핵심 용어", "Key terms in this clause",
                          "이 조항을 근거로 든 용어", "Glossary terms that cite this clause"):
                    if f">{h}</h2>" in html:
                        self.assertGreater(i, html.index(f">{h}</h2>"), f"{rel}: 칸이 '{h}' 보다 앞이다")
                self.assertLess(i, html.index('class="ct-pn"'), f"{rel}: 칸이 앞뒤 조항 뒤로 밀렸다")
                self.assertLess(i, html.index('rel="noopener">' + ("Official source" if lang == "en" else "공식 원문 보기")), f"{rel}: 칸이 공식 원문 링크 뒤다")
            else:
                item = 'class="fd-item"'
                before, after = html[:i].count(item), html[i:].count(item)
                if lang == "en" and before + after > 3:
                    # 영어 지적 문서·지적 4건 이상 — 지적 3건 바로 뒤
                    early[kind] += 1
                    self.assertEqual(before, 3, f"{rel}: 칸이 지적 3건 뒤가 아니다(앞에 {before}건)")
                    self.assertGreater(after, 0, rel)
                else:
                    self.assertFalse(lang == "ko" and after, f"{rel}: 한국어 면은 목록 뒤 그대로")
                    self.assertGreater(i, html.rindex('class="fd-item"'), f"{rel}: 칸이 지적 목록보다 앞이다")
                    for later in ('id="after"', 'class="fd-top"', 'class="fd-insp"', 'class="fd-rel3"',
                                  'id="similar"', 'id="clauses"', 'class="fd-rel"'):
                        if later in html:
                            self.assertLess(i, html.index(later), f"{rel}: 칸이 {later} 뒤로 밀렸다")
            form = html[i:html.index("</aside>", i)]
            self.assertIn("https://en.example.com/subscribe" if lang == "en" else "https://ko.example.com/subscribe", form)
            for field in ('name="email_address_check"', 'name="locale"', 'name="SIGNUP_PATH"', 'name="SIGNUP_LANG"'):
                self.assertIn(field, form, f"{rel}: {field}")
            if lang == "en":
                self.assertIsNone(re.search(r"[가-힣]", form), f"{rel}: 영문 칸에 한글이 섞였다")
        for key, n in seen.items():
            self.assertGreater(n, 0, f"시험 빌드에 {key} 면이 없다 — 가드가 비어 돈다: {seen}")
        self.assertGreater(early["doc"], 0, f"지적 4건 이상 영문 문서가 시험 빌드에 없다 — 앞당김 가드가 비어 돈다: {early}")

    def test_doc_opens_with_findings_and_jump_links_match_the_blocks(self):
        """[내용부터 2026-12-28 · 대표 승인 시안] 지적 문서는 머리말 → 지적 → 나머지 칸 순서다. 뒤로 옮긴 세 칸은 머리의
        바로가기가 잇는데, 링크는 그 칸이 있을 때만 · 칸 제목 그대로 · 빠짐없이 있어야 한다(없는 칸으로 가는 링크 금지)."""
        blocks = {"after": 0, "clause-peers": 0, "same-firm": 0}
        none = 0
        for kind, rel, html in self._pages():
            if kind != "doc":
                continue
            main = html[html.index("<main"):html.index("</main>")]
            first, last = main.index('class="fd-item"'), main.rindex('class="fd-item"')
            for later in ('class="fd-after"', 'class="fd-top"', 'class="fd-insp"', 'class="fd-rel3"', 'class="fd-about"'):
                if later in main:
                    self.assertGreater(main.index(later), last, f"{rel}: {later} 가 지적보다 앞이다")
            for gone in ('class="fd-chip', 'class="kick"'):
                self.assertNotIn(gone, main, rel)
            have = [b for b in blocks if f'id="{b}"' in main]
            nav = re.search(r'<nav class="fd-jump"[^>]*>(.*?)</nav>', main, re.S)
            links = re.findall(r'<a href="#([^"]+)">([^<]+)</a>', nav.group(1)) if nav else []
            self.assertEqual([k for k, _ in links], have, f"{rel}: 바로가기와 칸이 다르다")
            none += not have
            if nav:
                self.assertLess(nav.start(), first, rel)
            for key, label in links:
                blocks[key] += 1
                part = main[main.index(f'id="{key}"'):]
                self.assertEqual(re.search(r"<h2[^>]*>([^<]+)</h2>", part).group(1), label, f"{rel}: #{key}")
        for key, n in blocks.items():
            self.assertGreater(n, 0, f"{key} 칸이 있는 문서가 시험 빌드에 없다: {blocks}")
        self.assertGreater(none, 0, "세 칸이 모두 없는 문서가 시험 빌드에 없다 — '없으면 링크도 없다'가 비어 돈다")

    def test_copy(self):
        for kind, rel, html in self._pages():
            i = html.index(BOX)
            form = html[i:html.index("</aside>", i)]
            if rel.startswith("en/"):
                # [구독 칸 정비 2026-12-15] 영어는 한 벌의 문안
                self.assertIn("See what inspectors cite under each GMP clause", form, rel)
                self.assertIn("checked against the official texts every week", form, rel)
                self.assertNotIn("side by side", form, rel)
                continue
            self.assertIn("‘483 회신 점검 질문지’ PDF", form, rel)
            self.assertIn("구독을 확인하면 질문지를 받습니다.", form, rel)
            self.assertNotRegex(form, r"A4 \d+장", f"{rel}: 질문이 늘면 바뀌는 장수를 적었다")
            self.assertIn("질문마다 근거가 된 경고서한 문장이 있습니다.", form, rel)

    def test_impressions_and_submits_use_rum_ui(self):
        for _kind, rel, html in self._pages():
            self.assertIn("ui('view',sb,'sub-after-findings')", html, rel)
            self.assertIn("ui('submit',sb,'sub-after-findings')", html, rel)
            break
        else:
            self.fail("면이 없다")


if __name__ == "__main__":
    unittest.main()
