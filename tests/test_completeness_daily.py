"""수집 완전성 N6 — 사람이 보는 일보(completeness_daily.py).

합격 조건: 빠짐(놓침·결손·대조 안 돎·장부 차이)은 반드시 '사람 필요' 줄로 나오고, 같은 항목이 다음 날에도
남으면 제목에 'n일째'가 붙는다. 다 메워진 날은 한 줄("전 소스 정상")만 남는다.
"""
from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import completeness_daily as cd

DAY = date(2026, 11, 26)        # 목요일
MONDAY = date(2026, 11, 30)


def reconcile(*sources, day=DAY):
    return {"run_date": day.isoformat(), "sources": list(sources)}


def src(key, verdict="ok", missed=(), error=""):
    return {"key": key, "label": key.upper(), "verdict": verdict, "error": error,
            "missed": [{"document_id": d, "url": f"https://example.gov/{d}"} for d in missed]}


def ledger(admin_diff=0, incomplete=None):
    row = {"measurement_status": "measured", "source_count": 10, "db_count": 10 - admin_diff,
           "unexplained_difference": admin_diff}
    return {"mfds_admin": row, "mfds_recall": dict(row, unexplained_difference=0),
            "incomplete": incomplete}


def refill(*lines, day=DAY, apply=True):
    return {"day": day.isoformat(), "apply": apply, "lines": list(lines)}


REFILL_OK = refill()


def n2(**counts):
    return {"sources": {k: {"label": k, "incomplete": n, "by_field": {"f": n} if n else {},
                            "incomplete_ids": [f"{k}-{i}" for i in range(n)]} for k, n in counts.items()}}


