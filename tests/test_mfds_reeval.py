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
        missing = [it for it in BY_ID["2026-491"]["items"] if not it.get("entp_name")]
        self.assertEqual(len(missing), 1)                       # 원문 업체명 칸이 빈 줄 1개
        self.assertEqual(missing[0]["entp_note"], "원문 업체명 칸 비어 있음")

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

    def test_track_is_never_picked_for_the_member(self):
        # 공고는 품목별 시험 종류를 적지 않는다(본문·붙임 목록 모두). 한 기한을 고르지 않고 갈래마다 단계를 준다.
        for nid in ("2026-164", "2026-527"):
            n = BY_ID[nid]
            it = n["items"][0]
            sig = rv.signals_for(DOC, [_permit(it["item_seq"], it["item_name"], it["entp_name"])])[0]
            self.assertEqual({s["track"] for s in sig["stages"]}, {"bioequivalence", "in_vitro", "done"})
            ask = [a for a in sig["asks"] if a["id"] == "track"][0]
            self.assertEqual((ask["need"], ask["need_en"]), ("시험 종류 확인 필요", "Confirm the study type"))
            self.assertEqual([o["en"] for o in ask["options"]],
                             ["Bioequivalence study", "In vitro study", "Testing already completed"])
            self.assertEqual({o["track"] for o in ask["options"]}, {"bioequivalence", "in_vitro", "done"})
            for o in ask["options"]:
                self.assertNotIn("hit", o)                           # 대상 여부를 바꾸지 않는다
            self.assertNotIn("due", sig)
            # 갈래마다 기한이 다르다 = 하나를 고르면 틀린 남은 날이 나온다
            by_track = {}
            for s_ in sig["stages"]:
                by_track.setdefault(s_["track"], []).append(s_["due"])
            self.assertNotEqual(max(by_track["in_vitro"]), max(by_track["bioequivalence"]))
        self.assertEqual([s["due"] for s in BY_ID["2026-164"]["stages"] if s["track"] == "done"], ["2026-03-31"])
        self.assertIn("품목기준코드·품목명뿐", BY_ID["2026-164"]["track_source"])

    def _sig164(self):
        it = BY_ID["2026-164"]["items"][0]
        return it["item_seq"], rv.signals_for(DOC, [_permit(it["item_seq"], it["item_name"], it["entp_name"])])[0]

    def test_unanswered_track_never_gets_the_earliest_or_nearest_date(self):
        seq, sig = self._sig164()
        st = rv.item_deadline_state(sig, seq, {}, "2026-12-28")
        self.assertEqual(st["state"], "choose_track")
        self.assertIsNone(st["due"])                     # '3일 남음'(12-31) 금지
        self.assertEqual(len(st["stages"]), 4)           # 갈래별 기한을 모두 보인다
        # 날짜가 지나기 전에도 마찬가지로 하나를 고르지 않는다
        self.assertIsNone(rv.item_deadline_state(sig, seq, {}, "2026-01-01")["due"])

    def test_answered_in_vitro_past_deadline_is_overdue_then_submittable(self):
        seq, sig = self._sig164()
        st = rv.item_deadline_state(sig, seq, {"track": "in_vitro"}, "2026-12-28")
        self.assertEqual((st["state"], st["due"]), ("overdue", None))
        self.assertEqual([s["due"] for s in st["stages"]], ["2026-06-30"])
        st = rv.item_deadline_state(sig, seq, {"track": "in_vitro", "submitted_in_vitro": "yes"}, "2026-12-28")
        self.assertEqual((st["state"], st["due"]), ("submitted", None))

    def test_answered_bioequivalence_uses_its_own_next_stage(self):
        seq, sig = self._sig164()
        st = rv.item_deadline_state(sig, seq, {"track": "bioequivalence"}, "2026-12-28")
        self.assertEqual((st["state"], st["due"]), ("open", "2026-12-31"))
        st = rv.item_deadline_state(sig, seq, {"track": "bioequivalence"}, "2026-12-31")
        self.assertEqual((st["state"], st["due"]), ("open", "2026-12-31"))   # 당일은 아직 지나지 않음
        st = rv.item_deadline_state(sig, seq, {"track": "done"}, "2026-12-28")
        self.assertEqual(st["state"], "overdue")

    def _sig526(self):
        it = BY_ID["2026-526"]["items"][0]
        return rv.signals_for(DOC, [_permit("201000001", it["item_name"], it["entp_name"])])[0]

    def test_plan_route_never_counts_down_or_goes_overdue_without_a_date(self):
        sig = self._sig526()
        self.assertEqual(rv.item_deadline_state(sig, "201000001", {"target": "yes"}, "2026-12-28")["state"], "choose_track")
        st = rv.item_deadline_state(sig, "201000001", {"target": "yes", "track": "plan"}, "2026-12-28")
        self.assertEqual((st["state"], st["due"]), ("open", "2027-02-01"))      # 계획서 제출 기한
        st = rv.item_deadline_state(sig, "201000001", {"target": "yes", "track": "plan"}, "2027-03-01")
        self.assertEqual((st["state"], st["due"]), ("waiting_notice", None))    # 결과 기한은 통보 때 — '지남' 아님
        res = [x for x in st["stages"] if x["due"] is None][0]
        self.assertEqual(res["due_text"], "제출기한은 계획서 검토 결과 통보 때 정해짐")

    def test_member_added_date_fills_only_the_undated_stage(self):
        sig = self._sig526()
        st = rv.item_deadline_state(sig, "201000001", {"target": "yes", "track": "plan", "due_result": "2027-09-30"}, "2027-03-01")
        self.assertEqual((st["state"], st["due"]), ("open", "2027-09-30"))
        st = rv.item_deadline_state(sig, "201000001", {"target": "yes", "track": "plan", "due_result": "2027-09-30"}, "2027-10-01")
        self.assertEqual(st["state"], "overdue")
        # 공고에 적힌 날짜는 덮지 않는다
        st = rv.item_deadline_state(sig, "201000001", {"target": "yes", "track": "data", "due_result": "2027-09-30"}, "2027-03-01")
        self.assertEqual((st["state"], st["due"]), ("overdue", None))
        # 날짜 모양이 아니면 쓰지 않는다
        st = rv.item_deadline_state(sig, "201000001", {"target": "yes", "track": "plan", "due_result": "9월 말"}, "2027-03-01")
        self.assertEqual(st["state"], "waiting_notice")

    def test_submitted_is_per_stage(self):
        # 527 생동: 계획서를 내도 결과보고서 기한은 남는다
        it = BY_ID["2026-527"]["items"][0]
        seq = it["item_seq"]
        sig = rv.signals_for(DOC, [_permit(seq, it["item_name"], it["entp_name"])])[0]
        self.assertEqual({x["key"] for x in sig["stages"]}, {"application", "done_report", "in_vitro", "bioequivalence"})
        ans = {"track": "bioequivalence", "submitted_application": "yes"}
        st = rv.item_deadline_state(sig, seq, ans, "2027-03-30")
        self.assertEqual((st["state"], st["due"]), ("open", "2027-12-31"))
        st = rv.item_deadline_state(sig, seq, dict(ans, submitted_bioequivalence="yes"), "2027-03-30")
        self.assertEqual((st["state"], st["due"]), ("submitted", None))
        # 계획서만 내지 않은 채 4월이 되면 지난 단계가 남아 있어도 다음 기한(결과보고서)이 보인다
        st = rv.item_deadline_state(sig, seq, {"track": "bioequivalence"}, "2027-04-01")
        self.assertEqual((st["state"], st["due"]), ("open", "2027-12-31"))
        # 옛 이름(품목 하나로 끝내는 'submitted')은 쓰지 않는다
        st = rv.item_deadline_state(sig, seq, {"track": "bioequivalence", "submitted": "yes"}, "2027-03-30")
        self.assertEqual(st["state"], "open")
        for x in sig["stages"]:
            self.assertRegex("submitted_" + x["key"], r"^[a-z][a-z0-9_]{0,39}$")   # 221 question 규칙

    def _sig527(self):
        it = BY_ID["2026-527"]["items"][0]
        return it["item_seq"], rv.signals_for(DOC, [_permit(it["item_seq"], it["item_name"], it["entp_name"])])[0]

    def test_stage_keys_belong_to_one_track_so_switching_track_resets(self):
        for n in DOC["notices"]:
            keys = [x["key"] for x in n["stages"]]
            self.assertEqual(len(keys), len(set(keys)), n["id"])          # 공고 안에서 key 가 겹치지 않는다
        seq, sig = self._sig527()
        # 생동으로 신청서·계획서를 냈다가 생체외로 바꾸면 생체외 단계는 아직 내지 않은 것
        ans = {"track": "in_vitro", "submitted_application": "yes"}
        st = rv.item_deadline_state(sig, seq, ans, "2027-04-01")
        self.assertEqual((st["state"], st["due"]), ("open", "2027-06-30"))
        self.assertEqual([x["key"] for x in st["stages"]], ["in_vitro"])

    def test_postponed_date_keeps_key_and_submission(self):
        seq, sig = self._sig527()
        moved = dict(sig, stages=[dict(x, due="2028-06-30") if x["key"] == "bioequivalence" else x for x in sig["stages"]])
        ans = {"track": "bioequivalence", "submitted_application": "yes"}
        st = rv.item_deadline_state(moved, seq, ans, "2027-12-28")
        self.assertEqual((st["state"], st["due"], st["missed"]), ("open", "2028-06-30", []))   # 바뀐 날짜가 보인다
        st = rv.item_deadline_state(moved, seq, dict(ans, submitted_bioequivalence="yes"), "2027-12-28")
        self.assertEqual(st["state"], "submitted")                                             # 낸 것은 낸 것

    def test_undo_brings_the_deadline_back(self):
        seq, sig = self._sig527()
        done = {"track": "bioequivalence", "submitted_application": "yes", "submitted_bioequivalence": "yes"}
        self.assertEqual(rv.item_deadline_state(sig, seq, done, "2027-04-01")["state"], "submitted")
        undone = {k: v for k, v in done.items() if k != "submitted_bioequivalence"}
        st = rv.item_deadline_state(sig, seq, undone, "2027-04-01")
        self.assertEqual((st["state"], st["due"]), ("open", "2027-12-31"))
        st = rv.item_deadline_state(sig, seq, dict(undone, submitted_bioequivalence="no"), "2027-04-01")
        self.assertEqual(st["state"], "open")                                                  # yes 아닌 값은 안 냄

    def test_missed_past_stage_stays_visible(self):
        seq, sig = self._sig527()
        st = rv.item_deadline_state(sig, seq, {"track": "bioequivalence"}, "2027-04-01")
        self.assertEqual((st["state"], st["due"], st["missed"]), ("open", "2027-12-31", ["application"]))
        st = rv.item_deadline_state(sig, seq, {"track": "bioequivalence", "submitted_application": "yes"}, "2027-04-01")
        self.assertEqual(st["missed"], [])
        seq, sig = self._sig164()
        st = rv.item_deadline_state(sig, seq, {"track": "bioequivalence"}, "2026-12-28")
        self.assertEqual((st["due"], st["missed"]), ("2026-12-31", ["application"]))

    def test_preparing_is_stored_but_changes_nothing(self):
        # 준비 중(submitted_<key>='preparing')은 회원이 고른 값으로 남지만 기한 상태·남은 날은 답 없음과 같다
        seq, sig = self._sig527()
        base = {"track": "bioequivalence"}
        for today in ("2027-03-01", "2027-04-01"):
            self.assertEqual(rv.item_deadline_state(sig, seq, dict(base, submitted_application="preparing"), today),
                             rv.item_deadline_state(sig, seq, base, today))

    def test_exclusion_request_keeps_the_deadline(self):
        seq, sig = self._sig527()
        st = rv.item_deadline_state(sig, seq, {"track": "in_vitro", "exclusion": "requested"}, "2027-04-01")
        self.assertEqual((st["state"], st["due"], st["exclusion"]), ("open", "2027-06-30", "requested"))
        self.assertRegex("exclusion", r"^[a-z][a-z0-9_]{0,39}$")

    def test_target_answer_comes_first(self):
        sig = self._sig526()
        self.assertEqual(rv.item_deadline_state(sig, "201000001", {"track": "data"}, "2026-12-28"),
                         {"state": "confirm_target", "due": "2027-02-01", "stages": []})
        # 지났어도 '지남'으로 단정하지 않고 지난 날짜만 함께
        self.assertEqual(rv.item_deadline_state(sig, "201000001", {}, "2027-03-01"),
                         {"state": "confirm_target", "due": "2027-02-01", "stages": []})
        self.assertEqual(rv.item_deadline_state(sig, "201000001", {"target": "no", "track": "data"}, "2026-12-28"),
                         {"state": "not_target", "due": None, "stages": []})

    def test_common_first_due_only_when_all_tracks_agree(self):
        for nid, want in (("2026-491", "2027-01-13"), ("2026-494", "2027-01-13"), ("2026-526", "2027-02-01"),
                          ("2026-164", None), ("2026-527", None)):
            n = BY_ID[nid]
            it = n["items"][0]
            sig = rv.signals_for(DOC, [_permit(it.get("item_seq") or "201000001", it["item_name"], it["entp_name"])])[0]
            with self.subTest(nid):
                self.assertEqual(rv.common_first_due(sig), want)
        sig = self._sig526()
        st = rv.item_deadline_state(sig, "201000001", {"target": "yes"}, "2026-12-28")
        self.assertEqual((st["state"], st["due"]), ("choose_track", "2027-02-01"))
        seq, sig = self._sig164()
        self.assertEqual(rv.item_deadline_state(sig, seq, {}, "2026-01-01")["due"], None)

    def test_single_stage_notice_still_gives_stages(self):
        # 화면(signalView)은 stages 로만 제출 기한을 센다. 단계 하나짜리 공고가 와도 due 만 주면 화면에서 빠진다.
        n = dict(BY_ID["2026-526"], stages=[dict(BY_ID["2026-526"]["stages"][0], track=None)])
        n["stages"][0].pop("track")
        out = rv._base(n)
        self.assertNotIn("due", out)
        self.assertEqual([x["key"] for x in out["stages"]], ["data"])

    def test_unknown_track_is_not_overdue(self):
        seq, sig = self._sig164()
        st = rv.item_deadline_state(sig, seq, {"track": "renamed_track"}, "2026-12-28")
        self.assertEqual((st["state"], st["due"]), ("choose_track", None))

    def test_data_route_has_one_dated_stage(self):
        sig = self._sig526()
        st = rv.item_deadline_state(sig, "201000001", {"target": "yes", "track": "data"}, "2026-12-28")
        self.assertEqual((st["state"], st["due"]), ("open", "2027-02-01"))
        self.assertEqual(rv.item_deadline_state(sig, "201000001", {"target": "yes", "track": "data"}, "2027-02-02")["state"], "overdue")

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
        blank = [x for x in BY_ID["2026-491"]["items"] if not x.get("entp_name")][0]
        self.assertEqual(rv.signals_for(DOC, [_permit("201000002", blank["item_name"], "비오신코리아(주)")]), [])

    def test_no_signal_without_hits(self):
        self.assertEqual(rv.signals_for(DOC, [_permit("199999999", "없는정", "없는제약(주)")]), [])

    def test_fingerprint_changes_when_target_dropped(self):
        n = BY_ID["2026-164"]
        self.assertNotEqual(rv.item_fingerprint(n), rv.item_fingerprint(dict(n, items=n["items"][1:])))


