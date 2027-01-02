# -*- coding: utf-8 -*-
"""국가법령정보센터 API 이용자 ID(OC)가 저장·인계·화면으로 나가지 않는다는 약속."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "web"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import card_scaffold
import collect_mfds_law as law
import grm_queue
import news_page
import news_refresh
from law_links import public_law_links, public_law_links_deep

OC = "test-user"
API = "https://www.law.go.kr/DRF/lawService.do"
ADMRUL = f"{API}?OC={OC}&target=admrul&ID=2100000290170&type=HTML&mobileYn="
LAW = f"{API}?OC={OC}&target=law&MST=293005&type=HTML&mobileYn=&efYd=20261221"
ADMRUL_PUBLIC = "https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000290170"
LAW_PUBLIC = "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=293005&efYd=20261221"


class ConvertTest(unittest.TestCase):
    def test_known_forms_become_public_pages(self):
        for src, want in ((ADMRUL, ADMRUL_PUBLIC), (LAW, LAW_PUBLIC),
                          (ADMRUL.replace("&", "&amp;"), ADMRUL_PUBLIC),
                          (ADMRUL.replace("https://www.law.go.kr", ""), ADMRUL_PUBLIC),
                          (LAW.replace("https://www.", "http://"), LAW_PUBLIC)):
            with self.subTest(src):
                self.assertEqual(public_law_links(src), want)

    def test_unknown_form_only_loses_the_id(self):
        out = public_law_links(f"{API}?target=prec&oc={OC}&ID=7&type=HTML")
        self.assertEqual(out, f"{API}?target=prec&ID=7&type=HTML")

    def test_link_inside_text_and_other_text_untouched(self):
        self.assertEqual(public_law_links(f"시행일자: 20261222\n상세링크: {ADMRUL}\n끝"),
                         f"시행일자: 20261222\n상세링크: {ADMRUL_PUBLIC}\n끝")
        for same in ("", "본문 글", LAW_PUBLIC, "https://www.fda.gov/x?OC=1", "https://www.law.go.kr/법령/약사법"):
            self.assertEqual(public_law_links(same), same)

    def test_deep_and_idempotent(self):
        once = public_law_links_deep({"a": [ADMRUL, 3, None], "b": {"c": LAW}})
        self.assertEqual(once, {"a": [ADMRUL_PUBLIC, 3, None], "b": {"c": LAW_PUBLIC}})
        self.assertEqual(public_law_links_deep(once), once)


class OutletTest(unittest.TestCase):
    """새 수집 → 인계 → 뼈대 → 최근 소식 → 화면. 한 곳이라도 빠지면 값이 다시 샌다."""

    def test_collector_stores_public_link_everywhere(self):
        fields = {"행정규칙일련번호": "2100000290170", "행정규칙명": "의약품 제조 및 품질관리에 관한 규정",
                  "행정규칙종류": "고시", "발령일자": "20261222", "소관부처명": "식품의약품안전처",
                  "행정규칙상세링크": ADMRUL.replace("https://www.law.go.kr", "")}
        original = law.http_get_xml

        def fail(url, **_kw):
            raise RuntimeError(f"GET {url} 실패")

        law.http_get_xml = fail
        page = law._page_body
        law._page_body = lambda _doc: ""   # 공개 화면도 못 읽은 경우(통신 없음)
        try:
            item = law._to_item("admrul", fields, "q", law_go_kr_oc=OC)
        finally:
            law.http_get_xml = original
            law._page_body = page
        self.assertEqual(item.official_url, ADMRUL_PUBLIC)
        self.assertIn(ADMRUL_PUBLIC, item.body)
        self.assertIn("law_go_kr_body_error", item.raw_payload)
        self.assertNotIn(OC, json.dumps([item.body, item.official_url, item.raw_payload], ensure_ascii=False))

    def test_handoff_cleans_rows_already_stored(self):
        record = {"source": "MFDS", "document_id": "admrul-1",
                  "row_json": json.dumps({"official_url": ADMRUL, "body": f"상세링크: {ADMRUL}"}),
                  "raw_json": json.dumps({"행정규칙상세링크": ADMRUL})}
        snap, raw = grm_queue.snapshot_from_raw_signal(record, {}, ["official_url", "body"])
        self.assertEqual(snap["official_url"], ADMRUL_PUBLIC)
        self.assertNotIn(OC, json.dumps([snap, raw], ensure_ascii=False))

    def test_scaffold_links(self):
        info, official, _ = card_scaffold._dual_links("mfds-notice", {"official_url": ADMRUL}, {})
        self.assertEqual((info, official), (ADMRUL_PUBLIC, ADMRUL_PUBLIC))

    def test_news_refresh_and_news_page(self):
        row = {"source": "MFDS", "source_kind": "notice", "published_date": "2026-12-22",
               "title": "고시", "official_url": LAW}
        data, _ = news_refresh.build_snapshot([row], today="2026-12-24", days=30)
        self.assertEqual(data["items"][0]["official_url"], LAW_PUBLIC)
        view = news_page.build_view({"items": [row]}, "ko")
        self.assertEqual(view["weeks"][0]["items"][0]["url"], LAW_PUBLIC)

    def test_rendered_card_link(self):
        import render
        self.assertEqual(render._safe_url(ADMRUL), ADMRUL_PUBLIC)
        self.assertEqual(render._safe_url("https://www.fda.gov/x"), "https://www.fda.gov/x")


if __name__ == "__main__":
    unittest.main()