class LinesTest(unittest.TestCase):
    def test_all_normal_is_one_line(self):
        lines = cd.build_lines(DAY, reconcile(src("fda483"), src("wl", "source_quiet")),
                               ledger(incomplete=n2(fda483=0)), None, REFILL_OK)
        result = cd.plan(DAY, lines, {})
        self.assertTrue(result["normal"])
        self.assertEqual(result["summary"], "2026-11-26 전 소스 정상")

    def test_injected_missed_doc_needs_human_with_id(self):
        """빠짐 주입: 대조가 놓친 문서 하나 → 사람 필요 줄에 번호와 원천 링크."""
        lines = cd.build_lines(DAY, reconcile(src("fda483", "missed", ["fda483-1"])),
                               ledger(incomplete=n2(fda483=0)), None)
        result = cd.plan(DAY, lines, {})
        self.assertFalse(result["normal"])
        self.assertIn("FDA483 — 사람 필요(1) · 놓침 · fda483-1 · 원천 https://example.gov/fda483-1", result["body"])

    def test_reconcile_missing_or_stale_is_not_silent(self):
        for report in (None, reconcile(src("fda483"), day=date(2026, 11, 25))):
            lines = cd.build_lines(DAY, report, ledger(incomplete=n2()), None)
            self.assertEqual([l.state for l in lines if l.key == "reconcile"], [cd.HUMAN])

    def test_unreachable_and_store_errors(self):
        lines = cd.reconcile_lines(reconcile(src("mfds_gmp", "source_unreachable", error="proxy down"),
                                             src("x", "disabled")), DAY)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].state, cd.HUMAN)
        self.assertIn("원천 불가 — proxy down", lines[0].reason)

    def test_ledger_difference_and_off(self):
        lines = cd.ledger_lines(ledger(admin_diff=2))
        self.assertEqual((lines[0].state, lines[0].count), (cd.HUMAN, 2))
        off = cd.ledger_lines(None)
        self.assertTrue(all(l.state == cd.OK for l in off))
        placeholder = cd.ledger_lines({"mfds_admin": {"measurement_status": "not_measured"},
                                       "mfds_recall": {"measurement_status": "not_measured"}})
        self.assertTrue(all(l.state == cd.OK for l in placeholder))

    def test_ledger_kept_measurement_still_shows_failed_rerun(self):
        today = {"mfds_admin": {"measurement_status": "measured", "unexplained_difference": 0},
                 "mfds_recall": {"measurement_status": "measured", "unexplained_difference": 0,
                                 "rerun_unmeasured": {"measurement_status": "unavailable", "run_id": "1"}}}
        admin, recall = cd.ledger_lines(today)
        self.assertEqual((admin.state, admin.unverified), (cd.OK, ""))
        self.assertEqual(recall.state, cd.OK)
        self.assertIn("재실행 측정 불가(unavailable)", recall.unverified)

    def test_field_backlog_filling_only_when_shrinking(self):
        first = cd.field_lines(n2(fda483=5), None)[0]
        self.assertEqual(first.state, cd.FILLING)
        shrinking = cd.field_lines(n2(fda483=4), n2(fda483=5))[0]
        self.assertEqual(shrinking.state, cd.FILLING)
        self.assertIn("어제 5 → 4", shrinking.reason)
        stuck = cd.field_lines(n2(fda483=5), n2(fda483=5))[0]
        self.assertEqual(stuck.state, cd.HUMAN)
        self.assertEqual(stuck.items[:2], ["fda483-0", "fda483-1"])

    def test_confirmed_blanks_are_totalled_not_flagged(self):
        today = {"sources": {"fda483": {"label": "FDA 483", "incomplete": 0, "by_field": {}, "incomplete_ids": [],
                                        "all_ids": [], "reasons": {"원본 읽기 불가(사람 확인)": 12, "원문 접근 불가(404)": 1}}}}
        (line,) = cd.field_lines(today, today)
        self.assertEqual(line.state, cd.OK)
        normal = cd.plan(DAY, [line], {})
        self.assertTrue(normal["normal"])
        self.assertIn("FDA 483 칸 13(", normal["summary"])          # 정상인 날에도 총수가 남는다
        other = cd.Line("x", "다른 소스", cd.HUMAN, "놓침")
        self.assertIn("확정된 빈칸(총수): FDA 483 칸 13(", cd.plan(DAY, [line, other], {})["body"])

    def test_only_new_blanks_are_listed_for_human(self):
        def day_(ids):
            return {"sources": {"fda483": {"label": "FDA 483", "incomplete": len(ids), "by_field": {"f": len(ids)},
                                           "incomplete_ids": ids, "all_ids": ids, "reasons": {}}}}
        # 둘이 메워지고 하나가 새로 비었다 — 총수는 줄었지만 새 결손은 가려지지 않는다.
        (line,) = cd.field_lines(day_(["a", "new"]), day_(["a", "b", "c"]))
        self.assertEqual((line.state, line.count, line.items), (cd.HUMAN, 1, ["new"]))
        self.assertIn("어제 3 → 2", line.reason)
        (same,) = cd.field_lines(day_(["a", "b"]), day_(["a", "b"]))
        self.assertEqual((same.state, same.count), (cd.HUMAN, 2))   # 근거 없이 그대로면 여전히 사람 필요
        (less,) = cd.field_lines(day_(["a"]), day_(["a", "b"]))
        self.assertEqual(less.state, cd.FILLING)

    def test_field_result_absent_needs_human(self):
        self.assertEqual(cd.field_lines(None, None)[0].state, cd.HUMAN)

    def test_hc_line_on_monday_only(self):
        self.assertEqual(cd.hc_line(DAY), [])
        self.assertEqual(cd.hc_line(MONDAY)[0].state, cd.HUMAN)


class CountryBlankGateTest(unittest.TestCase):
    """국가 빈칸 게이트(192): 공개 문서 국가 빈칸이 기준선보다 늘면 사람 필요."""

    REPORT = {"total_docs": 100, "blank_docs": 7, "blank_by_type": {"FDA/warning-letter": 5, "HC/hc-inspection": 2}}

    def test_at_or_below_baseline_is_ok(self):
        [line] = cd.country_blank_line(self.REPORT, baseline=7)
        self.assertEqual(line.state, cd.OK)
        [line] = cd.country_blank_line(dict(self.REPORT, blank_docs=3), baseline=7)
        self.assertEqual(line.state, cd.OK)

    def test_above_baseline_needs_human_with_increase(self):
        [line] = cd.country_blank_line(self.REPORT, baseline=6)
        self.assertEqual((line.state, line.count), (cd.HUMAN, 1))
        self.assertIn("FDA/warning-letter 5", line.reason)

    def test_failed_read_is_not_silent(self):
        [line] = cd.country_blank_line({"error": "HTTPError"})
        self.assertEqual(line.state, cd.HUMAN)

    def test_build_lines_includes_gate_when_measured(self):
        lines = cd.build_lines(DAY, reconcile(src("fda_wl")), None, None, None,
                               dict(self.REPORT, blank_docs=cd.COUNTRY_BLANK_BASELINE + 1))
        self.assertEqual([l.state for l in lines if l.key == "country_blank"], [cd.HUMAN])

    def test_baseline_is_measured_not_placeholder(self):
        self.assertGreater(cd.COUNTRY_BLANK_BASELINE, 0)


