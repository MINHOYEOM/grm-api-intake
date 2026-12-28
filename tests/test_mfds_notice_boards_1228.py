"""식약처 공고·공지·보도자료 보드(기본 꺼짐)와 제목 거름 — 거른 글은 제외 장부에 까닭과 함께 남는다."""
from __future__ import annotations

import os
import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import collect_mfds as mfds  # noqa: E402
import intake_exclusion as xl  # noqa: E402
import source_reconcile as sr  # noqa: E402

# 2026-09-29~12-28 실제 게시글 제목(읽기만 해서 모은 표본)
KEEP = [
    "의약품 재평가 실시 공고",
    "의약품(한약(생약)제제) 동등성 재평가 실시 공고",
    "2026년 12월 대조약 선정 및 변경을 위한 의견조회",
    "국가출하승인 의약품의 시료량, 처리기간 및 검정항목 공고(식품의약품안전처 공고 제 2026-524호)",
    "의약품 제조시설의 식품첨가물 제조가공시설 이용 지정(제2026-485호)",
    "[보도참고] 식약처, 무균의약품 GMP 이행지원 가이드라인 2종 제정",
    "[보도참고] 식약처, 의약외품 생리대 원료 심사 사례집 및 체크리스트 발간",
    "[보도참고자료] 디지털의료기기·디지털융합의약품 현장 중심 정책 간담회 개최",
    "임시마약류 지정 공고",
]
DROP = {
    "의료기기 GMP 심사원 교육ㆍ훈련기관 지정 공고": "notice_other_domain",
    "2026년도 화장품 CGMP 온라인 설명회": "notice_other_domain",
    "2026년 제4차 HACCP 발전협의 행사 개최 알림": "notice_other_domain",
    "유전자변형 콩 COR-23134-4 등 4건 안전성심사 결과 보고서(안)에 관한 공개의견수렴": "notice_other_domain",
    "[보도참고] 의료기기 품목 및 품목별 등급에 관한 규정 개정안 행정예고": "notice_other_domain",
    "2027년 제2차 용역연구개발과제 주관연구기관 공모 공고": "notice_offtopic",
    "백신안전기술지원센터 제3차 기간제 직원 채용 공고": "notice_offtopic",
    "[보도참고] 식품의약품안전평가원, 고려대학교의료원과 업무협약(MOU) 체결": "notice_offtopic",
}


def _rss(*titles: str) -> ET.Element:
    items = "".join(
        f"<item><title>{t}</title><link>https://www.mfds.go.kr/brd/m_76/view.do?seq={1000 + i}</link>"
        f"<pubDate>Mon, 21 Dec 2026 01:00:00 GMT</pubDate><description>본문</description></item>"
        for i, t in enumerate(titles))
    return ET.fromstring(f"<rss version='2.0'><channel>{items}</channel></rss>")


class TitleGate(unittest.TestCase):
    def test_pharma_posts_pass(self):
        for t in KEEP:
            with self.subTest(t):
                self.assertEqual(mfds._notice_board_title_exclusion(t), "")

    def test_other_domains_and_offtopic_are_dropped_with_reason(self):
        for t, reason in DROP.items():
            with self.subTest(t):
                self.assertEqual(mfds._notice_board_title_exclusion(t), reason)


class Boards(unittest.TestCase):
    def test_off_by_default(self):
        with patch.dict(os.environ, {"ENABLE_MFDS_NOTICE_BOARDS": "", "MFDS_RSS_BOARD_IDS": "",
                                     "MFDS_RSS_BOARD_MODE": "all"}):
            ids = [b for b, _t in mfds._configured_rss_boards()]
        self.assertNotIn("ntc0004", ids)
        self.assertEqual(ids, [b for b, _t in mfds.MFDS_RSS_BOARDS])

    def test_flag_on_adds_three_boards(self):
        with patch.dict(os.environ, {"ENABLE_MFDS_NOTICE_BOARDS": "true", "MFDS_RSS_BOARD_IDS": "",
                                     "MFDS_RSS_BOARD_MODE": "all"}):
            got = dict(mfds._configured_rss_boards())
        self.assertEqual(got["ntc0004"], mfds.TYPE_PUBLIC_NOTICE)
        self.assertEqual(got["ntc0003"], mfds.TYPE_ANNOUNCEMENT)
        self.assertEqual(got["ntc0021"], mfds.TYPE_PRESS_RELEASE)

    def test_new_types_stay_out_of_library_and_regulation_branch(self):
        import library_staging_build as lib
        for t in mfds._MFDS_NOTICE_TYPES:
            self.assertNotIn(t, lib.MFDS_TYPES)
            for word in ("regulation", "notice-final", "legislative", "safety"):
                self.assertNotIn(word, t)

    def test_reconciler_knows_list_pages(self):
        for b, path in (("ntc0004", "m_76"), ("ntc0003", "m_74"), ("ntc0021", "m_99")):
            self.assertEqual(sr.MFDS_BOARD_LIST_PATHS[b], path)


class Ledger(unittest.TestCase):
    def setUp(self):
        self.led = xl.ExclusionLedger()
        assert self.led.configure("https://x.supabase.co", "K", date(2026, 12, 28))
        p = patch.object(xl, "LEDGER", self.led)
        p.start()
        self.addCleanup(p.stop)

    def test_dropped_post_is_kept_in_ledger_with_reason(self):
        root = _rss("의약품 재평가 실시 공고", "의료기기 GMP 심사원 교육ㆍ훈련기관 지정 공고")
        with patch.object(mfds, "http_get_xml", return_value=root):
            items = mfds._collect_rss_feed(mfds.TYPE_PUBLIC_NOTICE, "ntc0004",
                                           date(2026, 12, 14), date(2026, 12, 28))
        self.assertEqual([i.headline for i in items], ["의약품 재평가 실시 공고"])
        rows = {d: r for (_s, d), r in self.led._pending.items()}
        self.assertEqual(rows["ntc0004-1001"]["reason_code"], "notice_other_domain")
        self.assertEqual(rows["ntc0004-1001"]["rule_version"], mfds._notice_rule_version())
        self.assertNotIn("ntc0004-1000", rows)

    def test_existing_boards_untouched_by_title_gate(self):
        # 기존 보드(고시전문 등)는 제목 거름을 거치지 않는다.
        root = _rss("화장품 안전기준 등에 관한 규정 및 의약품 표시 기준")
        with patch.object(mfds, "http_get_xml", return_value=root):
            items = mfds._collect_rss_feed(mfds.TYPE_NOTICE_FINAL, "data0005",
                                           date(2026, 12, 14), date(2026, 12, 28))
        self.assertEqual(len(items), 1)


if __name__ == "__main__":
    unittest.main()
