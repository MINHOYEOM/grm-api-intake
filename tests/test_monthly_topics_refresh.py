#!/usr/bin/env python3
"""월간 주제 모음 스냅샷 갱신기(monthly_topics_refresh.py) — 공개 게이트·완성된 달만·영어 전용·0행/감소 게이트."""
from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import date

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))
import monthly_topics_refresh as R  # noqa: E402


def row(i, d, *, en=True, text="Aseptic filling was deficient.", clauses=(("21 CFR 211.113", 0.9),),
        url="https://www.fda.gov/media/1/download"):
    return {"finding_id": f"finding-{i}", "document_id": f"doc-{i}", "agency": "FDA", "source": "FDA 483",
            "firm_name": f"Firm {i}", "site_country": "India", "published_date": d, "finding_text": text,
            "original_is_english": en, "category_code": "aseptic_sterility_assurance", "evidence_url": url,
            "finding_clause": [{"citation_key": k, "confidence": c} for k, c in clauses]}


class BuildSnapshotTest(unittest.TestCase):
    TODAY = date(2026, 12, 11)

    def snap(self, rows):
        return R.build_snapshot({"aseptic-processing": rows}, self.TODAY)

    def months(self, snap):
        return snap["topics"]["aseptic-processing"]["months"]

    def test_only_complete_months(self):
        s = self.snap([row(1, "2026-11-30"), row(2, "2026-12-01"), row(3, "2026-12-09")])
        self.assertEqual(s["through"], "2026-11")
        self.assertEqual(list(self.months(s)), ["2026-11"])

    def test_january_rolls_back_to_december(self):
        s = R.build_snapshot({"aseptic-processing": [row(1, "2026-12-31")]}, date(2027, 1, 5))
        self.assertEqual(s["through"], "2026-12")

    def test_non_english_counted_not_stored(self):
        m = self.months(self.snap([row(1, "2026-11-02"), row(2, "2026-11-03", en=False, text="무균 공정")]))["2026-11"]
        self.assertEqual((len(m["rows"]), m["non_english"]), (1, 1))
        self.assertNotIn("무균", str(m["rows"]))

    def test_low_confidence_clause_dropped_and_text_not_truncated(self):
        long = "Sterile " + "x" * 5000
        m = self.months(self.snap([row(1, "2026-11-02", text=long,
                                       clauses=(("21 CFR 211.113", 0.9), ("21 USC 351", 0.5)))]))["2026-11"]
        self.assertEqual(m["rows"][0]["cl"], ["21 CFR 211.113"])
        self.assertEqual(m["rows"][0]["text"], long)

    def test_rows_without_text_or_source_link_dropped(self):
        m = self.months(self.snap([row(1, "2026-11-02"), row(2, "2026-11-02", text="  "),
                                   row(3, "2026-11-02", url="javascript:alert(1)")]))["2026-11"]
        self.assertEqual([r["id"] for r in m["rows"]], ["finding-1"])

    def test_fetch_paginates_and_sends_public_filters(self):
        calls = []

        class Resp:
            def __init__(self, data): self.status_code, self._d = 200, data
            def json(self): return self._d

        class Http:
            def get(self, url, params, headers, timeout):
                calls.append(params)
                return Resp([row(1, "2026-11-02"), row(2, "2026-11-03")] if params["offset"] == "0" else [row(3, "2026-11-04")])

        rows = R.fetch_rows("https://x.supabase.co", "k", ("aseptic_sterility_assurance",), "2025-12-01", "2026-12-01",
                            http=Http(), page_size=2)
        self.assertEqual(len(rows), 3)
        self.assertEqual(calls[0]["scope_status"], "eq.ok")
        self.assertEqual(calls[0]["review_status"], "eq.accepted")
        self.assertEqual(calls[0]["and"], "(published_date.gte.2025-12-01,published_date.lt.2026-12-01)")

    def test_db_window_equals_snapshot_window(self):
        # DB 에서 덜 읽어도 결과가 같아야 한다 — 첫날이 롤링 창의 첫 달과 어긋나면 한 달이 통째로 빠진다.
        for today in (self.TODAY, date(2027, 1, 5), date(2028, 2, 29)):
            start = R.window_start(today)
            self.assertEqual(start, R.page.window_floor(R.previous_month(today)) + "-01")
            snap = R.build_snapshot({"aseptic-processing": [row(1, start)]}, today)
            self.assertEqual(list(self.months(snap)), [start[:7]])

    def test_gate_zero_rows_and_big_drop(self):
        empty = self.snap([])
        with self.assertRaises(R.SnapshotError):
            R.gate(empty, None, 20)
        old = self.snap([row(i, "2026-11-02") for i in range(10)])
        new = self.snap([row(i, "2026-11-02") for i in range(7)])
        with self.assertRaises(R.SnapshotError):
            R.gate(new, old, 20)
        R.gate(self.snap([row(i, "2026-11-02") for i in range(9)]), old, 20)

    def test_window_constant_limits_snapshot(self):
        import monthly_topics_page as page
        rows = [row(i, f"{y}-{m:02d}-02") for i, (y, m) in enumerate(
            [(2025, 10), (2025, 11), (2025, 12)] + [(2026, k) for k in range(1, 12)])]
        months = list(self.months(self.snap(rows)))   # today 2026-12-11 -> through 2026-11
        self.assertEqual(len(months), page.WINDOW_MONTHS)
        self.assertEqual(months[0], page.window_floor("2026-11"))
        self.assertEqual(months[-1], "2026-11")
        self.assertNotIn("2025-11", months)

    def test_oldest_month_drops_when_new_month_arrives(self):
        rows = [row(i, f"2025-12-0{i}") for i in range(1, 4)] + [row(10, "2026-11-02"), row(11, "2026-12-02")]
        before = self.months(R.build_snapshot({"aseptic-processing": rows}, date(2026, 12, 11)))
        self.assertIn("2025-12", before)
        after = self.months(R.build_snapshot({"aseptic-processing": rows}, date(2027, 1, 11)))
        self.assertNotIn("2025-12", after)
        self.assertIn("2026-12", after)

    def test_gate_ignores_month_rolling_out_of_window(self):
        old = R.build_snapshot({"aseptic-processing": [row(i, "2025-12-02") for i in range(10)]
                                + [row(50, "2026-11-02")]}, date(2026, 12, 11))
        new = R.build_snapshot({"aseptic-processing": [row(i, "2025-12-02") for i in range(10)]
                                + [row(50, "2026-11-02"), row(51, "2026-12-02")]}, date(2027, 1, 11))
        self.assertNotIn("2025-12", self.months(new))
        R.gate(new, old, 20)   # 2025-12 이 사라졌지만 창 이탈이므로 통과
        # 창 안의 달이 줄면 여전히 막는다
        old2 = self.snap([row(i, "2026-11-02") for i in range(10)])
        with self.assertRaises(R.SnapshotError):
            R.gate(self.snap([row(i, "2026-11-02") for i in range(5)]), old2, 20)

    def test_output_is_deterministic(self):
        rows = [row(2, "2026-11-03"), row(1, "2026-11-02")]
        self.assertEqual(R.dumps(self.snap(rows)), R.dumps(self.snap(list(reversed(rows)))))


if __name__ == "__main__":
    unittest.main()