class RefillOverlayTest(unittest.TestCase):
    """N3 자동 메움 결과 겹치기 — 아침 놓침을 그날 메웠으면 정상, 못 메웠으면 사람 필요(이유 붙임)."""

    def lines(self, *refill_lines, report=None, apply=True):
        return cd.build_lines(DAY, report or reconcile(src("wl", "missed", ["wl-1"])),
                              ledger(incomplete=n2()), None, refill(*refill_lines, apply=apply))

    def test_filled_same_day_turns_line_ok(self):
        lines = self.lines({"key": "wl", "state": "done", "reason": "재수집 → 재대조 정상"})
        wl = next(l for l in lines if l.key == "reconcile:wl")
        self.assertEqual(wl.state, cd.OK)
        self.assertTrue(cd.plan(DAY, lines, {})["normal"])

    def test_unfilled_stays_human_with_refill_reason(self):
        lines = self.lines({"key": "wl", "state": "wait", "reason": "원천 불가 2회째", "ids": ["wl-1"], "count": 1})
        wl = next(l for l in lines if l.key == "reconcile:wl")
        self.assertEqual(wl.state, cd.HUMAN)
        self.assertIn("자동 메움: 원천 대기 원천 불가 2회째", wl.reason)
        self.assertEqual(wl.items, ["wl-1"])

    def test_missing_or_stale_refill_needs_human(self):
        for rf in (None, refill(day=date(2026, 11, 25))):
            lines = cd.build_lines(DAY, reconcile(src("wl")), ledger(incomplete=n2()), None, rf)
            self.assertEqual([l.state for l in lines if l.key == "refill"], [cd.HUMAN])

    def test_field_refill_alarm_surfaces_even_when_document_reconcile_is_ok(self):
        """[2026-12-23] 문서 대조가 정상이면 같은 소스의 칸 재수집 경보가 통째로 버려지고 있었다."""
        report = reconcile(src("fda483"))
        out = cd.build_lines(DAY, report, ledger(incomplete=n2(fda483=833)), None, refill(
            {"key": "fda483", "state": "human", "reason": "요청 3번이 잇달아 나아진 것 없음", "count": 30, "ids": ["a"]},
            {"key": "fda483", "state": "human", "reason": "3번 넘게 요청해도 그대로", "count": 19, "ids": ["b"]},
            {"key": "fda483", "state": "unfillable", "reason": "실사관 이름만 빔 — 이 경로로 못 채움", "count": 309}))
        got = {l.key: l for l in out}
        self.assertEqual(got["reconcile:fda483"].state, cd.OK)
        self.assertEqual((got["refill:fda483"].state, got["refill:fda483:2"].state), (cd.HUMAN, cd.HUMAN))
        self.assertEqual(got["field:fda483"].count, 833)              # 결손 수는 줄지 않는다
        self.assertIn("그중 실사관 이름만 빔 — 이 경로로 못 채움 309", got["field:fda483"].reason)

    def test_refill_only_human_line_surfaces(self):
        lines = self.lines({"key": "fda483", "state": "human", "reason": "DB 에 행이 없는 놓침", "ids": ["d"], "count": 1},
                           {"key": "mfds_gmp", "state": "pending", "reason": "요청함", "ids": ["g"], "count": 1},
                           report=reconcile(src("wl")))
        extra = [(l.key, l.state) for l in lines if l.key.startswith("refill:")]
        self.assertEqual(extra, [("refill:fda483", cd.HUMAN)])

    def test_apply_off_is_noted_not_alarmed(self):
        lines = self.lines(report=reconcile(src("wl")), apply=False)
        note = [l for l in lines if l.key == "refill"]
        self.assertEqual([l.state for l in note], [cd.OK])
        self.assertIn("GRM_REFILL_APPLY", note[0].reason)


