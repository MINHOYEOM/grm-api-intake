"""새 규제 글을 날마다 읽어 제품에 잇는 작업. 오프라인(DB·원천은 가짜)."""
import datetime as dt
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

import requests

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
PHARM = doc("「대한민국약전」 일부개정고시 (제2027-12호)", id="data0008-9", kind="notice-final")
INTAKE = {"schema": "grm-intake-counts/v1", "created_at": "2026-12-29T19:00:00Z", "run_date_kst": "2026-12-30",
          "ran": list(a.INTAKE_KEYS), "sources": [{"key": k, "fetched": 0} for k in a.INTAKE_KEYS]}


def not_applied(_key):
    raise a.NotApplied


class FakeDb:
    def __init__(self, state=None, loaded=(), drafts=(), notices=(), issued=()):
        self.old_drafts, self.old_notices, self.law = list(drafts), list(notices), dict(issued)
        self.st, self.done, self.sent, self.off, self.saved = state or {}, set(loaded), [], [], None

    def state(self): return self.st
    def set_state(self, s): self.saved = s
    def permits(self): return PERMITS
    def loaded(self): return self.done
    def drafts(self): return self.old_drafts
    def notices(self): return self.old_notices
    def issued(self, ids): return {k: v for k, v in self.law.items() if k in ids}
    def load(self, sig, backfill): self.sent += [(s, backfill) for s in sig]; return {"new": len(sig)}
    def rpc(self, fn, body): self.off.append(body); return 0
    def consign_unread(self): return []
    def ema_unread(self): return []
    def texts(self, ids): return {}


LAW = "「의약품 병용금기 성분 등의 지정에 관한 규정」 일부개정고시"
ROWS = "\n의약품 병용금기 성분 등의 지정에 관한 규정 일부를 다음과 같이 개정한다.\n별표 3에 연번 5를 다음과 같이 신설한다.\n5\nClobazam\n2등급"
DRAFT = doc(LAW + "(안) 행정예고(식품의약품안전처 공고 제2026-292호)", "의견이 있는 단체 또는 개인은 2026년 7월 9일까지 다음 사항을" + ROWS,
            id="data0009-1", kind="legislative-notice", date="2026-06-19", url="https://www.mfds.go.kr/brd/m_209/view.do?seq=1")
FINAL = doc(LAW, "(1) 행정예고(’26. 6. 19 .∼’26. 7. 9.) (2) 규제심사 비대상" + ROWS,
            id="data0008-1", kind="notice-final", date="2026-07-21", url="https://www.mfds.go.kr/brd/m_207/view.do?seq=1")


class Confirmed(unittest.TestCase):
    """사람이 원문과 허가 문서를 보고 확인한 글(product_change_reviews.json 의 link)."""
    LINK = {"doc": "data0008-7", "notice": "2026-90", "kind": "의약품 표준제조기준", "kind_en": "Standard", "quotes": [{"at": "제3장", "text": "8) 새 주의사항(클로바잠 함유제제)"}, {"at": "부칙 제2조", "text": "② 3개월 이내에 적합하도록 하여야 한다."}],
            "targets": [{"seq": "200000001", "name": "가상클로바잠정 10밀리그램", "ingredient": "클로바잠", "notes": ["제3장 8) 클로바잠"]}]}
    TITLE = "「의약품 표준제조기준」 일부개정고시 (제2026-90호, 2026. 12. 1.)"

    def judge(self, text="8) 새 주의사항 (클로바잠 함유제제)\n② 3개월  이내에 적합하도록 하여야 한다.", seqs=("200000001",), title=TITLE, name=None, **k):
        t = [{**self.LINK["targets"][0], "seq": s, **({"name": name} if name else {})} for s in seqs]
        return r.confirmed(doc(title, text, id="data0008-7", kind="notice-final", **k), PERMITS, {**self.LINK, "targets": t})

    def test_only_what_was_confirmed_and_is_still_true(self):
        res = self.judge(seqs=("200000001", "200000002", "200000003", "299999999"))
        self.assertEqual((res.verdict, [(t.seq, t.via, t.role) for t in res.targets]), ("auto", [("200000001", ("제3장 8) 클로바잠",), "note")]))
        self.assertEqual(len(res.unlinked), 3)                               # 취하, 성분이 다름, 없는 품목
        self.assertEqual(res.summary, "제3장 8) 새 주의사항(클로바잠 함유제제)\n부칙 제2조 ② 3개월 이내에 적합하도록 하여야 한다.")
        for bad in (dict(text="8) 새 주의사항(클로바잠 함유제제)"), dict(title=self.TITLE.replace("2026-90", "2026-91")), dict(name="다른이름정"),
                    dict(complete=False), dict(url="https://example.com/1")):
            self.assertEqual(self.judge(**bad).verdict, "hold", bad)

    def test_public_notice_and_draft_carry_the_number_in_the_title(self):
        """공고와 행정예고는 고시번호가 없으므로 제목이나 본문의 '공고 제○호'를 본다."""
        for kind in ("public-notice", "legislative-notice"):
            for no, want in (("2026-90", "auto"), ("2026-91", "hold")):
                d = doc(f"주의 정보의 공고(식품의약품안전처공고 제{no}호)", "\n".join(q["text"] for q in self.LINK["quotes"]), id="data0008-7", kind=kind)
                self.assertEqual(r.confirmed(d, PERMITS, self.LINK).verdict, want, (kind, no))

    def test_linked_notices_are_read_in_full(self):
        for it in a.pcc.load_reviews()["items"]:
            if "notice" in it.get("link", {}):                              # 제목으로 확인하는 가이드라인은 제목만 읽는다
                self.assertTrue(a.needs_text(it["refs"][0]["text"]), it["id"])

    def test_a_guideline_is_checked_by_its_title(self):
        """가이드라인에는 고시번호가 없다. 제목이 글자까지 같을 때만 잇는다."""
        title = "동등성 가이드라인 - 클로바잠 정제"
        link = {**{k: v for k, v in self.LINK.items() if k != "notice"}, "title": title, "quotes": [{"at": "제목", "text": title}]}
        for said, want in ((title, "auto"), (title + "(개정)", "hold"), ("동등성 가이드라인 - 클로바잠 캡슐제", "hold")):
            self.assertEqual(r.confirmed(doc(said, "", id="data0011-7", kind="guidance-industry", url="https://www.mfds.go.kr/brd/m_1060/view.do?seq=7"), PERMITS, link).verdict, want, said)

    def test_goes_out_even_after_the_issue_told_it(self):
        d = doc(self.TITLE, "\n".join(q["text"] for q in self.LINK["quotes"]), id="data0008-7", kind="notice-final")
        read = {"board": lambda s, t, skip: ([] if skip(d) else [d], []), "fr": lambda s, t: [], "stored": lambda s: [], "renewal": not_applied}
        for links, sent, held in (({}, 0, ["data0008-7"]), ({"data0008-7": self.LINK}, 1, [])):
            db = FakeDb()
            with mock.patch.object(a, "screen_ready", return_value=True), mock.patch.object(a.pcc, "confirmed_links", return_value=links):
                out = a.run(db, apply=True, today=TODAY, readers=read, intake=INTAKE)
                self.assertEqual((len(db.sent), out["held"]), (sent, held))
                db = FakeDb({"rules": a.rules_print()})
                out = a.run(db, apply=True, today=TODAY, readers=read, intake=INTAKE, told="| `data0008-7` | a | b | c |")
                self.assertEqual(len(db.sent), sent)
        sig = db.sent[0][0]["signal"]
        self.assertEqual((sig["match_rule"]["role"], sig.get("due"), sig["url"]), ("note", None, d.url))

    def test_the_file_says_no_judgement(self):
        link = a.pcc.confirmed_links(a.pcc.load_reviews())["data0008-15185"]
        self.assertEqual(len(link["targets"]), 31)
        for t in link["targets"]:
            self.assertRegex(t["notes"][0], r"^제\d+장 .+: 성분, 효능·효과, (?:1일 양이|농도가) 이 장의 기준과 같은 품목$")
            self.assertIn(t["ingredient"], t["notes"][0])


