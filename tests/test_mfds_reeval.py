"""재평가 공고 5건 시그널 자료(web/data/mfds_reevaluation_notices.json)와 mfds_reeval 표적 시험."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mfds_permit_sync as ps  # noqa: E402
import mfds_reeval as rv  # noqa: E402

DOC = rv.load()
BY_ID = {n["id"]: n for n in DOC["notices"]}
TODAY = date(2026, 12, 28)


class Data(unittest.TestCase):
    def test_five_notices_with_official_urls(self):
        self.assertEqual(sorted(BY_ID), ["2026-164", "2026-491", "2026-494", "2026-526", "2026-527"])
        for n in DOC["notices"]:
            with self.subTest(n["id"]):
                self.assertEqual(n["url"], f"https://www.mfds.go.kr/brd/m_76/view.do?seq={n['seq']}")
                self.assertTrue(n["notice_no"].startswith("제2026-") and n["notice_no"].endswith("호"))
                self.assertRegex(n["published"], r"^2026-\d{2}-\d{2}$")

    def test_item_counts_match_scope_text(self):
        # 공고문에 적힌 품목 수 그대로(목록에서 빠지거나 더해진 줄이 없다).
        self.assertEqual({k: len(v["items"]) for k, v in BY_ID.items()},
                         {"2026-164": 232, "2026-491": 25, "2026-494": 40, "2026-526": 3, "2026-527": 155})
        for n in DOC["notices"]:
            nums = [int(x) for x in re.findall(r"(\d+)\s*품목", n["scope"])]
            self.assertEqual(sum(nums), len(n["items"]), n["id"])
            for grp in {it.get("group") for it in n["items"]}:
                nos = [it["no"] for it in n["items"] if it.get("group") == grp]
                self.assertEqual(nos, list(range(1, len(nos) + 1)), (n["id"], grp))   # 연번 빠짐 없음

    def test_coded_notices_have_nine_digit_unique_codes(self):
        codes = []
        for nid in ("2026-164", "2026-527"):
            n = BY_ID[nid]
            self.assertEqual(n["match"], "item_seq")
            for it in n["items"]:
                self.assertRegex(it["item_seq"], r"^\d{9}$")
                self.assertTrue(it["entp_name"])
            codes += [it["item_seq"] for it in n["items"]]
        self.assertEqual(len(codes), 387)
        self.assertEqual(len(set(codes)), 387)
        self.assertEqual(len(rv.watch_codes(DOC)), 387)

    def test_named_notices_have_no_codes(self):
        for nid in ("2026-491", "2026-494", "2026-526"):
            n = BY_ID[nid]
            self.assertEqual(n["match"], "name_and_firm")
            for it in n["items"]:
                self.assertNotIn("item_seq", it)
        for nid in ("2026-491", "2026-494", "2026-526"):
            for it in BY_ID[nid]["items"]:
                self.assertTrue(it.get("entp_name"), (nid, it["no"]))   # 이름으로 잇는 공고에 업체명 빈 줄이 없다
                self.assertNotIn("entp_note", it)

    def test_stage_dates_are_the_raw_dates(self):
        for n in DOC["notices"]:
            for s in n["stages"]:
                if s["due"] is None:                 # 계획서 제출 품목의 결과 — 공고에 날짜 없음
                    self.assertIn("통보시 결정", s["due_raw"])
                    self.assertEqual(s["due_text"], "제출기한은 계획서 검토 결과 통보 때 정해짐")
                    continue
                y, m, d = (int(x) for x in s["due"].split("-"))
                m_raw = re.search(r"(\d{2})\.(\d{1,2})\.(\d{1,2})\.", s["due_raw"])
                self.assertIsNotNone(m_raw, s["due_raw"])
                self.assertEqual((2000 + int(m_raw.group(1)), int(m_raw.group(2)), int(m_raw.group(3))), (y, m, d))

    def test_no_company_story_words(self):
        text = rv.DATA.read_text(encoding="utf-8")
        for w in ("우리 회사", "BIZRNO", "사업자"):
            self.assertNotIn(w, text)


def _permit(seq, name, firm, status="정상"):
    return {"item_seq": seq, "item_name": name, "entp_name": firm, "cancel_name": status}


MIG = (ROOT / "web" / "migrations" / "224_member_signal_list.sql").read_text(encoding="utf-8")
DOWN = (ROOT / "web" / "migrations" / "rollback" / "224_member_signal_list_down.sql").read_text(encoding="utf-8")


def _norm(sql):
    return " ".join("\n".join(x.split("--", 1)[0] for x in sql.splitlines()).split()).lower()


class Signals(unittest.TestCase):
    def test_one_signal_per_notice_with_seqs(self):
        a, b = BY_ID["2026-527"]["items"][0], BY_ID["2026-527"]["items"][1]
        rows = [_permit(a["item_seq"], a["item_name"], a["entp_name"]),
                _permit(b["item_seq"], b["item_name"], b["entp_name"], "취하")]       # 취하도 그대로 넣는다
        out = rv.signals_for(DOC, rows)
        self.assertEqual(len(out), 1)
        sig = out[0]
        self.assertEqual(sig["id"], "mfds-notice:ntc0004:16397")
        self.assertNotIn("|", sig["id"])
        self.assertEqual(sig["match"], {"seqs": sorted([a["item_seq"], b["item_seq"]])})
        self.assertEqual((sig["kind"], sig["kind_code"]), ("의약품동등성 재평가", "reevaluation"))
        self.assertEqual(sig["summary"], "")                       # 품목 상태를 summary 에 적지 않는다
        self.assertEqual([a["id"] for a in sig["asks"]], ["track"])  # 코드 공고엔 target 질문 없음

    def test_stages_are_all_kept_with_plain_labels(self):
        it = BY_ID["2026-164"]["items"][0]
        sig = rv.signals_for(DOC, [_permit(it["item_seq"], it["item_name"], it["entp_name"])])[0]
        self.assertEqual([s["due"] for s in sig["stages"]],
                         ["2026-03-31", "2026-03-31", "2026-06-30", "2026-12-31"])  # 지난 단계도
        self.assertEqual([s["label"] for s in sig["stages"]],
                         ["신청서·생물학적동등성시험계획서", "결과보고서(시험을 이미 마친 업체)",
                          "신청서·생체외시험 결과보고서", "생물학적동등성시험 결과보고서"])
        for s in sig["stages"]:
            self.assertNotIn("지난", s["label"])
            self.assertTrue(s["label_en"])
        self.assertNotIn("due", sig)

    def _sig(self, nid, today_seq=None):
        it = BY_ID[nid]["items"][0]
        return rv.signals_for(DOC, [_permit(it.get("item_seq") or "201000001", it["item_name"], it["entp_name"])])[0]

    def test_tracks_with_different_dates_are_all_given_not_none(self):
        d = rv.deadlines(self._sig("2026-527"), "2027-01-10")
        self.assertEqual([(x["track"], x["label"]) for x in d["tracks"]],
                         [("bioequivalence", "생물학적동등성시험"), ("done", "시험을 이미 마침"), ("in_vitro", "생체외시험")])
        self.assertEqual({x["track"]: [s["due"] for s in x["stages"]] for x in d["tracks"]},
                         {"bioequivalence": ["2027-03-31", "2027-12-31"], "done": ["2027-03-31"], "in_vitro": ["2027-06-30"]})
        self.assertEqual(d["next_due"], "2027-03-31")
        self.assertEqual(d["next"], [{"track": "bioequivalence", "key": "application"}, {"track": "done", "key": "done_report"}])

    def test_passed_is_only_the_date_fact(self):
        d = rv.deadlines(self._sig("2026-164"), "2026-12-28")
        flat = {s["key"]: s["passed"] for x in d["tracks"] for s in x["stages"]}
        self.assertEqual(flat, {"application": True, "done_report": True, "in_vitro": True, "bioequivalence": False})
        self.assertEqual(d["next_due"], "2026-12-31")
        d = rv.deadlines(self._sig("2026-164"), "2026-12-31")        # 당일은 아직 지나지 않음
        self.assertEqual((d["next_due"], [s["passed"] for x in d["tracks"] for s in x["stages"] if s["key"] == "bioequivalence"]),
                         ("2026-12-31", [False]))
        d = rv.deadlines(self._sig("2026-164"), "2027-01-01")
        self.assertEqual((d["next_due"], d["next"]), (None, []))
        for x in d["tracks"]:
            for s in x["stages"]:
                self.assertEqual(sorted(k for k in s if k not in ("due_text", "due_text_en")),
                                 ["due", "key", "label", "label_en", "passed"])   # 냈는지·놓쳤는지 칸 없음

    def test_plan_result_stage_has_no_date_and_no_passed(self):
        d = rv.deadlines(self._sig("2026-526"), "2027-03-01")
        plan = next(x for x in d["tracks"] if x["track"] == "plan")
        last = plan["stages"][-1]
        self.assertEqual((last["key"], last["due"], last["passed"]), ("plan_result", None, None))
        self.assertEqual(last["due_text"], "제출기한은 계획서 검토 결과 통보 때 정해짐")
        self.assertIsNone(d["next_due"])

    def test_same_first_date_gives_one_next(self):
        for nid, want in (("2026-491", "2027-01-13"), ("2026-494", "2027-01-13"), ("2026-526", "2027-02-01")):
            with self.subTest(nid):
                d = rv.deadlines(self._sig(nid), "2026-12-28")
                self.assertEqual(d["next_due"], want)
                self.assertEqual({x["track"] for x in d["next"]}, {"data", "plan"})

    def test_answers_are_not_used(self):
        self.assertNotIn("answers", rv.deadlines.__code__.co_varnames)
        self.assertFalse(hasattr(rv, "item_deadline_state"))

    def test_single_stage_notice_still_gives_stages(self):
        # 화면(signalView)은 stages 로만 제출 기한을 센다. 단계 하나짜리 공고가 와도 due 만 주면 화면에서 빠진다.
        n = dict(BY_ID["2026-526"], stages=[dict(BY_ID["2026-526"]["stages"][0])])
        n["stages"][0].pop("track")
        out = rv._base(n)
        self.assertNotIn("due", out)
        self.assertEqual([x["key"] for x in out["stages"]], ["data"])
        d = rv.deadlines(out, "2026-12-28")
        self.assertEqual(([x["track"] for x in d["tracks"]], d["next_due"]), ([None], "2027-02-01"))

    def test_same_question_shape_for_all_five(self):
        keys = set()
        for n in DOC["notices"]:
            ask = rv.track_ask(n)
            keys.add(tuple(sorted(ask)))
            self.assertEqual({o["track"] for o in ask["options"]}, {x["track"] for x in n["stages"]})
            for o in ask["options"]:
                self.assertEqual(sorted(o), ["en", "ko", "track", "v"])         # hit 없음
        self.assertEqual(keys, {("id", "label", "label_en", "need", "need_en", "options")})
        self.assertEqual({o["v"] for o in rv.track_ask(BY_ID["2026-491"])["options"]}, {"data", "plan"})

    def test_named_notice_goes_to_check_seqs_with_target_ask(self):
        it = BY_ID["2026-526"]["items"][0]
        sig = rv.signals_for(DOC, [_permit("201000001", it["item_name"], it["entp_name"])])[0]
        self.assertEqual(sig["match"], {"check_seqs": ["201000001"]})
        self.assertNotIn("seqs", sig["match"])
        self.assertEqual(sig["asks"][0]["id"], "target")
        self.assertEqual(sig["asks"][0]["need"], "제품명과 업체명 일치, 확인 필요")
        self.assertEqual([o["hit"] for o in sig["asks"][0]["options"]], [True, False])
        self.assertEqual([a["id"] for a in sig["asks"]], ["target", "track"])
        self.assertNotIn("due", sig)

    def test_named_needs_both_and_skips_blank_firm(self):
        it = BY_ID["2026-526"]["items"][0]
        self.assertEqual(rv.signals_for(DOC, [_permit("201000001", it["item_name"], "다른제약(주)")]), [])
        self.assertEqual(rv.signals_for(DOC, [_permit("201000001", it["item_name"] + "2", it["entp_name"])]), [])
        blank = {"notices": [dict(BY_ID["2026-491"], items=[{"no": 1, "item_name": "가상주1mg", "entp_name": None}])]}
        self.assertEqual(rv.signals_for(blank, [_permit("201000002", "가상주1mg", "가상제약(주)")]), [])

    def test_merged_firm_cell_row_has_the_firm(self):
        # 491 이뮤노시아닌 2번: 원문 붙임 표에서 1·2번 업체명이 합쳐진 한 칸이다(본문 '1개사 2품목'). 빈 칸이 아니다.
        imm = [x for x in BY_ID["2026-491"]["items"] if x.get("group") == "이뮤노시아닌"]
        self.assertEqual([x["no"] for x in imm], [1, 2])
        self.assertEqual(imm[0]["entp_name"], imm[1]["entp_name"])
        sig = rv.signals_for(DOC, [_permit("201000002", imm[1]["item_name"], imm[1]["entp_name"])])
        self.assertEqual([x["match"] for x in sig], [{"check_seqs": ["201000002"]}])
        for nid in ("2026-164", "2026-491", "2026-494", "2026-526", "2026-527"):
            self.assertNotIn("unlinked", rv._base(BY_ID[nid]), nid)

    def test_blank_firm_row_is_counted_as_unlinked(self):
        # 업체명도 코드도 없는 줄은 이름만으로 잇지 않고 빠진 줄로 센다(지금 정본에는 없다).
        n = dict(BY_ID["2026-491"], items=BY_ID["2026-491"]["items"] + [{"no": 99, "item_name": "가상주1mg", "entp_name": None}])
        self.assertEqual(rv._base(n)["unlinked"], 1)

    def test_name_only_match_never_shows_as_target(self):
        # 이름으로 잇는 68줄 모두: 같은 이름이라도 다른 업체 허가면 시그널이 뜨지 않는다(남의 제품 공고가 뜨지 않게)
        n = 0
        for nid in ("2026-491", "2026-494", "2026-526"):
            for i, it in enumerate(BY_ID[nid]["items"]):
                n += 1
                for name in {it["item_name"], rv.match_name(it)}:
                    rows = [_permit(f"20900{i:04d}", name, "가상다른제약(주)")]
                    self.assertEqual(rv.signals_for(DOC, rows), [], (nid, it["no"]))
        self.assertEqual(n, 68)

    def test_match_fields_keep_notice_text(self):
        # 허가 화면 표기와 다른 두 줄: 공고 글자는 그대로, 잇기용 칸과 근거(허가 화면 사실)만 더한다
        by = {(x.get("group"), x["no"]): x for x in BY_ID["2026-491"]["items"]}
        heri, alpha = by[("싸이모신알파1", 2)], by[("싸이모신알파1", 16)]
        self.assertEqual((heri["item_name"], heri["entp_name"]), ("헤리주사(싸이모신알파원)", "싸이젠코리아(주)"))
        self.assertEqual(heri["match_item_name"], "헤리주사(싸이모신알파1)")
        self.assertNotIn("match_entp_name", heri)
        self.assertEqual((alpha["item_name"], alpha["entp_name"]), ("알파모신주(싸이모신알파1)", "한국유니온제약(주)"))
        self.assertEqual(alpha["match_entp_name"], "부광유니파마(주)")
        self.assertNotIn("match_item_name", alpha)
        self.assertIn("품목기준코드 200901797", heri["match_source"])
        self.assertIn("품목기준코드 202007386", alpha["match_source"])
        # 근거는 허가 화면의 사실만: 이름 변경·양도양수를 단정하지 않는다
        for x in (heri, alpha):
            for w in ("변경", "양도", "양수", "합병", "인수"):
                self.assertNotIn(w, x["match_source"])
        # 잇기 칸은 이 두 줄뿐이고, 있으면 근거도 있다
        rows = [(n["id"], x["no"]) for n in DOC["notices"] for x in n["items"]
                if x.get("match_item_name") or x.get("match_entp_name") or x.get("match_source")]
        self.assertEqual(rows, [("2026-491", 2), ("2026-491", 16)])
        for n in DOC["notices"]:
            for x in n["items"]:
                if x.get("match_item_name") or x.get("match_entp_name"):
                    self.assertTrue(x.get("match_source"), (n["id"], x["no"]))

    def test_match_fields_link_and_payload_keeps_notice_text(self):
        by = {(x.get("group"), x["no"]): x for x in BY_ID["2026-491"]["items"]}
        alpha = by[("싸이모신알파1", 16)]
        sig = rv.signals_for(DOC, [_permit("202007386", alpha["item_name"], "부광유니파마(주)")])
        self.assertEqual([x["match"] for x in sig], [{"check_seqs": ["202007386"]}])
        heri = by[("싸이모신알파1", 2)]
        # 이 코드는 527호 목록에도 같은 이름으로 있다(그 공고는 코드로 잇는다). 여기서는 491 만 본다.
        sid = rv.signal_id(BY_ID["2026-491"])
        sig = [x for x in rv.signals_for(DOC, [_permit("200901797", "헤리주사(싸이모신알파1)", heri["entp_name"])]) if x["id"] == sid]
        self.assertEqual([x["match"] for x in sig], [{"check_seqs": ["200901797"]}])
        pay = [x for x in rv.payload(DOC) if x["signal"]["id"] == rv.signal_id(BY_ID["2026-491"])][0]
        t = {(x["grp"], x["no"]): x for x in pay["targets"]}
        self.assertEqual(t[("싸이모신알파1", 16)]["entp_name"], "한국유니온제약(주)")
        self.assertEqual(t[("싸이모신알파1", 16)]["entp_key"], rv.entp_key("부광유니파마(주)"))
        self.assertEqual(t[("싸이모신알파1", 2)]["item_name"], "헤리주사(싸이모신알파원)")
        self.assertEqual(t[("싸이모신알파1", 2)]["name_key"], rv.name_key("헤리주사(싸이모신알파1)"))

    def test_all_68_named_rows_link_with_their_keys(self):
        # 이름으로 잇는 68줄: 잇기 열쇠(제품명·업체명)가 같은 허가가 있으면 모두 그 공고에 이어진다
        n = 0
        for nid in ("2026-491", "2026-494", "2026-526"):
            sid = rv.signal_id(BY_ID[nid])
            for i, it in enumerate(BY_ID[nid]["items"]):
                n += 1
                seq = f"21000{i:04d}"
                sig = [x for x in rv.signals_for(DOC, [_permit(seq, rv.match_name(it), rv.match_firm(it))]) if x["id"] == sid]
                self.assertEqual([x["match"] for x in sig], [{"check_seqs": [seq]}], (nid, it["no"]))
        self.assertEqual(n, 68)

    def test_every_item_has_a_name(self):
        for n in DOC["notices"]:
            for it in n["items"]:
                self.assertTrue((it.get("item_name") or "").strip(), (n["id"], it["no"]))

    def test_no_signal_without_hits(self):
        self.assertEqual(rv.signals_for(DOC, [_permit("199999999", "없는정", "없는제약(주)")]), [])

    def test_fingerprint_changes_when_target_dropped(self):
        n = BY_ID["2026-164"]
        self.assertNotEqual(rv.item_fingerprint(n), rv.item_fingerprint(dict(n, items=n["items"][1:])))


CASES = json.loads((ROOT / "tests" / "fixtures" / "member_deadline_cases.json").read_text(encoding="utf-8"))


class SharedDeadlineCases(unittest.TestCase):
    """화면 JS·메일이 견주는 공용 시험 자료(tests/fixtures/member_deadline_cases.json)가 함수·자료와 갈리지 않게."""

    def test_cases_match_the_function(self):
        self.assertGreaterEqual(len(CASES["cases"]), 12)
        for c in CASES["cases"]:
            with self.subTest(c["name"]):
                self.assertEqual(rv.deadlines(c["signal"], c["today"]), c["expect"])
                self.assertNotIn("answers", c)

    def test_case_signals_are_the_current_shape(self):
        by_id = {}
        for c in CASES["cases"]:
            by_id.setdefault(c["signal"]["id"], c["signal"])
        self.assertEqual(len(by_id), 5)
        for n in DOC["notices"]:
            sid = rv.signal_id(n)
            got = dict(rv._base(n), match=by_id[sid]["match"])
            self.assertEqual(by_id[sid], got, sid)

    def test_cases_cover_before_on_between_after(self):
        names = " ".join(c["name"] for c in CASES["cases"])
        for w in ("첫 기한 전", "기한 당일", "사이", "모두 지남", "날짜 없는 단계"):
            self.assertIn(w, names)


class Migration224(unittest.TestCase):
    def test_migration_holds_no_notice_data(self):
        # 224 에는 표·함수·권한만. 공고 자료는 정본 JSON → mfds_member_signal_load 한 길로만 들어간다.
        n = _norm(MIG)
        self.assertLess(len(MIG.encode("utf-8")), 40_000)
        self.assertNotRegex(n, r"insert into public\.mfds_member_signal(_target)? \([^)]*\) values")
        self.assertNotIn("ntc0004", n)
        self.assertNotIn("usp-carbomer-omission", n)

    def test_load_function_guards(self):
        n = _norm(MIG)
        body = n[n.index("create or replace function public.mfds_member_signal_load(p_signals jsonb)"):]
        body = body[:body.index("$$;")]
        self.assertIn("security definer", body)
        self.assertIn("정본에 없는 시그널이 표에 있다", body)
        self.assertIn("if n_new < n_old then", body)                       # 줄이 줄면 멈춘다
        self.assertIn("is not distinct from sig.fingerprint then n_same := n_same + 1; continue;", body)
        self.assertIn("넣은 뒤 지문이 정본과 다르다", body)
        self.assertNotIn("member_", body.replace("mfds_member_signal", ""))   # 회원 표를 읽지 않는다
        upd = body[body.index("on conflict (id) do update set"):]
        upd = upd[:upd.index(";")]
        self.assertNotIn("created_at", upd)
        for fn in ("mfds_member_signal_load(jsonb)", "mfds_member_signal_counts()", "mfds_member_signal_fingerprint(text)"):
            self.assertIn(f"revoke all on function public.{fn} from public, anon, authenticated;", n)
            self.assertIn(f"grant execute on function public.{fn} to service_role;", n)

    def test_fingerprint_rule_is_the_same_in_sql(self):
        n = _norm(MIG)
        self.assertIn("coalesce(t.item_seq, t.name_key || '|' || coalesce(t.entp_key, ''))", n)
        self.assertIn("left(encode(sha256(convert_to(string_agg(k, e'\\n' order by k collate \"c\"), 'utf8')), 'hex'), 16)", n)
        # 파이썬 쪽: 품목코드, 없으면 '제품명 키|업체 키'(업체명이 비면 빈 글자) — 글자 순서(코드포인트)로 정렬
        fp = {e["signal"]["id"]: e["signal"]["fingerprint"] for e in rv.payload(DOC)}
        for x in DOC["notices"]:
            self.assertEqual(fp[rv.signal_id(x)], rv.item_fingerprint(x))
        self.assertIsNone(fp["usp-carbomer-omission"])                       # 대상 줄 없음 → 표에서 센 지문도 null

    def test_payload_matches_table_and_json(self):
        p = rv.payload(DOC)
        self.assertEqual([e["signal"]["id"] for e in p][-1], "usp-carbomer-omission")
        self.assertEqual(len(p), len(DOC["notices"]) + 1)
        self.assertEqual(sum(len(e["targets"]) for e in p), sum(len(x["items"]) for x in DOC["notices"]))
        for e in p:
            self.assertEqual(tuple(e["signal"]), rv.SIGNAL_COLS)
            self.assertNotIn("created_at", e["signal"])
            for c in ("summary", "ref", "stages", "asks", "steps", "refs", "match_rule", "active"):
                self.assertIsNotNone(e["signal"][c], c)                      # 표의 not null 칸
            keys = [(t["grp"], t["no"]) for t in e["targets"]]
            self.assertEqual(len(keys), len(set(keys)))                       # 대상 키 겹침 없음
            for t in e["targets"]:
                self.assertTrue(t["item_seq"] is None or re.fullmatch(r"\d{6,12}", t["item_seq"]))
                self.assertEqual(t["entp_key"] is None, not t["entp_name"])   # 업체명이 비면 이름으로 잇지 않는다
        blank = [t for e in p for t in e["targets"] if not t["item_seq"] and not t["entp_name"]]
        self.assertEqual(blank, [])                                           # 코드도 업체명도 없는 줄 없음
        with self.assertRaises(ValueError):
            rv._signal_row({"id": "x", "created_at": "2026-01-01"})

    def test_name_key_rule_matches_python(self):
        self.assertIn("regexp_replace(replace(replace(coalesce(p, ''), '［', '['), '］', ']'), '\\s+', '', 'g')", MIG)
        self.assertEqual(rv.name_key("가 나［다］"), "가나[다]")

    def test_function_reads_own_companies_only_and_is_not_for_anon(self):
        n = _norm(MIG)
        self.assertIn("create or replace function public.member_signal_list(p_entp_key text default null) returns jsonb", n)
        self.assertIn("create or replace function public.member_signal_list_for(p_user uuid, p_entp_key text default null) returns jsonb", n)
        self.assertIn("else public.member_signal_list_for(auth.uid(), p_entp_key) end;", n)
        self.assertIn("revoke all on function public.member_signal_list_for(uuid, text) from public, anon, authenticated, service_role;", n)
        self.assertNotRegex(n, r"grant [^;]*member_signal_list_for")      # 아무 역할에도 열지 않는다
        self.assertEqual(n.count("on conflict (id) do update set"), 1)    # 넣기 함수 하나
        self.assertNotRegex(n, r"on conflict \(id\) do update set [^;]*created_at")
        self.assertIn("created_at timestamptz not null default now()", n)
        self.assertIn("where p_entp_key is null and m.user_id = p_user and m.kind = 'company'", n)
        self.assertNotRegex(n, r"limit \d")       # 허가번호 줄을 자르면 한 회사의 둘째 번호 품목이 빠진다
        self.assertIn("join firms f on i.entp_key = f.k and coalesce(i.entp_no, '-') = f.no union all", n)
        self.assertNotIn(" or (p_entp_key", n)   # or 로 묶으면 색인을 못 탄다
        self.assertIn("security definer", n)
        self.assertIn("revoke all on function public.member_signal_list(text) from public, anon, authenticated;", n)
        self.assertIn("grant execute on function public.member_signal_list(text) to authenticated;", n)
        self.assertNotRegex(n, r"grant [^;]*\banon\b")

    def test_named_match_needs_firm_key(self):
        n = _norm(MIG)
        self.assertIn("t.item_seq is null and t.entp_key is not null and t.name_key = p.nk and t.entp_key = p.entp_key", n)

    def test_sources_ok_at_not_invented(self):
        n = _norm(MIG)
        self.assertIn("'name', '식약처 재평가 공고', 'name_en', 'mfds re-evaluation notices', 'ok_at', null", n)
        self.assertIn("st.state -> 'last_ok' ->> 'at'", n)

    def test_carbomer_never_judges_replacement_grades(self):
        row = json.dumps(rv.load_ingredients()["signals"][0], ensure_ascii=False, separators=(",", ":"))
        for g in ("974p", "980", "981", "971p", "5984"):
            # hit 없음, 대신 제조원 확인으로 넘긴다
            self.assertRegex(row, r'\{"v":"%s","ko":"[^"]+","en":"[^"]+","need":"제조원 확인 필요",'
                                  r'"need_en":"Confirm with the manufacturer"\}' % g)
        self.assertIn("USP 수재 삭제 대상 등급 사용, 제조원 확인 필요", row)
        self.assertIn("카보머호머폴리머", row)
        self.assertIn("카르보머스", row)
        self.assertNotIn("해당 아님", row)

    def test_rollback(self):
        d = _norm(DOWN)
        for x in ("drop function if exists public.member_signal_list(text)", "drop function if exists public.member_signal_list_for(uuid, text)", "drop function if exists public.mfds_name_key(text)",
                  "drop function if exists public.mfds_member_signal_load(jsonb)", "drop function if exists public.mfds_member_signal_counts()",
                  "drop function if exists public.mfds_member_signal_fingerprint(text)",
                  "drop table if exists public.mfds_member_signal_target", "drop table if exists public.mfds_member_signal"):
            self.assertIn(x, d)


class SurveyWatch(unittest.TestCase):
    def test_survey_counts_targets_found_and_inactive(self):
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "SECRETKEY123"
        watch = rv.watch_codes(DOC)
        seqs = sorted(watch)[:3]
        sample = {"ITEM_NAME": "가상정", "ENTP_NAME": "가상제약(주)", "ENTP_NO": "1", "ITEM_PERMIT_DATE": "20200101"}
        items = [dict(sample, ITEM_SEQ=seqs[0], CANCEL_NAME="정상"), dict(sample, ITEM_SEQ=seqs[1], CANCEL_NAME="취하"),
                 dict(sample, ITEM_SEQ="199900001", CANCEL_NAME="정상")]

        def stub(url, params, timeout, retries):
            return {"header": {"resultCode": "00"}, "body": {"items": items if params["pageNo"] == 1 else [],
                                                              "totalCount": 3}}
        args = argparse.Namespace(mode="survey", entp_name="", since="", until="", max_pages=0, delay=0,
                                  restart=False, no_record_new=False)
        res = ps.run(args, get_json=stub, store=None, sleep=lambda s: None, today=TODAY)
        w = res["survey"]["watch"]
        self.assertEqual(sum(v["targets"] for v in w.values()), 387)
        self.assertEqual(sum(v["found"] for v in w.values()), 2)
        self.assertEqual(sum(v["missing"] for v in w.values()), 385)
        self.assertEqual(sum(v["status"].get("취하", 0) for v in w.values()), 1)
        self.assertEqual(res["_report"]["watch_not_active"], [seqs[1]])


class _SigStore:
    """224 mfds_member_signal_load 흉내: 받은 자료로 표를 세어 돌려준다."""

    def __init__(self, fail=None, drift=None):
        self.calls, self.fail, self.drift = [], fail, drift or {}

    def rpc(self, fn, body):
        self.calls.append(fn)
        if self.fail:
            raise RuntimeError(self.fail)
        sig = [{"id": e["signal"]["id"], "rows": len(e["targets"]) - self.drift.get(e["signal"]["id"], 0),
                "fingerprint": e["signal"]["fingerprint"], "computed": e["signal"]["fingerprint"]}
               for e in body["p_signals"]]
        return {"targets_changed": 0, "targets_same": len(sig), "signals": sig}


class SignalsMode(unittest.TestCase):
    def test_preview_needs_no_store_and_prints_ids_and_counts_only(self):
        res = ps.run_signals(None)
        self.assertTrue(res["ok"])
        self.assertEqual(res["rows"], 455)
        self.assertTrue(res["line"].startswith("미리보기 시그널 6 · "))
        self.assertIn("16397=155", res["line"])
        self.assertNotIn("제약", json.dumps(res, ensure_ascii=False))    # 업체·제품 이름은 싣지 않는다

    def test_apply_compares_readback_in_one_line(self):
        st = _SigStore()
        res = ps.run_signals(st)
        self.assertEqual(st.calls, ["mfds_member_signal_load"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["line"].count("\n"), 0)
        self.assertTrue(res["line"].startswith("일치 6/6 · "))
        self.assertIn("대상 바뀜 0 같음 6", res["line"])

    def test_readback_mismatch_fails(self):
        res = ps.run_signals(_SigStore(drift={"mfds-notice:ntc0004:16397": 1}))
        self.assertFalse(res["ok"])
        self.assertEqual(res["mismatch"], ["16397"])
        self.assertIn("불일치 5/6", res["line"])

    def test_refusal_from_db_is_a_stop_not_a_success(self):
        res = ps.run_signals(_SigStore(fail="mfds_member_signal_load HTTP 400: 대상 줄이 준다"))
        self.assertFalse(res["ok"])
        self.assertTrue(res["line"].startswith("멈춤(바꾼 것 없음)"))

    def test_cli_preview_exit_zero(self):
        self.assertEqual(ps.main(["--mode", "signals"]), 0)


if __name__ == "__main__":
    unittest.main()