class PlanTest(unittest.TestCase):
    def test_day_count_carries_over(self):
        lines = cd.build_lines(DAY, reconcile(src("wl", "missed", ["wl-1"])), ledger(incomplete=n2()), None,
                               REFILL_OK)
        first = cd.plan(DAY, lines, {})
        self.assertNotIn("일째", first["title"])
        state = cd.parse_state(first["body"])
        self.assertEqual(state, {"reconcile:wl": "2026-11-26"})
        later = cd.plan(date(2026, 11, 28), lines, state)
        self.assertTrue(later["title"].endswith("(3일째)"))
        self.assertIn("**3일째**", later["body"])

    def test_resolved_item_drops_from_state(self):
        lines = cd.build_lines(DAY, reconcile(src("wl", "missed", ["wl-1"]), src("ema", "missed", ["e"])),
                               ledger(incomplete=n2()), None, REFILL_OK)
        state = cd.parse_state(cd.plan(DAY, lines, {})["body"])
        next_lines = cd.build_lines(DAY, reconcile(src("wl"), src("ema", "missed", ["e"])),
                                    ledger(incomplete=n2()), None, REFILL_OK)
        self.assertEqual(set(cd.plan(DAY, next_lines, state)["since"]), {"reconcile:ema"})


NOW = datetime(2026, 12, 17, 14, 7, tzinfo=timezone.utc)   # 23:07 KST


def sig(hours_ago, done=False, who="h1"):
    """구독 확인 장부 한 행(가짜 데이터) — email_hash 는 해시 자리표시."""
    t = NOW.timestamp() - hours_ago * 3600
    c = datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")
    return {"email_hash": who, "created_at": c, "consumed_at": c if done else None}


