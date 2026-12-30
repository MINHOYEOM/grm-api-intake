"""회원 알림 메일: 무엇을 언제 알리나, 두 번 보내지 않나, 기록에 무엇이 남지 않나."""
import copy
import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import member_alert_copy as mc  # noqa: E402
import member_alert_service as ma  # noqa: E402

CASES = json.loads((ROOT / "tests/fixtures/member_deadline_cases.json").read_text(encoding="utf-8"))["cases"]
SEQ, UID, MAIL = "201601358", "00000000-0000-4000-8000-000000000001", "someone@example.test"


def case(name):
    return copy.deepcopy(next(c for c in CASES if c["name"].startswith(name)))


def member(signal, **kw):
    seqs = [SEQ]
    s = dict(copy.deepcopy(signal), match={"seqs": seqs})
    m = {"user_id": UID, "lang": "ko", "signals": [s], "active": seqs, "seen": [s["id"]],
         "since": "2026-01-01", "told": [], "lost": []}
    return dict(m, **kw)


def kinds(m, today, told=()):
    return ma.tally(ma.pending(ma.member_todos(m, today), set(told)))


class NoAnswers(unittest.TestCase):
    """회원에게 묻지 않는다: 공고에 적힌 날짜마다 알린다(공용 시험 자료의 실제 공고로 본다)."""

    def test_every_date_of_every_notice(self):
        signals = {json.dumps(c["signal"], sort_keys=True): c["signal"] for c in CASES}.values()
        self.assertGreaterEqual(len({s["id"] for s in signals}), 4)
        for s in signals:
            days = sorted({x["due"] for x in s["stages"] if x["due"]})
            self.assertTrue(days)
            for d in days:
                for back, kind in ((90, "due90"), (30, "due30"), (7, "due7"), (0, "due7"), (-1, None)):
                    with self.subTest(s["src"], due=d, back=back):
                        day = (datetime.fromisoformat(d) - timedelta(days=back)).date().isoformat()
                        got = {t.unit[1]: t.kind for t in ma.item_todos(s, SEQ, day)}
                        self.assertEqual(got.get(d), kind)   # 12-30 지난 기한은 보내지 않는다
                        self.assertEqual(set(got), {x for x in days if ma.bucket(x, day)})

    def test_next_due_of_the_shared_cases_is_always_told(self):
        """화면과 메일이 같은 기준(deadlines)을 쓴다: 공용 자료의 next_due 가 90일 안이면 그 날짜가 알릴 일에 있다."""
        near = 0
        for c in CASES:
            d = c["expect"]["next_due"]
            got = {t.unit[1]: t.kind for t in ma.item_todos(c["signal"], SEQ, c["today"])}
            if d and ma.bucket(d, c["today"]):
                near += 1
                self.assertIn(got.get(d), ("due7", "due30", "due90"), c["name"])
            for t in c["expect"]["tracks"]:
                for x in t["stages"]:
                    if x["passed"] and ma.bucket(x["due"], c["today"]):
                        self.assertEqual(got[x["due"]], "late", c["name"])
        self.assertGreater(near, 5)

    def test_same_day_deadlines_go_in_one_mail(self):
        s = case("527 ")["signal"]        # 두 갈래의 2027-03-31 은 한 건
        self.assertEqual(kinds(member(s), "2027-03-25"), {"due7": 1})
        two = dict(copy.deepcopy(s), id="other", match={"seqs": [SEQ]})
        m = member(s)
        m["signals"].append(two)
        self.assertEqual(kinds(dict(m, seen=[s["id"], "other"]), "2027-03-25"), {"due7": 2})


class When(unittest.TestCase):
    def setUp(self):
        self.m = member(case("527 ")["signal"])   # 기한 2027-03-31, 06-30, 12-31

    def walk(self, start, days, skip=()):
        told, out = set(), []
        d = datetime.fromisoformat(start)
        for i in range(days):
            day = (d + timedelta(days=i)).date().isoformat()
            left = ma.pending(ma.member_todos(self.m, day), told)
            if left and day not in skip:
                out.append((day, ma.tally(left)))
                told |= {k for t in left for k in t.keys}
        return out

    def test_once_each_at_90_30_7_and_the_day_after(self):
        # 12-30 기한마다 90·30·7일 전 각 한 번. 지난 뒤에는 보내지 않는다.
        self.assertEqual(self.walk("2026-12-28", 400), [
            ("2026-12-31", {"due90": 1}), ("2027-03-01", {"due30": 1}), ("2027-03-24", {"due7": 1}),
            ("2027-04-01", {"due90": 1}), ("2027-05-31", {"due30": 1}), ("2027-06-23", {"due7": 1}),
            ("2027-10-02", {"due90": 1}), ("2027-12-01", {"due30": 1}), ("2027-12-24", {"due7": 1})])

    def test_a_missed_run_is_caught_the_next_day(self):
        got = self.walk("2027-05-01", 70, skip=("2027-05-01", "2027-05-31", "2027-07-01"))
        self.assertEqual([d for d, _ in got], ["2027-05-02", "2027-06-01", "2027-06-23"])

    def test_deadlines_before_joining_stay_on_the_page(self):
        m = dict(self.m, since="2027-04-10")
        self.assertEqual(kinds(m, "2027-04-10"), {"due90": 1})
        self.assertEqual(kinds(dict(m, since="2027-03-31"), "2027-04-10"), {"due90": 1})   # 등록 때 이미 지난 기한도, 그 뒤 지난 기한도 없다

    def test_adding_a_company_keeps_the_past_deadline_of_the_other(self):
        """12-30 지난 기한은 누구에게도 보내지 않는다 — 회사를 더해도, 먼저 등록한 회사여도."""
        m = dict(self.m, since="2027-04-01")
        self.assertNotIn("late", kinds(dict(m, starts={SEQ: "2027-01-01"}), "2027-04-01"))
        self.assertNotIn("late", kinds(dict(m, starts={SEQ: "2027-04-01"}), "2027-04-01"))
        self.assertNotIn("late", kinds(m, "2027-04-01"))

    def test_moved_date_counts_again(self):
        told = {k for t in ma.member_todos(self.m, "2027-06-25") for k in t.keys}
        self.assertEqual(kinds(self.m, "2027-06-25", told), {})
        for x in self.m["signals"][0]["stages"]:
            if x["due"] == "2027-06-30":
                x["due"] = "2027-07-20"
        self.assertEqual(kinds(self.m, "2027-06-25", told), {"due30": 1})

    def test_inactive_products_are_silent(self):
        self.assertTrue(kinds(self.m, "2027-06-25"))
        self.assertEqual(kinds(dict(self.m, active=[]), "2027-06-25"), {})

    def test_reviewed_marks_no_longer_change_mail(self):
        # 12-30 '확인함'을 뺐다. 옛 함수가 confirmed 를 주어도 읽지 않고 기한마다 원래 규칙대로 보낸다.
        sid = self.m["signals"][0]["id"]
        plain, stages = self.m, self.m["signals"][0]["stages"]
        self.m["signals"][0]["stages"] = [x for x in stages if x["due"] == "2027-06-30"]
        want = [{"due90": 1}, {"due30": 1}, {"due7": 1}]
        for confirmed in ([], [{"signal": sid, "day": "2027-04-01"}]):
            self.m = dict(plain, confirmed=confirmed)
            self.assertEqual([k for _, k in self.walk("2027-04-01", 120)], want)
        self.assertEqual(kinds(dict(plain, seen=[], confirmed=[{"signal": sid, "day": "2026-12-28"}]), "2026-12-28"), {"new": 1})
        self.assertNotIn("confirmed", (ROOT / "member_alert_service.py").read_text(encoding="utf-8").split('"""', 2)[2])

    def test_new_signal_once(self):
        m = dict(self.m, seen=[])
        self.assertEqual(kinds(m, "2026-12-28"), {"new": 1})
        self.assertEqual(kinds(m, "2026-12-28", {m["signals"][0]["id"] + "|new"}), {})
        self.assertEqual(kinds(dict(m, active=[]), "2026-12-28"), {})
        firm_wide = {"id": "a1", "kind_code": "action", "match": {}, "reach": ["firm"]}      # 회사 전체 처분: 이어진 제품 없음
        self.assertEqual(kinds(dict(m, signals=[firm_wide], active=[]), "2026-12-28"), {"new": 1})
        recall = {"id": "r1", "kind_code": "recall", "match": {"seqs": [SEQ]}}
        self.assertEqual(kinds(dict(m, signals=[recall], active=[]), "2026-12-28"), {"new": 1})

    def test_single_stage_notice_has_deadlines_too(self):
        s = {"id": "one", "kind_code": "reevaluation", "stages": [{"key": "a", "due": "2027-01-20", "label": "x"}], "match": {}}
        self.assertEqual(kinds(member(s), "2026-12-28"), {"due30": 1})

    def test_other_dates_are_not_submission_deadlines(self):
        s = {"id": "usp", "kind_code": "ingredient", "due": "2027-01-20", "match": {}}
        self.assertEqual(kinds(member(s), "2026-12-28"), {})

    def test_pruned_records_do_not_come_back(self):
        """1년 뒤 기록이 지워져도(told 가 비어도) 옛 기한을 다시 알리지 않는다."""
        self.assertLess(ma.STALE_DAYS, 365)
        self.assertEqual(kinds(self.m, "2027-07-02"), {})   # 6-30 기한이 지난 다음 날 — 보내지 않는다
        self.assertEqual(kinds(self.m, "2029-07-02"), {})


