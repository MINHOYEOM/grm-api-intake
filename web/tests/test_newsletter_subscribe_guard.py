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
        self.deletes = []
        self.lists = []
        self.fail_create = False
        self.already_in = set()      # 격리 리스트에 이미 있는 주소 — Brevo 는 전부 이미 있으면 400
        self.add_error = None        # 다른 400 을 흉내
        self.list_contacts = {}
        self.recipients = {"lists": [3], "exclusionLists": [], "segments": []}   # Brevo GET 실제 모양

    def get(self, url, params=None, timeout=None):
        if url.endswith("/contacts/lists"):
            return Resp({"lists": self.lists})
        if url.endswith("/contacts/folders"):
            return Resp({"folders": [{"id": 1}]})
        if "/contacts/lists/" in url:
            lid = int(url.split("/contacts/lists/")[1].split("/")[0])
            rows = self.list_contacts.get(lid, CONTACTS)
            return Resp({"contacts": rows, "count": len(rows)})
        return Resp({"recipients": self.recipients})

    def delete(self, url, timeout=None):
        self.deletes.append(url)
        r = Resp({})
        r.status_code = 204
        return r

    def post(self, url, data=None, timeout=None):
        self.posts.append((url, json.loads(data) if data else None))
        if url.endswith("/contacts/add"):
            if self.add_error:
                r = Resp({"code": "invalid_parameter", "message": self.add_error})
                r.status_code = 400
                return r
            body = json.loads(data)
            if body["emails"] and all(e in self.already_in for e in body["emails"]):
                r = Resp({"code": "invalid_parameter",
                          "message": "Contact already in list and/or does not exist"})
                r.status_code = 400
                return r
            return Resp({})
        if url.endswith("/contacts/lists"):
            if self.fail_create:
                r = Resp({"message": "no"})
                r.status_code = 400
                return r
            return Resp({"id": 88})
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

    def test_fails_closed_when_list_cannot_be_created(self):
        self.s.fail_create = True
        with self.assertRaises(RuntimeError):
            self.create()
        self.assertFalse([p for p in self.s.posts if p[0].endswith("/emailCampaigns")])

    def test_creates_named_list_when_missing(self):
        self.create()
        mk = [p for p in self.s.posts if p[0].endswith("/contacts/lists")][0]
        self.assertEqual(mk[1], {"name": "GRM 격리(가짜가입)", "folderId": 1})
        camp = [p for p in self.s.posts if p[0].endswith("/emailCampaigns")][0]
        self.assertEqual(camp[1]["recipients"]["exclusionListIds"], [88])

    def test_reuses_existing_named_list(self):
        self.s.lists = [{"id": 66, "name": "GRM 격리(가짜가입)"}]
        self.create()
        self.assertFalse([p for p in self.s.posts if p[0].endswith("/contacts/lists")])
        camp = [p for p in self.s.posts if p[0].endswith("/emailCampaigns")][0]
        self.assertEqual(camp[1]["recipients"]["exclusionListIds"], [66])

    def test_quarantines_and_excludes(self):
        os.environ["GRM_NEWSLETTER_QUARANTINE_LIST_ID"] = "7"
        self.create()
        add = [p for p in self.s.posts if p[0].endswith("/contacts/lists/7/contacts/add")][0]
        self.assertEqual(add[1]["emails"], ["u47@x.com", "a@bad.com"])
        camp = [p for p in self.s.posts if p[0].endswith("/emailCampaigns")][0]
        self.assertEqual(camp[1]["recipients"]["exclusionListIds"], [7])

    def test_already_quarantined_does_not_block_create(self):
        # 2026-12-14 국문 발송 중단: 의심 주소가 이미 격리 리스트에 있으면 add 가 400 → 발송이 죽었다.
        os.environ["GRM_NEWSLETTER_QUARANTINE_LIST_ID"] = "6"
        self.s.already_in = {"u47@x.com", "a@bad.com"}
        cid = self.create()
        self.assertEqual(cid, "9")
        camp = [p for p in self.s.posts if p[0].endswith("/emailCampaigns")][0]
        self.assertEqual(camp[1]["recipients"]["exclusionListIds"], [6])
        self.assertEqual(camp[1]["recipients"]["listIds"], [3])

    def test_other_add_400_still_fails_closed(self):
        os.environ["GRM_NEWSLETTER_QUARANTINE_LIST_ID"] = "6"
        self.s.add_error = "Invalid email format"
        with self.assertRaises(RuntimeError):
            self.create()
        self.assertFalse([p for p in self.s.posts if p[0].endswith("/emailCampaigns")])

    # ── 리허설: 실발송과 같은 경로(격리·생성·검문), 발송 0, 초안 삭제 ──────────────
    def rehearse(self):
        return self.b.rehearse(name="n [REHEARSAL]", subject="s", html="h", list_ids=[3],
                               sender_name="a", sender_email="a@b.c")

    def test_rehearse_walks_send_path_without_sending(self):
        os.environ["GRM_NEWSLETTER_QUARANTINE_LIST_ID"] = "6"
        self.s.already_in = {"u47@x.com", "a@bad.com"}        # 12-14 장애 상황 그대로
        self.s.recipients = {"lists": [3], "exclusionLists": [6], "segments": []}
        self.s.list_contacts = {6: [CONTACTS[3], CONTACTS[4]]}
        self.rehearse()
        self.assertTrue([p for p in self.s.posts if p[0].endswith("/contacts/lists/6/contacts/add")])
        camp = [p for p in self.s.posts if p[0].endswith("/emailCampaigns")][0]
        self.assertEqual(camp[1]["recipients"]["exclusionListIds"], [6])
        self.assertFalse([p for p in self.s.posts if "sendNow" in p[0]])
        self.assertEqual(self.s.deletes, [self.b._url("/emailCampaigns/9")])

    def test_rehearse_fails_loudly_on_brevo_error(self):
        os.environ["GRM_NEWSLETTER_QUARANTINE_LIST_ID"] = "6"
        self.s.add_error = "Invalid email format"
        with self.assertRaises(RuntimeError):
            self.rehearse()
        self.assertFalse([p for p in self.s.posts if p[0].endswith("/emailCampaigns")])

    def test_rehearse_deletes_draft_even_if_check_fails(self):
        os.environ["GRM_NEWSLETTER_QUARANTINE_LIST_ID"] = "6"
        self.s.recipients = {"lists": [3], "exclusionLists": [], "segments": []}
        self.s.list_contacts = {6: []}                        # 제외 리스트에 의심 주소가 없음
        with self.assertRaises(RuntimeError):
            self.rehearse()
        self.assertEqual(len(self.s.deletes), 1)

    def test_rehearse_requires_suffix(self):
        with self.assertRaises(ValueError):
            self.b.rehearse(name="n", subject="s", html="h", list_ids=[3],
                            sender_name="a", sender_email="a@b.c")

    def test_test_campaign_skips_guard(self):
        self.create("n [TEST]")
        self.assertEqual(len(self.s.posts), 1)

    def test_send_blocks_reused_draft_without_exclusion(self):
        with self.assertRaises(RuntimeError):
            self.b.send_campaign("5")

    def test_send_passes_when_suspects_in_exclusion_lists(self):
        # 12-07 캠페인 48: Brevo GET 은 exclusionLists 로 준다. 격리 리스트에 의심 2명이 다 있으면 발송.
        self.s.recipients = {"lists": [3], "exclusionLists": [6], "segments": []}
        self.s.list_contacts = {6: [CONTACTS[3], CONTACTS[4]]}
        self.b.send_campaign("48")
        self.assertTrue([p for p in self.s.posts if p[0].endswith("/emailCampaigns/48/sendNow")])

    def test_send_blocks_when_exclusion_list_misses_a_suspect(self):
        self.s.recipients = {"lists": [3], "exclusionLists": [6], "segments": []}
        self.s.list_contacts = {6: [CONTACTS[3]]}           # a@bad.com 이 격리 안 됨
        with self.assertRaises(RuntimeError):
            self.b.send_campaign("48")
        self.assertFalse([p for p in self.s.posts if "sendNow" in p[0]])

    def test_send_accepts_post_style_exclusion_key(self):
        self.s.recipients = {"listIds": [3], "exclusionListIds": [6]}
        self.s.list_contacts = {6: [CONTACTS[3], CONTACTS[4]]}
        self.b.send_campaign("48")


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