class EmaGuides(unittest.TestCase):
    """EMA 제품별 동등성 지침. 초안도 잇되 초안이라고 적고, 의견 마감일은 회사의 기한으로 세지 않는다."""
    NAMES = {"M1": "세마글루티드", "M2": "랄테그라비르칼륨", "M3": "랄테그라비르칼륨(미분화)", "M4": "니라파립토실산염일수화물", "M5": "아비라테론아세테이트(미분화)",
             "M6": "토파시티닙", "M7": "토파시티닙시트르산염", "M8": "인슐린아이코덱"}
    PM = r.Permits([r.Item(str(i), name, "가상제약", True, tuple(main), (), "") for i, (name, main) in enumerate([
        ("가상세마정", ["M1"]), ("가상세마프리필드펜", ["M1"]), ("가상세마복합프리필드펜", ["M1", "M8"]),
        ("가상랄테정", ["M2"]), ("가상랄테에이치디정", ["M3"]), ("가상랄테츄정", ["M2"]),
        ("가상니라캡슐100밀리그램", ["M4"]), ("가상니라정100밀리그램", ["M4"]), ("가상니라복합정", ["M4", "M5"]), ("가상니라장용정", ["M4"]),
        ("가상토파정5밀리그램", ["M6"]), ("가상토파시트르산정", ["M7"]), ("가상토파XR서방정11밀리그램", ["M7"]), ("가상토파시럽", ["M7"])])],
        NAMES, [("M1", 5, "Semaglutide"), ("M2", 1, "Raltegravir Potassium"), ("M3", 1, "Raltegravir Potassium Micronized"),
                ("M4", 2, "Niraparib Tosylate Monohydrate"), ("M6", 7, "Tofacitinib"), ("M7", 30, "Tofacitinib Citrate")])
    HEAD = "Committee for Medicinal Products for Human Use (CHMP)\n%s\nAdopted by CHMP for release for consultation\n13 July 2026\nStart of public consultation\n26 October 2026\nEnd of consultation (deadline for comments)\n31 January 2027\n"
    SEMA = "Semaglutide tablet 1.5, 4, 9, 25 and 50 mg product-specific bioequivalence guidance"

    def ema(self, title, tail="", date="2026-10-26", id="ema1", text=None):
        return doc(title, self.HEAD % "Draft" + tail if text is None else text, id=id, source="EMA", kind="scientific-guidelines", date=date, url=f"https://www.ema.europa.eu/en/{id}_en.pdf")

    def names(self, title):
        res = r.judge(self.ema(title), self.PM)
        return res.verdict, [self.PM.items[t.seq].name for t in res.targets]

    def test_salts_and_exact_forms(self):
        self.assertEqual(self.names(self.SEMA), ("auto", ["가상세마정"]))
        self.assertEqual(self.names("Semaglutide and FlexTouch solution for injection in pre-filled pen product-specific bioequivalence guidance - various strengths"), ("auto", ["가상세마프리필드펜"]))
        self.assertEqual(self.names("Raltegravir product-specific bioequivalence guidance 400 mg and 600 mg film-coated tablet, 25 and 100 mg chewable tablet, 100 mg granules for oral suspension"),
                         ("auto", ["가상랄테정", "가상랄테에이치디정", "가상랄테츄정"]))
        self.assertEqual(self.names("Niraparib hard capsules 100 mg and film-coated tablets 100 mg product-specific bioequivalence guidance"), ("auto", ["가상니라캡슐100밀리그램", "가상니라정100밀리그램"]))
        self.assertEqual(self.names("Tofacitinib, prolonged-release tablets, 11 mg product-specific bioequivalence guidance"), ("auto", ["가상토파XR서방정11밀리그램"]))

    def test_a_second_name_is_not_guessed(self):
        for title in ("Niraparib/abiraterone tablets", "Niraparib and abirateronum film-coated tablets", "Niraparibum tablets", "Niraparib transdermal patch"):
            self.assertEqual(self.names(title + " product-specific bioequivalence guidance"), ("hold", []), title)

    def test_draft_says_so_and_its_dates_are_not_a_deadline(self):
        d = self.ema(self.SEMA)
        sig = a.to_signal(d, r.judge(d, self.PM))["signal"]
        self.assertEqual((sig["kind"], sig["kind_en"]), ("초안, 동등성 가이드라인", "Draft, bioequivalence guidance"))
        self.assertEqual(sig["refs"][0]["consult"], {"from": "2026-10-26", "until": "2027-01-31"})
        self.assertFalse({"due", "stages", "due_label"} & set(sig))

    def test_unread_status_is_held(self):
        for text in ("", "Draft\nStart of public consultation\n26 October 2026"):
            res = r.judge(self.ema(self.SEMA, text=text), self.PM)
            self.assertEqual((res.verdict, res.why), ("hold", "초안인지 확정본인지 원문에서 읽지 못했다"))

    def test_final_takes_the_draft_down(self):
        done = "Adopted by CHMP\n10 May 2027\nDate for coming into effect\n1 November 2027"
        draft = self.ema(self.SEMA)
        old = (a.to_signal(draft, r.judge(draft, self.PM))["signal"]["match_rule"]["draft"], a.draft_ref(draft))
        go = lambda *docs, loaded=(): a.pair_guides([(d, r.judge(d, self.PM)) for d in docs], loaded)
        final = self.ema("Semaglutide tablet product-specific bioequivalence guidance", done, "2027-05-20", "ema2")
        self.assertEqual(go(final, loaded=[old])["ema2"]["id"], "auto:ema1")
        self.assertEqual(go(final, draft)["ema2"]["id"], "auto:ema1")
        res = r.judge(final, self.PM)
        sig = a.to_signal(final, res, old[1])["signal"]
        self.assertEqual((sig["kind"], [x.get("draft") for x in sig["refs"]], "draft" in sig["match_rule"]), ("동등성 가이드라인", [None, True], False))
        self.assertTrue(go(self.ema(self.SEMA, date="2027-05-20", id="ema2", text=done), loaded=[old]))                  # 날짜를 적지 않은 확정본
        other = self.HEAD % "" + done
        for bad in (self.ema(self.SEMA, done, "2026-12-01", "ema2"),                                                     # 의견 마감 전
                    self.ema(self.SEMA, date="2027-05-20", id="ema2", text=other.replace("26 October 2026", "1 March 2025")),   # 다른 의견 수렴
                    self.ema("Semaglutide solution for injection product-specific bioequivalence guidance", done, "2027-05-20", "ema2")):
            self.assertEqual(go(bad, loaded=[old]), {})
        self.assertEqual(a.pair_drafts([FINAL], [old]), {})

    def test_text_comes_from_what_was_collected(self):
        db = a.Db("https://x", "k", http=mock.Mock())
        rows = [{"document_id": "ema1", "source": "EMA", "source_kind": "scientific-guidelines", "published_date": "2026-10-26", "title": self.SEMA, "official_url": "https://www.ema.europa.eu/x"},
                {"document_id": "ema9", "source": "EMA", "source_kind": "news", "published_date": "2026-10-26", "title": "News", "official_url": "https://www.ema.europa.eu/y"}]
        db.http.get.return_value = mock.Mock(status_code=200, json=mock.Mock(return_value=[{"document_id": "ema1", "raw_json": json.dumps({"article_excerpt": "Draft"})}]))
        with mock.patch.object(a.pcc, "fetch_signals", return_value=rows):
            self.assertEqual([d.text for d in a.db_stored(db, TODAY)], ["Draft", ""])
        self.assertEqual(db.http.get.call_args.kwargs["params"]["document_id"], "in.(ema1)")


