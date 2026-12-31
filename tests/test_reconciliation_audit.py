#!/usr/bin/env python3
"""reconciliation_audit 의 주(週) 버킷팅 로직 테스트(네트워크 없음)."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import reconciliation_audit as ra
from reconciliation_service import Anomaly, confirmed_by_source_compare, split_anomalies

_NOW = datetime(2026, 7, 12, tzinfo=timezone.utc)


def _d(days: int) -> str:
    return (_NOW - timedelta(days=days)).isoformat()


class BucketByWeekTest(unittest.TestCase):
    def test_current_and_history_buckets(self):
        rows = (
            [{"source": "MFDS", "ingested_at": _d(1)}] * 3      # 이번 주(week 0)
            + [{"source": "MFDS", "ingested_at": _d(8)}] * 10   # 1주 전
            + [{"source": "MFDS", "ingested_at": _d(15)}] * 12  # 2주 전
        )
        current, history = ra._bucket_by_week(rows, _NOW)
        self.assertEqual(current, {"MFDS": 3})
        self.assertEqual(history, {"MFDS": [10, 12]})

    def test_silent_week_recorded_as_zero_not_dropped(self):
        # ★[침묵의 0 2026-08-12] 수집 0건인 주는 raw 행이 없다. 종전 구현은 그 주를
        # 이력에서 **통째로 빼서** 중앙값을 부풀렸다(활동한 주들만의 중앙값).
        rows = (
            [{"source": "ISPE", "ingested_at": _d(1)}] * 2      # week 0
            + [{"source": "ISPE", "ingested_at": _d(15)}] * 6   # week 2 (week 1 은 무음)
            + [{"source": "ISPE", "ingested_at": _d(22)}] * 4   # week 3
        )
        current, history = ra._bucket_by_week(rows, _NOW)
        self.assertEqual(current, {"ISPE": 2})
        # week 1 이 0 으로 보존돼야 한다 — [6, 4] 가 아니라 [0, 6, 4].
        self.assertEqual(history, {"ISPE": [0, 6, 4]})

    def test_weeks_before_first_observation_are_not_zero_filled(self):
        # 반대쪽 과잉: 수집 시작 **전**까지 0 으로 세면 신생 소스가 매주 발화한다.
        # 관측된 가장 오래된 주까지만 메운다.
        rows = [{"source": "MHRA GMP NCR", "ingested_at": _d(8)}] * 5   # week 1 뿐
        _current, history = ra._bucket_by_week(rows, _NOW)
        self.assertEqual(history, {"MHRA GMP NCR": [5]})

    def test_junk_rows_dropped(self):
        rows = [
            {"source": "", "ingested_at": _d(1)},          # 빈 source
            {"source": "MFDS", "ingested_at": "bad-ts"},   # 파싱 불가 시각
            {"source": "MFDS", "ingested_at": _d(1)},      # 유효
        ]
        current, history = ra._bucket_by_week(rows, _NOW)
        self.assertEqual(current, {"MFDS": 1})
        self.assertEqual(history, {})

    def test_future_timestamp_counts_as_current(self):
        # 시계 오차로 미래 시각이 와도 음수 days → week 0 으로 흡수(방어).
        rows = [{"source": "FDA 483", "ingested_at": _d(-1)}]
        current, _ = ra._bucket_by_week(rows, _NOW)
        self.assertEqual(current, {"FDA 483": 1})

    def test_beyond_lookback_ignored(self):
        # 조회 윈도우(_LOOKBACK_WEEKS)보다 오래된 건 history 에서 제외.
        old = _d(7 * (ra._LOOKBACK_WEEKS + 2))
        rows = [{"source": "MFDS", "ingested_at": old}]
        current, history = ra._bucket_by_week(rows, _NOW)
        self.assertEqual(current, {})
        self.assertEqual(history, {})

    def test_date_only_timestamp_parses(self):
        # ingested_at 이 날짜만이어도(방어) 파싱된다.
        parsed = ra._parse_iso("2026-07-11")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.tzinfo, timezone.utc)


class ReportCoversExpectedSourcesTest(unittest.TestCase):
    """★[행이 사라지는 사각지대 2026-08-12] 창(9주) 전체가 0건인 소스는 raw 행이 하나도
    없어 `current`·`history` 어디에도 키가 안 생긴다 — 종전 리포트는 두 dict 의 합집합만
    돌아서 **그 소스의 행 자체가 표에서 사라졌다.** 사람이 봐도 "원래 없던 소스인지,
    죽어서 사라졌는지" 구별할 수 없다(가장 오래 사는 침묵이 이 모양이다).

    #727 이 감시 대상과 0-메움을 고쳤지만 그건 **행이 하나라도 있는** 소스 이야기고,
    이 사각지대는 남아 있었다. 기대 소스는 손목록이 아니라 수집 토큰 레지스트리 파생인
    `COVERAGE_SOURCE_LABELS` 에서 온다 — 소스를 추가하면 여기까지 자동으로 따라온다."""

    # ★실제 프로덕션 함수를 부른다 — 테스트가 리포트 로직을 복제하면 호출부는 영영
    #   미검사로 남는다(이 저장소가 #619/#655·#715 에서 반복해 당한 함정).
    _report = staticmethod(lambda current, history: ra.coverage_report_lines(current, history))

    def test_expected_sources_derived_from_registry(self):
        """0건 가드 — 파생이 비면 이 검사는 아무것도 지키지 못한다."""
        self.assertGreaterEqual(
            len({s for s, _ in ra.COVERAGE_SOURCE_LABELS}), 10,
            "기대 소스 파생이 비었다 — COVERAGE_SOURCE_LABELS 배선을 확인할 것")

    def test_source_silent_for_whole_window_still_gets_a_row(self):
        lines = self._report({"FDA 483": 40}, {"FDA 483": [38, 41, 39]})
        for source, _ in ra.COVERAGE_SOURCE_LABELS:
            with self.subTest(source=source):
                self.assertTrue(any(line.startswith(f"- {source}:") for line in lines),
                                f"{source} 행이 리포트에서 사라졌다")
        silent = [ln for ln in lines if "창 전체 0건" in ln]
        self.assertTrue(silent, "창 전체 0건 소스에 표시가 붙지 않았다")
        self.assertFalse([ln for ln in lines if ln.startswith("- FDA 483:") and "창 전체 0건" in ln],
                         "관측된 소스에 '창 전체 0건' 표시가 붙었다")

    def test_unregistered_observed_source_still_listed(self):
        """레지스트리에 없는 소스가 관측되면 그것도 빠지지 않는다(합집합)."""
        lines = self._report({"Mystery Source": 3}, {})
        self.assertTrue(any(ln.startswith("- Mystery Source:") for ln in lines))


class WlPermanent403LineTest(unittest.TestCase):
    """영구 403 으로 회수를 포기한 WL 은 주간 요약에 한 줄로 남는다(backfill_wl_body_recovery)."""

    def test_zero_is_still_reported(self):
        self.assertEqual(ra.wl_permanent_403_line([]),
                         "- FDA WL 본문 회수 포기(영구 403): 0건")

    def test_lists_ids_and_caps_at_ten(self):
        rows = [{"document_id": f"doc{i:02d}"} for i in range(12)]
        line = ra.wl_permanent_403_line(rows)
        self.assertIn("12건", line)
        self.assertIn("doc09 …", line)
        self.assertNotIn("doc10", line)

    def test_marker_matches_recovery_prefix(self):
        import backfill_wl_body_recovery as rec
        status = rec.next_403_status({"wl_body_status": "fetch-403:since=2026-01-01"}, "",
                                     datetime(2026, 2, 1).date())
        # 조회 필터 `like.*fetch-403:permanent*` 가 회수 스크립트의 표식을 실제로 잡는다.
        self.assertTrue(status.startswith("fetch-403:permanent"))


class KnownOutageTest(unittest.TestCase):
    """#1274 — 알려진 장애 표시·승격·fail-open·WHO 면제(순수 함수)."""

    @staticmethod
    def _silent(src):
        from reconciliation_service import Anomaly
        return Anomaly(src, "silent_drop", 0, 6.0, f"{src}: 이번 주 수집 0건")

    def test_open_issue_downgrades_to_info_note(self):
        from reconciliation_service import split_anomalies
        alerts, notes = split_anomalies([self._silent("Health Canada Inspection")],
                                        {"Health Canada Inspection": (1255, 12)})
        self.assertEqual(alerts, [])
        self.assertEqual(len(notes), 1)
        self.assertIn("#1255", notes[0])
        self.assertIn("12일째", notes[0])
        self.assertNotIn("⚠", notes[0])  # 워크플로가 grep 하는 마커 금지

    def test_escalates_after_thirty_days(self):
        from reconciliation_service import split_anomalies
        alerts, notes = split_anomalies([self._silent("Health Canada Inspection")],
                                        {"Health Canada Inspection": (1255, 31)})
        self.assertEqual(len(alerts), 1)
        self.assertEqual(notes, [])
        self.assertIn("승격", alerts[0].message)
        # 정확히 30일은 아직 안내
        alerts, notes = split_anomalies([self._silent("Health Canada Inspection")],
                                        {"Health Canada Inspection": (1255, 30)})
        self.assertEqual(alerts, [])

    def test_lookup_failure_is_fail_open(self):
        from reconciliation_service import split_anomalies
        for outages in (None, {}):
            alerts, notes = split_anomalies([self._silent("Health Canada Inspection")], outages)
            self.assertEqual(len(alerts), 1)
            self.assertEqual(notes, [])

    def test_other_sources_never_downgraded_by_outage(self):
        from reconciliation_service import split_anomalies
        alerts, _ = split_anomalies([self._silent("MFDS")],
                                    {"Health Canada Inspection": (1255, 3)})
        self.assertEqual([a.source for a in alerts], ["MFDS"])

    def test_who_silent_drop_exempt_but_volume_drop_is_not(self):
        from reconciliation_service import Anomaly, split_anomalies
        alerts, notes = split_anomalies([self._silent("WHO")], None)
        self.assertEqual(alerts, [])
        self.assertIn("silence_days=35", notes[0])
        vol = Anomaly("WHO", "volume_drop", 1, 10.0, "WHO: 급감")
        alerts, _ = split_anomalies([vol], None)
        self.assertEqual(len(alerts), 1)

    def test_find_open_outages_matches_title_and_skips_prs(self):
        now = datetime(2026, 11, 12, tzinfo=timezone.utc)
        issues = [
            {"number": 1255, "title": "HC 실사 주간 재수집 실패",
             "created_at": "2026-10-31T22:34:38Z"},
            {"number": 9, "title": "HC 실사 주간 재수집 실패", "pull_request": {},
             "created_at": "2026-01-01T00:00:00Z"},
            {"number": 5, "title": "다른 이슈", "created_at": "2026-10-01T00:00:00Z"},
        ]
        self.assertEqual(ra.find_open_outages(issues, now),
                         {"Health Canada Inspection": (1255, 11)})
        self.assertEqual(ra.find_open_outages([], now), {})