class Copy(unittest.TestCase):
    def test_only_counts_and_our_own_link(self):
        for lang, path in (("ko", "/me/"), ("en", "/en/me/")):
            mail = mc.build({k: 1 for k in mc.KINDS}, lang=lang, site_base_url="https://grm-solutions.com/")
            self.assertIn("https://grm-solutions.com" + path, mail["html"])
            self.assertIn(f'https://grm-solutions.com{path}#alerts"', mail["html"])
            self.assertEqual(mail["html"].count("href="), 2)
            for k in mc.KINDS:
                self.assertIn(mc.COPY[lang][k][0], mail["text"])
        self.assertEqual(set(mc.COPY["ko"]), set(mc.COPY["en"]))
        self.assertNotRegex(mc.build({k: 2 for k in mc.KINDS}, lang="en", site_base_url="https://x.test")["html"], "[가-힣]")

    def test_past_deadline_is_only_a_fact(self):
        for lang, bad in (("ko", "미제출|제출"), ("en", "(?i)submi|overdue|missed")):
            mail = mc.build({k: 2 for k in mc.KINDS}, lang=lang, site_base_url="https://x.test")
            self.assertNotRegex(mail["subject"] + mail["html"] + mail["text"], bad)

    def test_most_urgent_first(self):
        self.assertTrue(mc.build({"new": 3, "due30": 1}, lang="ko", site_base_url="https://x.test")["subject"].startswith("기한 30일 전 1건"))
        self.assertNotIn("late", mc.KINDS)                   # 12-30 지난 기한 갈래 없음


class FakeStore:
    def __init__(self, members, mails=None):
        self.m, self.rows, self.log = members, mails or {}, []

    def members(self): return self.m
    def prune(self): pass
    def emails(self, ids): return {i: MAIL for i in ids}
    def open_mails(self, since):
        return [dict(r, user_id=k[0], day=k[1]) for k, r in self.rows.items() if r["status"] in ("sending", "sent")]

    def claim(self, row):
        k = (row["user_id"], row["day"])
        if k in self.rows and self.rows[k]["status"] != "failed":
            return False
        self.rows[k] = dict(row)
        return True

    def mark(self, u, d, **ch): self.rows[(u, d)].update(ch)


class FakeMailer:
    def __init__(self, results=(), refused="", events=()):
        self.results, self.why, self.ev, self.sent = list(results), refused, list(events), []

    def refused(self, email): return self.why
    def events(self, *a): return self.ev

    def send(self, to, mail, off_url=""):
        self.sent.append((to, mail) if not off_url else (to, dict(mail, off_url=off_url)))
        return self.results.pop(0) if self.results else ("sent", "<id>")


NOW = datetime(2027, 6, 24, 23, 30, tzinfo=timezone.utc)     # KST 2027-06-25


