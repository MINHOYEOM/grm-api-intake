# -*- coding: utf-8 -*-
"""편집팀 보류·실패 경보 — 판정·중복 방지·본문(발송 함수는 가짜)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import editorial_hold_alert as eha  # noqa: E402

BRANCH = "claude/company-2026-12-07"
REPO = "OWNER/repo"
SECRET_TO = "ceo-secret@example.com"
SECRET_KEY = "KEY-SECRET-123"
REASON = "merge_parts exit 1 — 데스크 계획(delta.E)에 data0009-44340 이 있으나 스캐폴드에 없음"


class FakeGH:
    def __init__(self):
        self.issues = []          # {"number","title"}
        self.comments = {}        # number -> [{"body"}]
        self.created = 0

    def get(self, path, **params):
        assert path == "/issues"
        return list(self.issues)

    def paged(self, path, key=None):
        n = int(path.split("/")[2])
        return list(self.comments.get(n, []))

    def create_issue(self, title, body):
        self.created += 1
        n = 100 + self.created
        self.issues.append({"number": n, "title": title})
        return n

    def comment(self, number, text):
        self.comments.setdefault(number, []).append({"body": text})


ENV = {"GRM_APPROVAL_MAIL_TO": SECRET_TO, "NEWSLETTER_API_KEY": SECRET_KEY, "GRM_NEWSLETTER_SENDER_EMAIL": "s@example.com"}


def _env(name):
    return ENV.get(name, "")


class Base(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = td.name
        self.sent = []

    def mailer(self, *a):
        self.sent.append(a)

    def put(self, fname, doc, date="2026-12-07"):
        p = os.path.join(self.root, "company", "run", date, fname)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)

    def go(self, gh, enabled=True, branch=BRANCH, env=_env):
        return eha.process(self.root, branch, REPO, gh, enabled, mailer=self.mailer, env=env)


class FindHoldsTest(Base):
    def test_hold_and_fail_found_complete_ignored(self):
        self.put("desk.json", {"status": "완료"})
        self.put("copyedit.json", {"status": "보류", "code_gate": {"message": "합치기 실패: x"}})
        h = eha.find_holds(self.root, "2026-12-07")
        self.assertEqual([(x["stage"], x["status"], x["reason"]) for x in h], [("교열", "보류", "합치기 실패: x")])
        self.put("desk.json", {"status": "실패", "reason": "낡은 main 에서 만든 브랜치"})
        self.assertEqual([x["stage"] for x in eha.find_holds(self.root, "2026-12-07")], ["데스크", "교열"])

    def test_benign_desk_hold_is_not_alerted(self):
        self.put("desk.json", {"status": "보류", "reason": "이미 발행 길에 들어간 호"})
        self.assertEqual(eha.find_holds(self.root, "2026-12-07"), [])

    def test_missing_or_broken_files_are_skipped(self):
        with open(os.path.join(self.root, "x"), "w") as f:
            f.write("{")
        self.assertEqual(eha.find_holds(self.root, "2026-12-07"), [])

    def test_branch_date(self):
        self.assertEqual(eha.date_of_branch(BRANCH), "2026-12-07")
        self.assertIsNone(eha.date_of_branch("claude/company-rehearsal-1128a"))
        self.assertIsNone(eha.date_of_branch("main"))


class MessageTest(unittest.TestCase):
    H = {"stage": "교열", "status": "보류", "reason": REASON}

    def test_three_lines_with_branch_link(self):
        url = eha.branch_url(REPO, BRANCH, "2026-12-07")
        lines = eha.lines_of("2026-12-07", self.H, url)
        self.assertEqual(len(lines), 3)
        self.assertIn("교열", lines[0])
        self.assertIn("보류", lines[0])
        self.assertIn("data0009-44340", lines[1])
        self.assertEqual(lines[2], f"브랜치 · {url}")
        self.assertTrue(url.startswith("https://github.com/OWNER/repo/tree/claude/company-2026-12-07/"))
        subject, html = eha.build_mail("2026-12-07", self.H, url)
        self.assertEqual(subject, "[GRM 경보] 2026-12-07 브리프 교열 보류")
        self.assertEqual(html.count('<p style="margin:0 0 10px'), 3)

    def test_reason_is_one_line_and_capped_and_escaped(self):
        h = dict(self.H, reason=eha._one_line("a\n\nb " + "x" * 500))
        self.assertNotIn("\n", h["reason"])
        self.assertLessEqual(len(h["reason"]), eha.REASON_MAX)
        _, html = eha.build_mail("2026-12-07", dict(self.H, reason="<script>"), "https://x/y")
        self.assertNotIn("<script>", html)

    def test_key_changes_with_date_stage_or_reason_only(self):
        k = eha.alert_key("2026-12-07", "교열", "r")
        self.assertEqual(k, eha.alert_key("2026-12-07", "교열", "r"))
        for other in (("2026-12-14", "교열", "r"), ("2026-12-07", "데스크", "r"), ("2026-12-07", "교열", "r2")):
            self.assertNotEqual(k, eha.alert_key(*other))


class ProcessTest(Base):
    def test_first_push_sends_mail_and_issue_comment_once(self):
        self.put("copyedit.json", {"status": "보류", "reason": REASON})
        gh = FakeGH()
        self.assertEqual(self.go(gh), 0)
        self.assertEqual(len(self.sent), 1)
        api_key, _, sender, to, subject, html = self.sent[0]
        self.assertEqual((api_key, to), (SECRET_KEY, SECRET_TO))
        self.assertIn("[GRM 경보]", subject)
        self.assertIn("data0009-44340", html)
        n = gh.issues[0]["number"]
        bodies = [c["body"] for c in gh.comments[n]]
        self.assertEqual(len(bodies), 2)                       # 이슈 경보 + 메일 표식
        self.assertTrue(any(eha.KEY_MARK.split("{")[0] in b for b in bodies))
        self.assertTrue(any(eha.MAIL_MARK.split("{")[0] in b for b in bodies))

    def test_same_date_stage_reason_is_never_sent_twice(self):
        self.put("copyedit.json", {"status": "보류", "reason": REASON})
        gh = FakeGH()
        self.go(gh)
        self.go(gh)
        self.go(gh)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(gh.created, 1)
        self.assertEqual(len(gh.comments[gh.issues[0]["number"]]), 2)

    def test_changed_reason_alerts_again(self):
        gh = FakeGH()
        self.put("copyedit.json", {"status": "보류", "reason": REASON})
        self.go(gh)
        self.put("copyedit.json", {"status": "실패", "reason": "09:25 마감 못 함"})
        self.go(gh)
        self.assertEqual(len(self.sent), 2)

    def test_desk_and_copyedit_are_separate_alerts(self):
        self.put("desk.json", {"status": "보류", "reason": "handoff 없음(08:10 까지 대기)"})
        self.put("copyedit.json", {"status": "보류", "reason": REASON})
        self.go(FakeGH())
        self.assertEqual(len(self.sent), 2)

    def test_nothing_to_alert_for_complete_or_rehearsal(self):
        self.put("copyedit.json", {"status": "완료"})
        gh = FakeGH()
        self.assertEqual(self.go(gh), 0)
        self.assertEqual(self.go(gh, branch="claude/company-rehearsal-1128a"), 0)
        self.assertEqual((self.sent, gh.created), ([], 0))

    def test_mail_failure_keeps_issue_alert_and_retries_next_push(self):
        self.put("copyedit.json", {"status": "보류", "reason": REASON})
        gh = FakeGH()

        def boom(*a):
            raise RuntimeError(f"Brevo 발송 실패 {SECRET_TO}")
        self.mailer = boom
        self.assertEqual(self.go(gh), 1)
        n = gh.issues[0]["number"]
        self.assertEqual(len(gh.comments[n]), 1)               # 이슈 경보만, 메일 표식 없음
        self.mailer = lambda *a: self.sent.append(a)
        self.assertEqual(self.go(gh), 0)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(gh.comments[n]), 2)               # 이슈 경보는 중복 0

    def test_missing_recipient_fails_loud_but_issue_recorded(self):
        self.put("copyedit.json", {"status": "보류", "reason": REASON})
        gh = FakeGH()
        self.assertEqual(self.go(gh, env=lambda n: ""), 1)
        self.assertEqual(self.sent, [])
        self.assertEqual(len(gh.comments[gh.issues[0]["number"]]), 1)

    def test_switch_off_skips_mail_only(self):
        self.put("copyedit.json", {"status": "보류", "reason": REASON})
        gh = FakeGH()
        self.assertEqual(self.go(gh, enabled=False), 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(len(gh.comments[gh.issues[0]["number"]]), 1)

    def test_logs_never_contain_recipient_or_key(self):
        import contextlib
        import io
        self.put("copyedit.json", {"status": "보류", "reason": REASON})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.go(FakeGH())
            self.go(FakeGH(), env=lambda n: "bad" if n == "GRM_APPROVAL_MAIL_TO" else "")
        for secret in (SECRET_TO, SECRET_KEY, "bad"):
            self.assertNotIn(secret, out.getvalue() + err.getvalue())


class WorkflowWiringTest(unittest.TestCase):
    def test_workflow_triggers_and_default_on(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(root, ".github", "workflows", "grm-editorial-hold-alert.yml"), encoding="utf-8") as f:
            wf = f.read()
        for needle in ("claude/company-*", "company/run/**/desk.json", "company/run/**/copyedit.json",
                       "issues: write", "GRM_APPROVAL_MAIL_TO", "add-mask", "web/editorial_hold_alert.py"):
            self.assertIn(needle, wf)
        with open(os.path.join(root, "web", "editorial_hold_alert.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('!= "false"', src)                       # 기본 켜짐 — false 일 때만 끈다


if __name__ == "__main__":
    unittest.main()
