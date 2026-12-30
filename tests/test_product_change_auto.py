"""새 규제 글을 날마다 읽어 제품에 잇는 작업. 오프라인(DB·원천은 가짜)."""
import datetime as dt
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import mfds_reeval  # noqa: E402
import product_change_auto as a  # noqa: E402
import product_change_rules as r  # noqa: E402
from test_product_change_rules import PERMITS, doc, fr  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WF = (ROOT / ".github/workflows/grm-product-change-candidates.yml").read_text(encoding="utf-8")
SQL = (ROOT / "web/migrations/237_member_signal_auto.sql").read_text(encoding="utf-8")
TODAY = dt.date(2026, 12, 30)
GUIDE = doc("복합제네릭 동등성 가이드라인 - 클로바잠 정제", id="data0011-1", kind="guidance-industry")
PHARM = doc("「대한민국약전」 전부개정고시 (제2026-44호)", id="data0008-9", kind="notice-final")
INTAKE = {"schema": "grm-intake-counts/v1", "created_at": "2026-12-29T19:00:00Z", "run_date_kst": "2026-12-30",
          "ran": list(a.INTAKE_KEYS), "sources": [{"key": k, "fetched": 0} for k in a.INTAKE_KEYS]}


def not_applied(_key):
    raise a.NotApplied


class FakeDb:
    def __init__(self, state=None, loaded=()):
        self.st, self.done, self.sent, self.off, self.saved = state or {}, set(loaded), [], [], None

    def state(self): return self.st
    def set_state(self, s): self.saved = s
    def permits(self): return PERMITS
    def loaded(self): return self.done
    def load(self, sig, backfill): self.sent += [(s, backfill) for s in sig]; return {"new": len(sig)}
    def rpc(self, fn, body): self.off.append(body); return 0


class Run(unittest.TestCase):
    def go(self, db=None, *, screen=True, **k):
        db = db or FakeDb()
        rd = {"board": lambda s, t, skip: ([d for d in (PHARM,) if not skip(d)], []), "fr": lambda s, t: [], "stored": lambda s: [GUIDE],
              "renewal": not_applied, **k.pop("readers", {})}
        with mock.patch.object(a, "screen_ready", lambda *x: screen):
            return db, a.run(db, today=TODAY, readers=rd, **{"apply": True, "intake": INTAKE, **k})

    def test_exact_match_goes_out_and_the_rest_to_the_issue(self):
        db, out = self.go()
        self.assertEqual([s["signal"]["id"] for s, _b in db.sent], ["auto:data0011-1"])
        self.assertEqual((out["new_held"], out["late"]), (["data0008-9"], {}))
        self.assertIn("`data0008-9`", out["markdown"])
        self.assertTrue(db.saved["last_ok"]["at"] and db.saved["last_ok"]["board"])

    def test_told_once_and_loaded_once(self):
        _db, first = self.go()
        db, again = self.go(FakeDb(loaded=["data0011-1"]), told=first["markdown"])
        self.assertEqual((db.sent, again["new_held"], again["markdown"]), ([], [], ""))

    def test_unread_source_is_late_not_empty(self):
        old = {"last_ok": {"at": "A", "board": "B"}, "sources": {"fr": {"until": "2026-12-01"}}}
        seen = []

        def down(since, today):
            seen.append(since)
            raise RuntimeError("https://api k-secret")
        db, out = self.go(FakeDb(old), readers={"fr": down})
        self.assertEqual(out["late"], {"fr": "RuntimeError"})
        self.assertEqual(db.saved["last_ok"]["at"], "A")                     # 확인 시각은 그대로
        self.assertNotEqual(db.saved["last_ok"]["board"], "B")               # 읽은 게시판은 올라간다
        self.assertEqual(db.saved["sources"]["fr"]["until"], "2026-12-01")   # 밀린 날부터 다시
        self.assertEqual(seen, [dt.date(2026, 11, 28)])
        self.assertEqual(len(db.sent), 1)                                    # 다른 원천은 그대로 넣는다
        self.assertNotIn("k-secret", json.dumps(out, ensure_ascii=False))
        _db, out = self.go(intake={**INTAKE, "run_date_kst": "2026-12-29"})
        self.assertIn("stored", out["late"])
        _db, out = self.go(intake=None)
        self.assertIn("stored", out["late"])

    def test_flood_goes_to_the_issue(self):
        many = [doc(GUIDE.title, id=f"data0011-{i}", kind="guidance-industry") for i in range(a.MAX_AUTO + 1)]
        db, out = self.go(readers={"stored": lambda s: many})
        self.assertEqual((db.sent, len(out["held"])), ([], a.MAX_AUTO + 2))
        db, _out = self.go(readers={"stored": lambda s: many}, backfill=True)
        self.assertEqual({b for _s, b in db.sent}, {True})

    def test_writes_nothing_without_apply_or_screen(self):
        db, _out = self.go(apply=False)
        self.assertEqual((db.sent, db.saved), ([], None))
        db, out = self.go(screen=False)
        self.assertEqual((db.sent, db.saved, bool(out["error"])), ([], None, True))

    def test_screen_gate_reads_the_member_page(self):
        with mock.patch.object(Path, "read_text", return_value="own: !sig.stages && !sig.ref && !sig.auto"):
            self.assertTrue(a.screen_ready())
        with mock.patch.object(Path, "read_text", return_value="own: !sig.stages && !sig.ref"):
            self.assertFalse(a.screen_ready())