class Unmatched(unittest.TestCase):
    def test_rows_without_a_product_are_told_once_and_do_not_mute_the_notice(self):
        d = doc("2026년 2월 대조약 선정 및 변경 공고", "(2026.2.26. 기준)\n연번\t업체명\t제품명\t비고\n1\t가상제약\t가상클로바잠정10밀리그램\t대조약 취소\n2\t다른제약\t없는정", id="ntc0004-1")
        res = r.judge(d, PERMITS)
        sig = a.to_signal(d, res)
        self.assertEqual((sig["signal"]["match_rule"]["role"], sig["targets"][0]["v"]), ("note", ["대조약 취소"]))
        text = a.markdown([], {}, [(d, res)])
        self.assertIn("없는정 / 다른제약", text)
        self.assertNotIn("`ntc0004-1`", text)


class Copies(unittest.TestCase):
    """같은 고시가 세 군데에 올라온다: 고시 게시판, 고시 전문 게시판(data0005), 법령정보센터(admrul, 본문을 못 받는다)."""
    NOTICE = r.Doc(**{**vars(FINAL), "text": "식품의약품안전처 고시 제2025-86호(2025. 12. 23, 개정)\n식품의약품안전처 고시 제2026- 52호(2026. 7. 21, 개정)\n" + FINAL.text})
    FULL = doc("「의약품 병용금기 성분 등의 지정에 관한 규정」 고시 전문(제2026-52호)", id="data0005-14981", kind="notice-final", date="2026-07-21", complete=True)
    LAWGO = doc("의약품 병용금기 성분 등의 지정에 관한 규정", id="admrul-2100000289708", kind="notice-final", date="2026-07-21")
    ISSUED = {"admrul-2100000289708": {"no": "2026-52", "date": "2026-07-21", "body": False}}

    def go(self, final, stored, issued=ISSUED, **k):
        return Run.go(self, FakeDb(issued=issued, **k), readers={"board": lambda s, t, skip: ([d for d in final if not skip(d)], []), "stored": lambda s: stored})

    def test_copies_fold_the_same_day_and_later(self):
        db, out = self.go([self.NOTICE], [self.FULL, self.LAWGO])
        notice = db.sent[0][0]["signal"]["match_rule"]["notice"]
        self.assertEqual(notice, {"law": "의약품병용금기성분등의지정에관한규정", "no": "2026-52", "date": "2026-07-21", "posted": "2026-07-21"})
        later = self.go([], [self.FULL, self.LAWGO], notices=[{**notice, "id": "auto:data0008-1"}])[1]
        for got in (out, later):
            self.assertEqual(([c["id"] for c in got["copies"]], got["held"], got["late"]), (["data0005-14981", "admrul-2100000289708"], [], {}))
            self.assertEqual({c["of"] for c in got["copies"]}, {"data0008-1"})
            self.assertEqual(["본문은 받지 못해" in c["why"] for c in got["copies"]], [False, True])
            self.assertIn("본문은 받지 못해", got["summary"])

    def test_anything_different_stays_in_the_issue(self):
        rep = lambda d, **k: r.Doc(**{**vars(d), **k})          # noqa: E731
        law = lambda **k: {self.LAWGO.id: {**self.ISSUED[self.LAWGO.id], **k}}          # noqa: E731
        for name, d, issued in (("번호", rep(self.FULL, title=self.FULL.title.replace("-52", "-53")), {}), ("날짜", rep(self.FULL, date="2026-07-22"), {}),
                                ("이름", rep(self.FULL, title=self.FULL.title.replace("관한 규정", "관한 기준")), {}), ("전문이 아니다", rep(self.FULL, title=LAW + "(제2026-52호)"), {}),
                                ("발령번호", self.LAWGO, law(no="2026-53")), ("발령일", self.LAWGO, law(date="2026-07-20")), ("발령번호를 모른다", self.LAWGO, {})):
            with self.subTest(name):
                out = self.go([self.NOTICE], [d], issued)[1]
                self.assertEqual((out["copies"], d.id in out["held"]), ([], True))

    def test_issued_takes_three_values_only(self):
        db = a.Db("https://x", "k", http=mock.Mock())
        raw = '{"발령번호": "2026-87", "발령일자": "20261215", "law_go_kr_body_fetch_ok": false, "행정규칙상세링크": "/DRF/x?OC=someone"}'
        db.http.get.return_value = mock.Mock(status_code=200, json=mock.Mock(return_value=[{"document_id": "admrul-1", "raw_json": raw}]))
        self.assertEqual(db.issued(["admrul-1"]), {"admrul-1": {"no": "2026-87", "date": "2026-12-15", "body": False}})