CASES = json.loads((ROOT / "tests" / "fixtures" / "member_deadline_cases.json").read_text(encoding="utf-8"))


class SharedDeadlineCases(unittest.TestCase):
    """화면 JS·메일이 견주는 공용 시험 자료(tests/fixtures/member_deadline_cases.json)가 함수·자료와 갈리지 않게."""

    def test_cases_match_the_function(self):
        self.assertGreaterEqual(len(CASES["cases"]), 15)
        for c in CASES["cases"]:
            with self.subTest(c["name"]):
                st = rv.item_deadline_state(c["signal"], c["item_seq"], c["answers"], c["today"])
                self.assertEqual({k: st[k] for k in c["expect"]}, c["expect"])
                self.assertEqual(set(st) - {"stages"}, set(c["expect"]))
                self.assertIn(c["expect"]["state"], CASES["states"])

    def test_case_signals_are_the_current_shape(self):
        by_id = {}
        for c in CASES["cases"]:
            if "미뤄짐" not in c["name"]:          # 날짜를 바꾼 경우는 일부러 지금 자료와 다르다
                by_id.setdefault(c["signal"]["id"], c["signal"])
        for n in DOC["notices"]:
            sid = rv.signal_id(n)
            if sid in by_id:
                got = dict(rv._base(n), match=by_id[sid]["match"])
                self.assertEqual(by_id[sid], got, sid)

    def test_every_state_is_covered(self):
        self.assertEqual({c["expect"]["state"] for c in CASES["cases"]}, set(CASES["states"]))


class Migration224(unittest.TestCase):
    def test_seed_block_is_generated_from_the_json(self):
        a = MIG.index(rv.SEED_BEGIN)
        b = MIG.index(rv.SEED_END) + len(rv.SEED_END)
        self.assertEqual(MIG[a:b], rv.seed_sql(DOC))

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
        self.assertEqual(n.count("on conflict (id) do update set"), 6)    # 시드 다시 넣기(공고 5 + 카보머)
        self.assertNotRegex(n, r"on conflict \(id\) do update set [^;]*created_at")
        self.assertIn("created_at timestamptz not null default now()", n)
        self.assertIn("where p_entp_key is null and m.user_id = p_user and m.kind = 'company'", n)
        self.assertNotRegex(n, r"limit \d")       # 허가번호 줄을 자르면 한 회사의 둘째 번호 품목이 빠진다
        self.assertIn("join firms f on i.entp_key = f.k and i.entp_no = f.no union all", n)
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
        row = MIG[MIG.index("'usp-carbomer-omission'"):]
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


if __name__ == "__main__":
    unittest.main()