class SignupWatchTest(unittest.TestCase):
    """구독 확인 감시(⑤): 24시간 지나도 안 끝난 확인·같은 주소 되풀이는 사람 필요로 올라온다."""

    def states(self, rows):
        return {l.key: l.state for l in cd.signup_lines(rows, NOW)}

    def test_healthy_day_is_ok(self):
        rows = [sig(30, True, "a"), sig(28, True, "b"), sig(26, False, "c"), sig(3, False, "d")]
        self.assertEqual(self.states(rows), {"signup": cd.OK})

    def test_stalled_confirmations_raise_human(self):
        # 12-12 양상: 24시간 넘게 아무도 끝내지 못했다
        rows = [sig(40, False, "a"), sig(30, False, "b"), sig(26, True, "c")]
        lines = cd.signup_lines(rows, NOW)
        stall = [l for l in lines if l.key == "signup_stall"]
        self.assertEqual(len(stall), 1)
        self.assertEqual((stall[0].state, stall[0].count), (cd.HUMAN, 2))
        self.assertNotIn("a", stall[0].text())   # 해시는 이슈에 적지 않는다(건수만)

    def test_single_dropout_or_fresh_requests_are_not_alarms(self):
        self.assertEqual(self.states([sig(30, False, "a"), sig(29, True, "b")]), {"signup": cd.OK})
        # 아직 24시간이 안 된 신청은 막힘으로 세지 않는다
        self.assertEqual(self.states([sig(5, False, "a"), sig(4, False, "b"), sig(3, False, "c")]), {"signup": cd.OK})

    def test_mostly_completed_volume_is_not_an_alarm(self):
        rows = [sig(30, False, f"x{i}") for i in range(2)] + [sig(30, True, f"y{i}") for i in range(5)]
        self.assertEqual(self.states(rows), {"signup": cd.OK})

    def test_repeat_requests_without_finishing_raise_human(self):
        rows = [sig(6, False, "same"), sig(5.9, False, "same"), sig(5.8, False, "same")]
        lines = [l for l in cd.signup_lines(rows, NOW) if l.key == "signup_repeat"]
        self.assertEqual((lines[0].state, lines[0].count), (cd.HUMAN, 1))
        # 다시 받아 끝낸 사람은 세지 않는다
        self.assertEqual(self.states([sig(6, False, "p"), sig(5, True, "p")]), {"signup": cd.OK})

    def test_rows_outside_window_are_ignored(self):
        self.assertEqual(self.states([sig(60, False, "a"), sig(55, False, "b"), sig(50, False, "a")]), {"signup": cd.OK})

    def test_failed_read_is_not_silent(self):
        self.assertEqual(self.states({"error": "HTTPError"}), {"signup": cd.HUMAN})

    def test_build_lines_reaches_issue_title(self):
        lines = cd.build_lines(DAY, reconcile(src("fda_wl")), None, None, None, None,
                               [sig(40, False, "a"), sig(30, False, "b")], NOW)
        plan = cd.plan(DAY, lines, {})
        self.assertFalse(plan["normal"])
        self.assertIn("구독 확인", plan["body"])

    def test_main_raises_alarm_from_fake_unfinished_rows(self):
        """가짜 미완료 행을 넣으면 일보 전체가 '사람 필요'가 되고 구독 줄이 이슈 본문에 오른다(경보가 실제로 울린다)."""
        out = Path(self.id().split(".")[-1] + ".json")
        self.addCleanup(lambda: out.unlink(missing_ok=True))
        fake = [sig(40, False, "a"), sig(30, False, "b"), sig(6, False, "c"), sig(5, False, "c")]
        env = {"SUPABASE_URL": "https://p.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with patch.dict("os.environ", env, clear=True), patch("sys.stdout"), \
                patch.object(cd, "read_ledger", return_value=(None, None)), \
                patch.object(cd, "read_country_blank", return_value={"blank_docs": 0}), \
                patch.object(cd, "read_signups", return_value=fake), \
                patch.object(cd, "datetime", wraps=datetime) as dt:
            dt.now.return_value = NOW
            cd.main(["--reconcile", "nope.json", "--day", DAY.isoformat(), "--json", str(out)])
        data = json.loads(out.read_text(encoding="utf-8"))
        keys = {l["key"]: l["state"] for l in data["lines"]}
        self.assertFalse(data["normal"])
        self.assertEqual(keys.get("signup_stall"), cd.HUMAN)
        self.assertEqual(keys.get("signup_repeat"), cd.HUMAN)
        self.assertIn("구독 확인", data["body"])

    def test_read_is_light(self):
        calls = []

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return []

        with patch.object(cd.requests, "get", side_effect=lambda url, **kw: calls.append((url, kw)) or R()):
            cd.read_signups("https://p.supabase.co", "k", NOW)
        url, kw = calls[0]
        self.assertTrue(url.endswith("/rest/v1/newsletter_signup_challenge"))
        self.assertEqual(kw["params"]["select"], "email_hash,created_at,consumed_at")
        self.assertEqual(kw["params"]["created_at"], "gte.2026-12-15T14:07:00Z")
        self.assertLessEqual(int(kw["params"]["limit"]), 1000)


class MainTest(unittest.TestCase):
    def test_dry_run_without_store_flags_human(self):
        out = Path(self.id().split(".")[-1] + ".json")
        self.addCleanup(lambda: out.unlink(missing_ok=True))
        with patch.dict("os.environ", {}, clear=True), patch("sys.stdout"):
            code = cd.main(["--reconcile", "nope.json", "--day", DAY.isoformat(), "--json", str(out)])
        self.assertEqual(code, 0)
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertFalse(data["normal"])
        self.assertIn("store", [l["key"] for l in data["lines"]])

    def test_publish_closes_open_issue_on_normal_day(self):
        calls = []
        with patch.object(cd, "_gh", side_effect=lambda a: calls.append(a) or ""):
            how = cd.publish({"normal": True, "summary": "ok"}, {"number": 7}, "")
        self.assertEqual(how, "closed #7")
        self.assertEqual(calls[-1], ["issue", "close", "7"])

    def test_publish_creates_with_labels(self):
        calls = []
        with patch.object(cd, "_gh", side_effect=lambda a: calls.append(a) or ""):
            cd.publish({"normal": False, "title": "t", "body": "b", "summary": "s"}, None, "")
        self.assertIn("completeness-daily,automation-warning", calls[-1])


class ReportDayTest(unittest.TestCase):
    """23:07 예약이 지각해 다음 날 새벽에 돌아도 그 일보는 예약 날짜(전날) 몫이다 — 11-29 06:39 실측."""

    def kst(self, y, m, d, hh, mm=0):
        return datetime(y, m, d, hh, mm, tzinfo=cd.KST)

    def test_on_time_run_is_same_day(self):
        self.assertEqual(cd.report_day(self.kst(2026, 11, 28, 23, 7)), date(2026, 11, 28))

    def test_late_run_after_midnight_is_scheduled_day(self):
        self.assertEqual(cd.report_day(self.kst(2026, 11, 29, 6, 39)), date(2026, 11, 28))
        self.assertEqual(cd.report_day(self.kst(2026, 11, 29, 11, 59)), date(2026, 11, 28))

    def test_noon_onward_is_today(self):
        self.assertEqual(cd.report_day(self.kst(2026, 11, 29, 12, 0)), date(2026, 11, 29))

    def test_utc_input_is_read_in_kst(self):
        # 21:39Z = 06:39 KST 다음 날 → 전날 몫
        self.assertEqual(cd.report_day(datetime(2026, 11, 28, 21, 39, tzinfo=timezone.utc)), date(2026, 11, 28))

    def test_late_run_finds_previous_day_reconcile_and_refill(self):
        """지각 회차가 전날 대조·자동 메움을 그날 것으로 읽어 '사람 필요(대조 없음)'를 내지 않는다."""
        late = cd.report_day(self.kst(2026, 11, 27, 6, 39))          # = DAY(11-26)
        lines = cd.build_lines(late, reconcile(src("ema")), ledger(), ledger(),
                               refill(day=late))
        keys = {l.key: l.state for l in lines}
        self.assertNotIn("reconcile", keys)                          # "오늘 대조 결과 없음" 줄이 없다
        self.assertNotEqual(keys.get("refill"), cd.HUMAN)

    def test_default_day_uses_report_day(self):
        out = Path(self.id().split(".")[-1] + ".json")
        self.addCleanup(lambda: out.unlink(missing_ok=True))
        with patch.dict("os.environ", {}, clear=True), patch("sys.stdout"), \
                patch.object(cd, "report_day", return_value=DAY):
            cd.main(["--reconcile", "nope.json", "--json", str(out)])
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["day"], DAY.isoformat())