class Run(unittest.TestCase):
    def setUp(self):
        self.m = member(case("527 ")["signal"], since="2027-04-10")

    def go(self, store, mailer, **kw):
        return ma.run(store, mailer, send=True, now=NOW, **kw)

    def test_same_day_twice_sends_once(self):
        st, ml = FakeStore([self.m]), FakeMailer()
        self.go(st, ml); self.go(st, ml)
        self.assertEqual(len(ml.sent), 1)
        self.assertEqual(st.rows[(UID, "2027-06-25")]["status"], "sent")

    def test_backup_run_after_the_link_run_sends_nothing_more(self):
        """연결 뒤 실행과 예비 실행이 같은 날 모두 돈다. 그 사이 새 시그널이 들어와도 그날은 한 통, 새것은 이튿날."""
        st, ml = FakeStore([self.m]), FakeMailer()
        at = lambda h, m, d=25: datetime(2027, 6, d, h, m, tzinfo=ma.KST)  # noqa: E731
        ma.run(st, ml, send=True, now=at(7, 50))
        late = {"id": "mfds-raw:2", "kind_code": "recall", "match": {}, "published": "2027-06-25"}
        told = st.rows[(UID, "2027-06-25")]["keys"]
        st.m = [dict(self.m, signals=self.m["signals"] + [late], told=told)]
        ma.run(st, ml, send=True, now=at(10, 37))
        self.assertEqual((len(ml.sent), list(st.rows)), (1, [(UID, "2027-06-25")]))
        ma.run(st, ml, send=True, now=at(7, 50, 26))
        self.assertEqual((len(ml.sent), st.rows[(UID, "2027-06-26")]["keys"]), (2, ["mfds-raw:2|new"]))

    def test_deadline_goes_the_same_day_without_the_link_run(self):
        st, ml = FakeStore([self.m]), FakeMailer()
        self.m["signals"][0]["stages"] = [{"key": "a", "due": "2027-07-02", "track": None}]
        ma.run(st, ml, send=True, now=datetime(2027, 6, 25, 10, 37, tzinfo=ma.KST))
        self.assertEqual(st.rows[(UID, "2027-06-25")]["counts"], {"due7": 1})

    def test_cap_counts_the_whole_day(self):
        other = dict(member(case("527 ")["signal"], since="2027-04-10"), user_id=UID[:-1] + "9")
        st, ml = FakeStore([self.m, other]), FakeMailer()
        self.go(st, ml, cap=1)
        self.assertTrue(self.go(st, ml, cap=1)["stopped_at_limit"])
        self.assertEqual(len(ml.sent), 1)

    def test_link_run_outside_mail_hours_touches_nothing(self):
        at = lambda h, m: datetime(2027, 6, 25, h, m, tzinfo=ma.KST)  # noqa: E731
        self.assertEqual([ma.mail_hours(at(*t)) for t in ((4, 43), (6, 59), (7, 0), (20, 59), (21, 0), (0, 10))],
                         [False, False, True, True, False, False])
        with mock.patch.object(ma, "mail_hours", return_value=False), mock.patch.object(ma, "Store") as store, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(ma.main(["--after-link", "--send"]), 0)
        store.assert_not_called()

    def test_workflow_follows_the_link_and_keeps_a_later_backup(self):
        wf = ROOT / ".github/workflows"
        text = (wf / "grm-member-alert-mail.yml").read_text(encoding="utf-8")
        link = (wf / "grm-mfds-signal-products.yml").read_text(encoding="utf-8").splitlines()[0].removeprefix("name: ")
        self.assertIn(f'workflow_run:\n    workflows: ["{link}"]', text)
        self.assertEqual([x.strip() for x in text.splitlines() if "- cron:" in x], ["- cron: '37 1 * * *'"])

    def test_firm_wide_action_without_products_goes_once(self):
        """이어진 제품이 없는 처분(match 가 비고 reach 만 있음): 새 시그널로 한 번 나가고 이튿날에는 나가지 않는다."""
        s = {"id": "mfds-raw:1", "kind_code": "action", "match": {}, "reach": ["firm"], "published": "2027-06-24"}
        m = dict(self.m, signals=[s], active=[], seen=[])
        st, ml = FakeStore([m]), FakeMailer()
        self.go(st, ml)
        row = st.rows[(UID, "2027-06-25")]
        self.assertEqual((len(ml.sent), row["keys"], row["counts"]), (1, ["mfds-raw:1|new"], {"new": 1}))
        st.m = [dict(m, told=row["keys"])]
        ma.run(st, ml, send=True, now=NOW + timedelta(days=1))
        self.assertEqual((len(ml.sent), len(st.rows)), (1, 1))

    def test_inspection_goes_once_and_past_ones_stay_quiet(self):
        past = [{"id": f"mfds-raw:p{i}", "kind_code": "inspection", "match": {}} for i in range(5)]
        new = {"id": "mfds-raw:i1", "kind_code": "inspection", "match": {}}
        m = dict(self.m, signals=[*past, new], active=[], seen=[p["id"] for p in past])
        self.assertEqual(kinds(m, "2027-06-29"), {"new": 1})
        self.assertEqual(kinds(m, "2027-06-29", ["mfds-raw:i1|new"]), {})
        self.assertEqual(kinds(dict(m, seen=[s["id"] for s in m["signals"]]), "2027-06-29"), {})
        self.assertEqual(kinds(dict(m, signals=[{"id": "x", "kind_code": "inspection"}], seen=[]), "2027-06-29"), {"new": 1})

    def test_unknown_result_is_not_resent_the_same_day(self):
        st, ml = FakeStore([self.m]), FakeMailer([("unknown", "")])
        self.assertIn("send_unknown", self.go(st, ml)["errors"])
        self.go(st, ml)
        self.assertEqual(len(ml.sent), 1)

    def test_definite_failure_is_retried(self):
        st, ml = FakeStore([self.m]), FakeMailer([("failed", "")])
        self.go(st, ml); self.go(st, ml)
        self.assertEqual(len(ml.sent), 2)

    def test_limit_stops_and_urgent_goes_first(self):
        self.m["signals"][0]["stages"] = [{"key": "a", "due": "2027-07-20", "track": None}]
        other = dict(member(case("527 ")["signal"], since="2027-04-10"), user_id=UID[:-1] + "9")
        st, ml = FakeStore([self.m, other]), FakeMailer()
        r = self.go(st, ml, cap=1)
        self.assertTrue(r["stopped_at_limit"])
        self.assertIn("기한 7일 전", ml.sent[0][1]["subject"])
        self.assertEqual(list(st.rows), [(other["user_id"], "2027-06-25")])   # 넘친 회원은 기록이 없어 다음 날 다시 나간다
        st, ml = FakeStore([self.m, other]), FakeMailer([("limit", "")])
        self.assertTrue(self.go(st, ml)["stopped_at_limit"])
        self.assertEqual(len(ml.sent), 1)
        self.assertEqual({r["status"] for r in st.rows.values()}, {"failed"})

    def test_blocked_address_is_recorded_not_sent(self):
        st, ml = FakeStore([self.m]), FakeMailer(refused="unsubscribed")
        self.go(st, ml)
        row = st.rows[(UID, "2027-06-25")]
        self.assertEqual((ml.sent, row["status"], row["reason"]), ([], "blocked", "unsubscribed"))
        self.assertEqual(row["items"], [{"signal": self.m["signals"][0]["id"], "kind": "due7"}])
        st2 = FakeStore([dict(self.m, lost=row["keys"])])
        self.go(st2, ml)
        self.assertEqual(st2.rows, {})
        ok = FakeMailer()                                  # 주소가 고쳐지면 받지 못한 일이 나간다
        self.go(FakeStore([dict(self.m, lost=row["keys"])]), ok)
        self.assertEqual(len(ok.sent), 1)

    def test_dry_run_writes_nothing(self):
        st = FakeStore([self.m])
        ma.run(st, None, send=False, now=NOW)
        self.assertEqual(st.rows, {})

    def test_stuck_in_sending_is_settled_the_next_day(self):
        """표를 잡은 뒤 끊긴 줄: Brevo 에 없으면 다음 날 다시 보내고, 있으면 다시 보내지 않고, 못 물어보면 그대로 둔다."""
        def next_day(events):
            keys = sorted({k for t in ma.member_todos(self.m, "2027-06-24") for k in t.keys})
            st = FakeStore([dict(self.m)], {(UID, "2027-06-24"): {"status": "sending", "message_id": None, "keys": keys}})
            st.members = lambda: [dict(self.m, told=[k for r in st.rows.values() if r["status"] in ("sending", "sent", "delivered")
                                                     for k in r["keys"]])]
            ml = FakeMailer()
            ml.events = events
            return self.go(st, ml), st.rows[(UID, "2027-06-24")]["status"], len(ml.sent)

        def down(*a): raise ma.Failed("events:timeout")
        self.assertEqual(next_day(lambda *a: [])[1:], ("failed", 1))
        self.assertEqual(next_day(lambda *a: [{"event": "requests", "messageId": "<z>"}])[1:], ("sent", 0))
        r, status, sent = next_day(down)
        self.assertEqual((status, sent, r["errors"]), ("sending", 0, ["events:timeout"]))

    def test_settle(self):
        row = {"status": "sent", "message_id": "<a>"}
        ev = lambda *n, i="<a>": [{"event": x, "messageId": i} for x in n]  # noqa: E731
        self.assertEqual(ma.outcome(row, ev("requests", "delivered", "opened")), "delivered")
        self.assertEqual(ma.outcome(row, ev("requests", "hardBounces")), "bounced")
        self.assertEqual(ma.outcome(row, ev("hardBounces", i="<b>")), "")
        self.assertEqual(ma.outcome(row, []), "")
        lost = {"status": "sending", "message_id": None}
        self.assertEqual(ma.outcome(lost, []), "failed")
        self.assertEqual(ma.outcome(lost, ev("requests")), "sent")
        st = FakeStore([], {(UID, "2027-06-24"): dict(row)})
        self.go(st, FakeMailer(events=ev("hardBounces")))
        self.assertEqual(st.rows[(UID, "2027-06-24")]["status"], "bounced")

    def test_public_output_has_no_member_data_or_counts(self):
        def boom(*a, **k): raise RuntimeError(f"{MAIL} {UID}")
        for patch in ({}, {"members": boom}):
            st = FakeStore([self.m])
            for k, v in patch.items():
                setattr(st, k, v)
            out = io.StringIO()
            env = {"SUPABASE_URL": "https://x.test", "SUPABASE_SERVICE_ROLE_KEY": "k", "NEWSLETTER_API_KEY": "b",
                   "GRM_NEWSLETTER_SENDER_EMAIL": "s@example.test"}
            with mock.patch.dict("os.environ", env), mock.patch.object(ma, "Store", lambda *a: st), \
                    mock.patch.object(ma, "Mailer", lambda *a: FakeMailer()), redirect_stdout(out), redirect_stderr(out):
                ma.main(["--send"])
            for bad in (MAIL, UID, UID[:8], SEQ, self.m["signals"][0]["id"], "count", "건"):
                self.assertNotIn(bad, out.getvalue())
            r = json.loads(out.getvalue()[:out.getvalue().rindex("}") + 1])
            self.assertFalse([v for v in r.values() if isinstance(v, int) and not isinstance(v, bool)])


