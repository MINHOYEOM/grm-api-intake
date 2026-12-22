"""구독 폭탄 즉시 격리 스윕 · 확정 구독자 보정(176) — 멱등·마스킹·종료 코드·렌더·마이그레이션 계약."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
ROOT = WEB.parent
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(ROOT))
import newsletter as nl  # noqa: E402
import quarantine_sweep as qs  # noqa: E402
import quarantine_release as qr  # noqa: E402
import growth_daily as gd  # noqa: E402
import collect_newsletter_subscribers as cns  # noqa: E402


def c(i, created, path=None, email=None):
    a = {"DOUBLE_OPT-IN": "1"}
    if path:
        a["SIGNUP_PATH"] = path
    return {"id": i, "email": email or f"victim{i}@example.com", "createdAt": created, "attributes": a}


KO = [
    c(1, "2026-06-30T06:57:42+02:00"),                     # 옛 가입 — 정상
    c(2, "2026-11-20T10:00:00+01:00", "/glossary/"),       # 경로 있음
    c(3, "2026-12-01T16:28:34+01:00"),                     # 의심
    c(4, "2026-12-02T16:28:34+01:00", email="Bomb@Bad.com"),  # 의심(대소문자)
]


class Resp:
    status_code = 200

    def __init__(self, body):
        self._b = body

    def json(self):
        return self._b


class Sess:
    def __init__(self, quarantined=()):
        self.headers = {}
        self.posts = []
        self.quarantined = list(quarantined)

    def get(self, url, params=None, timeout=None):
        if url.endswith("/contacts/lists/3/contacts"):
            return Resp({"contacts": KO if (params or {}).get("offset", 0) == 0 else []})
        if url.endswith("/contacts/lists/7/contacts"):
            return Resp({"contacts": [c(i, "2026-12-01T00:00:00+00:00", email=e)
                                      for i, e in enumerate(self.quarantined)]})
        if url.endswith("/contacts/lists"):
            return Resp({"lists": [{"id": 7, "name": "GRM 격리(가짜가입)"}]})
        return Resp({})

    def post(self, url, data=None, timeout=None):
        self.posts.append((url, json.loads(data)))
        return Resp({})


def member(**attrs):
    """회원 옵트인 서버가 남기는 모양(SIGNUP_PATH 를 남기기 전)."""
    a = {"SOURCE": "signup-optin", "CONSENT_AT": "2026-12-22T06:44:20.901Z", "CONSENT_VER": "optin-v2", **attrs}
    return {"id": 9, "email": "member@example.com", "createdAt": "2026-12-22T07:44:21.137+01:00",
            "attributes": {k: v for k, v in a.items() if v is not None}}


class MemberConsentTest(unittest.TestCase):
    def test_member_optin_is_not_suspect(self):
        self.assertFalse(nl.is_suspect_contact(member()))
        self.assertFalse(nl.is_suspect_contact(member(SOURCE="login-nudge")))

    def test_path_alone_is_enough_after_attribute_fallback(self):
        # 동의 근거 속성이 400 으로 빠져도 가입 경로는 남는다(newsletter-optin 2차 시도).
        self.assertFalse(nl.is_suspect_contact(
            member(SOURCE=None, CONSENT_AT=None, CONSENT_VER=None, SIGNUP_PATH="/member/signup-optin/")))

    FAKES = {
            "속성 없음": member(SOURCE=None, CONSENT_AT=None, CONSENT_VER=None),
            "SOURCE 만": member(CONSENT_AT=None),
            "CONSENT_AT 만": member(SOURCE=None),
            "모르는 SOURCE": member(SOURCE="anything"),
            "서버 형식이 아닌 시각": member(CONSENT_AT="2026-12-22"),
            "생성보다 앞선 동의": member(CONSENT_AT="2026-12-01T00:00:00.000Z"),
            "구독 폼으로 흉내": member(**{"DOUBLE_OPT-IN": "1"}),
    }

    def test_fakes_are_still_caught(self):
        for name, contact in self.FAKES.items():
            with self.subTest(name):
                self.assertTrue(nl.is_suspect_contact(contact))


    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_admin_function_uses_the_same_rule(self):
        cases = [*self.FAKES.values(), *KO, member(), member(SOURCE="login-nudge"),
                 member(SIGNUP_PATH="/member/signup-optin/"), dict(member(), createdAt=None)]
        prog = ('import("./logic.ts").then(m => console.log(JSON.stringify('
                'JSON.parse(process.argv[1]).map(m.isSuspect))))')
        r = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", "-e", prog, json.dumps(cases)],
                           cwd=ROOT / "supabase/functions/admin-brevo", capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        self.assertEqual(json.loads(r.stdout), [nl.is_suspect_contact(x) for x in cases])


class ReleaseTest(unittest.TestCase):
    """격리 해제 — 서버 동의 기록이 있는 연락처만, 격리 리스트에서만, 기본은 미리보기."""

    def run_main(self, contact, *argv, status=200):
        s = Sess()
        resp = Resp(contact)
        resp.status_code = status
        get = s.get
        s.get = lambda url, **kw: resp if url.endswith("/contacts/9") else get(url, **kw)
        real = nl.BrevoSender
        out = io.StringIO()
        with patch.dict(os.environ, {"NEWSLETTER_API_KEY": "k", "GRM_NEWSLETTER_QUARANTINE_LIST_ID": ""}), \
                patch.object(nl, "BrevoSender", lambda k: real(k, session=s)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = qr.main(["--contact-id", "9", *argv])
        self.assertNotIn("example.com", out.getvalue())
        return code, s.posts, out.getvalue()

    def test_preview_is_default(self):
        code, posts, out = self.run_main(dict(member(), listIds=[4, 7]))
        self.assertEqual((code, posts), (0, []))
        self.assertIn("would_release", out)

    def test_apply_removes_from_quarantine_list_only(self):
        code, posts, _ = self.run_main(dict(member(), listIds=[4, 7]), "--apply")
        self.assertEqual(code, 0)
        self.assertEqual([(u.split("/v3")[1], b) for u, b in posts], [("/contacts/lists/7/contacts/remove", {"ids": [9]})])

    def test_refuses_without_member_consent(self):
        for contact in (*MemberConsentTest.FAKES.values(), c(9, "2026-12-01T00:00:00Z", "/glossary/")):
            code, posts, out = self.run_main(dict(contact, listIds=[3, 7]), "--apply")
            self.assertEqual((code, posts), (1, []), out)

    def test_not_quarantined_and_api_failure(self):
        code, posts, out = self.run_main(dict(member(), listIds=[4]), "--apply")
        self.assertEqual((code, posts), (0, []))
        self.assertIn("not_quarantined", out)
        self.assertEqual(self.run_main({"message": "bad a@example.com"}, "--apply", status=404)[:2], (3, []))

    def test_workflow_is_manual_and_defaults_to_preview(self):
        wf = (ROOT / ".github/workflows/grm-quarantine-release.yml").read_text(encoding="utf-8")
        self.assertNotIn("schedule:", wf)
        self.assertIn("default: false", wf)
        self.assertIn("group: signup-quarantine-sweep", wf)
        self.assertNotIn("${{ inputs", wf.split("run: |", 1)[1])

    def test_admin_release_contract(self):
        ts = (ROOT / "supabase/functions/admin-brevo/index.ts").read_text(encoding="utf-8")
        block = ts.split('postAction === "release_quarantine"', 1)[1].split("if (postAction ===", 1)[0]
        self.assertLess(block.index("would_be_requarantined"), block.index("/contacts/remove"))
        self.assertIn('audit(ctx, "brevo.release_quarantine"', block)
        self.assertNotIn("listId()", block.replace("quarantineListId()", ""))
        js = (WEB / "assets" / "admin.js").read_text(encoding="utf-8")
        self.assertIn('action === "release_quarantine" && !window.confirm(', js)
        self.assertIn("풀어도 다시 격리됨", js)


class SweepTest(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        os.environ.pop("GRM_NEWSLETTER_QUARANTINE_LIST_ID", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def run_sweep(self, quarantined=()):
        s = Sess(quarantined)
        rep = qs.sweep(nl.BrevoSender("k", session=s), [3])
        return rep, s

    def test_quarantines_only_suspects_and_only_adds(self):
        rep, s = self.run_sweep()
        self.assertEqual((rep["suspects_in_lists"], rep["newly_quarantined"], rep["verdict"]), (2, 2, "alarm"))
        adds = [p for p in s.posts if p[0].endswith("/contacts/lists/7/contacts/add")]
        self.assertEqual(len(adds), 1)
        self.assertEqual(sorted(adds[0][1]["emails"]), ["bomb@bad.com", "victim3@example.com"])
        # 구독 리스트에서 빼거나 지우는 호출은 없다
        self.assertFalse([p for p in s.posts if "remove" in p[0] or "blacklist" in p[0].lower()])
        self.assertEqual(len(s.posts), 1)

    def test_idempotent_when_already_quarantined(self):
        rep, s = self.run_sweep(quarantined=["victim3@example.com", "BOMB@bad.com"])
        self.assertEqual((rep["newly_quarantined"], rep["already_quarantined"], rep["verdict"]), (0, 2, "ok"))
        self.assertEqual(s.posts, [])

    def test_only_the_new_one_is_added(self):
        rep, s = self.run_sweep(quarantined=["victim3@example.com"])
        self.assertEqual(rep["newly_quarantined"], 1)
        self.assertEqual(s.posts[0][1]["emails"], ["bomb@bad.com"])

    def test_dry_run_adds_nothing(self):
        s = Sess()
        rep = qs.sweep(nl.BrevoSender("k", session=s), [3], dry_run=True)
        self.assertEqual(rep["newly_quarantined"], 2)
        self.assertEqual(s.posts, [])

    def test_report_has_counts_only(self):
        rep, _ = self.run_sweep()
        blob = json.dumps(rep, ensure_ascii=False).lower()
        self.assertNotIn("@", blob)
        self.assertNotIn("victim", blob)


class MainExitCodeTest(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self._orig = nl.BrevoSender
        os.environ.update({"NEWSLETTER_API_KEY": "k", "GRM_NEWSLETTER_LIST_ID": "3",
                           "GRM_NEWSLETTER_LIST_ID_EN": "", "GRM_NEWSLETTER_QUARANTINE_LIST_ID": "7"})
        _td = tempfile.TemporaryDirectory()
        self.addCleanup(_td.cleanup)
        self.tmp = _td.name
        self.out = str(Path(self.tmp) / "o.json")

    def tearDown(self):
        nl.BrevoSender = self._orig
        os.environ.clear()
        os.environ.update(self._env)

    def run_main(self, quarantined=()):
        sess = Sess(quarantined)
        nl.BrevoSender = lambda key: self._orig(key, session=sess)
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = qs.main(["--output", self.out])
        return code, buf.getvalue() + err.getvalue()

    def test_exit_1_when_new_quarantined_and_no_addresses_in_output(self):
        code, text = self.run_main()
        self.assertEqual(code, 1)
        self.assertNotIn("@", text.replace("::error::", ""))
        self.assertNotIn("victim", text)
        self.assertNotIn("@", Path(self.out).read_text(encoding="utf-8"))

    def test_exit_0_when_nothing_new(self):
        code, _ = self.run_main(quarantined=["victim3@example.com", "bomb@bad.com"])
        self.assertEqual(code, 0)

    def test_exit_3_when_quarantine_fails_and_error_is_scrubbed(self):
        class Boom(Sess):
            def post(self, url, data=None, timeout=None):
                raise RuntimeError("failed for victim3@example.com")
        sess = Boom()
        nl.BrevoSender = lambda key: self._orig(key, session=sess)
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = qs.main(["--output", self.out])
        self.assertEqual(code, 3)
        self.assertNotIn("victim3@example.com", err.getvalue())

    def test_exit_2_without_config(self):
        os.environ.pop("NEWSLETTER_API_KEY")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(qs.main(["--output", self.out]), 2)

    def test_scrub_masks_addresses(self):
        self.assertNotIn("victim3@example.com", qs.scrub("x victim3@example.com y"))

    def test_uses_guard_functions_not_copies(self):
        src = (WEB / "quarantine_sweep.py").read_text(encoding="utf-8")
        for name in ("find_suspect_emails", "quarantine(", "ensure_quarantine_list"):
            self.assertIn(name, src)
        self.assertNotIn("SIGNUP_PATH", re.sub(r'""".*?"""', "", src, flags=re.S).replace("# ", ""))


class WorkflowTest(unittest.TestCase):
    WF = (ROOT / ".github" / "workflows" / "grm-signup-quarantine-sweep.yml").read_text(encoding="utf-8")

    def test_schedule_every_three_hours_and_same_env_as_send(self):
        self.assertIn("cron: '23 */3 * * *'", self.WF)
        for v in ("GRM_NEWSLETTER_LIST_ID", "GRM_NEWSLETTER_LIST_ID_EN", "GRM_NEWSLETTER_QUARANTINE_LIST_ID"):
            self.assertIn(v, self.WF)

    def test_no_artifact_upload_and_read_only_permissions(self):
        self.assertNotIn("upload-artifact", self.WF)
        self.assertIn("contents: read", self.WF)


class CollectorOverlapTest(unittest.TestCase):
    def test_counts_by_list_ids(self):
        rows = [{"email": "a@x.com", "listIds": [3, 7]}, {"email": "b@x.com", "listIds": [7]},
                {"email": "c@x.com", "listIds": [3, 7]}]
        self.assertEqual(cns.count_overlap(rows, 3), 2)

    def test_falls_back_to_email_intersection_without_list_ids(self):
        rows = [{"email": "A@x.com"}, {"email": "b@x.com"}]
        self.assertEqual(cns.count_overlap(rows, 3, lambda: ["a@x.com", "z@x.com"]), 1)

    def test_empty_quarantine_is_zero(self):
        self.assertEqual(cns.count_overlap([], 3), 0)


def _payload(q):
    p = {"version": 2, "report_date": "2026-12-07",
         "growth": {"report_date": "2026-12-07", "day": {"best_visits": 50, "best_visits_sample_interval": 1.0},
                    "trend_14d": [], "funnel": {"day": {"submits": 1}, "this_week_submits": 2},
                    "referrers": {}, "countries": {"day": []},
                    "newsletter": {"latest": {"total": 100, "snap_date": "2026-12-08", "blacklisted": 0},
                                   "delta_since_previous": 40, "delta_7d": 60},
                    "data_quality": {"rum_present_on_date": True}, "week_compare": {}},
         "search": {}, "pages": {}, "mail": {}}
    if q is not None:
        p["newsletter_quarantine"] = q
    return p


class RenderTest(unittest.TestCase):
    def test_confirmed_subtracts_overlap_and_shows_both_numbers(self):
        q = {"available": True, "raw_total": 100, "quarantined": 37, "quarantine_list_total": 41,
             "confirmed": 63, "delta_since_previous": 3, "delta_7d": 5}
        md = gd.render_daily(_payload(q))
        self.assertIn("구독자 **63**(+3, 7일 +5)", md)
        self.assertIn("Brevo 원래 100명 − 격리 겹침 37명", md)
        self.assertNotIn("구독자 **100**", md)

    def test_unknown_delta_is_dash_not_raw_delta(self):
        q = {"available": True, "raw_total": 100, "quarantined": 37, "quarantine_list_total": 37,
             "confirmed": 63, "delta_since_previous": None, "delta_7d": None}
        self.assertIn("구독자 **63**(—, 7일 —)", gd.render_daily(_payload(q)))

    def test_falls_back_to_raw_when_not_available(self):
        for q in (None, {"available": False, "raw_total": 100, "confirmed": None}):
            md = gd.render_daily(_payload(q))
            self.assertIn("구독자 **100**(+40, 7일 +60)", md)
            self.assertIn("격리 보정 없음", md)


class MigrationTest(unittest.TestCase):
    SQL = (WEB / "migrations" / "176_newsletter_quarantine_confirmed.sql").read_text(encoding="utf-8")

    def test_additive_and_null_means_unmeasured(self):
        low = self.SQL.lower()
        self.assertNotRegex(low, r"\bdrop\s+(table|function|column)")
        self.assertIn("add column if not exists quarantined_overlap", low)
        self.assertNotRegex(low, r"quarantined_overlap integer[^,]*default")   # 0 으로 채우지 않는다
        self.assertNotRegex(low, r"create\s+or\s+replace\s+function\s+public\.growth_daily_v2\s*\(")

    def test_v2_patched_from_live_definition_once(self):
        self.assertIn("pg_get_functiondef", self.SQL)
        self.assertIn("public.newsletter_quarantine_summary(d)", self.SQL)
        self.assertIn("position('newsletter_quarantine' in src) > 0", self.SQL)   # 멱등

    def test_service_role_only(self):
        for sig in ("newsletter_quarantine_summary(date)", "growth_daily_v2(date)"):
            self.assertIn(f"revoke all on function public.{sig} from public, anon, authenticated", self.SQL)
            self.assertIn(f"grant execute on function public.{sig} to service_role", self.SQL)


if __name__ == "__main__":
    unittest.main()
