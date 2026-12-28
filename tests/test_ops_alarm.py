#!/usr/bin/env python3
"""경보 이슈 -> 운영 센터 업무 (131 + web/ops_alarm_sync.py + grm-ops-alarm.yml).

DB 없이 본다: 라벨->팀 표 고정, 경보 판정, 동기화 계획(멱등 입력), 이벤트 해석, 마이그레이션 텍스트 계약,
워크플로 안전 장치, 화면 렌더(Node). 행동(멱등·닫힘·재오픈·3일 경계·ops_home 가산)은 격리 PostgreSQL 에서
tests/sql/ops_center_alarm.sql 이 보고, 뮤테이션은 tests/run_ops_center_sql_mutations.py 가 CI 에서 돌린다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
import ops_alarm_sync as al  # noqa: E402

MIG = ROOT / "web" / "migrations" / "131_ops_alarm_tasks.sql"
MIG226 = ROOT / "web" / "migrations" / "226_ops_alarm_stops.sql"
WF = ROOT / ".github" / "workflows" / "grm-ops-alarm.yml"
OPS_JS = ROOT / "web" / "assets" / "admin-ops.js"
FIXTURE = ROOT / "tests" / "fixtures" / "ops_home_sample.json"


def _code(sql: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


def _issue(n, labels, state="open", title="t", pr=False, body=""):
    d = {"number": n, "title": title, "html_url": f"https://github.com/MINHOYEOM/grm-api-intake/issues/{n}",
         "state": state, "body": body, "labels": [{"name": x} for x in labels]}
    if pr:
        d["pull_request"] = {}
    return al.issue_view(d)


class MappingTest(unittest.TestCase):
    """라벨 -> 팀 표. 바꾸면 이 표가 같이 바뀌어야 한다(고정)."""

    CASES = [
        (["reconciliation", "reconcile-mfds"], "infra"),        # 원천 대조 경보
        (["reconciliation"], "infra"),
        (["reconcile-fda"], "infra"),                           # reconcile-<소스> 접두
        (["reconciliation", "reconcile-monitor"], "dev"),       # 감시 자체 실패는 개발팀(접두 규칙보다 위)
        (["reconcile-monitor"], "dev"),
        (["site-errors"], "dev"),                               # 사이트 오류 징후 -> 개발팀
        (["site-errors", "automation-warning"], "dev"),
        (["automation-failure"], "infra"),
        (["automation-warning"], "infra"),
        (["grm-intake", "automation-failure"], "infra"),
        (["source-verify"], "infra"),
        (["automation-warning", "grm-fda-coverage"], "brief"),  # 발행 전 점검은 수집 계열 라벨보다 우선
        (["grm-intake", "automation-warning", "grm-publish-watchdog"], "brief"),
        (["newsletter-freshness"], "brief"),
        (["newsletter-send-failed"], "brief"),
        (["newsletter-rehearsal"], "brief"),
        (["findings-detail-pending"], "translation"),
        (["findings-detail-stale"], "translation"),
        (["findings-docs"], "quality"),
        (["monthly-topics"], "quality"),
        (["quiz-freshness"], "education"),
        (["growth-weekly"], "growth"),
        (["findings-backlog"], "translation"),
        (["grm-findings", "automation-failure"], "quality"),    # 지적사항 파이프라인 실패는 데이터품질팀
        (["taxonomy-drift"], "quality"),
        (["classification-audit"], "quality"),
        (["grm-brand-new-monitor"], "situation-room"),          # 표에 없는 경보 -> 종합상황실
        (["automation-new-thing"], "situation-room"),
    ]

    def test_table(self):
        for labels, team in self.CASES:
            self.assertTrue(al.is_alarm(labels), labels)
            self.assertEqual(al.team_for(labels), team, labels)

    def test_label_order_does_not_matter(self):
        self.assertEqual(al.team_for(["grm-fda-coverage", "automation-warning"]), "brief")
        self.assertEqual(al.team_for(["reconcile-monitor", "reconciliation"]), "dev")

    def test_non_alarm_labels(self):
        for labels in ([], ["bug"], ["enhancement", "question"], ["dependencies", "python"]):
            self.assertFalse(al.is_alarm(labels), labels)

    def test_every_target_team_exists_in_seed(self):
        seed = (ROOT / "web" / "migrations" / "124_ops_center_seed.sql").read_text(encoding="utf-8")
        teams = {t for _, t in al.LABEL_TEAM} | {t for _, t in al.PREFIX_TEAM} | {al.FALLBACK_TEAM}
        for t in teams:
            self.assertRegex(seed, r"\('" + re.escape(t) + r"',", t)

    def test_labels_in_table_are_real(self):
        """표의 라벨이 워크플로가 실제로 쓰는 라벨인지(오타 방지) — 저장소 라벨 + 워크플로 문자열 전수."""
        blob = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / ".github" / "workflows").glob("*.yml"))
        blob += (ROOT / "source_reconcile.py").read_text(encoding="utf-8")
        for label, _ in al.LABEL_TEAM:
            self.assertIn(label, blob, label)

    def test_reconcile_monitor_rule_above_prefix(self):
        names = [k for k, _ in al.LABEL_TEAM]
        self.assertIn("reconcile-monitor", names)
        self.assertEqual(al.team_for(["reconcile-monitor", "reconcile-mfds"]), "dev")


class PlanTest(unittest.TestCase):
    def test_sync_plan(self):
        issues = [_issue(1274, ["reconciliation"]), _issue(1267, ["automation-warning", "grm-fda-coverage"]),
                  _issue(1255, ["automation-failure"]), _issue(1214, ["source-verify"]),
                  _issue(5, ["bug"]), _issue(6, ["automation-failure"], pr=True)]
        plan = al.plan_sync(issues, {1214, 999})
        self.assertEqual(plan["to_upsert"], [1214, 1255, 1267, 1274])       # 일괄 등록 대상 4건 · 버그/PR 제외
        self.assertEqual(plan["to_close_check"], [999])                      # DB 엔 열림인데 목록에 없다 -> 닫혔는지 확인
        self.assertEqual(al.plan_sync(issues, {1214, 999}), plan, "같은 입력은 같은 계획(멱등)")

    def test_rpc_args_same_for_same_issue(self):
        a = al.rpc_args(_issue(1274, ["reconciliation", "reconcile-mfds"], title="낙차"))
        b = al.rpc_args(_issue(1274, ["reconcile-mfds", "reconciliation"], title="낙차"))
        self.assertEqual(a, b, "라벨 순서가 달라도 같은 호출 -> 같은 업무")
        self.assertEqual(a["p_issue"], 1274)
        self.assertEqual(a["p_team"], "infra")
        self.assertEqual(a["p_state"], "open")
        self.assertTrue(a["p_url"].endswith("/issues/1274"))

    def test_closed_and_reopened_state(self):
        self.assertEqual(al.rpc_args(_issue(7, ["automation-failure"], state="closed"))["p_state"], "closed")
        self.assertEqual(al.rpc_args(_issue(7, ["automation-failure"], state="open"))["p_state"], "open")

    def test_neglect_comment_has_marker(self):
        c = al.neglect_comment(4)
        self.assertIn(al.NEGLECT_MARK, c)
        self.assertIn("4일째", c)


class StopTest(unittest.TestCase):
    """빨간 띠에 올릴 것과 할 일로 둘 것."""

    def _probe(self, mark, labels=("automation-failure",), title=al.PROBE_TITLE):
        return _issue(1, list(labels), title=title, body=f"실패한 점검\n{mark}")

    def test_stops(self):
        for iss, want in (
                (_issue(1, ["newsletter-send-failed"]), ["mail"]),
                (_issue(1, ["newsletter-freshness"]), ["mail"]),
                (_issue(1, ["grm-intake", "automation-failure"], title="GRM Intake 실패 — 2026-12-28"), ["intake"]),
                (self._probe("<!-- grm-stop: login site -->"), ["site", "login"]),
                (self._probe("<!-- grm-stop: search -->"), ["search"]),
                # 아래는 모두 할 일
                (self._probe("<!-- grm-stop:  -->"), []),                      # 파일·자료 신선도만 실패
                (self._probe("표시 없음"), []),
                (self._probe("<!-- grm-stop: nope -->"), []),
                (self._probe("<!-- grm-stop: login -->", labels=()), []),      # 라벨 없는 남의 이슈
                (self._probe("<!-- grm-stop: login -->", title="다른 제목"), []),
                (_issue(1, ["grm-intake", "automation-warning"], title="GRM Intake 운영 경고"), []),
                (_issue(1, ["newsletter-rehearsal"]), []), (_issue(1, ["site-errors"]), []),
                (_issue(1, ["automation-failure"], title="HC 실사 주간 재수집 실패"), [])):
            self.assertEqual(al.stop_areas(iss), want, iss)

    def test_rpc_args_carry_area_team_and_sentence(self):
        a = al.rpc_args(self._probe("<!-- grm-stop: login search -->"))
        self.assertEqual((a["p_labels"], a["p_team"]), (["automation-failure", "stop:search", "stop:login"], "dev"))   # 멈춤에는 rank 를 붙이지 않는다
        self.assertEqual(a["p_title"], "지적사항 검색이 되지 않거나 너무 느립니다 · 회원이 로그인하지 못합니다")
        # 라벨에 stop: 을 직접 달아도 띠에 올라가지 않는다
        self.assertEqual(al.rpc_args(_issue(1, ["automation-warning", "stop:login", "rank:0"]))["p_labels"], ["automation-warning"])

    def test_todo_rank_puts_what_visitors_see_first(self):
        rank = lambda *labels, title="t": int(al.rpc_args(_issue(1, list(labels), title=title))["p_labels"][-1].split(":")[1])  # noqa: E731
        order = [rank("reconciliation", title="[source-reconcile] 식약처 회수 — 원천에 없는데 DB 에 남은 문서가 있습니다(주간)"),
                 rank("findings-detail-pending"), rank("completeness-daily"), rank("findings-review-queue"), rank("reconciliation"),
                 rank("automation-failure", title="GRM 예약 지각 보완기 경보")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(set(order)), len(order))

    def test_counts_and_agencies_come_from_the_issue(self):
        for title, label, body, want in (
                ("t", "findings-detail-pending", "- 대기 **42**행(65592자) · 7일 넘음 **41**행(가장 오래된 것", "FDA 483 지적 41건의 상세 번역이 일주일 넘게 비어 있습니다"),
                ("t", "findings-detail-stale", "- 재번역 대기(stale): **3**행 · 잡문", "FDA 483 지적 3건의 번역을 다시 해야 합니다"),
                ("t", "findings-review-queue", "기한 3일 초과: **10**건\n- 소스별: FDA Warning Letter 14\n", "사람이 확인할 FDA 경고서한 지적 10건이 기한을 넘겼습니다"),
                ("t", "findings-review-queue", "기한 3일 초과: **10**건\n- 소스별: FDA Warning Letter 4 · MFDS 6\n", "사람이 확인할 지적 10건이 기한을 넘겼습니다"),
                ("t", "completeness-daily", "### 사람 필요\n- ECA 칸 — 사람 필요(4) · x\n- FDA 483 칸 — 사람 필요(1794) · y\n- fda483_ocr 자동 메움 — 사람 필요(1)\n\n### 메우는 중\n- EMA 칸 — 메우는 중(2)",
                 "수집하지 못한 내용이 있습니다: FDA 483 1,794건, ECA 4건"),
                ("t", "content-completeness", "**잘림 의심 0칸 · 안 쓰이는 칸 0개**\n## EMA 문서(PDF) 본문 빈칸\n\n**2행** — 원문", "EMA 문서 2건의 본문이 비었거나 잘렸습니다"),
                ("t", "content-completeness", "## 잘림 의심\n\n| 소스 | 칸 | 상한 |\n|---|---|---:|\n| MFDS | `a` | 480 |\n| MFDS | `b` | 480 |\n", "식약처 일부의 본문이 비었거나 잘렸습니다"),
                ("t", "reconciliation", "  - [silent_drop] MHRA Inspectorate: 이번 주 수집 0건 (기대", "영국 MHRA 소식 자료가 이번 주 0건으로 평소보다 적습니다"),
                ("t", "reconciliation", "  - [silent_drop] WHO: 이번 주 수집 0건\n  - [soft_drop] EMA: 이번 주 수집 2건", "이번 주에 들어온 자료가 평소보다 적습니다: WHO 0건, EMA 2건"),
                ("[GRM 경보] 조항 원문 개정 감시", "automation-warning", "### 수동 확인 필요 — 이번 주 자동 확인에 실패한 문서 2개\n\n- `eu_gmp/a` — x\n- `eu_gmp/b` — y\n\n### 상시 수동 확인 문서\n- `ich/q7` — z",
                 "EU GMP 규정 문서 2개가 바뀌었는지 확인하지 못했습니다"),
                ("GRM Intake 운영 경고", "automation-warning", "| 코드 | 소스 | 경과 | 내용 |\n|---|---|---|---|\n| `fda483-fulltext-gap` | FDA 483 | **8일째** | 483 전문 결손 531건 — 관찰은 |",
                 "FDA 483 531건의 전문이 비어 있습니다"),
                ("[GRM] 배치 PR 방치", "automation-failure", "- #1 https://x\n- #2 https://y", "자동으로 만든 번역·퀴즈 변경 2건이 반영되지 못하고 있습니다")):
            self.assertEqual(al.plain_title(_issue(1, [label], title=title, body=body)), want)
        # 읽지 못하거나 0 이면 수를 지어내지 않는다
        for label in ("findings-detail-pending", "completeness-daily", "content-completeness", "reconciliation", "findings-review-queue"):
            for body in ("", "모양이 바뀐 본문", "7일 넘음 **0**행"):
                self.assertEqual(al.plain_title(_issue(1, [label], body=body)), dict(al.PLAIN)[label])

    def test_count_patterns_match_what_the_monitors_write(self):
        sys.path.insert(0, str(ROOT))
        import source_reconcile as sr
        body = sr.issue_body(sr.SourceResult(key="k", source="FDA 483", label="l", slug="s", verdict=sr.V_OK, window_start="a", window_end="b",
                                             counts={k: 7 for k in ("missed", "listed", "collected", "excluded", "deferred", "pre_ledger", "deferred_recent", "deferred_overdue")}))
        self.assertEqual(al.plain_title(_issue(1, ["reconciliation"], title=sr.issue_title("FDA 483"), body=body)), "FDA 483 자료 7건이 수집되지 않았습니다")
        text = "".join((ROOT / p).read_text(encoding="utf-8") for p in ("content_completeness.py", "clause_revision_watch.py", "completeness_daily.py"))
        for piece in ("## EMA 문서(PDF) 본문 빈칸", "## 식약처 고시·안내서·법령 본문 빈칸", "## 잘림 의심", "자동 확인에 실패한 문서 ", "원문 개정 의심 — 문서 ", "사람 필요"):
            self.assertIn(piece, text)

    def _get(self, runs, jobs):
        def get(args):
            path = args[0]
            m = re.search(r"actions/workflows/([^/]+)/runs", path)
            return {"workflow_runs": runs.get(m[1], [])} if m else {"jobs": [{"steps": jobs[int(re.search(r"runs/(\d+)/jobs", path)[1])]}]}
        return get

    def test_last_checks_counts_only_runs_that_really_checked(self):
        ok = lambda name, at="2026-12-28T10:00:00Z", c="success": {"name": name, "conclusion": c, "completed_at": at}  # noqa: E731
        run = lambda i, event="schedule": {"id": i, "event": event, "html_url": f"https://github.com/a/b/actions/runs/{i}"}  # noqa: E731
        mail = al.CHECKS["mail"][1]
        got = al.last_checks("a/b", self._get(
            {"grm-site-probe.yml": [run(3), run(2)], "grm-newsletter-freshness.yml": [run(5, "workflow_dispatch"), run(4)], "grm-intake.yml": [run(6)]},
            {3: [ok("확인함: site"), ok("확인함: login", c="skipped")], 2: [ok("확인함: site", "2026-12-27T10:00:00Z"), ok("확인함: login", "2026-12-27T10:00:00Z")],
             5: [ok(mail)], 4: [ok(mail, "2026-12-22T06:00:00Z")], 6: [ok(al.CHECKS["intake"][1], c="skipped")]}))
        self.assertEqual({c["area"]: c["checked_at"][:10] for c in got}, {"site": "2026-12-28", "login": "2026-12-27", "mail": "2026-12-22"})

    def test_check_steps_exist_in_the_workflows(self):
        self.assertEqual(set(al.CHECKS), set(al.STOPS))
        for area, (wf, step, _) in al.CHECKS.items():
            text = (WF.parent / wf).read_text(encoding="utf-8")
            self.assertRegex(text, r'- name: "?' + re.escape(step) + r'"?\n', area)
        probe = (WF.parent / "grm-site-probe.yml").read_text(encoding="utf-8")
        for area in ("site", "search", "login"):
            self.assertIn(f"- name: \"확인함: {area}\"\n        if: ${{{{ !cancelled() && contains(steps.checked.outputs.areas, '{area}') }}}}", probe)
        self.assertLess(probe.index("확인함: login"), probe.index("- name: Surface scheduled failure"))

    def test_check_failure_does_not_stop_the_sync(self):
        log = []
        with mock.patch.object(al, "last_checks", side_effect=RuntimeError("secret")):
            al.run_checks("a/b", None, log)
        self.assertIn("RuntimeError", log[0])
        self.assertNotIn("secret", log[0])

    def test_every_known_alarm_has_a_plain_sentence(self):
        generic = {"automation-failure", "automation-warning", "grm-intake"}
        for label in [k for k, _ in al.LABEL_TEAM if k not in generic]:
            s = al.plain_title(_issue(1, [label], title=f"[{label}] raw"))
            self.assertNotEqual(s, al.PLAIN_FALLBACK, label)
        self.assertEqual(len({s for _, s in al.PLAIN}), len(al.PLAIN), "서로 다른 알림이 같은 문장으로 보이지 않는다")
        for _, s in (*al.PLAIN, *al.STOPS.values(), ("", al.PLAIN_FALLBACK)):
            self.assertRegex(s, r"(니다)$")
            self.assertNotRegex(s.replace("FDA", ""), r"[A-Za-z_\[\]]", s)
            self.assertNotRegex(s, "방치|경보|이슈|워크플로|캐시|델타")

    def test_plain_title(self):
        sys.path.insert(0, str(ROOT))
        import source_reconcile as sr
        for title, labels, want in (
                (sr.issue_title("FDA 483"), ["reconciliation"], "FDA 483 자료 일부가 수집되지 않았습니다"),
                (sr.DB_ONLY_ISSUE_TITLE, ["reconciliation"], "원본에 없는 식약처 회수 문서가 아직 공개돼 있습니다"),
                ("GRM 예약 지각 보완기 경보", ["automation-failure"], "정해진 시각에 돌지 않은 작업이 있습니다"),
                ("[예약 작업 실패] GRM KG Link", ["automation-failure"], al.PLAIN_FALLBACK),
                ("[머리] 새로운 문제가 생겼습니다", ["automation-warning"], "새로운 문제가 생겼습니다"),
                ("[source-reconcile] 원천 대조 감시 자체가 실패했습니다", ["reconciliation", "reconcile-monitor"], "수집한 자료를 원본과 맞춰 보지 못했습니다")):
            self.assertEqual(al.plain_title(_issue(1, labels, title=title)), want)

    def test_areas_match_the_probe_and_the_screen(self):
        sys.path.insert(0, str(ROOT))
        import site_probe
        self.assertLessEqual(set(site_probe.STOP_CHECKS), set(al.STOPS))
        block = OPS_JS.read_text(encoding="utf-8").split("var STOP_TEXT = {")[1].split("};")[0]
        self.assertEqual(dict(re.findall(r'(\w+): "([^"]+)"', block)), {k: v[1] for k, v in al.STOPS.items()})
        probe = (WF.parent / "grm-site-probe.yml").read_text(encoding="utf-8")
        self.assertIn("`<!-- grm-stop: ${stops.join(' ')} -->`", probe)
        self.assertIn("title = '" + al.PROBE_TITLE + "'", probe)
        self.assertIn("issue_number: existing.number, body });", probe)
        intake = (WF.parent / "grm-intake.yml").read_text(encoding="utf-8")
        close = intake.split("- name: Close failure issues on recovery")[1].split("- name:")[0]
        self.assertIn("if: success() && !inputs.dry_run", close)
        self.assertIn("i.title.startsWith('GRM Intake 실패 — ')", close)
        send = (WF.parent / "grm-newsletter-send.yml").read_text(encoding="utf-8")
        job = send.split("  close-on-recovery:")[1].split("  alert-on-failure:")[0]
        for need in ("outputs.mode == 'send'", "outputs.checked == 'true'", "needs.newsletter-en.result == 'success'", "labels: 'newsletter-send-failed'", "state: 'closed'"):
            self.assertIn(need, job)


class Migration226Test(unittest.TestCase):
    def test_contract(self):
        raw = MIG226.read_text(encoding="utf-8")
        self.assertNotIn(b"\r\n", MIG226.read_bytes())
        n = " ".join(_code(raw).split())
        self.assertEqual(sorted(re.findall(r"create or replace function ([a-z_]+\.[a-z_]+)\(", n)),
                         ["private.ops_alarm_summary", "public.ops_alarm_checks", "public.ops_alarm_neglect_scan"])
        self.assertEqual(re.findall(r"alter table (\S+)", n), ["public.ops_alarm_check"])
        self.assertEqual(re.findall(r"insert into (\S+)", n), ["public.ops_alarm_check"])
        self.assertIn("revoke all on public.ops_alarm_check from public, anon, authenticated;", n)
        self.assertIn("revoke all on function public.ops_alarm_checks(jsonb, timestamptz) from public, anon, authenticated;", n)
        areas = re.search(r"check \(area in \(([^)]*)\)\)", n)[1].replace("'", "").split(", ")
        self.assertEqual(areas, list(al.STOPS))
        self.assertEqual(re.findall(r"\(\d, '(\w+)', interval", n), list(al.STOPS))
        for bad in ("drop ", "delete from", "truncate", "cron.", "to authenticated", "to anon"):
            self.assertNotIn(bad, n, bad)
        self.assertEqual(n.count("set search_path = public"), 3)
        self.assertIn("revoke all on function private.ops_alarm_summary(timestamptz) from public, anon, authenticated;", n)


class MainTest(unittest.TestCase):
    def test_event_dry_run_and_skip(self):
        import os
        import tempfile
        env = {k: os.environ.get(k) for k in ("GITHUB_EVENT_PATH", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")}
        try:
            os.environ.pop("SUPABASE_URL", None)
            os.environ.pop("SUPABASE_SERVICE_ROLE_KEY", None)
            with tempfile.TemporaryDirectory() as d:
                for name, issue, want in (
                        ("alarm", {"number": 9, "title": "경보", "html_url": "https://github.com/a/b/issues/9", "state": "open",
                                   "labels": [{"name": "reconciliation"}]}, "[dry-run] #9 open"),
                        ("plain", {"number": 10, "title": "버그", "html_url": "https://github.com/a/b/issues/10", "state": "open",
                                   "labels": [{"name": "bug"}]}, "경보 라벨 없음")):
                    p = Path(d) / f"{name}.json"
                    p.write_text(json.dumps({"issue": issue}), encoding="utf-8")
                    os.environ["GITHUB_EVENT_PATH"] = str(p)
                    import io
                    import contextlib
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        self.assertEqual(al.main(["--mode", "event", "--dry-run"]), 0)
                    self.assertIn(want, buf.getvalue(), name)
        finally:
            for k, v in env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_stdout_guard_in_main(self):
        src = (ROOT / "web" / "ops_alarm_sync.py").read_text(encoding="utf-8")
        self.assertIn('stream.reconfigure(encoding="utf-8", errors="replace")', src)


class MigrationContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = MIG.read_text(encoding="utf-8")
        cls.sql = _code(cls.raw)
        cls.norm = " ".join(cls.sql.split())

    def test_file(self):
        self.assertNotIn(b"\r\n", MIG.read_bytes())
        self.assertEqual([p.name for p in MIG.parent.glob("131_*.sql")], [MIG.name])
        self.assertGreaterEqual(self.raw.count("--"), 30)
        self.assertIn("information_schema.routine_privileges", self.raw)
        self.assertIn("drop table if exists public.ops_alarm;", self.raw)

    def test_additive_only(self):
        for bad in ("drop table", "alter table public.ops_task", "alter table public.ops_team", "truncate", "delete from",
                    "insert into public.ops_team", "insert into public.ops_member", "cron.", "create or replace function private.ops_home_at"):
            self.assertNotIn(bad, self.norm, bad)
        made = re.findall(r"create or replace function ([a-z_]+\.[a-z_]+)\(", self.sql)
        self.assertEqual(sorted(made), ["private.ops_alarm_summary", "public.ops_alarm_neglect_scan", "public.ops_alarm_neglected",
                                        "public.ops_alarm_upsert", "public.ops_home"])
        self.assertEqual(re.findall(r"create table if not exists public\.(\w+)", self.sql), ["ops_alarm"])

    def test_table_locked_to_service_role(self):
        n = self.norm
        self.assertIn("alter table public.ops_alarm enable row level security;", n)
        self.assertIn("revoke all on public.ops_alarm from public, anon, authenticated;", n)
        self.assertIn("grant all on public.ops_alarm to service_role;", n)
        self.assertNotIn("create policy", n, "정책 없음 = 회원·관리자 토큰으로도 직접 못 읽음")
        self.assertNotIn("to authenticated", n.split("grant all on public.ops_alarm")[1].split("create or replace")[0])

    def test_function_grants(self):
        n = self.norm
        up = "public.ops_alarm_upsert(integer, text, text, text, text[], text, timestamptz)"
        for fn in (up, "public.ops_alarm_neglected(timestamptz)", "public.ops_alarm_neglect_scan(timestamptz)"):
            self.assertIn(f"revoke all on function {fn} from public, anon, authenticated;", n, fn)
            self.assertIn(f"grant execute on function {fn} to service_role;", n, fn)
        self.assertIn("revoke all on function private.ops_alarm_summary(timestamptz) from public, anon, authenticated;", n)
        self.assertNotIn("grant execute on function private.ops_alarm_summary", n)
        self.assertIn("grant execute on function public.ops_home() to authenticated;", n)
        for m in re.finditer(r"grant execute on function ([^;]*?) to ([^;]*);", n):
            if "ops_home" not in m.group(1):
                self.assertEqual(m.group(2).strip(), "service_role", m.group(0))
        self.assertEqual(self.sql.count("set search_path = public"), 5)

    def test_ops_home_additive_and_guarded(self):
        n = self.norm
        self.assertIn("if not coalesce(private.is_admin(), false) then raise exception 'ops_home: admin only' using errcode = '42501';", n)
        self.assertIn("return private.ops_home_at(now()) || jsonb_build_object('alarms', private.ops_alarm_summary(now()));", n)
        head = n.split("create or replace function public.ops_home()")[1].split("$$")[0]
        for tok in ("returns jsonb", "language plpgsql", "stable", "security definer", "set search_path = public"):
            self.assertIn(tok, head)
        # 반환 shape 가산만: 123 본체는 그대로, alarms 요약 키 고정
        self.assertIn("'open'", n)
        self.assertIn("'neglected'", n)
        self.assertIn("'neglect_days', 3", n)
        self.assertIn("'items'", n)

    def test_neglect_defined_in_one_place(self):
        self.assertEqual(self.sql.count("interval '3 days'"), 1)
        self.assertIn("p_now - t.updated_at > interval '3 days'", self.norm)

    def test_idempotency_key_and_url_guard(self):
        n = self.norm
        self.assertIn("issue_number integer primary key", n)
        self.assertIn("task_id bigint not null unique references public.ops_task(id)", n)
        self.assertIn("pg_advisory_xact_lock(hashtext('ops_alarm'), p_issue)", n)
        self.assertIn("'^https://github\\.com/[^ ]+$'", self.sql.replace("\n", " "))

    def test_no_mail_or_net(self):
        for bad in ("http_post", "pg_net", "net.http", "brevo", "mail"):
            self.assertNotIn(bad, self.norm.lower(), bad)

    def test_not_defined_in_other_migrations(self):
        for p in sorted(MIG.parent.glob("*.sql")):
            if p.name in (MIG.name, MIG226.name):   # 226 는 같은 두 함수의 새 판
                continue
            code = _code(p.read_text(encoding="utf-8"))
            for token in ("ops_alarm", "private.ops_alarm_summary"):
                self.assertNotIn(token, code, p.name)


class WorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wf = WF.read_text(encoding="utf-8")
        cls.code = "\n".join(l for l in cls.wf.splitlines() if not l.lstrip().startswith("#"))

    def test_triggers(self):
        self.assertIn("issues:\n    types: [opened, reopened, closed, labeled, unlabeled]", self.code)
        # 매시간: GITHUB_TOKEN 으로 닫힌 경보는 이벤트가 없어 동기화만이 업무를 닫는다(11-15)
        self.assertRegex(self.code, r"schedule:\n\s+- cron: '41 \* \* \* \*'")
        self.assertIn("workflow_dispatch:", self.code)
        names = re.findall(r"'([^']+)'", re.search(r"workflow_run:\n\s+workflows: \[(.+)\]", self.code)[1])
        self.assertEqual(len(names), 4)
        real = {re.match(r"name: *(.+)", l)[1].strip(" '\"") for p in WF.parent.glob("*.yml")
                for l in p.read_text(encoding="utf-8").splitlines()[:3] if l.startswith("name:")}
        self.assertLessEqual(set(names), real)
        self.assertNotRegex(self.code, r"(?m)^  pull_request(?:_target)?:")

    def test_reconcile_staleness_routes_to_ops_and_requires_apply_for_issue_writes(self):
        staleness = self.code.split("  reconcile-staleness:", 1)[1].split("\n  sync:", 1)[0]
        self.assertIn("github.event_name == 'schedule'", staleness)
        self.assertIn('python source_reconcile.py --check-freshness "$reports"', staleness)
        self.assertIn("::warning title=원천 대조 지연", staleness)
        self.assertIn("if: vars.GRM_RECONCILE_STALENESS_APPLY == 'true'", staleness)
        self.assertTrue(al.is_alarm(["reconcile-staleness"]))
        self.assertEqual(al.team_for(["reconcile-staleness"]), "infra")

    def test_default_off_and_dry_run(self):
        self.assertIn("ENABLED: ${{ vars.GRM_OPS_ALARM_ENABLED }}", self.code)
        self.assertIn('DRY="--dry-run"', self.code)
        self.assertRegex(self.code, r"dry_run:\n(?:.*\n)*?\s+default: true\n\s+type: boolean")
        self.assertIn('if [ "$ENABLED" = "true" ]; then', self.code)
        self.assertIn('[ "$DISPATCH_DRY" = "false" ] && DRY=""', self.code)

    def test_no_untrusted_input_in_shell(self):
        run = self.code.split("run: |")[-1]
        self.assertNotIn("github.event.issue", run)
        self.assertNotIn("${{", run, "run 블록에 표현식을 끼우지 않는다")
        self.assertNotIn("github.event.issue", self.code)

    def test_permissions_and_secrets(self):
        self.assertIn("permissions:\n  contents: read\n  issues: write", self.code)
        self.assertIn("persist-credentials: false", self.code)
        self.assertIn("::add-mask::$SUPABASE_SERVICE_ROLE_KEY", self.code)
        self.assertIn("secrets.SUPABASE_SERVICE_ROLE_KEY", self.code)
        self.assertNotIn("DECISION_MAIL", self.code, "결재 메일과 연결하지 않는다")
        for bad in ("sendmail", "brevo", "smtp", "api.brevo"):
            self.assertNotIn(bad, self.code.lower())

    def test_uses_pinned_actions_and_script(self):
        for m in re.finditer(r"uses: (\S+)", self.code):
            self.assertRegex(m.group(1), r"@[0-9a-f]{40}$", m.group(1))
        self.assertIn("web/ops_alarm_sync.py", self.code)


@unittest.skipUnless(shutil.which("node"), "Node.js required")
class RenderTest(unittest.TestCase):
    def _run(self, alarms):
        js = (
            "const ops=require(process.argv[1]);const d=JSON.parse(require('fs').readFileSync(process.argv[2],'utf8'));"
            "const before=ops.render(d,{});"
            "if(process.argv[3]!=='none')d.alarms=JSON.parse(process.argv[3]);"
            "console.log(JSON.stringify({a:ops.renderAlarms(d),all:ops.render(d,{}),before}));"
        )
        res = subprocess.run(["node", "-e", js, str(OPS_JS), str(FIXTURE), alarms],
                             capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_absent_or_zero_renders_nothing_and_page_unchanged(self):
        out = self._run("none")
        self.assertEqual(out["a"], "")
        self.assertEqual(out["all"], out["before"])
        # 226 적용 전 자료(stops·todos 없음)로도 깨지지 않고, 옛 '방치' 띠를 그리지 않는다
        out = self._run(json.dumps({"open": 3, "neglected": 2, "neglect_days": 3, "items": [{"issue": 1, "title": "x", "url": "", "days": 4, "team": "dev"}]}))
        self.assertEqual(out["a"], "")
        self.assertEqual(out["all"], out["before"])

    STOP = {"area": "login", "url": "https://github.com/a/b/issues/1", "team": "개발팀", "since": "2026-11-06T00:32:00+00:00", "working": False}
    TODO = {"title": "<img src=x onerror=1> 낙차", "url": "javascript:alert(1)", "team": "데이터품질팀", "days": 5, "working": False}

    def test_only_stops_are_red(self):
        out = self._run(json.dumps({"stops": [], "todos": [self.TODO], "todo_count": 1}))["a"]
        self.assertNotIn("oc-alarm", out)
        self.assertNotIn('role="alert"', out)
        self.assertIn("할 일로 남은 알림 1<", out)
        self.assertNotIn("<details open", out)
        out = self._run(json.dumps({"stops": [self.STOP], "todos": [self.TODO], "todo_count": 9}))["a"]
        band, todo = out.split("<details", 1)
        self.assertIn("지금 멈춘 서비스 1<", band)
        self.assertNotIn("낙차", band)
        self.assertNotIn("그 밖에", self._run(json.dumps({"todos": [self.TODO] * 5, "todo_count": 5}))["a"])

    def test_rest_opens_in_place_and_keeps_the_given_order(self):
        todos = [dict(self.TODO, title=f"일{i}", days=i) for i in range(8)]
        out = self._run(json.dumps({"todos": todos, "todo_count": 8}))["a"]
        first, more = out.split('<details class="oc-rest"><summary>그 밖에 3건</summary>')
        self.assertEqual(re.findall(r"일(\d)<", first), list("01234"))
        self.assertEqual(re.findall(r"일(\d)<", more), list("567"))

    def test_checks(self):
        now = "2026-11-06T00:32:00+00:00"
        c = lambda area, state, at=now: {"area": area, "state": state, "checked_at": at}  # noqa: E731
        text = lambda checks: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", self._run(json.dumps({"stops": [], "checks": checks}))["a"]))  # noqa: E731
        fine = text([c("site", "ok"), c("mail", "ok")])
        self.assertIn("멈춘 서비스 없음", fine)
        self.assertRegex(fine, r"사이트 \S+( \S+)? 09:32 확인 메일")
        bad = text([c("site", "ok"), c("login", "unknown", "2026-11-01T00:00:00+00:00"), c("mail", "unknown", None)])
        self.assertNotIn("멈춘 서비스 없음", bad)
        self.assertIn("확인하지 못한 서비스 2", bad)
        self.assertIn("로그인 확인하지 못했습니다 마지막 확인 11월 1일 09:00", bad)
        self.assertIn("메일 확인하지 못했습니다 확인한 기록이 없습니다", bad)
        stopped = text([c("site", "stopped"), c("mail", "ok")])
        self.assertIn("사이트 멈춤", stopped)
        self.assertNotIn("멈춘 서비스 없음", stopped)
        self.assertIn("확인하지 못했습니다", text([c("site", "새 상태")]))

    def test_one_line_says_what_and_who(self):
        busy = dict(self.STOP, area="mail", team="브리프편집팀", working=True, since="2026-10-01T00:00:00+00:00")
        out = self._run(json.dumps({"stops": [self.STOP, busy, dict(self.STOP, area="constructor")]}))["a"]
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", out))
        self.assertIn("회원이 로그인하지 못합니다 개발팀이 볼 일", text)
        self.assertIn("뉴스레터 발송이 끝나지 않았습니다 브리프편집팀이 보는 중 10월 1일부터 자세히", text)
        self.assertIn("멈춘 서비스가 있습니다", text)
        self.assertNotIn("function", text)

    def test_escaped(self):
        out = self._run(json.dumps({"stops": [dict(self.STOP, team="<img>", url="javascript:1")], "todos": [self.TODO], "todo_count": 1}))["a"]
        self.assertNotIn("<img", out)
        self.assertNotIn("javascript:", out)
        self.assertIn("5일째", out)

    def test_wiring(self):
        admin = (ROOT / "web" / "assets" / "admin.js").read_text(encoding="utf-8")
        html = (ROOT / "web" / "templates" / "admin.html").read_text(encoding="utf-8")
        self.assertIn('id="grm-oc-alarms"', html)
        self.assertIn("window.GRMOps.renderAlarms(state.opsHome)", admin)
        self.assertIn(".oc-alarm{", html)


if __name__ == "__main__":
    unittest.main()