class Request(unittest.TestCase):
    def test_send_asks_brevo_once(self):
        ml = ma.Mailer("k", "GRM", "s@example.test")
        mail = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test")
        for status, body, want in ((201, {"messageId": "<a>"}, ("sent", "<a>")), (500, {}, ("unknown", "")),
                                   (400, {"code": "not_enough_credits"}, ("limit", "")), (429, {}, ("limit", "")),
                                   (400, {"code": "invalid_parameter"}, ("failed", ""))):
            r = mock.Mock(status_code=status, json=lambda b=body: b)
            with mock.patch.object(ma.requests, "post", return_value=r) as post:
                self.assertEqual(ml.send(MAIL, mail), want)
                self.assertEqual(post.call_count, 1)
        with mock.patch.object(ma.requests, "post", side_effect=ma.requests.exceptions.Timeout) as post:
            self.assertEqual(ml.send(MAIL, mail), ("unknown", ""))
            self.assertEqual(post.call_count, 1)



class OtherFirmCasesNotMailed(unittest.TestCase):
    """236 다른 회사 회수(kind_code case, match.case_seqs)는 화면에만 — 새 시그널로도 기한으로도 알리지 않는다."""

    def test_case_is_never_a_todo(self):
        s = {"id": "mfds-case:tab:A1", "kind_code": "case", "ref": True, "match": {"case_seqs": [SEQ]}}
        m = {"user_id": UID, "lang": "ko", "signals": [s], "active": [SEQ], "seen": [], "since": "2026-01-01", "told": [], "lost": []}
        self.assertEqual(ma.member_todos(m, "2027-01-05"), [])




def _sig(i, kind="recall", **kw):
    return dict({"id": f"mfds-raw:n{i}", "kind_code": kind, "match": {"seqs": [SEQ]}, "title": f"가상정 {i} 회수",
                 "title_en": f"Recall of Examplet {i}", "kind": "회수", "kind_en": "Recall", "src": "식약처", "src_en": "MFDS",
                 "published": f"2027-06-{20 + i:02d}"}, **kw)