class Shape(unittest.TestCase):
    def test_words_come_from_the_source(self):
        s = a.to_signal(GUIDE, r.judge(GUIDE, PERMITS))
        self.assertEqual((s["signal"]["title"], s["signal"]["published"], s["signal"]["url"]), (GUIDE.title, GUIDE.date, GUIDE.url))
        self.assertIsNone(s["signal"]["title_en"])
        self.assertNotIn("due", s["signal"])
        self.assertEqual(s["targets"], [{"s": "200000001", "v": ["클로바잠"]}])
        self.assertEqual(s["signal"]["fingerprint"], mfds_reeval.item_fingerprint({"items": [{"item_seq": "200000001"}]}))

    def test_only_reevaluation_uses_the_deadline_group(self):
        d = fr("t", "repeal use of FD&C Red No. 3 in ingested drugs.", effective="2027-01-15", dates="Effective January 15, 2027.", cfr=((21, 74),))
        res = r.judge(d, PERMITS)
        res.stages = [{"key": "effective", "due": "2027-01-15", "label": "시행일", "label_en": "Effective date"}]
        s = a.to_signal(d, res)["signal"]
        self.assertEqual((s["due"], s["due_label"], "stages" in s, s["match_rule"]["role"]), ("2027-01-15", "시행일", False, "excipient"))

    def test_table_and_code_agree(self):
        self.assertIn("'" + a.JOB + "'", SQL)
        kinds = set(re.findall(r"'(\w+)'", re.search(r"check \(kind_code in \((.*?)\)\)", SQL).group(1)))
        self.assertLessEqual({"reevaluation", "ingredient", "notice", "renewal"}, kinds)

    def test_issue_table_cannot_be_broken(self):
        d = doc("a | b\n@someone", url="javascript:x")
        md = a.markdown([(d, r.Result("hold", why="까닭"))], {})
        self.assertIn("a / b @\u200bsomeone", md)
        self.assertNotIn("javascript", md)