class Drafts(unittest.TestCase):
    def go(self, docs, **k):
        return Run.go(self, FakeDb(**k), readers={"board": lambda s, t, skip: ([d for d in docs if not skip(d)], []), "stored": lambda s: []})

    def test_draft_alone_says_so(self):
        db, _out = self.go([DRAFT])
        s = db.sent[0][0]["signal"]
        self.assertEqual((s["kind"], s["kind_en"]), ("행정예고, 성분별 주의정보", "Draft notice, ingredient-specific cautions"))
        self.assertEqual(s["match_rule"]["draft"], {"law": "의약품병용금기성분등의지정에관한규정", "from": "2026-06-19", "until": "2026-07-09"})

    def test_draft_folds_under_its_final(self):
        same_day = self.go([DRAFT, FINAL])
        before = self.go([FINAL], drafts=[(r.consultation(DRAFT), a.draft_ref(DRAFT))], loaded=["data0009-1"])
        for db, out in (same_day, before):
            self.assertEqual([s["signal"]["id"] for s, _b in db.sent], ["auto:data0008-1"])
            self.assertEqual([(x["date"], x.get("id")) for x in db.sent[0][0]["signal"]["refs"]], [("2026-07-21", None), ("2026-06-19", "auto:data0009-1")])
            self.assertEqual(out["drafts_folded"], 1)

    def test_folded_draft_is_not_read_again(self):
        db = a.Db("https://x", "k", http=mock.Mock())
        row = {"id": "auto:data0008-1", "match_rule": {"version": a.RULE_VERSION}, "refs": [{"text": "고시"}, a.draft_ref(DRAFT)]}
        db.http.get.return_value = mock.Mock(status_code=200, json=mock.Mock(return_value=[row]))
        self.assertEqual(db.loaded(), {"data0008-1", "data0009-1"})

    def test_draft_reaches_salts_only_through_the_rule_in_force(self):
        """예고문에는 염 문구가 없다. 예고가 고치는 현행 고시에서 문장을 확인했을 때만 염까지 잇고, 그 원문을 근거로 남긴다."""
        said = "별도의 표시가 없는 한 해당 유효성분의 염, 수화물 또는 이성체 등을 포함한다."
        cite = "「의약품 병용금기 성분 등의 지정에 관한 규정」(식품의약품안전처고시 제2025-86호, 2025. 12. 23.)을 일부 개정함에 있어 "
        row = '<a href="./view.do?seq=15125&page=1">%s</a><td>2025-12-23</td></body>' % LAW
        rows = ROWS.replace("Clobazam", "Metformin")

        def run(body, day="2025-12-23", text=cite, status=True):
            d = r.Doc(**{**vars(DRAFT), "text": text + DRAFT.text.replace(ROWS, rows), "basis": {}})

            def read(b, _get):
                b.text = b.page = body
                return status
            with mock.patch.object(a, "read_board_doc", read):
                ok = a.find_basis(d, lambda url: row.replace("2025-12-23", day).encode())
            return ok, d, r.judge(d, PERMITS)
        ok, d, res = run("식품의약품안전처 고시 제2025- 86호(2025. 12. 23, 개정) " + said)
        self.assertTrue(ok and res.verdict == "auto" and res.targets)
        self.assertEqual([(x["date"], x["url"][-5:], x.get("basis")) for x in a.to_signal(d, res)["signal"]["refs"]][1], ("2025-12-23", "15125", True))
        for name, k in {"문장이 없다": dict(body="고시 제2025-86호"), "다른 고시": dict(body="고시 제2025-85호 " + said),
                        "날짜가 다르다": dict(body="고시 제2025-86호 " + said, day="2025-12-24"), "어느 고시인지 없다": dict(body="고시 제2025-86호 " + said, text=""),
                        "뜻풀이를 고친다": dict(body="고시 제2025-86호 " + said, text=cite + "제3조제10호를 다음과 같이 한다. ")}.items():
            ok, d, res = run(**k)
            self.assertEqual((ok, d.basis, res.verdict), (True, {}, "hold"), name)
        self.assertFalse(run("", status=False)[0])          # 받지 못했으면 다음 실행이 다시 읽는다

    def test_measure_draft_is_found_weeks_later(self):
        """조치기준은 고시만 싣는다. 몇 주 전 예고는 게시판에서 찾아 고시의 근거 줄에 붙인다."""
        t = "「마약류의 오남용 방지를 위한 조치기준」 일부개정고시"
        final = doc(t + "(제2026-35호, 2026.4.29.)", "1) 행정예고(2026. 4. 7. ～ 4. 27.) 결과", id="data0008-15166", kind="notice-final", date="2026-04-30")
        row = f'<a href="./view.do?seq=44235&page=1">{t}(안) 행정예고</a><td>2026-04-07</td></body>'

        def read(b, _get):
            b.text = b.page = "의견이 있는 기관은 2026년 4월 27일까지 제출"
            return True
        with mock.patch.object(a, "read_board_doc", read):
            got = a.find_draft(final, lambda url: row.encode())
            self.assertEqual(a.find_draft(final, lambda url: row.replace("04-07", "04-08").encode()), [])
        self.assertEqual([d.id for d in got], ["data0009-44235"])
        self.assertEqual(r.judge(got[0], PERMITS).verdict, "hold")
        self.assertEqual(a.pair_drafts([final], [(r.consultation(got[0]), a.draft_ref(got[0]))])["data0008-15166"]["id"], "auto:data0009-44235")

    def test_period_without_the_second_year(self):
        d = doc("「마약류의 오남용 방지를 위한 조치기준」 일부개정고시(제2026-35호, 2026.4.29.)", "1) 행정예고(2026. 4. 7. ～ 4. 27.) 결과, 반대 의견 없음", kind="notice-final")
        self.assertEqual(r.consultation(d), {"law": "마약류의오남용방지를위한조치기준", "from": "2026-04-07", "until": "2026-04-27"})

    def test_uncertain_pair_stays_apart(self):
        rep = lambda d, x, y: r.Doc(**{**vars(d), "text": d.text.replace(x, y)})          # noqa: E731
        for name, docs in {"의견 마감일이 다르다": [DRAFT, rep(FINAL, "7. 9.", "7. 19.")], "예고한 날이 다르다": [DRAFT, rep(FINAL, "6. 19", "6. 18")],
                           "고시에 예고 기간이 없다": [DRAFT, rep(FINAL, "행정예고", "예고")],
                           "예고가 두 번 적혔다": [DRAFT, rep(FINAL, "규제심사", "행정예고(’26. 5. 1.∼’26. 5. 9.)")],
                           "규정이 다르다": [r.Doc(**{**vars(DRAFT), "title": DRAFT.title.replace("에 관한 규정", "에 관한 기준")}), FINAL],
                           "맞는 예고가 둘": [DRAFT, r.Doc(**{**vars(DRAFT), "id": "data0009-2"}), FINAL],
                           "맞는 고시가 둘": [DRAFT, FINAL, r.Doc(**{**vars(FINAL), "id": "data0008-2"})]}.items():
            db, out = self.go(docs)
            self.assertEqual((len(db.sent), out["drafts_folded"]), (len(docs), 0), name)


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

    def test_pharmacopoeia_notice_is_one_line_in_the_issue(self):
        """게시판 두 곳에 문서번호가 다르게 실린 같은 고시는 한 줄. 이미 읽은 두 고시와 행정예고는 올리지 않는다."""
        copy = doc("「대한민국약전」 일부개정고시(제2027-12호, 2027.3.2.)", id="data0005-7", kind="notice-final")
        other = doc("「대한민국약전」 일부개정고시(제2027-13호, 2027.3.9.)", id="data0005-8", kind="notice-final")
        done = [doc("「대한민국약전」 전부개정고시 (제2026-44호, 2026.6.29.)", id="data0008-90", kind="notice-final"),
                doc("「대한민국약전외한약(생약)규격집」 일부개정고시(식품의약품안전처고시 제2026-68호, 2026.9.30.)", id="data0005-91", kind="notice-final")]
        draft = doc("「대한민국약전」 일부개정고시(안) 행정예고(식품의약품안전처 공고 제2027-90호)", id="data0009-9", kind="legislative-notice")
        db, out = self.go(readers={"stored": lambda s: [copy, *done, draft]})
        self.assertEqual((db.sent, out["new_held"], out["drafts_folded"]), ([], ["data0008-9"], 1))
        self.assertIn("kp_monograph_change", out["markdown"])
        # 다른 게시판 글이 며칠 뒤에 와도 다시 알리지 않고, 번호가 다른 고시는 알린다
        _db, again = self.go(readers={"stored": lambda s: [copy, other]}, told=out["markdown"])
        self.assertEqual(again["new_held"], ["data0005-8"])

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