class MailItems(unittest.TestCase):
    """12-30 메일에 소식 줄(종류·제목 원문·기관·날짜·기한)을 싣는다. 5건까지, 나머지는 건수."""

    def test_rows_title_org_date_and_rest_as_count(self):
        m = member(_sig(0), seen=[], signals=[_sig(i) for i in range(7)])
        left = ma.pending(ma.member_todos(m, "2027-06-29"), set())
        items = ma.mail_items(left, m["signals"])
        self.assertEqual(len(items), 7)
        mail = mc.build(ma.tally(left), lang="ko", site_base_url="https://x.test", items=items, today="2027-06-29")
        self.assertEqual(mail["subject"], "새 규제 소식 7건: 가상정 0 회수")
        for i in range(5):
            self.assertIn(f"가상정 {i} 회수", mail["html"])
        self.assertNotIn("가상정 5 회수", mail["html"])
        self.assertIn("외 2건은 마이페이지에서 볼 수 있습니다.", mail["html"])
        self.assertIn("회수 · 식약처 · 2027-06-20", mail["text"])
        self.assertEqual(mail["html"].count("href="), 2)        # 마이페이지·끄기 뿐, 주소에 소식을 넣지 않는다
        en = mc.build(ma.tally(left), lang="en", site_base_url="https://x.test", items=items, today="2027-06-29")
        self.assertEqual(en["subject"], "7 new regulatory updates: Recall of Examplet 0")
        self.assertNotRegex(en["html"], "[가-힣]")
        self.assertIn("2 more on My page.", en["html"])

    def test_238_certificate_and_reexamination_dates_go_at_90_30_7(self):
        for sig in ({"id": "mfds-cert:x", "kind_code": "cert", "match": {}}, {"id": "mfds-reexam:x", "kind_code": "reexam", "match": {"seqs": [SEQ]}}):
            s = dict(_sig(0), published=None, stages=[{"key": "a", "due": "2027-06-30"}, {"key": "b", "due": None, "due_text": "종료 뒤 3개월 안"}], **sig)
            m = member(s, signals=[s])                       # 235 는 만료·재심사를 늘 '본 것'으로 넣는다 — 새 소식이 아니다
            with self.subTest(sig["id"]):
                for day, want in (("2027-03-31", {}), ("2027-04-01", {"due90": 1}), ("2027-05-31", {"due30": 1}), ("2027-06-23", {"due7": 1}), ("2027-07-01", {})):
                    self.assertEqual({k: v for k, v in kinds(m, day).items() if v}, want, day)
                told = {k for t in ma.member_todos(m, "2027-05-31") for k in t.keys}
                self.assertEqual({k: v for k, v in kinds(m, "2027-06-01", told).items() if v}, {})   # 같은 때 두 번 보내지 않는다

    def test_238_contract_site_action_is_news_with_its_products(self):
        s = _sig(0, "action", id="mfds-consign:r1", title="위탁 제조소 예시제조(주) 정제 제조업무정지", products={"n": 12, "names": ["가상정"]})
        m = member(s, seen=[], signals=[s])
        self.assertEqual({k: v for k, v in kinds(m, "2027-06-29").items() if v}, {"new": 1})
        self.assertEqual(ma.mail_items(ma.member_todos(m, "2027-06-29"), m["signals"])[0]["products"], 12)

    def test_deadline_row_carries_its_date(self):
        m = member(case("527 ")["signal"], since="2027-04-10")
        m["signals"][0].update(title="2027년도 재평가 공고", kind="의약품동등성 재평가", src="식약처 공고")
        left = ma.pending(ma.member_todos(m, "2027-06-25"), set())
        items = ma.mail_items(left, m["signals"])
        self.assertEqual([x["kind"] for x in items], ["due7"])
        mail = mc.build(ma.tally(left), lang="ko", site_base_url="https://x.test", items=items, today="2027-06-25")
        self.assertTrue(mail["subject"].startswith("기한 7일 전 1건: 2027년도 재평가 공고"))
        self.assertRegex(mail["text"], r"기한 2027-0\d-\d\d, \d일 남음")
        one = mc.build({"new": 1}, lang="en", site_base_url="https://x.test",
                       items=[{"kind": "new", "title": "가", "title_en": "A", "label": "", "org": "", "date": "", "due": ""}])
        self.assertEqual(one["subject"], "1 new regulatory update: A")

    def test_long_title_is_shortened_only_in_the_subject(self):
        t = "가" * 90
        mail = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test",
                        items=[{"kind": "new", "title": t, "label": "", "org": "", "date": "", "due": ""}])
        self.assertEqual(mail["subject"], "새 규제 소식 1건: " + "가" * 59 + "…")
        self.assertIn(t, mail["html"])

    def test_old_function_without_titles_still_sends_counts(self):
        m = member(_sig(0), seen=[])
        for k in ("title", "title_en"):
            m["signals"][0].pop(k)
        left = ma.pending(ma.member_todos(m, "2027-06-29"), set())
        self.assertEqual(ma.mail_items(left, m["signals"]), [])
        mail = mc.build(ma.tally(left), lang="ko", site_base_url="https://x.test", items=[])
        self.assertEqual(mail["subject"], "새 규제 소식 1건")

    def test_no_new_news_no_mail(self):
        st, ml = FakeStore([member(_sig(0))]), FakeMailer()          # seen 에 든 소식뿐
        ma.run(st, ml, send=True, now=NOW)
        self.assertEqual((ml.sent, st.rows), ([], {}))

    def test_registering_does_not_flood_past_news(self):
        # 225: 회사를 등록하고 알림을 켜기 전부터 있던 소식은 seen 으로 온다 — 과거 소식이 한꺼번에 가지 않는다.
        past = [_sig(i) for i in range(30)]
        st, ml = FakeStore([member(_sig(0), signals=past, seen=[x["id"] for x in past])]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertEqual(ml.sent, [])
        sql = (ROOT / "web/migrations/235_member_alert_mail_items.sql").read_text(encoding="utf-8")
        self.assertIn("a.at <= g.start_at", sql)

    def test_same_news_goes_once(self):
        m = member(_sig(0), seen=[])
        st, ml = FakeStore([m]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertEqual(len(ml.sent), 1)
        self.assertIn("가상정 0 회수", ml.sent[0][1]["html"])
        row = st.rows[(UID, "2027-06-25")]
        st.m = [dict(m, told=row["keys"])]
        ma.run(st, ml, send=True, now=NOW + timedelta(days=1))
        self.assertEqual(len(ml.sent), 1)
        self.assertNotIn("title", json.dumps(row))                    # 보낸 기록에 제목을 저장하지 않는다

    def test_235_only_adds_fields(self):
        sql = (ROOT / "web/migrations/235_member_alert_mail_items.sql").read_text(encoding="utf-8")
        for k in ("'title'", "'title_en'", "'kind'", "'kind_en'", "'src'", "'src_en'", "'published'", "'due'"):
            self.assertIn(k, sql)
        self.assertNotIn("from public.member_note", sql)
        self.assertIn("confirmed jsonb, told jsonb, lost jsonb, starts jsonb)", sql)
        down = (ROOT / "web/migrations/rollback/235_member_alert_mail_items_down.sql").read_text(encoding="utf-8")
        self.assertIn("from public.member_note", down)


class ProductLine(unittest.TestCase):
    """12-30 소식 줄 제목 아래 '해당 제품: 이름 외 N개' — 정확히 이은 제품이 있을 때만."""

    def item(self, **kw):
        return dict({"kind": "new", "title": "회수 공고", "label": "회수", "org": "식약처", "date": "2027-06-20", "due": ""}, **kw)

    def test_one_name_and_the_rest_as_a_number(self):
        ko = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test", items=[self.item(product="예시정 5밀리그램", products=3)])
        self.assertIn("해당 제품: 예시정 5밀리그램 외 2개", ko["html"])
        self.assertIn("  해당 제품: 예시정 5밀리그램 외 2개", ko["text"])
        one = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test", items=[self.item(product="예시정", products=1)])
        self.assertIn("해당 제품: 예시정<", one["html"])
        en = mc.build({"new": 1}, lang="en", site_base_url="https://x.test",
                      items=[self.item(title_en="Recall", product="예시정", product_en="Examplet", products=2)])
        self.assertIn("Products: Examplet and 1 more", en["html"])
        raw = mc.build({"new": 1}, lang="en", site_base_url="https://x.test", items=[self.item(title_en="Recall", product="예시정", products=1)])
        self.assertIn("Product: 예시정", raw["html"])       # 영문 이름이 없으면 원문 그대로, 지어서 옮기지 않는다

    def test_no_line_without_a_linked_product(self):
        for kw in ({}, {"product": "", "products": 2}, {"product": "예시정", "products": 0}):
            mail = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test", items=[self.item(**kw)])
            self.assertNotIn("해당 제품", mail["html"] + mail["text"], kw)

    def test_service_passes_the_product_of_the_signal(self):
        m = member(_sig(0, products={"name": "가상정 10밀리그램", "n": 2}), seen=[], signals=[_sig(0, products={"name": "가상정 10밀리그램", "n": 2}), _sig(1)])
        left = ma.pending(ma.member_todos(m, "2027-06-29"), set())
        items = {x["title"]: x for x in ma.mail_items(left, m["signals"])}
        self.assertEqual((items["가상정 0 회수"]["product"], items["가상정 0 회수"]["products"]), ("가상정 10밀리그램", 2))
        self.assertEqual(items["가상정 1 회수"]["products"], 0)

    def test_names_never_reach_the_mail_record(self):
        sig = _sig(0, products={"name": "가상정 10밀리그램", "n": 1})
        st, ml = FakeStore([member(sig, seen=[], signals=[sig])]), FakeMailer()
        rep = ma.run(st, ml, send=True, now=NOW)
        self.assertIn("가상정 10밀리그램", ml.sent[0][1]["html"])
        self.assertNotIn("가상정", str(st.rows) + json.dumps(rep, ensure_ascii=False))

    def test_235_takes_exact_links_only(self):
        sql = (ROOT / "web/migrations/235_member_alert_mail_items.sql").read_text(encoding="utf-8")
        body = sql[sql.index("'products'"):]
        self.assertIn("'{match,seqs}'", body[:900])
        self.assertNotIn("check_seqs", body[:900])


class IngredientRuleProducts(unittest.TestCase):
    """원료 규제(families·actives·excipients)도 해당 제품 줄을 싣고, 해당 제품이 없는 회원에게는 보내지 않는다."""
    RULE = {"families": [{"ask": "grade", "stems": ["카보머"]}]}

    def sig(self, **kw):
        return dict({"id": "usp-x", "kind_code": "usp", "match": self.RULE, "title": "카보머 규격 변경", "kind": "원료 규제",
                     "src": "USP", "published": "2027-06-25", "asks": [{"id": "grade"}]}, **kw)

    def mem(self, sig):
        return {"user_id": UID, "lang": "ko", "signals": [sig], "active": [SEQ], "seen": [], "since": "2026-01-01", "told": [], "lost": []}

    def test_uses_line_when_grade_decides(self):
        s = self.sig(products={"name": "가상겔", "n": 3}, uses=True)
        st, ml = FakeStore([self.mem(s)]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertEqual(len(ml.sent), 1)
        self.assertIn("해당 원료를 쓰는 제품: 가상겔 외 2개", ml.sent[0][1]["html"])
        self.assertNotIn("해당 제품:", ml.sent[0][1]["html"])
        one = mc.build({"new": 1}, lang="en", site_base_url="https://x.test",
                       items=[{"kind": "new", "title": "x", "title_en": "x", "product": "가상겔", "products": 1, "uses": True}])
        self.assertIn("Uses this ingredient: 가상겔", one["html"])

    def test_exact_ingredient_rule_says_product(self):
        s = self.sig(match={"actives": ["가상성분"]}, products={"name": "가상정", "n": 1})
        st, ml = FakeStore([self.mem(s)]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertIn("해당 제품: 가상정", ml.sent[0][1]["html"])

    def test_no_product_no_mail(self):
        for m in (self.RULE, {"actives": ["가상성분"]}, {"excipients": ["정제수"]}):
            st, ml = FakeStore([self.mem(self.sig(match=m, products={"n": 0}))]), FakeMailer()
            ma.run(st, ml, send=True, now=NOW)
            self.assertEqual(ml.sent, [], m)

    def test_235_fills_ingredient_rules(self):
        sql = (ROOT / "web/migrations/235_member_alert_mail_items.sql").read_text(encoding="utf-8")
        self.assertIn("public.member_ingr_hit(g.item -> 'match', i.main_ingr_raw, i.ingr_raw)", sql)
        self.assertIn("'uses'", sql)
        down = (ROOT / "web/migrations/rollback/235_member_alert_mail_items_down.sql").read_text(encoding="utf-8")
        self.assertIn("drop function if exists public.member_ingr_hit(jsonb, text, text);", down)

OFF_VECTOR = "bW6HKzTDZrhXZTMm_D1sdZlDN7SznFdgFPp677Pemo4"   # supabase/functions/member-alert-off/logic_test.ts 와 같다


class OffInOneStep(unittest.TestCase):
    """메일 하단에서 한 번에 끄기 — 열쇠는 주소의 # 뒤(마이페이지)와 메일 앱의 한 번 누르기 주소에만."""

    def test_token_matches_the_edge_function(self):
        uid = "00000000-0000-4000-8000-000000000001"
        self.assertEqual(ma.off_token(uid, "s3cret"), OFF_VECTOR)   # 회원 번호가 열쇠에 없다
        self.assertEqual(ma.off_token(uid, ""), "")

    def test_footer_link_keeps_the_token_after_the_hash(self):
        mail = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test", off_token="u.sig")
        self.assertIn('href="https://x.test/me/#off=u.sig"', mail["html"])
        self.assertNotIn("?t=", mail["html"] + mail["text"])
        self.assertIn("https://x.test/me/#alerts", mc.build({"new": 1}, lang="ko", site_base_url="https://x.test")["html"])
        self.assertIn('href="https://x.test/en/me/#off=u.sig"', mc.build({"new": 1}, lang="en", site_base_url="https://x.test", off_token="u.sig")["html"])

    def test_run_sends_one_click_header_only_with_the_secret(self):
        m = member(_sig(0), seen=[])
        st, ml = FakeStore([copy.deepcopy(m)]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW, off_secret="s3cret", off_base="https://db.test")
        mail = ml.sent[0][1]
        tok = ma.off_token(UID, "s3cret")
        self.assertEqual(mail["off_url"], f"https://db.test/functions/v1/member-alert-off?t={tok}")
        self.assertIn("#off=" + tok + '"', mail["html"])
        self.assertNotIn(UID, mail["html"] + mail["text"] + mail["off_url"])
        st, ml = FakeStore([copy.deepcopy(m)]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertNotIn("off_url", ml.sent[0][1])
        self.assertNotIn("#off=", ml.sent[0][1]["html"])

    def test_brevo_headers(self):
        ml = ma.Mailer("k", "GRM", "s@example.test")
        r = mock.Mock(status_code=201, json=lambda: {"messageId": "<a>"})
        with mock.patch.object(ma.requests, "post", return_value=r) as post:
            ml.send(MAIL, mc.build({"new": 1}, lang="ko", site_base_url="https://x.test"), "https://db.test/functions/v1/member-alert-off?t=u.s")
            h = post.call_args.kwargs["json"]["headers"]
            self.assertEqual(h["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
            self.assertTrue(h["List-Unsubscribe"].startswith("<https://db.test/functions/v1/member-alert-off?t=u.s>, <mailto:"))
            ml.send(MAIL, mc.build({"new": 1}, lang="ko", site_base_url="https://x.test"))
            self.assertNotIn("List-Unsubscribe-Post", post.call_args.kwargs["json"]["headers"])

    def test_public_report_has_no_token(self):
        m = member(_sig(0), seen=[])
        rep = ma.run(FakeStore([m]), FakeMailer(), send=True, now=NOW, off_secret="s3cret", off_base="https://db.test")
        self.assertNotIn(OFF_VECTOR[:10], json.dumps(rep))
        self.assertNotIn(UID, json.dumps(rep))


class OtherFirmCasesNotMailed(unittest.TestCase):
    """236 다른 회사 회수(kind_code case, match.case_seqs)는 화면에만 — 새 시그널로도 기한으로도 알리지 않는다."""

    def test_case_is_never_a_todo(self):
        s = {"id": "mfds-case:tab:A1", "kind_code": "case", "ref": True, "match": {"case_seqs": [SEQ]}}
        m = {"user_id": UID, "lang": "ko", "signals": [s], "active": [SEQ], "seen": [], "since": "2026-01-01", "told": [], "lost": []}
        self.assertEqual(ma.member_todos(m, "2027-01-05"), [])




def _sig(i, kind="recall", **kw):
    return dict({"id": f"mfds-raw:n{i}", "kind_code": kind, "match": {"seqs": [SEQ]}, "title": f"가상정 {i} 회수",
                 "title_en": f"Recall of Examplet {i}", "kind": "회수", "kind_en": "Recall", "src": "식약처", "src_en": "MFDS",
                 "published": f"2027-06-{20 + i:02d}"}, **kw)


class MailItems(unittest.TestCase):
    """12-30 메일에 소식 줄(종류·제목 원문·기관·날짜·기한)을 싣는다. 5건까지, 나머지는 건수."""

    def test_rows_title_org_date_and_rest_as_count(self):
        m = member(_sig(0), seen=[], signals=[_sig(i) for i in range(7)])
        left = ma.pending(ma.member_todos(m, "2027-06-29"), set())
        items = ma.mail_items(left, m["signals"])
        self.assertEqual(len(items), 7)
        mail = mc.build(ma.tally(left), lang="ko", site_base_url="https://x.test", items=items, today="2027-06-29")
        self.assertEqual(mail["subject"], "새 규제 소식 7건: 가상정 0 회수")
        for i in range(5):
            self.assertIn(f"가상정 {i} 회수", mail["html"])
        self.assertNotIn("가상정 5 회수", mail["html"])
        self.assertIn("외 2건은 마이페이지에서 볼 수 있습니다.", mail["html"])
        self.assertIn("회수 · 식약처 · 2027-06-20", mail["text"])
        self.assertEqual(mail["html"].count("href="), 2)        # 마이페이지·끄기 뿐, 주소에 소식을 넣지 않는다
        en = mc.build(ma.tally(left), lang="en", site_base_url="https://x.test", items=items, today="2027-06-29")
        self.assertEqual(en["subject"], "7 new regulatory updates: Recall of Examplet 0")
        self.assertNotRegex(en["html"], "[가-힣]")
        self.assertIn("2 more on My page.", en["html"])

    def test_deadline_row_carries_its_date(self):
        m = member(case("527 ")["signal"], since="2027-04-10")
        m["signals"][0].update(title="2027년도 재평가 공고", kind="의약품동등성 재평가", src="식약처 공고")
        left = ma.pending(ma.member_todos(m, "2027-06-25"), set())
        items = ma.mail_items(left, m["signals"])
        self.assertEqual([x["kind"] for x in items], ["due7"])
        mail = mc.build(ma.tally(left), lang="ko", site_base_url="https://x.test", items=items, today="2027-06-25")
        self.assertTrue(mail["subject"].startswith("기한 7일 전 1건: 2027년도 재평가 공고"))
        self.assertRegex(mail["text"], r"기한 2027-0\d-\d\d, \d일 남음")
        one = mc.build({"new": 1}, lang="en", site_base_url="https://x.test",
                       items=[{"kind": "new", "title": "가", "title_en": "A", "label": "", "org": "", "date": "", "due": ""}])
        self.assertEqual(one["subject"], "1 new regulatory update: A")

    def test_long_title_is_shortened_only_in_the_subject(self):
        t = "가" * 90
        mail = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test",
                        items=[{"kind": "new", "title": t, "label": "", "org": "", "date": "", "due": ""}])
        self.assertEqual(mail["subject"], "새 규제 소식 1건: " + "가" * 59 + "…")
        self.assertIn(t, mail["html"])

    def test_old_function_without_titles_still_sends_counts(self):
        m = member(_sig(0), seen=[])
        for k in ("title", "title_en"):
            m["signals"][0].pop(k)
        left = ma.pending(ma.member_todos(m, "2027-06-29"), set())
        self.assertEqual(ma.mail_items(left, m["signals"]), [])
        mail = mc.build(ma.tally(left), lang="ko", site_base_url="https://x.test", items=[])
        self.assertEqual(mail["subject"], "새 규제 소식 1건")

    def test_no_new_news_no_mail(self):
        st, ml = FakeStore([member(_sig(0))]), FakeMailer()          # seen 에 든 소식뿐
        ma.run(st, ml, send=True, now=NOW)
        self.assertEqual((ml.sent, st.rows), ([], {}))

    def test_registering_does_not_flood_past_news(self):
        # 225: 회사를 등록하고 알림을 켜기 전부터 있던 소식은 seen 으로 온다 — 과거 소식이 한꺼번에 가지 않는다.
        past = [_sig(i) for i in range(30)]
        st, ml = FakeStore([member(_sig(0), signals=past, seen=[x["id"] for x in past])]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertEqual(ml.sent, [])
        sql = (ROOT / "web/migrations/235_member_alert_mail_items.sql").read_text(encoding="utf-8")
        self.assertIn("a.at <= g.start_at", sql)

    def test_same_news_goes_once(self):
        m = member(_sig(0), seen=[])
        st, ml = FakeStore([m]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertEqual(len(ml.sent), 1)
        self.assertIn("가상정 0 회수", ml.sent[0][1]["html"])
        row = st.rows[(UID, "2027-06-25")]
        st.m = [dict(m, told=row["keys"])]
        ma.run(st, ml, send=True, now=NOW + timedelta(days=1))
        self.assertEqual(len(ml.sent), 1)
        self.assertNotIn("title", json.dumps(row))                    # 보낸 기록에 제목을 저장하지 않는다

    def test_235_only_adds_fields(self):
        sql = (ROOT / "web/migrations/235_member_alert_mail_items.sql").read_text(encoding="utf-8")
        for k in ("'title'", "'title_en'", "'kind'", "'kind_en'", "'src'", "'src_en'", "'published'", "'due'"):
            self.assertIn(k, sql)
        self.assertNotIn("from public.member_note", sql)
        self.assertIn("confirmed jsonb, told jsonb, lost jsonb, starts jsonb)", sql)
        down = (ROOT / "web/migrations/rollback/235_member_alert_mail_items_down.sql").read_text(encoding="utf-8")
        self.assertIn("from public.member_note", down)


class ProductLine(unittest.TestCase):
    """12-30 소식 줄 제목 아래 '해당 제품: 이름 외 N개' — 정확히 이은 제품이 있을 때만."""

    def item(self, **kw):
        return dict({"kind": "new", "title": "회수 공고", "label": "회수", "org": "식약처", "date": "2027-06-20", "due": ""}, **kw)

    def test_one_name_and_the_rest_as_a_number(self):
        ko = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test", items=[self.item(product="예시정 5밀리그램", products=3)])
        self.assertIn("해당 제품: 예시정 5밀리그램 외 2개", ko["html"])
        self.assertIn("  해당 제품: 예시정 5밀리그램 외 2개", ko["text"])
        one = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test", items=[self.item(product="예시정", products=1)])
        self.assertIn("해당 제품: 예시정<", one["html"])
        en = mc.build({"new": 1}, lang="en", site_base_url="https://x.test",
                      items=[self.item(title_en="Recall", product="예시정", product_en="Examplet", products=2)])
        self.assertIn("Products: Examplet and 1 more", en["html"])
        raw = mc.build({"new": 1}, lang="en", site_base_url="https://x.test", items=[self.item(title_en="Recall", product="예시정", products=1)])
        self.assertIn("Product: 예시정", raw["html"])       # 영문 이름이 없으면 원문 그대로, 지어서 옮기지 않는다

    def test_no_line_without_a_linked_product(self):
        for kw in ({}, {"product": "", "products": 2}, {"product": "예시정", "products": 0}):
            mail = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test", items=[self.item(**kw)])
            self.assertNotIn("해당 제품", mail["html"] + mail["text"], kw)

    def test_service_passes_the_product_of_the_signal(self):
        m = member(_sig(0, products={"name": "가상정 10밀리그램", "n": 2}), seen=[], signals=[_sig(0, products={"name": "가상정 10밀리그램", "n": 2}), _sig(1)])
        left = ma.pending(ma.member_todos(m, "2027-06-29"), set())
        items = {x["title"]: x for x in ma.mail_items(left, m["signals"])}
        self.assertEqual((items["가상정 0 회수"]["product"], items["가상정 0 회수"]["products"]), ("가상정 10밀리그램", 2))
        self.assertEqual(items["가상정 1 회수"]["products"], 0)

    def test_names_never_reach_the_mail_record(self):
        sig = _sig(0, products={"name": "가상정 10밀리그램", "n": 1})
        st, ml = FakeStore([member(sig, seen=[], signals=[sig])]), FakeMailer()
        rep = ma.run(st, ml, send=True, now=NOW)
        self.assertIn("가상정 10밀리그램", ml.sent[0][1]["html"])
        self.assertNotIn("가상정", str(st.rows) + json.dumps(rep, ensure_ascii=False))

    def test_235_takes_exact_links_only(self):
        sql = (ROOT / "web/migrations/235_member_alert_mail_items.sql").read_text(encoding="utf-8")
        body = sql[sql.index("'products'"):]
        self.assertIn("'{match,seqs}'", body[:900])
        self.assertNotIn("check_seqs", body[:900])


class IngredientRuleProducts(unittest.TestCase):
    """원료 규제(families·actives·excipients)도 해당 제품 줄을 싣고, 해당 제품이 없는 회원에게는 보내지 않는다."""
    RULE = {"families": [{"ask": "grade", "stems": ["카보머"]}]}

    def sig(self, **kw):
        return dict({"id": "usp-x", "kind_code": "usp", "match": self.RULE, "title": "카보머 규격 변경", "kind": "원료 규제",
                     "src": "USP", "published": "2027-06-25", "asks": [{"id": "grade"}]}, **kw)

    def mem(self, sig):
        return {"user_id": UID, "lang": "ko", "signals": [sig], "active": [SEQ], "seen": [], "since": "2026-01-01", "told": [], "lost": []}

    def test_uses_line_when_grade_decides(self):
        s = self.sig(products={"name": "가상겔", "n": 3}, uses=True)
        st, ml = FakeStore([self.mem(s)]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertEqual(len(ml.sent), 1)
        self.assertIn("해당 원료를 쓰는 제품: 가상겔 외 2개", ml.sent[0][1]["html"])
        self.assertNotIn("해당 제품:", ml.sent[0][1]["html"])
        one = mc.build({"new": 1}, lang="en", site_base_url="https://x.test",
                       items=[{"kind": "new", "title": "x", "title_en": "x", "product": "가상겔", "products": 1, "uses": True}])
        self.assertIn("Uses this ingredient: 가상겔", one["html"])

    def test_exact_ingredient_rule_says_product(self):
        s = self.sig(match={"actives": ["가상성분"]}, products={"name": "가상정", "n": 1})
        st, ml = FakeStore([self.mem(s)]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertIn("해당 제품: 가상정", ml.sent[0][1]["html"])

    def test_no_product_no_mail(self):
        for m in (self.RULE, {"actives": ["가상성분"]}, {"excipients": ["정제수"]}):
            st, ml = FakeStore([self.mem(self.sig(match=m, products={"n": 0}))]), FakeMailer()
            ma.run(st, ml, send=True, now=NOW)
            self.assertEqual(ml.sent, [], m)

    def test_235_fills_ingredient_rules(self):
        sql = (ROOT / "web/migrations/235_member_alert_mail_items.sql").read_text(encoding="utf-8")
        self.assertIn("public.member_ingr_hit(g.item -> 'match', i.main_ingr_raw, i.ingr_raw)", sql)
        self.assertIn("'uses'", sql)
        down = (ROOT / "web/migrations/rollback/235_member_alert_mail_items_down.sql").read_text(encoding="utf-8")
        self.assertIn("drop function if exists public.member_ingr_hit(jsonb, text, text);", down)

OFF_VECTOR = "bW6HKzTDZrhXZTMm_D1sdZlDN7SznFdgFPp677Pemo4"   # supabase/functions/member-alert-off/logic_test.ts 와 같다


class EnglishTitle(unittest.TestCase):
    """영문 제목이 없는 소식은 영문 종류 이름이 제목, 국문 원제목이 아래 줄(마이페이지 영문 화면과 같은 규칙)."""

    def mail(self, lang="en", **kw):
        s = dict(_sig(0), **{"title": "2026년도 소량포장단위 공급 대상 품목 공고", "title_en": None, "kind": "소량포장단위", "kind_en": "Small-pack supply", **kw})
        m = member(s, seen=[], signals=[s])
        return mc.build({"new": 1}, lang=lang, site_base_url="https://x.test", items=ma.mail_items(ma.member_todos(m, "2027-06-29"), m["signals"]))

    def test_kind_is_the_title_and_the_korean_title_follows(self):
        en = self.mail()
        self.assertEqual(en["subject"], "1 new regulatory update: Small-pack supply")
        self.assertRegex(en["html"], r'font-weight:600;margin-top:6px">Small-pack supply</div><div lang="ko"[^>]*>2026년도 소량포장단위 공급 대상 품목 공고</div>')
        self.assertIn("- New · MFDS · 2027-06-20\n  Small-pack supply\n  2026년도 소량포장단위 공급 대상 품목 공고\n", en["text"])
        self.assertEqual(en["html"].count("Small-pack supply"), 2)      # <title> 과 제목 — 꼬리표에 되풀이하지 않는다

    def test_official_english_title_stays(self):
        en = self.mail(title_en="Official title")
        self.assertIn("Official title", en["html"])
        self.assertIn("Small-pack supply · MFDS", en["text"])
        self.assertNotRegex(en["html"], "[가-힣]")

    def test_korean_mail_and_missing_kind_are_unchanged(self):
        self.assertIn("소량포장단위 · 식약처", self.mail("ko")["text"])
        self.assertNotIn('lang="ko" style', self.mail("ko")["html"])
        self.assertIn("  2026년도 소량포장단위 공급 대상 품목 공고\n", self.mail(kind_en=None)["text"])


class OffInOneStep(unittest.TestCase):
    """메일 하단에서 한 번에 끄기 — 열쇠는 주소의 # 뒤(마이페이지)와 메일 앱의 한 번 누르기 주소에만."""

    def test_token_matches_the_edge_function(self):
        uid = "00000000-0000-4000-8000-000000000001"
        self.assertEqual(ma.off_token(uid, "s3cret"), OFF_VECTOR)   # 회원 번호가 열쇠에 없다
        self.assertEqual(ma.off_token(uid, ""), "")

    def test_footer_link_keeps_the_token_after_the_hash(self):
        mail = mc.build({"new": 1}, lang="ko", site_base_url="https://x.test", off_token="u.sig")
        self.assertIn('href="https://x.test/me/#off=u.sig"', mail["html"])
        self.assertNotIn("?t=", mail["html"] + mail["text"])
        self.assertIn("https://x.test/me/#alerts", mc.build({"new": 1}, lang="ko", site_base_url="https://x.test")["html"])
        self.assertIn('href="https://x.test/en/me/#off=u.sig"', mc.build({"new": 1}, lang="en", site_base_url="https://x.test", off_token="u.sig")["html"])

    def test_run_sends_one_click_header_only_with_the_secret(self):
        m = member(_sig(0), seen=[])
        st, ml = FakeStore([copy.deepcopy(m)]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW, off_secret="s3cret", off_base="https://db.test")
        mail = ml.sent[0][1]
        tok = ma.off_token(UID, "s3cret")
        self.assertEqual(mail["off_url"], f"https://db.test/functions/v1/member-alert-off?t={tok}")
        self.assertIn("#off=" + tok + '"', mail["html"])
        self.assertNotIn(UID, mail["html"] + mail["text"] + mail["off_url"])
        st, ml = FakeStore([copy.deepcopy(m)]), FakeMailer()
        ma.run(st, ml, send=True, now=NOW)
        self.assertNotIn("off_url", ml.sent[0][1])
        self.assertNotIn("#off=", ml.sent[0][1]["html"])

    def test_brevo_headers(self):
        ml = ma.Mailer("k", "GRM", "s@example.test")
        r = mock.Mock(status_code=201, json=lambda: {"messageId": "<a>"})
        with mock.patch.object(ma.requests, "post", return_value=r) as post:
            ml.send(MAIL, mc.build({"new": 1}, lang="ko", site_base_url="https://x.test"), "https://db.test/functions/v1/member-alert-off?t=u.s")
            h = post.call_args.kwargs["json"]["headers"]
            self.assertEqual(h["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
            self.assertTrue(h["List-Unsubscribe"].startswith("<https://db.test/functions/v1/member-alert-off?t=u.s>, <mailto:"))
            ml.send(MAIL, mc.build({"new": 1}, lang="ko", site_base_url="https://x.test"))
            self.assertNotIn("List-Unsubscribe-Post", post.call_args.kwargs["json"]["headers"])

    def test_public_report_has_no_token(self):
        m = member(_sig(0), seen=[])
        rep = ma.run(FakeStore([m]), FakeMailer(), send=True, now=NOW, off_secret="s3cret", off_base="https://db.test")
        self.assertNotIn(OFF_VECTOR[:10], json.dumps(rep))
        self.assertNotIn(UID, json.dumps(rep))

if __name__ == "__main__":
    unittest.main()
