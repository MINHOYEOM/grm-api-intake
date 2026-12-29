"""[2026-12-28] 이미 저장된 식약처 실사에는 정기 수집이 새 지적을 넣지 않는다.

수집기가 지적 표를 더 잘 읽게 되면 기간 안의 저장 문서가 새 표로 다시 읽힌다. 그때 뭉친 옛 1건 옆에 새 줄이 들어가면 안 된다."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import findings_store  # noqa: E402
import findings_supabase_append as fsa  # noqa: E402
import raw_update as ru  # noqa: E402
from collect_intake import IntakeItem  # noqa: E402

AT = datetime(2026, 12, 28, tzinfo=timezone.utc)
TEXT = "평가 결과: 지적(보완)사항 있음\n시설장비\n기타\n작업소 청정도 관리 절차가 미흡함\n시험실\n기타\n시험 기록 관리 절차가 미흡함"
ROWS = [{"area": "시설장비", "classification": "기타", "legal_basis": "[별표1] 제2.1", "summary": "작업소 청정도 관리 절차가 미흡함"},
        {"area": "시험실", "classification": "기타", "legal_basis": "[별표1] 제7.1", "summary": "시험 기록 관리 절차가 미흡함"}]


def raw(rows=None, text=TEXT):
    out = {"manufacturer": "가상제약", "attachment_text": text, "attachment_deficiency_assessment": "present",
           "attachment_deficiency_excerpt": " ".join(text.split()),
           "gmp_deficiency_table_status": "extracted" if rows else "gate-degraded"}
    return {**out, "gmp_deficiencies": rows} if rows else out


def item(payload):
    return IntakeItem(source="MFDS", document_id="gmpinspect-X1", date_iso="2026-12-23", headline="[GMP실사] 가상제약",
                      official_url="https://nedrug.mfds.go.kr/", type_or_class="gmp-inspection", firm="가상제약", body="",
                      api_query="", qa_relevance="Likely", osd_relevance="N/A", source_type="Official Scrape",
                      signal_tier="Tier 3", raw_payload=payload, source_url="https://nedrug.mfds.go.kr/x", language="KO")


def row(payload):
    return findings_store.raw_signal_from_intake_item(item(payload), collected_at=AT)


class Resp:
    status_code = 200

    def __init__(self, rows):
        self.rows = rows

    def json(self):
        return self.rows


class DailyUpdateTest(unittest.TestCase):
    def run_daily(self, stored, today):
        kept, applied, inserted = row(stored), [], []
        live = ru.fe.findings_from_raw_signal(kept)
        self.assertTrue(live)

        def get(url, **_k):
            return Resp([kept] if url.endswith("raw_signals") else live)

        def apply_fn(_b, _k, **kw):
            applied.append(json.loads(kw["record"]["raw_json"]))
            return {"status": "applied"}

        def append_fn(_b, _k, rows):
            inserted.extend(rows)
            return len(rows), 0, False, []
        summary, _ = ru.apply_updates("https://x.supabase.co", "k", [item(today)], collected_at=AT, get=get, apply_fn=apply_fn,
                                      sync_fn=lambda *_a: None, append_fn=append_fn, changed_by="t")
        return summary, applied, inserted

    def test_the_new_table_really_has_more_findings(self):
        self.assertEqual((len(ru.fe.findings_from_raw_signal(row(raw()))), len(ru.fe.findings_from_raw_signal(row(raw(ROWS))))), (1, 2))

    def test_blob_document_read_better_is_left_alone(self):
        summary, applied, inserted = self.run_daily(raw(), raw(ROWS))
        self.assertEqual((applied, inserted), ([], []))
        self.assertEqual(summary["observations_held"], [{"document_id": "gmpinspect-X1", "observations": [0, 2], "reason": "same_body"}])

    def test_table_with_more_rows_is_left_alone(self):
        _summary, applied, inserted = self.run_daily(raw(ROWS[:1]), raw(ROWS))
        self.assertEqual((applied, inserted), ([], []))

    def test_changed_text_is_stored_but_table_and_findings_stay(self):
        changed = TEXT + "\n보완 완료 여부를 다시 확인하였음"
        summary, applied, inserted = self.run_daily(raw(ROWS[:1]), raw(ROWS, changed))
        self.assertEqual(applied[0]["attachment_text"], changed)
        self.assertEqual(applied[0]["gmp_deficiencies"], ROWS[:1])
        self.assertEqual(inserted, [])
        self.assertEqual(summary["observations_held"][0]["reason"], "body_changed")

    def test_changed_text_without_a_table_adds_nothing_and_is_counted(self):
        changed = TEXT.replace("시험 기록", "출하 시험 기록과 원자료")
        summary, applied, inserted = self.run_daily(raw(), raw(None, "의약품안전관리과\n" + changed))
        self.assertEqual((len(applied), inserted), (1, []))
        self.assertEqual(summary["stored_doc_held"], [{"document_id": "gmpinspect-X1", "insert": 1}])
        self.assertEqual((summary["findings_inserted"], summary["findings_pending_insert"]), (0, 0))

    def test_held_findings_leave_number_and_count_but_no_text(self):
        changed = TEXT + "\n보완 완료 여부를 다시 확인하였음"
        for today, reason in ((raw(ROWS), "전문은 그대로"), (raw(ROWS, changed), "전문도 달라짐")):
            with mock.patch.object(ru, "log") as log:
                summary, _applied, _inserted = self.run_daily(raw(), today)
            lines = [c.args[1] for c in log.call_args_list if "관찰 보류" in c.args[1]]
            self.assertEqual(len(lines), 1)
            self.assertIn("gmpinspect-X1: 관찰 0건 → 오늘 2건", lines[0])
            self.assertIn(reason, lines[0])
            kept = json.dumps(summary, ensure_ascii=False) + lines[0]      # summary 는 실행 결과 파일에 그대로 실린다
            for secret in ("작업소 청정도", "시험 기록", "가상제약"):
                self.assertNotIn(secret, kept)


class RefetchedAsNewTest(unittest.TestCase):
    """원문은 있는데 대기열에 없어 새 문서처럼 다시 들어오는 길."""

    def send(self, status, record):
        sent, found = [], ru.fe.findings_from_raw_signal(record)

        def batch(_url, _key, rows, *_a, **_k):
            sent.extend(rows)
            return len(rows), 0, False, []
        result = fsa.SupabaseRawSignalAppendResult(status, raw_signal_id=record["raw_signal_id"])
        with mock.patch.object(fsa, "_append_findings_batch", side_effect=batch), \
                mock.patch.object(fsa, "_append_raw_signal", return_value=result):
            out = fsa._append_raw_signal_with_findings("https://x.supabase.co", "k", record, found)
        return len(sent), out.status

    def test_only_a_new_document_gets_findings(self):
        with mock.patch.object(fsa, "log") as log:
            self.assertEqual(self.send("duplicate", row(raw(ROWS))), (0, "duplicate"))
        self.assertIn("gmpinspect-X1: 읽은 지적 2건", log.call_args.args[1])
        self.assertNotIn("작업소", log.call_args.args[1])
        self.assertEqual(self.send("inserted", row(raw(ROWS))), (2, "inserted"))

    def test_other_mfds_documents_keep_the_old_rule(self):
        record = {**row(raw(ROWS)), "source_kind": "admin-action"}
        found = [{"raw_signal_id": record["raw_signal_id"]}]
        with mock.patch.object(fsa, "_append_findings_batch", return_value=(1, 0, False, [])) as batch, \
                mock.patch.object(fsa.gf, "validate_finding", return_value=[]), \
                mock.patch.object(fsa, "_append_raw_signal", return_value=fsa.SupabaseRawSignalAppendResult(
                    "duplicate", raw_signal_id=record["raw_signal_id"])):
            fsa._append_raw_signal_with_findings("https://x.supabase.co", "k", record, found)
        self.assertEqual(batch.call_args.args[2], found)


if __name__ == "__main__":
    unittest.main()
