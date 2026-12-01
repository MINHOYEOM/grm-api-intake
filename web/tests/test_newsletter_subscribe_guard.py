"""구독 폭탄 가드 — 가입 경로 없는 신규 가입은 발송 대상에서 빠진다(뮤테이션 검증 대상)."""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import newsletter as nl  # noqa: E402


def c(i, created, path=None, email=None):
    a = {"DOUBLE_OPT-IN": "1"}
    if path:
        a["SIGNUP_PATH"] = path
    return {"id": i, "email": email or f"u{i}@x.com", "createdAt": created, "attributes": a}


CONTACTS = [
    c(1, "2026-06-30T06:57:42+02:00"),                       # 옛 가입, 경로 없음 → 정상
    c(35, "2026-11-09T23:33:11+01:00"),                      # 경로 속성 도입 전 → 정상
    c(38, "2026-11-11T00:58:44+01:00", "/glossary/x/"),      # 경로 있음
    c(47, "2026-11-30T16:59:12+01:00"),                      # 의심
    c(59, "2026-12-01T16:28:34+01:00", email="A@Bad.com"),   # 의심(대소문자)
]


class Resp:
    status_code = 200

    def __init__(self, body):
        self._b = body

    def json(self):
        return self._b


class Sess:
    def __init__(self):
        self.headers = {}
        self.posts = []

    def get(self, url, params=None, timeout=None):
        if "/contacts/lists/" in url:
            return Resp({"contacts": CONTACTS, "count": len(CONTACTS)})
        return Resp({"recipients": {"listIds": [3]}})

    def post(self, url, data=None, timeout=None):
        self.posts.append((url, json.loads(data) if data else None))
        return Resp({"id": 9})


class GuardTest(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        os.environ.pop("GRM_NEWSLETTER_QUARANTINE_LIST_ID", None)
        self.s = Sess()
        self.b = nl.BrevoSender("k", session=self.s)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def create(self, name="n"):
        return self.b.create_campaign(name=name, subject="s", html="h", list_ids=[3],
                                      sender_name="a", sender_email="a@b.c")

    def test_is_suspect(self):
        self.assertEqual([x["id"] for x in CONTACTS if nl.is_suspect_contact(x)], [47, 59])

    def test_fails_closed_without_quarantine_list(self):
        with self.assertRaises(RuntimeError):
            self.create()
        self.assertEqual(self.s.posts, [])

    def test_quarantines_and_excludes(self):
        os.environ["GRM_NEWSLETTER_QUARANTINE_LIST_ID"] = "7"
        self.create()
        add = [p for p in self.s.posts if p[0].endswith("/contacts/lists/7/contacts/add")][0]
        self.assertEqual(add[1]["emails"], ["u47@x.com", "a@bad.com"])
        camp = [p for p in self.s.posts if p[0].endswith("/emailCampaigns")][0]
        self.assertEqual(camp[1]["recipients"]["exclusionListIds"], [7])

    def test_test_campaign_skips_guard(self):
        self.create("n [TEST]")
        self.assertEqual(len(self.s.posts), 1)

    def test_send_blocks_reused_draft_without_exclusion(self):
        with self.assertRaises(RuntimeError):
            self.b.send_campaign("5")


if __name__ == "__main__":
    unittest.main()


class SignupPathCountsTest(unittest.TestCase):
    def test_counts_by_path_and_none_line(self):
        import growth_weekly as gw
        cs = [c(1, "2026-11-30T10:00:00+09:00", "/a/"), c(2, "2026-11-30T11:00:00+09:00", "/a/"),
              c(3, "2026-11-30T12:00:00+09:00"), c(4, "2026-11-20T12:00:00+09:00", "/b/")]
        r = gw.signup_path_counts(cs, "2026-11-30", "2026-12-06")
        self.assertEqual(r["rows"], [("/a/", 2)])
        self.assertEqual(r["none"], 1)
        html = gw.build_report_html({"week_start": "2026-11-30", "week_end": "2026-12-06"}, {}, r)
        self.assertIn("경로 없음", html)