class WorkflowDayTest(unittest.TestCase):
    """워크플로가 같은 규칙으로 날짜를 정하고, 그날 마감 전 회차의 아티팩트만 고른다."""

    def setUp(self):
        self.wf = (Path(__file__).resolve().parent.parent / ".github" / "workflows"
                   / "grm-completeness-daily.yml").read_text(encoding="utf-8")

    def test_day_rule_matches_python(self):
        self.assertIn("TZ=Asia/Seoul date -d '-12 hours' +%F", self.wf)
        self.assertEqual(cd.REPORT_DAY_ROLLOVER_HOUR, 12)

    def test_report_day_passed_to_script(self):
        self.assertIn('args+=(--day "$REPORT_DAY")', self.wf)
        self.assertIn("REPORT_DAY: ${{ steps.day.outputs.day }}", self.wf)

    def test_artifacts_selected_before_cutoff(self):
        self.assertIn('cutoff=${day}T15:00:00Z', self.wf)
        self.assertEqual(self.wf.count('select(.createdAt < \\"$CUTOFF\\")'), 1)            # 자동 메움
        self.assertIn('--workflow grm-source-reconcile.yml --limit 30 --before "$CUTOFF"', self.wf)   # 원천 대조
        self.assertNotIn("--limit 1 --json databaseId", self.wf)


if __name__ == "__main__":
    unittest.main()