class Sources(unittest.TestCase):
    def rows(self, first, n=3):
        return [(f"글 {i}", f"http://www.mfds.go.kr/brd/m_76/view.do?seq={i}", (dt.date.fromisoformat(first) + dt.timedelta(days=i)).isoformat())
                for i in range(n)]

    def test_short_list_falls_back_to_pages(self):
        page = "".join(f'<a href="view.do?seq={i}&x">글<b> {i}</b></a><td>{d}</td>' for i, d in
                       ((1, "2020-01-01"), (30, "2026-12-29"), (29, "2026-12-01"), (28, "2026-11-01"))) + "</body>"   # 맨 위는 고정 글
        get = mock.Mock(return_value=page.encode())
        docs, late = a.read_boards(dt.date(2026, 11, 20), TODAY, lambda d: False, lister=lambda b: self.rows("2026-12-20"), get=get)
        self.assertEqual((late, [d.id for d in docs][:2], get.call_count), ([], ["ntc0004-30", "ntc0004-29"], 3))
        self.assertTrue(all(d.url.startswith("https://") for d in docs))

    def test_empty_list_is_a_failure(self):
        with self.assertRaises(a.ReadFail):
            a.read_boards(TODAY, TODAY, lambda d: False, lister=lambda b: [], get=mock.Mock())

    def test_missing_attachment_is_late_then_held(self):
        rows = [("의약품 재평가 실시 공고", "https://www.mfds.go.kr/brd/m_76/view.do?seq=5", "2026-12-20"), ("옛 글", "https://x?seq=1", "2026-12-01")]
        with mock.patch.object(a, "read_board_doc", return_value=False):
            docs, late = a.read_boards(dt.date(2026, 12, 15), dt.date(2026, 12, 22), lambda d: False, lister=lambda b: rows, get=mock.Mock())
            self.assertEqual((docs, len(late)), ([], 3))
            docs, late = a.read_boards(dt.date(2026, 12, 15), TODAY, lambda d: False, lister=lambda b: rows, get=mock.Mock())
            self.assertEqual((len(docs), late), (3, []))

    def test_fr_partial_answer_fails(self):
        http = mock.Mock()
        http.get.return_value.json.return_value = {"count": 2, "total_pages": 1, "results": [
            {"document_number": "1", "title": "t", "type": "Rule", "publication_date": "2026-12-01", "html_url": "u", "cfr_references": [{"title": "21", "part": "74"}]}]}
        with self.assertRaises(a.ReadFail):
            a.read_fr(TODAY, TODAY, http=http)
        http.get.return_value.json.return_value["count"] = 1
        self.assertEqual(a.read_fr(TODAY, TODAY, http=http)[0].cfr, ((21, 74),))


class Renewal(unittest.TestCase):
    def http(self, body, status=200):
        h = mock.Mock()
        h.get.return_value = mock.Mock(status_code=status, text=json.dumps(body), json=mock.Mock(return_value=body))
        return h

    def test_reads_only_code_and_deadline(self):
        body = {"body": {"totalCount": 1, "items": [{"ITEM_SEQ": "200000001", "VALID_TERM_DATE_CUTLINE": "20270331", "BIZRNO": "9"}]}}
        self.assertEqual(a.read_renewals("k", http=self.http(body)), {"200000001": "2027-03-31"})
        body["body"]["totalCount"] = 5
        body2 = self.http(body)
        body2.get.side_effect = [body2.get.return_value, mock.Mock(status_code=200, text="", json=mock.Mock(return_value={"body": {"totalCount": 5, "items": []}}))]
        with self.assertRaises(a.ReadFail):
            a.read_renewals("k", http=body2, sleep=lambda s: None)

    def test_key_without_permission_is_not_a_failure(self):
        for h in (self.http({"e": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}, 403), self.http({"e": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"})):
            with self.assertRaises(a.NotApplied):
                a.read_renewals("k", http=h)
        with self.assertRaises(a.NotApplied):
            a.read_renewals("")
        with self.assertRaises(a.ReadFail):      # 까닭을 모르는 403 은 활용신청 전으로 넘기지 않는다
            a.read_renewals("k", http=self.http({}, 403))

    def test_groups_by_deadline(self):
        got = a.renewal_signals({"200000001": "2027-03-31", "200000003": "2027-03-31", "200000002": "2027-03-31",
                                 "200000004": "2026-01-01", "299999999": "2027-03-31"}, PERMITS, TODAY)
        self.assertEqual([(s["signal"]["id"], [t["s"] for t in s["targets"]]) for s in got],
                         [("auto:renewal:2027-03-31", ["200000001", "200000003"])])


class Workflow(unittest.TestCase):
    def test_both_switches_are_off_by_default(self):
        self.assertIn("vars.ENABLE_PRODUCT_CHANGE_CANDIDATES == 'true'", WF)
        self.assertIn("(github.event_name == 'schedule' && vars.ENABLE_PRODUCT_CHANGE_SIGNALS == 'true') || inputs.apply == true", WF)
        self.assertRegex(WF, r"(?s)apply:\s+description:[^\n]*\n\s+type: boolean\n\s+default: false")
        self.assertNotRegex(WF, r"git (?:push|commit)")

    def test_only_its_own_comments_count_as_told(self):
        self.assertIn('select(.author.login == "github-actions")', WF)
        self.assertIn('select(.author.login == "app/github-actions")', WF)

    def test_inputs_do_not_enter_the_script_directly(self):
        for block in WF.split("run: |")[1:]:
            self.assertNotRegex(block.split("failure-issue:")[0].split("env:")[0], r"\$\{\{ *inputs")


if __name__ == "__main__":
    unittest.main()