class Issue(unittest.TestCase):
    """이슈에 적은 글을 다시 읽는 때와, 본문을 지금 남은 글만으로 새로 쓰는 일."""
    NOW = doc(GUIDE.title, id="data0008-9", kind="guidance-industry", url="https://www.mfds.go.kr/brd/m_207/view.do?seq=9")     # 규칙이 좋아져 이제 이어지는 글
    OTHER = doc("「생물학적제제 기준 및 시험방법」 일부개정고시(제2027-3호)", id="data0008-3", kind="notice-final")

    def go(self, told, board, state=None, loaded=(), **k):
        db = FakeDb(state, loaded=loaded)
        rd = {"board": lambda s, t, skip: ([d for d in board if not skip(d)], []), "fr": lambda s, t: [], "stored": lambda s: [], "renewal": not_applied,
              **k.pop("readers", {})}
        with mock.patch.object(a, "screen_ready", lambda *x: True):
            return db, a.run(db, today=TODAY, readers=rd, **{"apply": True, "intake": INTAKE, "told": told, **k})

    def setUp(self):
        self.same = {"rules": a.rules_print()}
        self.told = a.markdown([(self.NOW, r.Result("hold", why="규칙이 없다")), (self.OTHER, r.Result("hold", why="까닭"))], {})

    def test_backfill_links_a_document_already_in_the_issue(self):
        db, out = self.go(self.told, [self.NOW, self.OTHER], self.same, backfill=True)
        self.assertEqual([s["signal"]["id"] for s, _b in db.sent], ["auto:data0008-9"])
        self.assertEqual((out["new_held"], out["markdown"]), ([], ""))                     # 남은 글을 다시 알리지 않는다
        self.assertEqual(list(a.told_rows(out["issue"])), ["data0008-3"])                   # 이은 글은 본문에서 빠진다

    def test_daily_run_rereads_once_after_the_rules_change(self):
        for state, sent in ((self.same, 0), ({"rules": "old"}, 1), ({}, 1)):
            db, _out = self.go(self.told, [self.NOW], state)
            self.assertEqual((len(db.sent), db.saved["rules"]), (sent, a.rules_print()), state)
        db, out = self.go(self.told, [self.NOW], {"rules": "old"}, apply=False)             # 지문을 적지 않는 실행은 날마다 다시 읽지 않는다
        self.assertEqual((db.saved, out["read"]), (None, 0))

    def test_rules_print_waits_until_the_board_is_read(self):
        db, _out = self.go(self.told, [], {"rules": "old"}, readers={"board": lambda s, t, skip: ([], ["data0008-9 붙임을 받지 못했다"])})
        self.assertEqual(db.saved["rules"], "old")

    def test_finished_row_stays_gone_and_is_not_announced_again(self):
        _db, first = self.go(self.told, [self.NOW, self.OTHER], self.same, backfill=True)
        told = first["issue"] + "\n" + self.told                                           # 댓글에는 옛 줄이 그대로 있다
        self.assertIn("`data0008-9`", told)
        _db, again = self.go(told, [self.OTHER], self.same, loaded=["data0008-9"])
        self.assertEqual((again["issue"], again["markdown"]), (first["issue"], ""))
        # 나중에 다시 이어지지 않게 되면 본문에는 돌아오고 새 글로는 알리지 않는다
        back = doc(self.OTHER.title, id="data0008-9", kind="notice-final")
        _db, held = self.go(told, [back], self.same, backfill=True)
        self.assertEqual((held["new_held"], set(a.told_rows(held["issue"]))), ([], {"data0008-3", "data0008-9"}))

    def test_rows_not_read_this_time_are_kept(self):
        new = doc("「생물학적제제 기준 및 시험방법」 일부개정고시(제2027-4호)", id="data0008-4", kind="notice-final")
        _db, out = self.go(self.told, [new], self.same)
        self.assertEqual((out["new_held"], list(a.told_rows(out["issue"]))), (["data0008-4"], ["data0008-9", "data0008-3", "data0008-4"]))
        self.assertNotIn("`data0008-3`", out["markdown"])
        _db, out = self.go(self.told, [self.NOW], self.same, backfill=True, apply=False)    # 넣지 않은 실행은 끝난 글로 치지 않는다
        self.assertIn("data0008-9", a.told_rows(out["issue"]))

    def test_pharmacopoeia_rows_follow_the_notice_number(self):
        kp = "「대한민국약전」 일부개정고시"
        own = doc(kp + "(제2027-12호, 2027.3.2.)", id="data0008-20", kind="notice-final", url="https://www.mfds.go.kr/brd/m_207/view.do?seq=20")
        copy = doc(own.title, id="data0005-20", kind="notice-final", url="https://www.mfds.go.kr/brd/m_211/view.do?seq=20")
        old = [doc("「대한민국약전외한약(생약)규격집」 일부개정고시(식품의약품안전처고시 제2026-68호, 2026.9.30.)", id="data0008-15197", kind="notice-final", url="https://a.b/1"),
               doc("「대한민국약전」 전부개정고시안 행정예고", id="data0009-44199", kind="legislative-notice", url="https://a.b/2")]
        why = r.Result("hold", why="옛 까닭")
        # 읽지 않은 줄: 고시번호로 검토를 마친 고시와 행정예고만 빠진다
        _db, out = self.go(a.markdown([(d, why) for d in (own, *old)], {}), [], self.same)
        self.assertEqual(list(a.told_rows(out["issue"])), ["data0008-20"])
        # backfill: 자기 줄은 새 까닭으로 바뀌고, 다른 게시판 사본은 어느 쪽을 먼저 읽어도 줄이 늘지 않는다
        for told in (a.markdown([(own, why)], {}), a.markdown([(own, r.judge(own, PERMITS))], {})):
            for docs in ([own, copy], [copy, own]):
                _db, out = self.go(told, docs, self.same, backfill=True)
                rows = a.told_rows(out["issue"])
                self.assertEqual((len(rows), out["markdown"].count("| `data000")), (1, 0))
                self.assertIn("kp_monograph_change", "".join(rows.values()))

    def test_unmatched_lines_are_kept_and_told_once(self):
        d = doc("2026년 2월 대조약 선정 및 변경 공고", id="ntc0004-1", date="2026-02-26", url="https://www.mfds.go.kr/brd/m_76/view.do?seq=1")
        line = a.markdown([], {}, [(d, r.Result("auto", unlinked=["없는정"]))])
        _db, out = self.go(line, [], self.same)
        self.assertIn("없는정", out["issue"])
        self.assertEqual(out["markdown"], "")
        body = a.issue_body(line, [], lambda i, x: False, [], [d])                           # 다시 읽어 모두 이어지면 지운다
        self.assertEqual(body, "")

    def test_full_list_rows_leave_when_the_list_no_longer_has_them(self):
        told = a.markdown([(doc("처분", id="x1", url="https://a.b/1"), r.Result("hold", why="위탁 제조소 처분: 기간을 읽지 못했다"))], {})
        _db, out = self.go(told, [], self.same)
        self.assertEqual(a.told_rows(out["issue"]), {})
        with mock.patch.object(FakeDb, "consign_unread", side_effect=a.ReadFail("x")):       # 목록을 못 읽은 날은 그대로
            _db, out = self.go(told, [], self.same)
        self.assertEqual(list(a.told_rows(out["issue"])), ["x1"])

    def test_too_long_body_is_left_alone(self):
        many = [(doc("가" * 300, id=f"n{i}", url="https://a.b/1"), r.Result("hold", why="까닭")) for i in range(300)]
        self.assertEqual(a.issue_body("", many, lambda i, x: False, [], []), "")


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
        http.get.return_value.status_code = 200
        http.get.return_value.json.return_value = {"count": 2, "total_pages": 1, "results": [
            {"document_number": "1", "title": "t", "type": "Rule", "publication_date": "2026-12-01", "html_url": "u", "cfr_references": [{"title": "21", "part": "74"}]}]}
        with self.assertRaises(a.ReadFail):
            a.read_fr(TODAY, TODAY, http=http)
        http.get.return_value.json.return_value["count"] = 1
        self.assertEqual(a.read_fr(TODAY, TODAY, http=http)[0].cfr, ((21, 74),))


