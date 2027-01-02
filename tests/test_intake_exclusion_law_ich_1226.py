"""식약처 법령·ICH 수집기가 버린 글을 제외 장부에 남기는지."""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import collect_intake as ci  # noqa: E402
import collect_ich as ich  # noqa: E402
import collect_mfds as mfds  # noqa: E402
import collect_mfds_law as law  # noqa: E402
import intake_exclusion as xl  # noqa: E402


class _Ledger(unittest.TestCase):
    def setUp(self):
        self.led = xl.ExclusionLedger()
        assert self.led.configure("https://x.supabase.co", "K", date(2026, 12, 28))
        p = patch.object(xl, "LEDGER", self.led)
        p.start()
        self.addCleanup(p.stop)

    def rows(self):
        return {d: r for (_s, d), r in self.led._pending.items()}


def _law_fields(title, org="식품의약품안전처", day="20261215"):
    return {"법령일련번호": "777", "법령명한글": title, "공포일자": day, "소관부처명": org,
            "법령상세링크": "/DRF/lawService.do?OC=someone&target=law&MST=777"}


class Law(_Ledger):
    def _item(self, fields, target="law", **kw):
        return law._to_item(target, fields, "q", start=date(2026, 12, 1), end=date(2026, 12, 28), **kw)

    def test_dropped_law_is_recorded(self):
        self.assertIsNone(self._item(_law_fields("식품위생법 시행규칙")))
        row = self.rows()["law-777"]
        self.assertEqual((row["source"], row["reason_code"], row["basis"], row["published_date"], row["title"]),
                         (law.SOURCE_MFDS, "relevance_pending", "metadata", "2026-12-15", "식품위생법 시행규칙"))
        self.assertEqual(row["rule_version"], mfds._exclusion_rule_version())
        self.assertNotIn("someone", row["official_url"], "이용자 ID 는 저장하지 않는다")

    def test_body_basis(self):
        fields = {"행정규칙일련번호": "888", "행정규칙명": "식품등의 표시기준", "발령일자": "20261215",
                  "소관부처명": "식품의약품안전처"}
        for got, basis in ((("표시 기준 본문", "u", ""), "text"), (("", "u", "timeout"), "text_missing")):
            with self.subTest(basis), patch.object(law, "_fetch_body_excerpt", return_value=got), \
                    patch.object(law, "_page_body", return_value=""):
                self.assertIsNone(self._item(fields, target="admrul"))
                self.assertEqual(self.rows()["admrul-888"]["basis"], basis)

    def test_admrul_without_body_is_read_from_the_public_page_or_held(self):
        fields = {"행정규칙일련번호": "888", "행정규칙명": "식품등의 표시기준", "발령일자": "20261215",
                  "소관부처명": "식품의약품안전처"}
        with patch.object(law, "_fetch_body_excerpt", return_value=("", "u", "timeout")):
            with patch.object(law, "_page_body", return_value=""):
                self.assertIsNone(self._item(fields, target="admrul"))
            row = self.rows()["admrul-888"]
            self.assertEqual((row["reason_code"], row["basis"]), (law.HOLD_REASON, "text_missing"))
            with patch.object(law, "_page_body", return_value="[시행 2026] 의약품 제조 및 품질관리기준"):
                item = self._item(fields, target="admrul")
        self.assertIn("의약품 제조", item.body)

    def test_held_admrul_is_seen_again_after_the_window(self):
        fields = {"행정규칙일련번호": "888", "행정규칙명": "의약품 안전에 관한 규정", "발령일자": "20260101",
                  "소관부처명": "식품의약품안전처"}
        self.assertIsNone(self._item(fields, target="admrul"))
        self.led._known[(law.SOURCE_MFDS, "admrul-888")] = xl.KnownEntry("v", law.HOLD_REASON, "text_missing")
        self.assertIsNotNone(self._item(fields, target="admrul"))

    def test_not_our_documents_and_kept_ones_are_not_recorded(self):
        self.assertIsNone(self._item(_law_fields("공중위생관리법", org="보건복지부")))
        self.assertIsNone(self._item(_law_fields("식품위생법 시행규칙", day="20260101")))
        self.assertIsNotNone(self._item(_law_fields("약사법 시행령")))
        self.assertEqual(self.rows(), {})

    def test_food_cosmetic_device_laws_stay_out(self):
        for t in ("식품위생법 시행규칙", "화장품법 시행규칙", "의료기기법 시행규칙", "건강기능식품에 관한 법률",
                  "축산물 위생관리법", "수입식품안전관리 특별법", "체외진단의료기기법", "디지털의료제품법 시행규칙",
                  "식품 중 마약류 성분 기준", "화장품 항암제 원료 기준", "의료기기 디지털치료제 심사"):
            with self.subTest(t):
                self.assertIsNone(self._item(_law_fields(t)))

    def test_pharmacopoeia_and_test_method_terms_1228(self):
        # [2026-12-28] 약전·첨가제·시험방법 검색어를 더했다. 의약품 고시는 들어오고, 같은 낱말의 식품 고시는 여전히 빠진다.
        for t in ("약전", "첨가제", "시험방법"):
            self.assertIn(t, law.LAW_QUERY_TERMS)
        for t in ("대한민국약전", "의약품등의 기준 및 시험방법", "생물학적제제 기준 및 시험방법"):
            with self.subTest(t):
                self.assertIsNotNone(self._item(_law_fields(t)))
        for t in ("식품의 기준 및 규격 시험방법", "식품첨가물의 기준 및 규격"):
            with self.subTest(t):
                self.assertIsNone(self._item(_law_fields(t)))

    def test_title_words_alone_can_never_lift_the_exclusion(self):
        """제외어를 푸는 말은 모두 그 자체로 의약품·GMP 신호다 → 제목 낱말표로 새로 들어오는 글에는 제외어가 없다."""
        for word in mfds.MFDS_KO_RESCUE_TERMS:
            gmp, pharma, *_ = mfds._mfds_signal_counts(word, "")
            self.assertGreater(gmp + pharma, 0, word)


class Ich(_Ledger):
    HTML = ("<a>Home</a><h2>Q12 Lifecycle Management</h2><h2>Q99</h2><h2>E6 Good Clinical Practice</h2>"
            f"<h2>M20 {'long title ' * 20}</h2><p>User login</p>")

    def test_numbered_lines_that_are_dropped_are_recorded(self):
        with patch.object(ich, "_get_html", return_value=self.HTML), \
                patch.object(ich, "PAGE_REQUEST_DELAY_SECONDS", 0):
            items, err = ich._collect_page("quality-guidelines", ich.TYPE_ICH_GUIDELINE, True, date(2026, 12, 28))
        self.assertIsNone(err)
        self.assertEqual([i.raw_payload["section_title"] for i in items], ["Q12 Lifecycle Management"])
        got = {r["title"].split()[0]: r["reason_code"] for r in self.rows().values()}
        self.assertEqual(got, {"Q99": "code_only", "E6": "other_topic_series", "M20": "title_too_long"})

    def test_ledger_reads_ich_so_a_line_that_comes_back_is_released(self):
        self.assertIn(ci.SOURCE_ICH, ci._EXCLUSION_LEDGER_SOURCES)


if __name__ == "__main__":
    unittest.main()
