# -*- coding: utf-8 -*-
"""hc_inspection_migration_check — DHPID 중단·복구 판정 규칙을 잠근다(네트워크 0).

2026-12-15 실측 상태(공식 안내 페이지에 중단 공지 · GMP 링크는 옛 주소 그대로 · 그 주소는
무응답)를 대역으로 재현하고, 복구 신호(공지 해제 · GMP 주소 응답 · 링크 변경)를 하나씩 켰을 때
판정이 어떻게 바뀌는지 본다. ★읽기 실패·문구 변경을 "복구"로 읽지 않는 것이 핵심이다.
"""
import os
import sys
import unittest

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hc_inspection_migration_check as mod

PAGE = mod.NOTICE_PAGE
GMP = mod.EXPECTED_GMP_URL
DSO = "https://drug-inspection-results.canada.ca/dso/en/search"

NOTICE = (
    '<div class="alert alert-warning"><h2 class="h3">Website outages</h2>'
    '<p>Due to cybersecurity concerns, the Drug Health Products Inspection Database (DHPID) is '
    'temporarily offline while work is underway to restore service securely.</p></div>'
)


def _button(href, text):
    return ('<div class="col-md-4 col-sm-6"><p><a class="btn btn-lg btn-primary btn-block '
            f'text-center" href="{href}">{text}</a></p></div>')


def page(*, notice=NOTICE, gmp_href=GMP, gmp_text="Drug inspections and establishment licences",
         extra=""):
    """공식 안내 페이지 대역 — 실측 구조(머리 메뉴 · main 안 공지 · 버튼 줄)를 줄여 옮겼다."""
    buttons = (_button(gmp_href, gmp_text) if gmp_href else "") + \
        _button("https://www.drug-inspections.canada.ca/gcp/index-en.html",
                "Clinical trial inspections<br>\n      &nbsp; ") + \
        _button(DSO, "Donor sperm and ova inspections<br>\n      &nbsp; ")
    return (
        # 머리 메뉴의 낱말은 본문이 아니다 — "offline" 이 여기 있어도 공지로 세지 않는다.
        '<html><header><a href="/en/services.html">Offline services</a></header>'
        '<main property="mainContentOfPage"><h1>The drug and health products inspections '
        f'database (DHPID)</h1>{notice}<div class="row">{buttons}</div>{extra}'
        '<h2>On this page</h2><a href="/gmp/whatever.html">canada.ca 자기 경로</a></main>'
        '<footer>Contact us</footer></html>'
    )


class _Resp:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text


class _Fake:
    """url → _Resp 또는 예외. 기본: 2026-12-15 실측 상태."""

    def __init__(self, **over):
        self.routes = {
            PAGE: _Resp(200, page()),
            GMP: requests.exceptions.ReadTimeout("Read timed out. (read timeout=20)"),
        }
        self.routes.update(over)
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        r = self.routes[url]
        if isinstance(r, Exception):
            raise r
        return r


