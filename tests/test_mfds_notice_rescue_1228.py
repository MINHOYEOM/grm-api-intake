"""공고·공지·보도자료 보드의 제목 말 올림(_notice_title_rescue) 표적 시험.

90일 실측 341건(tests/fixtures/mfds_notice_boards_90d_1228.json, 공개 RSS 제목·본문)에서
정확히 4건만 Pending → Possible 로 올라가고, 의료기기 가이드라인·교육 소식은 올라가지 않는다.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_mfds as cm  # noqa: E402

ROWS = json.loads((ROOT / "tests" / "fixtures" / "mfds_notice_boards_90d_1228.json").read_text(encoding="utf-8"))
TYPES = dict(cm.MFDS_NOTICE_BOARDS)
THREE = [r for r in ROWS if r["board"] in TYPES]


def _judge(r):
    rel = cm._mfds_relevance(r["title"], r["rss_body"])
    return rel, cm._notice_title_rescue(TYPES[r["board"]], r["title"], rel)


class Rescue(unittest.TestCase):
    def test_sample_is_the_341_rows(self):
        self.assertEqual(len(THREE), 341)

    def test_exactly_four_lifted(self):
        lifted = sorted((r["board"], r["seq"]) for r in THREE
                        if not cm._notice_board_title_exclusion(r["title"]) and _judge(r)[0] != _judge(r)[1])
        self.assertEqual(lifted, [("ntc0004", "16376"), ("ntc0004", "16393"),
                                  ("ntc0021", "50488"), ("ntc0021", "50630")])

    def test_device_guideline_and_training_news_stay_out(self):
        for seq in ("50549", "50477", "50389", "50516", "50500"):     # 의료기기 가이드라인 2, ICH 교육 1, 교육 소식 2
            r = next(x for x in THREE if x["seq"] == seq)
            with self.subTest(seq):
                self.assertEqual(_judge(r), ("Pending", "Pending"))

    def test_rare_member_notices_never_stay_pending_with_empty_body(self):
        # 90일 안에 없던, 회원 기능의 핵심 공고. RSS 본문이 비어도 Pending 으로 빠지지 않는다.
        # 앞 다섯은 재평가 자료(2026-164·491·494·526·527)의 실제 제목.
        titles = [
            "2026년도 의약품동등성 재평가 실시 변경 공고", "의약품 재평가 실시 공고",
            "의약품(한약(생약)제제) 동등성 재평가 실시 공고", "2027년도 의약품동등성 재평가 실시 공고",
            "의약품 재평가 결과 공시", "2026년 의약품 재평가 실시 공고",
            "의약품 첨가제 기준 변경 안내", "의약품 부형제 기준 변경 안내", "원료의약품 규격 변경 안내",
            "의약품 불순물(니트로사민) 관련 안내", "니트로사민류 불순물 관련 의약품 안내",
            "대한민국약전 개정 고시", "대한민국약전 일부개정 고시(안) 행정예고",
            "의약품 허가사항 변경지시", "의약품 허가사항 변경지시(안) 의견조회",
            "의약품 회수 공고", "의약품 회수·폐기 명령",
            "대조약 선정 공고", "대조약 변경 공고", "생물학적동등성시험 대조약 선정·변경 공고",
        ]
        for t in titles:
            with self.subTest(t):
                self.assertFalse(cm._notice_board_title_exclusion(t))
                rel = cm._mfds_relevance(t, "")
                self.assertNotEqual(cm._notice_title_rescue(cm.TYPE_PUBLIC_NOTICE, t, rel), "Pending")

    def test_other_domains_are_not_lifted(self):
        for t in ("의료기기 재평가 실시 공고", "건강기능식품 재평가 결과 공시", "건강기능식품 기능성 원료 재평가 공고",
                  "대조군 설정 안내", "의료기기 대조 시험 변경 안내"):
            with self.subTest(t):
                self.assertEqual(cm._notice_title_rescue(cm.TYPE_PUBLIC_NOTICE, t, cm._mfds_relevance(t, "")), "Pending")
        for t in ("국가백신센터 채용 공고", "식품 회수 공고", "화장품 회수 공고", "의료기기 회수 공고", "식품첨가물 기준 변경"):
            with self.subTest(t):
                self.assertTrue(cm._notice_board_title_exclusion(t))   # 제외 어휘가 먼저 막는다

    def test_only_pending_on_notice_boards(self):
        t = "생물학적동등성 인정품목 공고(2026년 9월)"
        self.assertEqual(cm._notice_title_rescue(cm.TYPE_PUBLIC_NOTICE, t, "Pending"), "Possible")
        self.assertEqual(cm._notice_title_rescue(cm.TYPE_PUBLIC_NOTICE, t, "Likely"), "Likely")
        for other in {t2 for _b, t2 in cm.MFDS_RSS_BOARDS}:
            self.assertEqual(cm._notice_title_rescue(other, t, "Pending"), "Pending", other)

    def test_lifted_items_reach_build_item(self):
        it = cm._build_item(brd_id="ntc0004", type_or_class=cm.TYPE_PUBLIC_NOTICE,
                            feed_url="https://www.mfds.go.kr/www/rss/brd.do?brdId=ntc0004",
                            title="생물학적동등성 인정품목 공고(2026년 9월)",
                            link="https://www.mfds.go.kr/brd/m_76/view.do?seq=16393",
                            date_iso="2026-11-20", body="", raw={})
        self.assertEqual(it.qa_relevance, "Possible")


if __name__ == "__main__":
    unittest.main()
