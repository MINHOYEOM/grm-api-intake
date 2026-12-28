#!/usr/bin/env python3
"""뉴스레터(T1.3) 테스트 — 티저 빌더(결정론·무변형·provenance)·게이트·Brevo 어댑터(네트워크 0).

CI(`unittest discover -s tests`)는 `tests/test_web_newsletter.py` shim 으로 순회. 직접:
  python web/tests/test_newsletter.py
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import sys
import unittest
from unittest import mock

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent          # …/web
sys.path.insert(0, str(WEB_DIR))
import newsletter  # noqa: E402  (web/newsletter.py)
import linkcheck   # noqa: E402  (상태 상수)
import utm         # noqa: E402  (web/utm.py — 전달 링크 기대값 계산용)

TESTS_DIR = pathlib.Path(__file__).resolve().parent
DATA_DIR = WEB_DIR / "data" / "briefs"
REAL_FIXTURE = DATA_DIR / "brief_web_2026_06_26.json"
BRIEF_TEMPLATE = WEB_DIR / "templates" / "brief.html"
BASE = "https://grm.example"

# CI shim(tests/test_web_newsletter.py)은 이 모듈의 TestCase 하위클래스를 **전수 자동**
# 수집한다(예전 수동 __all__ 목록은 새 클래스를 빠뜨리면 조용히 미실행됐다 — 렌더 shim 선례).


def _real() -> dict:
    return json.loads(REAL_FIXTURE.read_text(encoding="utf-8"))


def _minimal(pub: str = "2026-06-01", *, tldr=None, cards=None, ai=True) -> dict:
    if cards is None:
        cards = [{
            "id": "x1", "render_order": 0, "group": "글로벌", "group_label": None,
            "agency": "FDA", "card_type": "Recall", "category": "Other", "modality": None,
            "evidence_level": "A", "signal_tier": 3, "signal_label": "High", "type_tag": "Recall",
            "headline_target": "ACME", "title_issue": "", "summary": "",
            "facts": [{"label": "발행일", "value": pub}], "quotes": [],
            "evidence_basis": "Intake raw", "key_facts": [], "implication": "", "checks": [],
            "merged_count": 1, "merged_items": [],
            "sources": {"info_url": "https://example.org/i", "official_url": "https://example.org/o",
                        "official_is_pdf": False, "link_check": {"info": "pending", "official": "pending"}},
        }]
    return {
        "schema_version": "grm-web-card/v1",
        "brief": {"run_date_kst": pub, "window": f"{pub} ~ {pub}", "publish_date": pub,
                  "agencies": ["FDA"], "categories": ["Other"], "tldr": tldr or [],
                  "coverage": {"intake_total": 1, "rendered": 1, "evidence": {"A": 1, "B": 0, "C": 0}},
                  "ai_disclosure": ai},
        "cards": cards,
    }


# ── 티저 빌더(순수·결정론·무변형·provenance) ──────────────────────────────────
class NewsletterTeaserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.brief = _real()
        cls.t = newsletter.build_teaser(cls.brief, site_base_url=BASE, issue_no=2)
        cls.html = cls.t["html"]

    def test_subject_is_headline(self):
        """[포맷 실험 2026-09] 제목 = 그 주 헤드라인(tldr[0], 60자 초과 시 말줄임).

        종전 주차형("{N}주차 ({날짜} 발행)")은 매주 제목이 같아 정보가 0 이었다 —
        실측(공지형 오픈 5/클릭 25 vs 브리프형 오픈 1/클릭 0)에 따라 공지형 제목을
        이식했다. 요일 표기 금지(산술 금지 클래스)는 그대로 유지."""
        tldr0 = self.brief["brief"]["tldr"][0]
        self.assertGreater(len(tldr0), newsletter.SUBJECT_HEADLINE_MAX)  # 픽스처가 절단 경로를 태운다
        self.assertEqual(
            self.t["subject"],
            "[GRM 규제뉴스] " + tldr0[:newsletter.SUBJECT_HEADLINE_MAX - 1].rstrip() + "…")
        self.assertNotIn("주차", self.t["subject"])
        self.assertNotRegex(self.t["subject"], r"(월|화|수|목|금|토|일)요일")

    def test_subject_short_headline_no_ellipsis(self):
        t = newsletter.build_teaser(_minimal("2026-06-01", tldr=["짧은 헤드라인"]),
                                    site_base_url=BASE, issue_no=1)
        self.assertEqual(t["subject"], "[GRM 규제뉴스] 짧은 헤드라인")

    def test_subject_falls_back_to_dateform_without_tldr(self):
        # tldr 없는 호(합성·과거분)는 종전 주차형 유지 — 빈 헤드라인 제목 차단.
        t = newsletter.build_teaser(_minimal("2026-06-01"), site_base_url=BASE, issue_no=1)
        self.assertEqual(t["subject"], "[GRM 규제뉴스] 2026년 6월 1주차 (2026-06-01 발행)")

    def test_tldr_rest_rendered_as_linked_blocks(self):
        """[포맷 실험 2026-09] tldr[0] 은 h1 제목, 나머지는 항목마다 "자세히 보기 →" 링크가
        달린 블록(announce 항목 골격 이식). 링크 대상은 우리 브리프 페이지뿐(무변형)."""
        rest = self.brief["brief"]["tldr"][1:]
        self.assertTrue(rest)
        self.assertEqual(self.html.count("자세히 보기 →"), len(rest))
        # 링크 없는 <ul> 불릿(옛 형식)으로의 회귀 차단.
        self.assertNotIn("<li", self.html.split("주제별 바로가기")[0])

    def test_title_is_tldr0(self):
        self.assertIn(self.brief["brief"]["tldr"][0], self.html)            # 제목 = tldr[0]

    def test_tldr_verbatim(self):
        for t in self.brief["brief"]["tldr"]:
            self.assertIn(t, self.html)                                    # 요약 verbatim

    def test_brief_cta_and_section_anchors(self):
        self.assertIn(f'href="{BASE}/briefs/2026-06-26/?utm_source=newsletter&utm_medium=email&utm_campaign=brief_2026-06-26"', self.html)      # 전체 보기(본문 표식)
        # 섹션 앵커(관심 주제 클릭 신호) — 06-26 = 글로벌/국내/Recall, #sec-{그룹}(percent-encode).
        self.assertIn(f'{BASE}/briefs/2026-06-26/?utm_source=newsletter&utm_medium=email&utm_campaign=brief_2026-06-26#sec-Recall', self.html)
        from urllib.parse import quote
        for g in ("글로벌", "국내"):
            self.assertIn(f'#sec-{quote(g, safe="")}', self.html)
        self.assertEqual(self.t["section_count"], 3)

    def test_watchlist_ladder_block(self):
        """[성장 3차] 구독→회원 사다리 — 메일 안 유일한 워치리스트 진입점.

        링크는 우리 랜딩 앵커(#watchlist) 하나뿐(추적 파라미터 0 정책·카드 출처 URL
        불포함 원칙과 동일 계열). 앵커 실재는 test_render 의 워치리스트 배너 테스트가
        landing.html 쪽에서 고정한다(파일 간 계약의 양끝을 각자 잠근다)."""
        self.assertIn("관심 업체 알림", self.html)
        self.assertIn("관심 업체 등록하기 →", self.html)
        self.assertIn(f'href="{BASE}/?utm_source=newsletter&utm_medium=email&utm_campaign=brief_2026-06-26#watchlist"', self.html)

    def test_no_card_source_urls_in_mail(self):
        # 무변형/provenance — 카드 출처 URL(보호 대상)은 메일에 들어가지 않는다(우리 페이지만).
        for c in self.brief["cards"]:
            s = c.get("sources") or {}
            for u in (s.get("info_url"), s.get("official_url")):
                if u:
                    self.assertNotIn(u, self.html, f"카드 출처 URL 누출: {u}")

    def test_no_tracking_query_on_our_links(self):
        """[2026-11-04 개정] 모든 링크는 utm 세 키(사전 `utm.CHANNELS`)만 쿼리로 갖는다 — 전달 링크는
        newsletter/forward, 나머지 본문 링크는 newsletter/email. 그 밖의 파라미터는 0(무변형 불변식)."""
        pub = self.brief["brief"]["publish_date"]
        from urllib.parse import parse_qsl, urlsplit
        for h in re.findall(r'href="([^"]*)"', self.html):
            q = dict(parse_qsl(urlsplit(h).query))
            self.assertEqual({"utm_source", "utm_medium", "utm_campaign"}, set(q), f"표식 누락/잉여: {h}")
            self.assertEqual("newsletter", q["utm_source"])
            self.assertEqual(f"brief_{pub}", q["utm_campaign"])
            self.assertEqual("forward" if h == utm.channel_url(f"{BASE}/#subscribe", "newsletter_forward", date=pub) else "email", q["utm_medium"])

    # ── 팀 동료에게 전달(N-03 2026-09-23) ─────────────────────────────────────
    def test_share_line_copy_present(self):
        self.assertIn("같이 볼 팀원이 있으면 이 메일을 전달해 주세요. 받은 분은 ", self.html)
        self.assertIn(">여기서 바로 신청</a>할 수 있습니다.", self.html)

    def test_share_link_carries_forward_utm(self):
        pub = self.brief["brief"]["publish_date"]
        expected = f'{BASE}/?utm_source=newsletter&utm_medium=forward&utm_campaign=brief_{pub}#subscribe'
        self.assertEqual(expected, utm.with_utm(f"{BASE}/#subscribe", "newsletter", "forward", f"brief_{pub}"))
        self.assertIn(f'href="{expected}"', self.html)

    def test_share_block_between_watchlist_and_disclosure(self):
        i_watchlist = self.html.index("관심 업체 알림")
        i_share = self.html.index("이 메일을 전달해 주세요")
        i_disclosure = self.html.index("AI 자동 생성 안내")
        self.assertLess(i_watchlist, i_share, "전달 카드가 관심 업체 카드보다 앞에 있음")
        self.assertLess(i_share, i_disclosure, "전달 카드가 면책 문구보다 뒤에 있음")

    def test_share_link_passes_provenance_gate(self):
        self.assertEqual(newsletter.gate_provenance(self.t, BASE), [])

    def test_run_gates_still_passes_with_share_block(self):
        report, _ = newsletter.run_gates(
            self.brief, expected_date=self.brief["brief"]["publish_date"],
            site_base_url=BASE, issue_no=2, checker=lambda u: linkcheck.OK)
        self.assertTrue(report.ok, report.text())

    def test_disclaimer_present_ko_en(self):
        self.assertIn("AI 자동 생성 안내", self.html)
        self.assertIn(newsletter.DISCLOSURE_EN, self.html)
        self.assertIn("원문을 확인하십시오", self.html)

    def test_deterministic(self):
        a = newsletter.build_teaser(self.brief, site_base_url=BASE, issue_no=2)
        b = newsletter.build_teaser(self.brief, site_base_url=BASE, issue_no=2)
        self.assertEqual(a["html"], b["html"])
        self.assertEqual(a["subject"], b["subject"])

    def test_section_groups_distinct_render_order(self):
        self.assertEqual(newsletter.section_groups(self.brief), ["글로벌", "국내", "Recall"])

    def test_unsubscribe_injected_only_when_passed(self):
        no_unsub = newsletter.build_teaser(self.brief, site_base_url=BASE, issue_no=2)
        with_unsub = newsletter.build_teaser(self.brief, site_base_url=BASE, issue_no=2,
                                             unsubscribe_html=newsletter.BREVO_UNSUBSCRIBE_HTML)
        self.assertNotIn("{{ unsubscribe }}", no_unsub["html"])
        self.assertIn("{{ unsubscribe }}", with_unsub["html"])

    # ── 1클릭 피드백(N-04 2026-09-23) — #fb-up/#fb-down 앵커, 새 엔드포인트 0 ───────
    def test_feedback_line_between_share_and_disclosure(self):
        i_share = self.html.index("이 메일을 전달해 주세요")
        i_feedback = self.html.index("이번 호, 유용했나요?")
        i_disclosure = self.html.index("AI 자동 생성 안내")
        self.assertLess(i_share, i_feedback, "피드백 줄이 전달 카드보다 앞에 있음")
        self.assertLess(i_feedback, i_disclosure, "피드백 줄이 면책 문구보다 뒤에 있음")

    def test_feedback_hrefs_are_brief_url_anchors_only(self):
        q = "?utm_source=newsletter&utm_medium=email&utm_campaign=brief_2026-06-26"
        self.assertIn(f'href="{self.t["brief_url"]}{q}#fb-up"', self.html)
        self.assertIn(f'href="{self.t["brief_url"]}{q}#fb-down"', self.html)
        self.assertIn("👍 유용했어요", self.html)
        self.assertIn("👎 아쉬웠어요", self.html)

    def test_feedback_links_keep_anchor_after_utm(self):
        # 2026-11-04: 표식이 붙어도 앵커(#fb-up/#fb-down)는 쿼리 **뒤**에 남는다 — N-05 수집기가
        # Brevo linksStats 의 URL 끝 앵커로 두 수를 가르므로 이 순서가 계약이다.
        hs = re.findall(r'href="([^"]*)"', self.html)
        self.assertEqual(1, sum(h.endswith("#fb-up") for h in hs))
        self.assertEqual(1, sum(h.endswith("#fb-down") for h in hs))

    def test_feedback_links_pass_provenance_gate(self):
        self.assertEqual(newsletter.gate_provenance(self.t, BASE), [])

    def test_run_gates_still_passes_with_feedback_line(self):
        report, _ = newsletter.run_gates(
            self.brief, expected_date=self.brief["brief"]["publish_date"],
            site_base_url=BASE, issue_no=2, checker=lambda u: linkcheck.OK)
        self.assertTrue(report.ok, report.text())


# ── 로그에는 인원 수만 ────────────────────────────────────────────────────────
class NewsletterLogCountsTest(unittest.TestCase):
    """받는 사람은 인원 수로만 적고, 오류 문구에 섞인 주소는 지운다."""

    def test_people_count(self):
        self.assertEqual(newsletter.people_count(["one@corp.example", " ", None, "two@corp.example"]), "2명")
        self.assertEqual(newsletter.people_count([]), "0명")

    def test_brevo_error_message_has_no_address(self):
        class R:
            status_code = 400

            @staticmethod
            def json():
                return {"code": "invalid_parameter", "message": "one@corp.example is not valid"}
        with self.assertRaises(RuntimeError) as cm:
            newsletter.BrevoSender._check(R)
        self.assertIn("invalid_parameter", str(cm.exception))
        self.assertIn("is not valid", str(cm.exception))
        self.assertNotIn("corp.example", str(cm.exception))

    def test_quarantine_list_failure_has_no_address(self):
        sender = newsletter.BrevoSender.__new__(newsletter.BrevoSender)
        with mock.patch.object(sender, "find_suspect_emails", return_value=["one@corp.example"]), \
                mock.patch.object(sender, "ensure_quarantine_list", side_effect=RuntimeError("no folder")), \
                mock.patch.object(newsletter, "_env", return_value=""), \
                self.assertRaises(RuntimeError) as cm:
            sender.prepare_recipients([1])
        self.assertIn("1명", str(cm.exception))
        self.assertIn("no folder", str(cm.exception))
        self.assertNotIn("@", str(cm.exception))

    def test_send_paths_do_not_format_addresses(self):
        """출력부가 주소 목록을 문자열로 잇거나 가린 꼴로 적지 않는다."""
        web = pathlib.Path(newsletter.__file__).resolve().parent
        for name in ("newsletter.py", "newsletter_en.py", "announce.py", "growth_weekly.py"):
            src = (web / name).read_text(encoding="utf-8")
            self.assertNotIn("mask_emails(", src, name)
            self.assertNotRegex(src, r"join\([^)\n]*(?:emails|recipients|suspects)", name)
            self.assertIn("people_count(", src, name)


# ── 발송 게이트 ────────────────────────────────────────────────────────────────
class NewsletterGateTest(unittest.TestCase):
    def test_publishable_ok(self):
        self.assertEqual(newsletter.gate_publishable(_minimal("2026-06-01"), "2026-06-01"), [])

    def test_publishable_rejects(self):
        self.assertTrue(newsletter.gate_publishable(_minimal("2026-06-01"), "2026-06-02"))  # 날짜 불일치
        bad_schema = _minimal("2026-06-01"); bad_schema["schema_version"] = "x"
        self.assertTrue(newsletter.gate_publishable(bad_schema, "2026-06-01"))
        no_disc = _minimal("2026-06-01", ai=False)
        self.assertTrue(newsletter.gate_publishable(no_disc, "2026-06-01"))                 # 면책 누락
        empty = _minimal("2026-06-01", cards=[])
        self.assertTrue(newsletter.gate_publishable(empty, "2026-06-01"))                   # 빈 호

    def test_provenance_clean_vs_dirty(self):
        # 이 픽스처는 tldr 1건뿐이지만 build_teaser 가 항상 붙이는 전달 한 줄
        # 때문에 정본 티저에도 자기 호스트 utm_* 쿼리가 하나 들어간다(N-03) — 그래도 통과.
        t = newsletter.build_teaser(_minimal("2026-06-01", tldr=["요약"]), site_base_url=BASE, issue_no=1)
        self.assertEqual(newsletter.gate_provenance(t, BASE), [])
        # utm_* 아닌 파라미터(`ref`)가 붙은 우리 호스트 링크 + 외부 호스트 링크 — 둘 다 실패.
        dirty = {"html": f'<a href="{BASE}/briefs/x/?ref=a">x</a>'
                         '<a href="https://evil.example/track">y</a>'}
        fails = newsletter.gate_provenance(dirty, BASE)
        self.assertEqual(len(fails), 2)                                    # 쿼리 1 + 외부 호스트 1

    # ── N-03(2026-09-23) — utm_* 자기 호스트 예외 세부 판정 ──────────────────────
    def test_provenance_allows_own_host_utm_triplet(self):
        t = {"html": f'<a href="{BASE}/briefs/x/?utm_source=newsletter&utm_medium=forward'
                     f'&utm_campaign=brief_2026-06-01">x</a>'}
        self.assertEqual(newsletter.gate_provenance(t, BASE), [])

    def test_provenance_allows_own_host_utm_source_only(self):
        t = {"html": f'<a href="{BASE}/briefs/x/?utm_source=newsletter">x</a>'}
        self.assertEqual(newsletter.gate_provenance(t, BASE), [])

    def test_provenance_rejects_own_host_extra_param(self):
        for bad in (f'{BASE}/briefs/x/?ref=x', f'{BASE}/briefs/x/?utm_source=a&foo=b'):
            t = {"html": f'<a href="{bad}">x</a>'}
            self.assertTrue(newsletter.gate_provenance(t, BASE), bad)

    def test_provenance_rejects_malformed_utm_value(self):
        for bad_value in ("Newsletter", "for ward", "a@b"):     # 대문자·공백·`@`
            t = {"html": f'<a href="{BASE}/briefs/x/?utm_source={bad_value}">x</a>'}
            self.assertTrue(newsletter.gate_provenance(t, BASE), bad_value)

    def test_provenance_rejects_external_host_even_with_clean_utm(self):
        t = {"html": '<a href="https://evil.example/x?utm_source=newsletter'
                     '&utm_medium=forward&utm_campaign=brief_2026-06-01">x</a>'}
        self.assertTrue(newsletter.gate_provenance(t, BASE))

    def test_provenance_still_passes_no_query_links(self):
        t = {"html": f'<a href="{BASE}/briefs/2026-06-01/">x</a>'
                     f'<a href="{BASE}/briefs/2026-06-01/#sec-Recall">y</a>'}
        self.assertEqual(newsletter.gate_provenance(t, BASE), [])

    def test_linkcheck_gate_broken_holds(self):
        brief = _minimal("2026-06-01")
        fails_ok, tally_ok = newsletter.gate_linkcheck(brief, checker=lambda u: linkcheck.OK)
        self.assertEqual(fails_ok, [])
        fails_bad, tally_bad = newsletter.gate_linkcheck(brief, checker=lambda u: linkcheck.BROKEN)
        self.assertTrue(fails_bad)
        self.assertGreaterEqual(tally_bad.get(linkcheck.BROKEN, 0), 1)

    def test_linkcheck_gate_names_the_dead_link_without_query(self):
        brief = _minimal("2026-06-01")
        brief["cards"][0].setdefault("sources", {})["info_url"] = "https://x.test/a.json?key=SECRET"
        fails, _ = newsletter.gate_linkcheck(
            brief, checker=lambda u: linkcheck.BROKEN if "x.test" in u else linkcheck.OK)
        self.assertIn("https://x.test/a.json", fails[0])
        self.assertNotIn("SECRET", fails[0])

    def test_linkcheck_gate_does_not_mutate_input(self):
        brief = _minimal("2026-06-01")
        before = json.dumps(brief, sort_keys=True)
        newsletter.gate_linkcheck(brief, checker=lambda u: linkcheck.BROKEN)
        self.assertEqual(json.dumps(brief, sort_keys=True), before)        # deepcopy 보장

    def test_run_gates_integration(self):
        brief = _minimal("2026-06-01", tldr=["요약 한 줄"])
        report, teaser = newsletter.run_gates(brief, expected_date="2026-06-01",
                                              site_base_url=BASE, issue_no=1,
                                              checker=lambda u: linkcheck.OK)
        self.assertTrue(report.ok)
        report2, _ = newsletter.run_gates(brief, expected_date="2026-06-09",  # 날짜 불일치 → FAIL
                                          site_base_url=BASE, issue_no=1,
                                          checker=lambda u: linkcheck.OK)
        self.assertFalse(report2.ok)

    def test_idempotency_name_deterministic(self):
        self.assertEqual(newsletter.idempotency_campaign_name("2026-06-26", 2),
                         "GRM Weekly Brief — 2026-06-26 (No.2)")


# ── 자료실 업데이트 블록(그 주 자료 유입을 주간호에 태우는 경로) ───────────────
_LIB_ENTRY = {
    "date": "2026-07-27",
    "sources": {
        "mfds": {"new_ids": ["m1", "m2"], "changed_ids": [], "removed_ids": [],
                 "total_count": 81, "truncated": False},
        "pmda": {"new_ids": ["p1"], "changed_ids": ["p2"], "removed_ids": [],
                 "total_count": 15, "truncated": False},
    },
}
# 카탈로그 뷰 스텁 — render._catalog_view 산출 중 이 블록이 쓰는 키만(외부 원문 URL 포함:
# 메일이 그 URL 을 링크로 새지 않는지 확인하려면 뷰에 실제로 들어 있어야 한다).
_LIB_CATALOGS = [
    {"source": "mfds", "slug": "mfds", "short": "식약처", "title": "MFDS 지침·고시 아카이브",
     "items_by_id": {
         "m1": {"title": "고시 A", "sub": "", "official_url": "https://www.mfds.go.kr/a"},
         "m2": {"title": "고시 B", "sub": "", "official_url": "https://www.mfds.go.kr/b"}}},
    {"source": "pmda", "slug": "pmda", "short": "PMDA", "title": "PMDA 실사 지적사례",
     "items_by_id": {
         "p1": {"title": "Orange Letter C", "sub": "", "official_url": "https://www.pmda.go.jp/c"},
         "p2": {"title": "Annual Report D", "sub": "", "official_url": "https://www.pmda.go.jp/d"}}},
]


def _lib_view(cap: int = newsletter.LIBRARY_UPDATE_ITEM_CAP):
    return newsletter.render.build_library_update_view(_LIB_ENTRY, _LIB_CATALOGS, cap=cap)


class NewsletterLibraryBlockTest(unittest.TestCase):
    """자료실 업데이트 블록 — 웹과 같은 이력을 싣되 메일 규칙(우리 링크만·신선도)을 지킨다."""

    def test_block_links_only_to_our_own_pages(self):
        """provenance 불변식 — 문서 원문 URL 은 제목 옆에 링크로 새지 않는다."""
        html = newsletter.render_library_block(_lib_view(), site_base_url=BASE)
        hrefs = re.findall(r'href="([^"]+)"', html)
        self.assertTrue(hrefs)
        for h in hrefs:
            self.assertTrue(h.startswith(BASE + "/library/"), f"우리 페이지가 아님: {h}")
        self.assertNotIn("mfds.go.kr", html)
        self.assertNotIn("pmda.go.jp", html)

    def test_block_shows_titles_and_per_catalog_counts(self):
        html = newsletter.render_library_block(_lib_view(), site_base_url=BASE)
        for title in ("고시 A", "고시 B", "Orange Letter C", "Annual Report D"):
            self.assertIn(title, html)
        self.assertIn("식약처", html)
        self.assertIn("신규 2건", html)
        self.assertIn("신규 1건 · 변경 1건", html)
        self.assertIn(f'href="{BASE}/library/mfds/"', html)

    def test_display_cap_admits_what_it_hid(self):
        html = newsletter.render_library_block(_lib_view(cap=2), site_base_url=BASE)
        self.assertIn("외 1건", html)      # 4건 중 2건만 표시 → 카탈로그별 잔여 표기

    def test_teaser_embeds_the_block_and_passes_provenance(self):
        html = newsletter.render_library_block(_lib_view(), site_base_url=BASE)
        teaser = newsletter.build_teaser(_minimal(tldr=["a"]), site_base_url=BASE,
                                         issue_no=1, library_html=html)
        self.assertIn("규정·조항 업데이트", teaser["html"])
        self.assertEqual(newsletter.gate_provenance(teaser, BASE), [])

    def test_library_block_precedes_service_news(self):
        """콘텐츠(자료 유입)가 제품 공지보다 앞 — 순서 계약."""
        teaser = newsletter.build_teaser(
            _minimal(tldr=["a"]), site_base_url=BASE, issue_no=1,
            library_html='<div id="lib"></div>', updates_html='<div id="ann"></div>')
        self.assertLess(teaser["html"].index('id="lib"'), teaser["html"].index('id="ann"'))

    def test_absent_block_keeps_the_mail_byte_identical(self):
        """실을 게 없는 주는 기존 메일과 완전히 동일해야 한다."""
        brief = _minimal(tldr=["a"])
        self.assertEqual(
            newsletter.build_teaser(brief, site_base_url=BASE, issue_no=1)["html"],
            newsletter.build_teaser(brief, site_base_url=BASE, issue_no=1,
                                    library_html="")["html"])

    def test_freshness_window_is_measured_from_the_issue_not_today(self):
        """지난 호를 다시 빌드해도 같은 결과 — now() 를 쓰지 않는다(결정론)."""
        tmp = pathlib.Path(TESTS_DIR / "_tmp_library_updates.json")
        tmp.write_text(json.dumps({"schema_version": "grm-library-updates/v1",
                                   "entries": [_LIB_ENTRY]}), encoding="utf-8")
        try:
            def view(pub):
                return newsletter.library_update_for_issue(
                    pub, catalogs=_LIB_CATALOGS, updates_file=tmp)
            self.assertIsNotNone(view("2026-07-27"))          # 당일
            self.assertIsNotNone(view("2026-08-03"))          # 7일 뒤(경계 포함)
            self.assertIsNone(view("2026-08-04"))             # 창 밖 — 같은 소식 반복 발송 방지
            self.assertIsNone(view("2026-07-26"))             # 그 호보다 나중 변경은 소급 금지
        finally:
            tmp.unlink()

    def test_missing_history_yields_no_block(self):
        self.assertIsNone(newsletter.library_update_for_issue(
            "2026-07-27", catalogs=_LIB_CATALOGS,
            updates_file=pathlib.Path(TESTS_DIR / "_absent.json")))


# ── 면책 캐논 drift 가드(메일 = brief.html 동일 문안) ──────────────────────────
class NewsletterDisclosureDriftTest(unittest.TestCase):
    def test_canon_matches_brief_template(self):
        """[고지 정리 2026-11-16] 웹 브리프는 긴 고지를 한 줄(.ai-line)로 줄였다 — 메일 문안은
        발송물이라 그대로 두고, 두 곳이 같은 약속(생성형 AI 작성 · 수치·인용·링크는 원문 그대로 ·
        판단은 원문 확인)을 하는지만 지킨다. 한쪽에서 약속 하나가 빠지면 여기서 걸린다."""
        tpl = BRIEF_TEMPLATE.read_text(encoding="utf-8")
        norm = re.sub(r"\s+", " ", tpl)
        line = norm[norm.index('<section class="ai-line" id="ai-notice"'):]
        line = line[:line.index("</section>")]
        mail = re.sub(r"\s+", " ", newsletter.DISCLOSURE_KO)
        for promise in ("생성형 AI", "원문 인용", "링크", "원문"):
            self.assertIn(promise, mail, f"메일 면책에서 '{promise}' 약속이 빠졌다")
            self.assertIn(promise, line, f"브리프 고지 한 줄에서 '{promise}' 약속이 빠졌다")
        self.assertIn("원문 그대로", line)
        self.assertIn("원문을 그대로", mail)
        self.assertIn("verify against the original", newsletter.DISCLOSURE_EN)


# ── Brevo 어댑터(FakeSession — 네트워크 0, 엔드포인트·페이로드 단언) ────────────
class _FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status = data, status

    def raise_for_status(self):
        if self.status >= 400:
            raise AssertionError(f"HTTP {self.status}")

    def json(self):
        return self._d


class _FakeSession:
    def __init__(self, campaigns=None, create_id="cid-99"):
        self.headers: dict = {}
        self.calls: list = []
        self._campaigns = campaigns or []
        self._create_id = create_id

    def get(self, url, params=None, timeout=None):
        self.calls.append(("GET", url, params))
        return _FakeResp({"campaigns": self._campaigns})

    def post(self, url, data=None, timeout=None):
        self.calls.append(("POST", url, data))
        if url.endswith("/emailCampaigns"):
            return _FakeResp({"id": self._create_id})
        return _FakeResp({}, status=204)


class BrevoSenderTest(unittest.TestCase):
    def _sender(self, **kw):
        sess = _FakeSession(**kw)
        return newsletter.BrevoSender("key-123", session=sess), sess

    def test_requires_api_key(self):
        with self.assertRaises(ValueError):
            newsletter.BrevoSender("", session=_FakeSession())

    def test_auth_header_set(self):
        _, sess = self._sender()
        self.assertEqual(sess.headers.get("api-key"), "key-123")

    def test_find_campaign_match_and_miss(self):
        s, _ = self._sender(campaigns=[{"id": 7, "name": "GRM Weekly Brief — 2026-06-26 (No.2)",
                                        "status": "sent"}])
        c = s.find_campaign("GRM Weekly Brief — 2026-06-26 (No.2)")
        self.assertEqual(c, {"id": "7", "status": "sent"})           # dict(id+status) — draft 구분용
        s2, _ = self._sender(campaigns=[{"id": 7, "name": "other", "status": "sent"}])
        self.assertIsNone(s2.find_campaign("GRM Weekly Brief — 2026-06-26 (No.2)"))

    def test_idempotency_skips_dispatched_not_draft(self):
        # 멱등: 'sent/queued/...' 만 재발송 스킵. 'draft'(create 후 sendNow 실패 잔여)는 미발송
        # 으로 보고 재사용해야(false-skip=메일 영영 미발송 방지).
        self.assertIn("sent", newsletter._DISPATCHED_STATUSES)
        self.assertIn("queued", newsletter._DISPATCHED_STATUSES)
        self.assertNotIn("draft", newsletter._DISPATCHED_STATUSES)

    def test_create_campaign_payload(self):
        s, sess = self._sender()
        cid = s.create_campaign(name="N", subject="S", html="<b>h</b>", list_ids=[3],
                                sender_name="GRM", sender_email="brief@grm.example")
        self.assertEqual(cid, "cid-99")
        post = [c for c in sess.calls if c[0] == "POST"][0]
        self.assertTrue(post[1].endswith("/emailCampaigns"))
        body = json.loads(post[2])
        self.assertEqual(body["name"], "N")
        self.assertEqual(body["subject"], "S")
        self.assertEqual(body["htmlContent"], "<b>h</b>")
        self.assertEqual(body["type"], "classic")
        self.assertEqual(body["recipients"], {"listIds": [3]})
        self.assertEqual(body["sender"], {"name": "GRM", "email": "brief@grm.example"})

    def test_send_now_and_test_endpoints(self):
        s, sess = self._sender()
        s.send_campaign("42")
        s.send_test("42", ["a@x.com", "b@x.com"])
        urls = [c[1] for c in sess.calls if c[0] == "POST"]
        self.assertTrue(any(u.endswith("/emailCampaigns/42/sendNow") for u in urls))
        test_call = [c for c in sess.calls if c[1].endswith("/emailCampaigns/42/sendTest")][0]
        self.assertEqual(json.loads(test_call[2]), {"emailTo": ["a@x.com", "b@x.com"]})

    def _send_with_lost_reply(self, statuses):
        """sendNow 응답이 끊기고, 이어지는 상태 조회가 statuses 를 차례로 돌려준다."""
        s, sess = self._sender()
        s._assert_no_suspects = lambda cid: None
        posts, seq = [], iter(statuses)

        def post(url, **kw):
            posts.append(url)
            raise TimeoutError("read timed out")

        def get(url, **kw):
            st = next(seq)
            if isinstance(st, Exception):
                raise st
            return mock.Mock(status_code=200, json=lambda: {"status": st})

        sess.post, sess.get = post, get
        with mock.patch.object(newsletter.time, "sleep"):
            try:
                s.send_campaign("42")
                err = None
            except TimeoutError as e:
                err = e
        return err, posts

    def test_lost_send_reply_confirmed_by_status(self):
        for seq in (["sent"], ["draft", "queued"], [OSError("x"), "sent"]):
            err, posts = self._send_with_lost_reply(seq)
            self.assertIsNone(err)
            self.assertEqual(len(posts), 1)                      # 다시 보내지 않는다

    def test_lost_send_reply_unconfirmed_still_fails(self):
        err, posts = self._send_with_lost_reply(["draft", "suspended", "draft"])
        self.assertIsInstance(err, TimeoutError)
        self.assertEqual(len(posts), 1)


# ── 호 로딩 + issue 번호(render 파생 재사용) ──────────────────────────────────
class NewsletterLoadTest(unittest.TestCase):
    def test_load_issue_assigns_render_issue_no(self):
        brief, issue_no = newsletter.load_issue(DATA_DIR, "2026-06-26")
        self.assertEqual(brief["brief"]["publish_date"], "2026-06-26")
        self.assertEqual(issue_no, 2)                          # 06-22=1 · 06-26=2(date 오름차순)

    def test_load_issue_missing_raises(self):
        with self.assertRaises(SystemExit):
            newsletter.load_issue(DATA_DIR, "1999-01-01")


# ── T1.4 주간 자동 발송 — 최신 호 해석 · 멱등 사전점검(should_send) ──────────────
import contextlib            # noqa: E402
import io                    # noqa: E402
import os                    # noqa: E402
import tempfile              # noqa: E402


@contextlib.contextmanager
def _env_patch(**kw):
    """env 키를 임시 설정(값 None=삭제) 후 원복 — 테스트 격리(공유 프로세스)."""
    backup = {k: os.environ.get(k) for k in kw}
    try:
        for k, v in kw.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, old in backup.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


def _sender_with(campaigns):
    """FakeSession 주입 BrevoSender — find_campaign 가 실제 페이지네이션 로직을 탄다(네트워크 0)."""
    return newsletter.BrevoSender("k", session=_FakeSession(campaigns=campaigns))


class NewsletterScheduleSendTest(unittest.TestCase):
    # 06-26 = 최신(06-22 다음). issue_no=2 → 멱등 캠페인명 단일 파생.
    NAME = "GRM Weekly Brief — 2026-06-26 (No.2)"

    # ── 최신 발행일 해석(스케줄 진입점·하드코딩 0) ──
    # ★기대치는 라이브 web/data/briefs 가 아니라 동결 fixture(single/)로 검증한다 —
    # 라이브 대조는 새 브리프 발행마다 이 테스트 2개를 깨서 발행 PR CI 를 항구 red 로
    # 만들던 결합(렌더 SINGLE_GOLDENS 분리 v1.80 과 동일 클래스, 2026-07-07 E2E 실측
    # PR #127). 로직(ISO 사전식 max)은 fixture 로 동일하게 검증되고, 라이브 파손은
    # WebLiveBriefsRenderSmokeTest·발행 파이프 assemble 게이트가 잡는다.
    FIXED_DIR = WEB_DIR / "tests" / "fixtures" / "single"

    def test_resolve_latest_publish_date(self):
        self.assertEqual(
            newsletter.resolve_latest_publish_date(self.FIXED_DIR), "2026-07-06")

    def test_latest_date_cli_prints_only_date(self):
        # 워크플로 resolve 스텝이 $() 로 캡처 — 잡음 없이 날짜 한 줄만 나와야.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = newsletter.main(["--mode", "latest-date", "--data", str(self.FIXED_DIR)])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "2026-07-06")

    # ── 멱등 결정(③) — decide_should_send ──
    def test_decide_skip_when_dispatched(self):
        sender = _sender_with([{"id": 7, "name": self.NAME, "status": "sent"}])
        should, reason = newsletter.decide_should_send(sender, "2026-06-26", 2)
        self.assertFalse(should)                          # 이미 발송 → 발송 불필요
        self.assertIn("재발송 0", reason)

    def test_decide_send_when_missing(self):
        sender = _sender_with([])
        should, _ = newsletter.decide_should_send(sender, "2026-06-26", 2)
        self.assertTrue(should)                           # 신규 호 → 발송 필요

    def test_decide_send_when_unsent_draft(self):
        # draft(create 후 sendNow 실패 잔여)는 미발송 → 재사용 발송해야(false-skip 방지).
        sender = _sender_with([{"id": 7, "name": self.NAME, "status": "draft"}])
        should, _ = newsletter.decide_should_send(sender, "2026-06-26", 2)
        self.assertTrue(should)

    # ── should_send 방출(GitHub Actions step output) ──
    def test_emit_writes_github_output(self):
        # stdout 리다이렉트 — 직접 호출은 main()의 utf-8 재설정을 안 거치므로 Windows cp949
        # 콘솔의 em-dash 인코딩 에러를 피한다(Actions/Linux·main() 경로는 utf-8 로 무해).
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "out.txt"
            with _env_patch(GITHUB_OUTPUT=str(out)), contextlib.redirect_stdout(io.StringIO()):
                newsletter._emit_should_send(False, "이유")
                newsletter._emit_should_send(True, "이유2")
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines, ["should_send=false", "should_send=true"])

    # ── precheck(main) 엔드투엔드 — 발송 0, should_send 만 결정 ──
    def _run_precheck(self, *, api_key, sender_cls=None):
        """precheck 모드 main() 실행 → (exit code, GITHUB_OUTPUT 의 should_send 값)."""
        orig = newsletter.BrevoSender
        if sender_cls is not None:
            newsletter.BrevoSender = sender_cls
        try:
            with tempfile.TemporaryDirectory() as td:
                out = pathlib.Path(td) / "o.txt"
                with _env_patch(GITHUB_OUTPUT=str(out), NEWSLETTER_API_KEY=api_key):
                    rc = newsletter.main(["--mode", "precheck", "--publish-date", "2026-06-26",
                                          "--data", str(DATA_DIR)])
                val = out.read_text(encoding="utf-8").strip() if out.exists() else ""
        finally:
            newsletter.BrevoSender = orig
        return rc, val

    def test_precheck_already_sent_skips_no_approval(self):
        # 핵심(§1.3/§1.4): 최신 호 이미 발송 → should_send=false·exit 0 →
        # send 잡(=사람 승인 요청)에 도달하지 않는다(승인 요청 0, 중복 0).
        name = self.NAME

        class _Sent(newsletter.NewsletterSender):
            def __init__(self, *a, **k):
                pass

            def find_campaign(self, n):
                return {"id": "7", "status": "sent"} if n == name else None

        rc, val = self._run_precheck(api_key="key-123", sender_cls=_Sent)
        self.assertEqual(rc, 0)
        self.assertEqual(val, "should_send=false")

    def test_precheck_new_issue_requests_send(self):
        class _New(newsletter.NewsletterSender):
            def __init__(self, *a, **k):
                pass

            def find_campaign(self, n):
                return None                               # 미발송 신규

        rc, val = self._run_precheck(api_key="key-123", sender_cls=_New)
        self.assertEqual(rc, 0)
        self.assertEqual(val, "should_send=true")

    def test_precheck_no_api_key_clean_skip(self):
        # API 키 미설정 → 멱등 조회 불가 → 안전하게 보류(false)·exit 0(승인 요청 0). 네트워크 0.
        rc, val = self._run_precheck(api_key=None)
        self.assertEqual(rc, 0)
        self.assertEqual(val, "should_send=false")


# ── 발송 누락 감시(freshness, N-01 2026-09-23) — 순수 판정 ────────────────────
class NewsletterFreshnessDecisionTest(unittest.TestCase):
    """decide_freshness — brief-missing/not-sent/ok 3가지 verdict(네트워크 0)."""

    @staticmethod
    def _monday(as_of: dt.date) -> dt.date:
        return as_of - dt.timedelta(days=as_of.weekday())

    def test_ok_when_sent_brief_dated_this_monday(self):
        as_of = dt.date(2026, 9, 21)
        monday = self._monday(as_of)
        verdict, reason = newsletter.decide_freshness(
            monday.isoformat(), as_of, {"id": "7", "status": "sent"})
        self.assertEqual(verdict, "ok")
        self.assertIn(monday.isoformat(), reason)

    def test_ok_on_tuesday_as_of(self):
        # as_of 가 화요일이어도 "이번 주 월요일" 파생은 동일해야(발송일이 아니라 검사일 요일 무관).
        as_of = dt.date(2026, 9, 22)
        monday = self._monday(as_of)
        verdict, _ = newsletter.decide_freshness(
            monday.isoformat(), as_of, {"id": "1", "status": "queued"})
        self.assertEqual(verdict, "ok")

    def test_brief_missing_when_latest_is_last_week(self):
        as_of = dt.date(2026, 9, 21)
        monday = self._monday(as_of)
        last_week = (monday - dt.timedelta(days=7)).isoformat()
        verdict, reason = newsletter.decide_freshness(last_week, as_of, None)
        self.assertEqual(verdict, "brief-missing")
        self.assertIn(last_week, reason)

    def test_brief_missing_when_none(self):
        as_of = dt.date(2026, 9, 21)
        verdict, _ = newsletter.decide_freshness(None, as_of, None)
        self.assertEqual(verdict, "brief-missing")

    def test_not_sent_when_campaign_none(self):
        as_of = dt.date(2026, 9, 21)
        monday = self._monday(as_of)
        verdict, reason = newsletter.decide_freshness(monday.isoformat(), as_of, None)
        self.assertEqual(verdict, "not-sent")
        self.assertIn(monday.isoformat(), reason)

    def test_not_sent_when_status_draft(self):
        as_of = dt.date(2026, 9, 21)
        monday = self._monday(as_of)
        verdict, reason = newsletter.decide_freshness(
            monday.isoformat(), as_of, {"id": "9", "status": "draft"})
        self.assertEqual(verdict, "not-sent")
        self.assertIn("draft", reason)

    def test_sunday_dated_brief_allowed(self):
        # 과거 한 호가 일요일 발행 이력이 있어 1일 허용 — 이번 주 월요일-1일까지는 정상.
        as_of = dt.date(2026, 9, 21)
        monday = self._monday(as_of)
        sunday = (monday - dt.timedelta(days=1)).isoformat()
        verdict, _ = newsletter.decide_freshness(sunday, as_of, {"id": "2", "status": "sent"})
        self.assertEqual(verdict, "ok")


# ── 발송 누락 감시 — CLI(--mode freshness) 엔드투엔드 ─────────────────────────
class NewsletterFreshnessCLITest(unittest.TestCase):
    """precheck 테스트와 동일 패턴(BrevoSender 클래스 스왑)으로 fake sender 주입."""

    AS_OF = "2026-09-21"           # 임의 고정일 — decide_freshness 는 weekday() 로 계산해 요일 무관

    def _monday(self) -> dt.date:
        d = dt.date.fromisoformat(self.AS_OF)
        return d - dt.timedelta(days=d.weekday())

    def _write_brief(self, data_dir: pathlib.Path, pub: str) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "brief_web_x.json").write_text(
            json.dumps(_minimal(pub, tldr=["헤드라인"]), ensure_ascii=False), encoding="utf-8")

    def _run(self, *, data_dir, api_key, sender_cls=None, as_of=None):
        orig = newsletter.BrevoSender
        if sender_cls is not None:
            newsletter.BrevoSender = sender_cls
        try:
            with tempfile.TemporaryDirectory() as td:
                out = pathlib.Path(td) / "report.json"
                with _env_patch(NEWSLETTER_API_KEY=api_key):
                    rc = newsletter.main([
                        "--mode", "freshness", "--data", str(data_dir),
                        "--as-of", as_of or self.AS_OF, "--output", str(out)])
                report = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
        finally:
            newsletter.BrevoSender = orig
        return rc, report

    def test_ok_exit_0(self):
        pub = self._monday().isoformat()

        class _Sent(newsletter.NewsletterSender):
            def __init__(self, *a, **k):
                pass

            def find_campaign(self, n):
                return {"id": "7", "status": "sent"}

        with tempfile.TemporaryDirectory() as td:
            data_dir = pathlib.Path(td)
            self._write_brief(data_dir, pub)
            rc, report = self._run(data_dir=data_dir, api_key="key-123", sender_cls=_Sent)
        self.assertEqual(rc, 0)
        self.assertEqual(report["verdict"], "ok")
        self.assertEqual(report["latest_publish_date"], pub)
        self.assertEqual(report["campaign_status"], "sent")
        self.assertIsNotNone(report["campaign_name"])
        self.assertIn("checked_at_kst", report)

    def test_not_sent_exit_1(self):
        pub = self._monday().isoformat()

        class _Missing(newsletter.NewsletterSender):
            def __init__(self, *a, **k):
                pass

            def find_campaign(self, n):
                return None

        with tempfile.TemporaryDirectory() as td:
            data_dir = pathlib.Path(td)
            self._write_brief(data_dir, pub)
            rc, report = self._run(data_dir=data_dir, api_key="key-123", sender_cls=_Missing)
        self.assertEqual(rc, 1)
        self.assertEqual(report["verdict"], "not-sent")

    def test_brief_missing_exit_1_skips_api_call(self):
        # brief-missing 은 API 없이 판정돼야 — fake sender 생성 자체를 못하게 막아 확인한다.
        class _Boom(newsletter.NewsletterSender):
            def __init__(self, *a, **k):
                raise AssertionError("brief-missing 인데 Brevo 조회를 시도했다")

        with tempfile.TemporaryDirectory() as td:
            data_dir = pathlib.Path(td)      # 빈 디렉터리 — 브리프 0건
            rc, report = self._run(data_dir=data_dir, api_key="key-123", sender_cls=_Boom)
        self.assertEqual(rc, 1)
        self.assertEqual(report["verdict"], "brief-missing")
        self.assertIsNone(report["campaign_name"])
        self.assertIsNone(report["latest_publish_date"])

    def test_api_error_exit_2_no_message_leak(self):
        pub = self._monday().isoformat()
        secret_detail = "api-key-abcd1234-should-not-leak"

        class _Raising(newsletter.NewsletterSender):
            def __init__(self, *a, **k):
                pass

            def find_campaign(self, n):
                raise RuntimeError(secret_detail)

        with tempfile.TemporaryDirectory() as td:
            data_dir = pathlib.Path(td)
            self._write_brief(data_dir, pub)
            rc, report = self._run(data_dir=data_dir, api_key="key-123", sender_cls=_Raising)
        self.assertEqual(rc, 2)
        self.assertEqual(report["verdict"], "api-error")
        self.assertIn("RuntimeError", report["reason"])
        self.assertNotIn(secret_detail, report["reason"])
        self.assertNotIn(secret_detail, json.dumps(report, ensure_ascii=False))

    def test_api_error_when_key_missing_exit_2(self):
        pub = self._monday().isoformat()
        with tempfile.TemporaryDirectory() as td:
            data_dir = pathlib.Path(td)
            self._write_brief(data_dir, pub)
            rc, report = self._run(data_dir=data_dir, api_key=None)
        self.assertEqual(rc, 2)
        self.assertEqual(report["verdict"], "api-error")


# ── 발송 누락 감시 — 워크플로 텍스트 계약(grm-newsletter-freshness.yml) ────────
class NewsletterFreshnessWorkflowTest(unittest.TestCase):
    """YAML 텍스트 대조 — 스케줄·모드·시크릿·권한·이슈 제목·continue-on-error 존재.
    (YAML 파싱까지는 하지 않는다 — 그건 Task 5 verify 단계 소관.)"""

    WORKFLOW = WEB_DIR.parent / ".github" / "workflows" / "grm-newsletter-freshness.yml"

    @classmethod
    def setUpClass(cls):
        cls.text = cls.WORKFLOW.read_text(encoding="utf-8")

    def test_both_cron_schedules_present(self):
        self.assertIn("'13 11 * * 1'", self.text)     # 월 20:13 KST
        self.assertIn("'13 0 * * 2'", self.text)       # 화 09:13 KST

    def test_runs_freshness_mode(self):
        self.assertIn("--mode freshness", self.text)

    def test_uses_newsletter_api_key_secret(self):
        self.assertIn("secrets.NEWSLETTER_API_KEY", self.text)

    def test_issues_write_permission(self):
        self.assertIn("issues: write", self.text)

    def test_issue_title_present(self):
        self.assertIn("[newsletter-freshness] 이번 주 뉴스레터가 발송되지 않았습니다", self.text)

    def test_monitor_step_continues_on_error(self):
        self.assertIn("continue-on-error: true", self.text)

    def test_monday_hourly_cron_after_publish(self):
        # 11-25 — 월요일 낮 매시간(10:43~19:43 KST) 검사, 기준은 발행 PR 머지 + 유예.
        self.assertIn("'43 1-10 * * 1'", self.text)

    def test_merge_time_lookup_by_publish_branch(self):
        self.assertIn('--head "publish/brief-${LATEST}"', self.text)
        self.assertIn("--merged-at $MERGED_AT", self.text)
        self.assertIn("pull-requests: read", self.text)

    def test_pending_neither_alarms_nor_closes(self):
        self.assertIn("report.verdict === 'pending'", self.text)
        # 종료(복구) 스텝은 exit 0(ok)일 때만 — pending 은 exit 3 이라 닫지 않는다.
        self.assertIn("if: steps.monitor.outcome == 'success'", self.text)


# ── 발행 머지 기준 유예(2026-11-25) — apply_publish_grace ─────────────────────
class NewsletterPublishGraceTest(unittest.TestCase):
    """11-23 재현: 발행 PR 머지 01:17Z, 발송 skipped. 머지 + 2시간이 지나면 경보해야 한다."""

    MERGED = dt.datetime(2026, 11, 23, 1, 17, 9, tzinfo=dt.timezone.utc)

    def _g(self, verdict, *, now, merged_at=MERGED):
        return newsletter.apply_publish_grace(verdict, "r", merged_at=merged_at, now=now)

    def test_within_grace_is_pending(self):
        v, reason = self._g("not-sent", now=self.MERGED + dt.timedelta(minutes=50))
        self.assertEqual(v, "pending")
        self.assertIn("유예", reason)

    def test_after_grace_alarms_on_monday_afternoon(self):
        # 11-23 12:43 KST(03:43Z) 매시간 검사 — 머지 2.4시간 뒤 → not-sent(경보).
        v, _ = self._g("not-sent", now=dt.datetime(2026, 11, 23, 3, 43, tzinfo=dt.timezone.utc))
        self.assertEqual(v, "not-sent")

    def test_unknown_merge_time_quiet_until_20_kst_monday(self):
        v, _ = self._g("not-sent", merged_at=None,
                       now=dt.datetime(2026, 11, 23, 5, 43, tzinfo=dt.timezone.utc))   # 14:43 KST
        self.assertEqual(v, "pending")
        v, _ = self._g("not-sent", merged_at=None,
                       now=dt.datetime(2026, 11, 23, 11, 13, tzinfo=dt.timezone.utc))  # 20:13 KST
        self.assertEqual(v, "not-sent")

    def test_brief_missing_quiet_on_monday_before_publish(self):
        v, _ = self._g("brief-missing", merged_at=None,
                       now=dt.datetime(2026, 11, 23, 1, 43, tzinfo=dt.timezone.utc))   # 10:43 KST
        self.assertEqual(v, "pending")
        # 화요일 아침은 예전대로 경보.
        v, _ = self._g("brief-missing", merged_at=None,
                       now=dt.datetime(2026, 11, 24, 0, 13, tzinfo=dt.timezone.utc))
        self.assertEqual(v, "brief-missing")

    def test_ok_and_api_error_untouched(self):
        now = self.MERGED + dt.timedelta(minutes=5)
        self.assertEqual(self._g("ok", now=now)[0], "ok")
        self.assertEqual(self._g("api-error", now=now)[0], "api-error")

    def test_no_now_keeps_legacy_verdict(self):
        self.assertEqual(self._g("not-sent", now=None)[0], "not-sent")
        self.assertEqual(self._g("brief-missing", now=None)[0], "brief-missing")


class NewsletterFreshnessGraceCLITest(unittest.TestCase):
    """CLI --merged-at/--now 경로 — pending 은 exit 3, 유예가 지나면 exit 1."""

    AS_OF = NewsletterFreshnessCLITest.AS_OF
    _monday = NewsletterFreshnessCLITest._monday
    _write_brief = NewsletterFreshnessCLITest._write_brief

    def _run_grace(self, *, now, merged_at):
        pub = self._monday().isoformat()

        class _Missing(newsletter.NewsletterSender):
            def __init__(self, *a, **k):
                pass

            def find_campaign(self, n):
                return None

        orig = newsletter.BrevoSender
        newsletter.BrevoSender = _Missing
        try:
            with tempfile.TemporaryDirectory() as td:
                data_dir = pathlib.Path(td) / "d"
                self._write_brief(data_dir, pub)
                out = pathlib.Path(td) / "report.json"
                with _env_patch(NEWSLETTER_API_KEY="key-123"):
                    rc = newsletter.main([
                        "--mode", "freshness", "--data", str(data_dir), "--as-of", self.AS_OF,
                        "--now", now, "--merged-at", merged_at, "--output", str(out)])
                report = json.loads(out.read_text(encoding="utf-8"))
        finally:
            newsletter.BrevoSender = orig
        return rc, report

    def test_pending_exit_3(self):
        rc, report = self._run_grace(now="2026-09-21T02:00:00Z", merged_at="2026-09-21T01:30:00Z")
        self.assertEqual(rc, 3)
        self.assertEqual(report["verdict"], "pending")
        self.assertEqual(report["merged_at"], "2026-09-21T01:30:00+00:00")

    def test_after_grace_exit_1(self):
        rc, report = self._run_grace(now="2026-09-21T04:00:00Z", merged_at="2026-09-21T01:30:00Z")
        self.assertEqual(rc, 1)
        self.assertEqual(report["verdict"], "not-sent")


if __name__ == "__main__":
    unittest.main()