class TestVerdict(unittest.TestCase):
    def test_current_state_is_outage_and_quiet(self):
        r = mod.check(http_get=_Fake())
        self.assertEqual(r["verdict"], mod.VERDICT_OUTAGE)
        self.assertFalse(r["notify"])
        self.assertEqual(r["notice"], mod.NOTICE_PRESENT)
        self.assertIn("temporarily offline", r["notice_detail"])
        self.assertEqual(r["gmp_link"], GMP)
        self.assertFalse(r["gmp_link_changed"])
        self.assertFalse(r["gmp_responding"])
        self.assertIn("ReadTimeout", r["gmp_error"])
        self.assertEqual(r["reasons"], [])

    def test_notice_gone_and_gmp_answers_is_restored(self):
        r = mod.check(http_get=_Fake(**{PAGE: _Resp(200, page(notice="")), GMP: _Resp(200, "<html>")}))
        self.assertEqual(r["verdict"], mod.VERDICT_RESTORED)
        self.assertTrue(r["notify"])

    def test_restored_on_a_new_address_is_restored_moved(self):
        new = "https://drug-inspection-results.canada.ca/gmp/en/search"
        r = mod.check(http_get=_Fake(**{
            PAGE: _Resp(200, page(notice="", gmp_href=new)), new: _Resp(200, "<html>")}))
        self.assertEqual(r["verdict"], mod.VERDICT_RESTORED_MOVED)
        self.assertTrue(r["notify"])
        self.assertTrue(r["gmp_link_changed"])
        self.assertTrue(r["gmp_host_changed"])
        self.assertEqual(r["gmp_probe_url"], new)
        self.assertTrue(any(new in x for x in r["reasons"]))

    def test_same_host_new_path_counts_as_changed_link(self):
        new = "https://www.drug-inspections.canada.ca/gmp/en/search"
        r = mod.check(http_get=_Fake(**{
            PAGE: _Resp(200, page(notice="", gmp_href=new)), new: _Resp(200, "<html>")}))
        self.assertEqual(r["verdict"], mod.VERDICT_RESTORED_MOVED)
        self.assertFalse(r["gmp_host_changed"])

    def test_link_changed_while_notice_remains_is_surfaced(self):
        # 공지는 그대로인데 링크만 바뀌었다 — 복구는 아니지만 사람이 알아야 한다.
        new = "https://drug-inspection-results.canada.ca/gmp/en/search"
        r = mod.check(http_get=_Fake(**{
            PAGE: _Resp(200, page(gmp_href=new)),
            new: requests.exceptions.ConnectTimeout("timed out")}))
        self.assertEqual(r["verdict"], mod.VERDICT_NEEDS_REVIEW)
        self.assertTrue(r["notify"])

    def test_gmp_answers_while_notice_remains_needs_review(self):
        r = mod.check(http_get=_Fake(**{GMP: _Resp(200, "<html>")}))
        self.assertEqual(r["verdict"], mod.VERDICT_NEEDS_REVIEW)
        self.assertTrue(any("공지가 남아" in x for x in r["reasons"]))

    def test_notice_gone_but_gmp_silent_is_not_restored(self):
        r = mod.check(http_get=_Fake(**{PAGE: _Resp(200, page(notice=""))}))
        self.assertEqual(r["verdict"], mod.VERDICT_NEEDS_REVIEW)
        self.assertNotIn(r["verdict"], (mod.VERDICT_RESTORED, mod.VERDICT_RESTORED_MOVED))

    def test_maintenance_503_under_notice_is_still_outage(self):
        r = mod.check(http_get=_Fake(**{GMP: _Resp(503, "maintenance")}))
        self.assertEqual(r["verdict"], mod.VERDICT_OUTAGE)

    def test_cert_failure_means_server_answered_and_needs_review(self):
        r = mod.check(http_get=_Fake(**{GMP: requests.exceptions.SSLError(
            "SSLCertVerificationError CERTIFICATE_VERIFY_FAILED")}))
        self.assertEqual(r["verdict"], mod.VERDICT_NEEDS_REVIEW)


class TestReadFailureIsNotRecovery(unittest.TestCase):
    """읽기 실패 ≠ 공지 해제. GMP 주소가 응답해도 페이지를 못 읽었으면 단정하지 않는다."""

    def _unknown(self, page_route):
        r = mod.check(http_get=_Fake(**{PAGE: page_route, GMP: _Resp(200, "<html>")}))
        self.assertEqual(r["verdict"], mod.VERDICT_UNKNOWN)
        self.assertFalse(r["notify"])
        self.assertEqual(r["notice"], mod.NOTICE_UNREADABLE)
        self.assertTrue(r["reasons"])
        return r

    def test_connection_failure(self):
        self._unknown(requests.exceptions.ConnectionError("reset"))

    def test_http_error(self):
        for status in (403, 404, 500, 503):
            self._unknown(_Resp(status, page(notice="")))

    def test_200_that_is_not_the_dhpid_page(self):
        # 차단·오류 페이지가 200 으로 오는 경우 — 공지가 "없는" 것이 아니라 못 읽은 것이다.
        self._unknown(_Resp(200, "<html><main><h1>Access Denied</h1></main></html>"))
        self._unknown(_Resp(200, ""))