class PublicLinks(unittest.TestCase):
    """국가법령정보센터 API 주소의 이용자 값(OC)이 이슈에도 시그널에도 나가지 않는다."""
    API = "https://www.law.go.kr/DRF/lawService.do?OC=test-user&target="

    def test_known_pages_open_and_the_rest_is_blank(self):
        base = "https://www.law.go.kr/LSW/"
        for url, want in ((self.API + "admrul&ID=2100000290170&type=HTML&mobileYn=", base + "admRulLsInfoP.do?admRulSeq=2100000290170"),
                          (self.API + "law&MST=293005&type=HTML&mobileYn=&efYd=20261221", base + "lsInfoP.do?lsiSeq=293005&efYd=20261221"),
                          (self.API + "prec&ID=7", ""), ("https://www.lawmaking.go.kr/rest/ogLmPp.xml?type=XML&OC=test-user", ""),
                          ("https://x.kr/go?u=https%3A%2F%2Fwww.law.go.kr%2Fa%3FOC%3Dtest-user", ""),
                          ("https://www.mfds.go.kr/brd/m_76/view.do?seq=1", "https://www.mfds.go.kr/brd/m_76/view.do?seq=1"), (None, "")):
            with self.subTest(url):
                self.assertEqual(r.public_url(url), want)

    def test_nothing_that_leaves_carries_the_id(self):
        law = {"source": "MFDS", "source_kind": "notice-final", "published_date": "2026-12-29", "source_url": ""}
        rows = [{**law, "document_id": "admrul-1", "title": LAW, "official_url": self.API + "admrul&ID=2100000290170&type=HTML"},
                {**law, "document_id": "admrul-2", "title": PHARM.title, "official_url": "", "source_url": self.API + "admrul&ID=2100000290171"},
                {**law, "document_id": "prec-3", "title": PHARM.title, "official_url": self.API + "prec&ID=7"}]
        docs = a.stored_docs(rows)
        docs[0].text, docs[0].page = FINAL.text, FINAL.page
        held = [(d, r.Result("hold", why="까닭")) for d in docs]
        auto = r.judge(docs[0], PERMITS)
        self.assertEqual(auto.verdict, "auto", auto.why)
        docs[0].basis = {"title": "근거", "date": "2026-01-01", "url": docs[1].url}
        db = a.Db("https://x", "k", http=mock.Mock())
        old = {"id": "auto:1", "src": "식약처", "src_en": "MFDS", "title": "예고", "published": "2026-01-01", "url": rows[0]["official_url"], "match_rule": {"draft": {}}}
        db.http.get.return_value = mock.Mock(status_code=200, json=mock.Mock(return_value=[old]))
        sent = [a.markdown(held, {}, [(d, r.Result("auto", unlinked=["없는정"])) for d in docs]), a.to_signal(docs[0], auto), a.to_signal(docs[0], auto, a.draft_ref(docs[0])), db.drafts()]
        text = json.dumps(sent, ensure_ascii=False)
        self.assertNotRegex(text, r"(?i)OC=|/DRF/|test-user")
        self.assertIn("admRulLsInfoP.do?admRulSeq=2100000290170", text)
        self.assertNotIn("]()", text)


