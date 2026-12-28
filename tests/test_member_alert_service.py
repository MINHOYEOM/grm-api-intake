"""회원 알림 메일: 무엇을 언제 알리나, 두 번 보내지 않나, 기록에 무엇이 남지 않나."""
import copy
import io
import json
import shutil
import subprocess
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
SCREEN = ROOT / "web/member/member-company-data.js"
SEQ, UID, MAIL = "201601358", "00000000-0000-4000-8000-000000000001", "someone@example.test"


def case(name):
    return copy.deepcopy(next(c for c in CASES if c["name"].startswith(name)))


def member(signal, answers=None, **kw):
    seqs = [SEQ]
    s = dict(copy.deepcopy(signal), match={"seqs": seqs})
    m = {"user_id": UID, "lang": "ko", "signals": [s], "active": seqs, "seen": [s["id"]],
         "answers": [{"signal": s["id"], "item": SEQ, "question": q, "answer": a} for q, a in (answers or {}).items()],
         "reported": [], "notes": [], "told": [], "lost": []}
    return dict(m, **kw)


def kinds(m, today, told=()):
    return ma.tally(ma.pending(ma.member_todos(m, today), set(told)))


class Fixture36(unittest.TestCase):
    """공용 시험 자료의 기대값에서 곧바로 '보내야 할 갈래'를 뽑아 견준다(함수가 돌려준 상태를 다시 쓰지 않는다)."""

    def test_every_case(self):
        self.assertEqual(len(CASES), 36)
        for c in CASES:
            with self.subTest(c["name"]):
                x, s, today = c["expect"], c["signal"], c["today"]
                got = {t.kind for t in ma.item_todos(s, c["item_seq"], c["answers"], today)}
                want = set()
                if x["state"] in ("confirm_target", "choose_track"):
                    if any(d["due"] and ma.bucket(d["due"], today) for d in s["stages"]):
                        want = {"check"}
                else:
                    if x.get("missed"):
                        want.add("late")
                    if x["due"] and ma.bucket(x["due"], today):
                        want.add("due" + ma.bucket(x["due"], today))
                self.assertEqual(got, want)
                if x["state"] in ("submitted", "not_target"):
                    self.assertEqual(got, set())

    def test_unanswered_members_are_never_skipped_near_a_deadline(self):
        n = 0
        for c in CASES:
            if c["expect"]["state"] in ("confirm_target", "choose_track"):
                for d in (x["due"] for x in c["signal"]["stages"] if x["due"]):
                    n += 1
                    day = (datetime.fromisoformat(d) - timedelta(days=5)).date().isoformat()
                    self.assertEqual([t.kind for t in ma.item_todos(c["signal"], SEQ, c["answers"], day)], ["check"])
        self.assertGreater(n, 10)

    @unittest.skipUnless(shutil.which("node") and SCREEN.is_file() and "deadline: deadline" in SCREEN.read_text(encoding="utf-8"),
                         "node 가 없거나 화면에 기한 상태 함수가 아직 없음")
    def test_screen_gives_the_same_state(self):
        js = ("require(process.argv[1]);const c=JSON.parse(require('fs').readFileSync(0,'utf8'));"
              "process.stdout.write(JSON.stringify(c.map(x=>{const r=GRM_MEMBER_PURE.deadline(x.signal,x.answers,x.today);"
              "return [r.state,r.due||null,r.missed||[]]})))")
        r = subprocess.run([shutil.which("node"), "-e", js, str(SCREEN)], input=json.dumps(CASES), capture_output=True,
                           text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        mine = [ma.item_deadline_state(c["signal"], c["item_seq"], c["answers"], c["today"]) for c in CASES]
        self.assertEqual(json.loads(r.stdout), [[m["state"], m["due"], m.get("missed", [])] for m in mine])


class When(unittest.TestCase):
    def setUp(self):
        self.c = case("527 생체외 — 다음 단계")          # 기한 2027-06-30
        self.m = member(self.c["signal"], self.c["answers"])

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
        self.assertEqual(self.walk("2027-01-01", 260), [
            ("2027-04-01", {"due90": 1}), ("2027-05-31", {"due30": 1}), ("2027-06-23", {"due7": 1}), ("2027-07-01", {"late": 1})])

    def test_a_missed_run_is_caught_the_next_day(self):
        got = self.walk("2027-01-01", 260, skip=("2027-05-31", "2027-07-01"))
        self.assertEqual([d for d, _ in got], ["2027-04-01", "2027-06-01", "2027-06-23", "2027-07-02"])

    def test_moved_date_counts_again(self):
        told = {k for t in ma.member_todos(self.m, "2027-06-25") for k in t.keys}
        self.assertEqual(kinds(self.m, "2027-06-25", told), {})
        for x in self.m["signals"][0]["stages"]:
            if x["due"] == "2027-06-30":
                x["due"] = "2027-07-20"
        self.assertEqual(kinds(self.m, "2027-06-25", told), {"due30": 1})

    def test_answering_does_not_repeat_the_same_day(self):
        m = member(self.c["signal"], {})
        told = {k for t in ma.member_todos(m, "2027-06-25") for k in t.keys}
        self.assertEqual(kinds(self.m, "2027-06-25", told), {})

    def test_submitted_reported_closed_and_inactive_are_silent(self):
        sid, day = self.m["signals"][0]["id"], "2027-06-25"
        self.assertTrue(kinds(self.m, day))
        done = dict(self.c["answers"], submitted_in_vitro="yes")
        for m in (member(self.c["signal"], done), dict(self.m, reported=[{"signal": sid, "item": SEQ}]),
                  dict(self.m, notes=[{"signal": sid, "status": "not_applicable"}]),
                  dict(self.m, notes=[{"signal": sid, "status": "done"}]), dict(self.m, active=[])):
            self.assertEqual(kinds(m, day), {})
        self.assertTrue(kinds(dict(self.m, notes=[{"signal": sid, "status": "doing"}]), day))

    def test_new_signal_once(self):
        m = dict(self.m, seen=[])
        self.assertEqual(kinds(m, "2026-12-28"), {"new": 1})
        self.assertEqual(kinds(m, "2026-12-28", {m["signals"][0]["id"] + "|new"}), {})
        self.assertEqual(kinds(dict(m, active=[]), "2026-12-28"), {})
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
        self.assertEqual(kinds(self.m, "2027-07-02"), {"late": 1})
        self.assertEqual(kinds(self.m, "2028-07-02"), {})
        self.assertEqual(kinds(member(self.c["signal"], {}), "2029-07-02"), {})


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

    def test_most_urgent_first(self):
        self.assertIn("기한이 지난 제출", mc.build({"new": 3, "late": 1}, lang="ko", site_base_url="https://x.test")["subject"])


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

    def send(self, to, mail):
        self.sent.append((to, mail))
        return self.results.pop(0) if self.results else ("sent", "<id>")


NOW = datetime(2027, 6, 24, 23, 30, tzinfo=timezone.utc)     # KST 2027-06-25


class Run(unittest.TestCase):
    def setUp(self):
        c = case("527 생체외 — 다음 단계")
        self.m = member(c["signal"], c["answers"])

    def go(self, store, mailer, **kw):
        return ma.run(store, mailer, send=True, now=NOW, **kw)

    def test_same_day_twice_sends_once(self):
        st, ml = FakeStore([self.m]), FakeMailer()
        self.go(st, ml); self.go(st, ml)
        self.assertEqual(len(ml.sent), 1)
        self.assertEqual(st.rows[(UID, "2027-06-25")]["status"], "sent")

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
        late = case("527 지난 신청서를 안 냄")
        other = dict(member(late["signal"], late["answers"]), user_id=UID[:-1] + "9")
        st, ml = FakeStore([self.m, other]), FakeMailer()
        r = self.go(st, ml, cap=1)
        self.assertTrue(r["stopped_at_limit"])
        self.assertIn("기한이 지난 제출", ml.sent[0][1]["subject"])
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


if __name__ == "__main__":
    unittest.main()