class TestNoticeWording(unittest.TestCase):
    def test_reworded_notices_still_count_as_present(self):
        for wording in (
            "<p>The database remains offline.</p>",
            "<h2>Service outage</h2><p>We are working on it.</p>",
            "<p>The DHPID is currently unavailable.</p>",
            "<p>Work continues following a cyber security incident.</p>",
            "<p>We are working to restore service.</p>",
        ):
            state, _ = mod.notice_state(200, page(notice=wording))
            self.assertEqual(state, mod.NOTICE_PRESENT, wording)

    def test_reworded_notice_with_silent_gmp_stays_outage(self):
        r = mod.check(http_get=_Fake(**{
            PAGE: _Resp(200, page(notice="<p>The DHPID is currently unavailable.</p>"))}))
        self.assertEqual(r["verdict"], mod.VERDICT_OUTAGE)

    def test_words_outside_main_are_not_a_notice(self):
        # 대역의 머리 메뉴에 "Offline services" 가 있다 — 본문만 본다.
        state, _ = mod.notice_state(200, page(notice=""))
        self.assertEqual(state, mod.NOTICE_ABSENT)


class TestGmpLink(unittest.TestCase):
    def test_found_by_button_text(self):
        self.assertEqual(mod.find_gmp_link(page()), GMP)

    def test_donor_sperm_and_ova_link_is_not_gmp(self):
        # 옛 오판의 뿌리 — drug-inspection-results/dso 는 정자·난자 기증 실사다.
        self.assertNotEqual(mod.find_gmp_link(page()), DSO)
        self.assertEqual(mod.find_gmp_link(page(gmp_href="")), "")

    def test_falls_back_to_gmp_path_when_text_changes(self):
        self.assertEqual(mod.find_gmp_link(page(gmp_text="Drug GMP inspections")), GMP)

    def test_canada_ca_own_gmp_path_is_not_the_database(self):
        html = page(gmp_href="", extra='<a href="https://www.canada.ca/en/gmp/guide.html">g</a>')
        self.assertEqual(mod.find_gmp_link(html), "")

    def test_missing_link_needs_review_and_probes_collector_address(self):
        fake = _Fake(**{PAGE: _Resp(200, page(gmp_href=""))})
        r = mod.check(http_get=fake)
        self.assertEqual(r["verdict"], mod.VERDICT_NEEDS_REVIEW)
        self.assertEqual(r["gmp_probe_url"], GMP)

    def test_missing_link_is_never_restored(self):
        r = mod.check(http_get=_Fake(**{
            PAGE: _Resp(200, page(notice="", gmp_href="")), GMP: _Resp(200, "<html>")}))
        self.assertEqual(r["verdict"], mod.VERDICT_NEEDS_REVIEW)


class TestContract(unittest.TestCase):
    def test_collector_host_matches_the_collector(self):
        import collect_hc_inspection_backfill as collector
        self.assertEqual(mod.COLLECTOR_HOST, collector.HC_HOST)

    def test_no_request_ever_disables_verification(self):
        fake = _Fake()
        mod.check(http_get=fake)
        self.assertTrue(fake.calls)
        self.assertTrue(all(kw.get("verify", True) is not False for _, kw in fake.calls))

    def test_old_migration_premise_is_gone(self):
        # "새 도메인에 GMP 가 생기면" 을 기다리던 판정·탐침은 돌아오면 안 된다.
        for name in ("VERDICT_MIGRATING", "VERDICT_GMP_MIGRATED", "NEW_GMP_CANDIDATES", "NEW_HOST"):
            self.assertFalse(hasattr(mod, name), name)

    def test_workflow_speaks_the_new_verdicts(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, ".github", "workflows", "grm-hc-inspection-backfill.yml"),
                  encoding="utf-8") as fh:
            wf = fh.read()
        for gone in ("migrating", "gmp_migrated", "GMP 미이전", "원천 이전", "새 도메인 감지"):
            self.assertNotIn(gone, wf, gone)
        self.assertIn("원천 중단(보건부 공지, 외부)", wf)
        self.assertIn("from_date=2026-09-01", wf)
        self.assertIn("verdict === 'outage'", wf)


if __name__ == "__main__":
    unittest.main()