class Again(unittest.TestCase):
    """읽기는 시간 초과·연결 끊김·5xx 만 두 번 더, 쓰기는 한 번만."""

    def setUp(self):
        p = mock.patch.object(a.pcc.time, "sleep")
        self.sleep = p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def resp(status=200, body=()):
        r_ = requests.Response()
        r_.status_code, r_._content = status, json.dumps(list(body)).encode()
        return r_

    def stored(self, *answers):
        """raw_signals 조회의 답을 차례로 준다. 다 쓰면 빈 목록."""
        left, http = list(answers), mock.Mock(spec=["get", "post"])

        def get(*_a, **_k):
            x = left.pop(0) if left else self.resp()
            if isinstance(x, Exception):
                raise x
            return x
        http.get.side_effect = get
        db = FakeDb()
        db.base, db.h, db.http = "https://x/rest/v1/", {"apikey": "k"}, http
        empty = {"board": lambda since, today, skip: ([], []), "fr": lambda since, today: [], "renewal": not_applied}
        return a.run(db, apply=True, today=TODAY, intake=INTAKE, readers=empty), http, db

    def waits(self):
        return [c.args[0] for c in self.sleep.call_args_list]

    def test_second_answer_leaves_nothing_late(self):
        for first in (requests.ReadTimeout(), requests.ConnectionError(), requests.exceptions.ChunkedEncodingError(), self.resp(503)):
            with self.subTest(first=type(first).__name__):
                self.sleep.reset_mock()
                out, http, db = self.stored(first)
                self.assertEqual((out["late"], self.waits(), http.get.call_count), ({}, [3], len(a.pcc.KINDS) + 1))
                self.assertIn("at", db.saved["last_ok"])

    def test_three_failures_are_late(self):
        for bad, reason in ((requests.ReadTimeout, "ReadTimeout"), (lambda: self.resp(502), "HTTPError")):
            with self.subTest(reason):
                self.sleep.reset_mock()
                out, http, db = self.stored(bad(), bad(), bad())
                self.assertEqual((out["late"], self.waits(), http.get.call_count), ({"stored": reason}, [3, 10], 3))
                self.assertNotIn("at", db.saved["last_ok"])

    def test_404_is_asked_once(self):
        out, http, _db = self.stored(self.resp(404))
        self.assertEqual((out["late"], self.waits(), http.get.call_count), ({"stored": "HTTPError"}, [], 1))

    def test_tables_and_federal_register_ask_again(self):
        row = self.resp(200, [{"id": "auto:x"}])
        db = a.Db("https://x", "k", http=mock.Mock())
        db.http.get.side_effect = [requests.ReadTimeout(), self.resp(500), row]
        self.assertEqual(db.all("t", "id", "id"), [{"id": "auto:x"}])
        db.http.get.side_effect = [self.resp(401)]
        with self.assertRaisesRegex(a.ReadFail, "HTTP 401"):
            db.get("t")
        ok = mock.Mock(status_code=200, json=mock.Mock(return_value={"count": 0, "total_pages": 1, "results": []}))
        http = mock.Mock()
        http.get.side_effect = [requests.ConnectTimeout(), ok]
        self.assertEqual(a.read_fr(TODAY, TODAY, http=http), [])

    def test_board_asks_again_only_for_5xx(self):
        import mfds_attachment as ma
        for errors, calls in ((["http-503"], 2), (["http-404"], 1), (["ReadTimeout"], 1), (["http-503"] * 3, 3)):
            with self.subTest(errors), mock.patch.object(ma, "fetch", side_effect=[*map(ma.FetchError, errors), b"ok", ma.FetchError("http-503")]) as f:
                get = a.board_get()
                if calls > len(errors):
                    self.assertEqual(get("u"), b"ok")
                else:
                    with self.assertRaises(ma.FetchError):
                        get("u")
                self.assertEqual(f.call_count, calls)
                if len(errors) == 3:             # 서버가 내려갔으면 다음 주소부터는 한 번씩만
                    self.assertEqual(get("v"), b"ok")
                    with self.assertRaises(ma.FetchError):
                        get("w")
                    self.assertEqual(f.call_count, 5)

    def test_writes_are_sent_once(self):
        db = a.Db("https://x", "k", http=mock.Mock())
        for bad in ({"side_effect": requests.ReadTimeout()}, {"side_effect": None, "return_value": mock.Mock(status_code=503, headers={})}):
            for write in (lambda: db.load([{"targets": []}], False), lambda: db.rpc("mfds_member_signal_auto_off", {}), lambda: db.set_state({})):
                db.http.post.reset_mock()
                db.http.post.configure_mock(**bad)
                with self.assertRaises((requests.ReadTimeout, a.ReadFail)):
                    write()
                self.assertEqual(db.http.post.call_count, 1)
        self.assertEqual(self.waits(), [])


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

    def test_new_goes_to_a_comment_and_the_body_is_rewritten(self):
        self.assertIn("--issue issue.md", WF)
        self.assertLess(WF.index('gh issue comment "$NUM" --body-file new.md'), WF.index('gh issue edit "$NUM" --body-file issue.md'))

    def test_inputs_do_not_enter_the_script_directly(self):
        for block in WF.split("run: |")[1:]:
            self.assertNotRegex(block.split("failure-issue:")[0].split("env:")[0], r"\$\{\{ *inputs")


if __name__ == "__main__":
    unittest.main()