class SourceCompareConfirmTest(unittest.TestCase):
    """12-21 FDA 483 0건(기준선 64) — 원천 목록 221건 중 놓침 0 이라 원천이 조용했던 것."""
    NOW = datetime(2026, 12, 21, 0, 20, tzinfo=timezone.utc)
    KEYS = {"FDA 483": {"fda483"}}

    def _row(self, **over):
        row = {"key": "fda483", "verdict": "ok", "partial": False,
               "window": {"start": "2026-11-21", "end": "2026-12-21"},
               "counts": {"listed": 221, "missed": 0, "deferred_overdue": 0, "pre_ledger": 0}}
        counts = over.pop("counts", {})
        row.update(over)
        row["counts"] = {**row["counts"], **counts}
        return row

    def _confirm(self, rows, at="2026-12-21T06:55:08+09:00", keys=None):
        return confirmed_by_source_compare([{"generated_at": at, "sources": rows}],
                                           keys or self.KEYS, self.NOW)

    def test_quiet_source_becomes_note_not_alert(self):
        confirmed = self._confirm([self._row()])
        drop = Anomaly("FDA 483", "silent_drop", 0, 64, "m")
        alerts, notes = split_anomalies([drop], {}, confirmed)
        self.assertEqual(alerts, [])
        self.assertIn("원천 목록 221건 중 놓침 0건", notes[0])
        self.assertNotIn("⚠️", notes[0])
        # 다른 소스의 낙차는 그대로 경보
        other = Anomaly("MFDS", "volume_drop", 1, 40, "m")
        self.assertEqual(split_anomalies([other], {}, confirmed)[0], [other])

    def test_anything_short_of_clean_keeps_the_alert(self):
        for bad in (dict(verdict="missed"), dict(verdict="source_unreachable"), dict(verdict="source_quiet"),
                    dict(verdict="disabled"), dict(partial=True), dict(window={"start": "2026-12-18"}),
                    dict(window={}), dict(counts={"listed": 0}), dict(counts={"missed": 1}),
                    dict(counts={"deferred_overdue": 1}), dict(counts={"pre_ledger": 1}),
                    dict(counts={"missed": None})):
            with self.subTest(bad):
                self.assertEqual(self._confirm([self._row(**bad)]), {})
        for at in ("2026-12-18T06:00:00+09:00", "2026-12-22T06:00:00+09:00", "", "2026-12-21T06:55:08"):
            with self.subTest(at):
                self.assertEqual(self._confirm([self._row()], at=at), {})

    def test_every_channel_of_a_source_must_be_clean(self):
        keys = {"MFDS": {"mfds_rss", "mfds_recall"}}
        rows = [self._row(key="mfds_rss"), self._row(key="mfds_recall")]
        self.assertIn("442건", self._confirm(rows, keys=keys)["MFDS"])
        self.assertEqual(self._confirm(rows[:1], keys=keys), {})

    def test_quiet_feed_counts_only_with_proof_it_was_read(self):
        """12-28 MHRA: 블로그 새 글 12-18(창 밖), 경보 2건은 규칙상 제외 — 수집 누락이 아니다."""
        keys = {"MHRA Inspectorate": {"mhra_blog", "mhra_alert"}}
        alert = self._row(key="mhra_alert", counts={"listed": 2})
        def blog(**over):
            return self._row(**{"key": "mhra_blog", "verdict": "source_quiet", "counts": {"listed": 0},
                                "window": {"start": "2026-12-14"}, "feed": {"entries": 10, "newest": "2026-12-11"}, **over})
        note = self._confirm([alert, blog()], keys=keys)["MHRA Inspectorate"]
        self.assertIn("2건 중 놓침 0건", note)
        self.assertIn("2026-12-11", note)
        for bad in (dict(feed={}), dict(feed={"entries": 0, "newest": ""}), dict(feed={"entries": 10, "newest": ""}),
                    dict(feed={"entries": 10, "newest": "2026-12-15"}), dict(partial=True), dict(counts={"listed": 1})):
            with self.subTest(bad):
                self.assertEqual(self._confirm([alert, blog(**bad)], keys=keys), {})

    def test_newest_report_wins(self):
        reports = [{"generated_at": "2026-12-21T06:55:08+09:00", "sources": [self._row(verdict="missed")]},
                   {"generated_at": "2026-12-20T06:55:08+09:00", "sources": [self._row()]}]
        self.assertEqual(confirmed_by_source_compare(reports, self.KEYS, self.NOW), {})

    def test_runner_reads_reports_and_fails_open(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"RECONCILE_REPORTS_DIR": d}), \
                mock.patch.object(ra, "_emit"):
            self.assertEqual(ra._source_compare_confirmed(self.NOW), {})
            for name, text in (("1", json.dumps({"generated_at": "2026-12-21T06:55:08+09:00",
                                                 "sources": [self._row()]})), ("2", "{깨짐")):
                p = Path(d) / name
                p.mkdir()
                (p / "source-reconcile.json").write_text(text, encoding="utf-8")
            self.assertEqual(set(ra._source_compare_confirmed(self.NOW)), {"FDA 483"})
        with mock.patch.dict("os.environ", {"RECONCILE_REPORTS_DIR": ""}):
            self.assertEqual(ra._source_compare_confirmed(self.NOW), {})

    def test_workflow_hands_the_reports_over(self):
        text = (Path(ra.__file__).parent / ".github/workflows/grm-reconciliation.yml").read_text(encoding="utf-8")
        self.assertIn("--name source-reconcile", text)
        self.assertIn("RECONCILE_REPORTS_DIR: ${{ runner.temp }}/reconcile-reports", text)
        self.assertIn("actions: read", text)


if __name__ == "__main__":
    unittest.main()
