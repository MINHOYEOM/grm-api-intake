"""매일 누락 점검 결과 셋 — 빠짐 없음 / 빠짐 N건 / 확인 못 함 — 과 규칙상 제외(사유별)를 일보에 따로 적는다.

재현: 원천 목록 일부만 받은 날(partial — 독립 목록 실패·쪽 한도·보드 일부 실패)도 놓침이 0 이면 일보에 '전 소스 정상'
한 줄만 남아, 확인 못 한 구간이 '빠짐 없음'으로 읽혔다. 규칙상 제외는 원천 대조 표의 합계 칸에만 있고 사유가 없었다.
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import completeness_daily as cd  # noqa: E402
import source_reconcile as sr  # noqa: E402

DAY = date(2026, 11, 26)


def _src(key, *, partial=False, notes=(), excluded=None, verdict="ok", missed=()):
    return {"key": key, "label": key.upper(), "verdict": verdict, "error": "", "partial": partial,
            "notes": list(notes), "excluded_reasons": dict(excluded or {}),
            "missed": [{"document_id": d, "url": f"https://example.gov/{d}"} for d in missed]}


def _plan(*sources):
    rec = {"run_date": DAY.isoformat(), "sources": list(sources)}
    row = {"measurement_status": "measured", "source_count": 1, "db_count": 1, "unexplained_difference": 0}
    ledger = {"mfds_admin": row, "mfds_recall": row, "incomplete": {"sources": {}}}
    lines = cd.build_lines(DAY, rec, ledger, None, {"day": DAY.isoformat(), "apply": True, "lines": []})
    return cd.plan(DAY, lines, {})


class DailyReportTest(unittest.TestCase):
    def test_all_verified_is_still_one_line(self):
        self.assertEqual(_plan(_src("ema"))["summary"], "2026-11-26 전 소스 정상")

    def test_unverified_is_not_written_as_plain_normal(self):
        res = _plan(_src("ema", partial=True, notes=["EMA 공식 JSON 확인 못 함(RSS 만 대조): 503"]))
        self.assertTrue(res["normal"])                       # 사람 필요(경보)는 아니다
        self.assertIn("확인 못 함 1곳", res["summary"])
        self.assertIn("EMA 공식 JSON 확인 못 함", res["summary"])

    def test_unverified_section_and_not_in_ok_list_when_issue_open(self):
        res = _plan(_src("ema", partial=True, notes=["목록 실패"]), _src("wl", verdict="missed", missed=["wl-1"]))
        self.assertFalse(res["normal"])
        self.assertIn("### 확인 못 함(일부 원천)", res["body"])
        self.assertIn("- EMA · 목록 실패", res["body"])
        ok_line = next(l for l in res["body"].splitlines() if l.startswith("정상 "))
        self.assertNotIn("EMA", ok_line)

    def test_rule_exclusions_counted_by_reason(self):
        res = _plan(_src("who_rss", excluded={"out_of_scope_program": 1, "out_of_scope_program(RSS 밖 목록)": 5}))
        self.assertIn("규칙상 제외: WHO_RSS out_of_scope_program 1, out_of_scope_program(RSS 밖 목록) 5",
                      res["summary"])


class ReconcileReasonsTest(unittest.TestCase):
    def test_ledger_reasons_and_list_rule_exclusions(self):
        spec = sr.SPEC_BY_KEY["who_rss"]
        docs = [sr.SourceDoc("a", published="2026-11-20"), sr.SourceDoc("b", published="2026-11-20"),
                sr.SourceDoc("c", published="2026-11-20")]
        ledger = {"a": sr.LedgerRow(basis="metadata", reason_code="out_of_scope_program"),
                  "b": sr.LedgerRow(basis="metadata", reason_code="out_of_scope_program")}
        out = sr.FetchOutcome(docs=docs, rule_excluded={"out_of_scope_program": 4})
        res = sr.reconcile_source(spec, out, run_date=date(2026, 12, 22), window=(date(2026, 11, 15), DAY),
                                  collected={"WHO::c"}, ledger=ledger)
        self.assertEqual(res.counts["excluded"], 2)
        self.assertEqual(res.excluded_reasons, {"out_of_scope_program": 2,
                                                "out_of_scope_program(RSS 밖 목록)": 4})
        self.assertEqual(res.as_dict()["excluded_reasons"], res.excluded_reasons)

    def test_markdown_marks_partial_and_reasons(self):
        spec = sr.SPEC_BY_KEY["who_rss"]
        win = (date(2026, 11, 15), DAY)
        out = sr.FetchOutcome(docs=[sr.SourceDoc("x", published="2026-11-20")], partial=True,
                              notes=["PQ 뉴스 목록 확인 못 함(RSS 만 대조): timeout"],
                              rule_excluded={"out_of_scope_program": 3})
        rep = sr.build_report(run_date=date(2026, 12, 22), specs=[spec], outcomes={"who_rss": out},
                              windows={"who_rss": win}, collected={"WHO::x"}, store_error="",
                              ledger={"WHO": {}}, ledger_error="")
        md = sr.render_markdown(rep)
        self.assertIn("**확인 못 함(일부)**", md)
        self.assertIn("규칙상 제외(사유별): out_of_scope_program(RSS 밖 목록) 3", md)

if __name__ == "__main__":
    unittest.main()
