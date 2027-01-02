#!/usr/bin/env python3
"""국문 번역을 공개 전에 원문과 견주는 검사(2027-01-01): 규칙, 보류, 적용 직전 막기, 보류 명단.

견본 글은 지어낸 것이다. 실제 업체·사람 이름을 쓰지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import findings_backlog_monitor as mon  # noqa: E402
import findings_detail_apply as detail  # noqa: E402
import findings_translate as ft  # noqa: E402
import findings_translate_apply_service as svc  # noqa: E402
import ko_held_ledger as ledger  # noqa: E402
import ko_source_check as c  # noqa: E402
from findings_translate_pick import pick  # noqa: E402

EN = "Your firm failed to test each component for identity, strength, and purity (21 CFR 211.84(d)) on March 3, 2024."
KO = "귀사는 2024년 3월 3일 각 원료의 동일성, 함량, 순도를 시험하지 않았다(21 CFR 211.84(d))."


def rules(en, ko, **kw):
    return [f["rule"] for f in c.check(en, ko, **kw)]


class TableTest(unittest.TestCase):
    def test_table_matches_the_playbook(self):
        text = (ROOT / "company/translation/PLAYBOOK.md").read_text(encoding="utf-8")
        block = text.split("확정 용어(사전보다 먼저):**", 1)[1].split("(기계가 읽는 표는", 1)[0]
        listed = [" ".join(t.split()).rstrip(".") for t in re.split(r" ·\s", block) if t.strip()]
        self.assertEqual(sorted(listed), sorted(t["playbook"] for t in c._table()["terms"]))

    def test_ids_are_unique_and_every_term_can_catch(self):
        terms = c._table()["terms"]
        self.assertEqual(len({t["id"] for t in terms}), len(terms))
        for t in terms:
            self.assertTrue(t.get("ko_bad") or t.get("ko_need"), t["id"])


class RuleTest(unittest.TestCase):
    def test_good_translation_passes(self):
        self.assertEqual(rules(EN, KO), [])

    def test_number_lost_and_added(self):
        self.assertEqual(rules(EN, KO.replace("211.84", "211.48")), ["num_lost", "num_added"])
        self.assertEqual(rules(EN, KO.replace("3월 3일", "4월 3일")), ["num_added"])

    def test_month_name_words_and_units_are_the_same_number(self):
        for en, ko in (("Two lots were made in October 2023.", "2023년 10월에 2개 로트를 제조했다."),
                       ("Three of 12 lots.", "12개 로트 중 세 개."),
                       ("About 1,200,000 tablets.", "약 120만 정."),
                       ("8 billion CFU", "80억 CFU"),
                       ("Recorded at 2:00 pm.", "14:00에 기록했다."),
                       ("around-the-clock use", "24시간 사용"),
                       ("(b)(4) batches", "(b)(4) 배치")):
            with self.subTest(en=en):
                self.assertEqual(c.number_gaps(en, ko), ([], []))

    def test_twelve_hour_clock_only_applies_to_times(self):
        self.assertEqual(c.number_gaps("3 lots", "15개 로트"), (["3"], ["15"]))

    def test_broken_scan_digits_are_not_required(self):
        self.assertEqual(c.number_gaps("Your firm faile4 to review any tu1explained discrepancy", "검토하지 않았다"), ([], []))

    def test_terms(self):
        for en, ko, rule in (("Our investigators observed residue.", "조사관은 잔류물을 보았다.", "investigator"),
                             ("Your response is inadequate.", "귀사의 답변은 미흡하다.", "response"),
                             ("to ensure quality", "품질을 보증하기 위해", "ensure"),
                             ("objectionable microorganisms", "문제가 되는 미생물", "objectionable"),
                             ("samples were lost", "시료가 분실되었다", "sample")):
            with self.subTest(rule=rule):
                self.assertIn("term:" + rule, rules(en, ko))

    def test_starting_raw_material_may_be_starting_material(self):
        en = "retain samples of key starting raw material"
        self.assertEqual(rules(en, "핵심 출발물질의 보관검체"), [])
        self.assertIn("term:raw_material", rules(en + " and other raw materials", "핵심 출발물질과 그 밖의 물질의 보관검체"))

    def test_api_is_written_in_korean(self):
        en = "The API batches were not tested."
        self.assertEqual(rules(en, "API 배치를 시험하지 않았다."), ["term:api"])
        self.assertEqual(rules(en, "API(원료의약품) 배치를 시험하지 않았다."), ["term:api"])
        for ko in ("원료의약품(API) 배치를 시험하지 않았다.", "원료의약품 배치를 시험하지 않았다.",
                   "원료의약품 배치를 시험하지 않았다(SOP 'API Release')."):
            self.assertEqual(rules(en, ko), [], ko)

    def test_same_korean_word_for_another_english_word_is_left_alone(self):
        for en, ko in (("quality assurance staff ensure this", "품질보증 인력이 이를 보장한다"),
                       ("personal protective equipment", "개인 보호장비"),
                       ("Your response did not answer the question.", "귀사의 회신은 질문에 답변하지 않았다.")):
            with self.subTest(en=en):
                self.assertEqual(rules(en, ko), [])

    def test_needless_english_in_parentheses(self):
        self.assertEqual(rules("No deviation was opened.", "일탈(deviation)을 열지 않았다."), ["paren"])
        self.assertEqual(rules("No OOS was opened.", "기준 이탈(OOS)을 열지 않았다."), [])

    def test_negation_lost(self):
        self.assertEqual(rules("Records were not reviewed.", "기록을 검토했다."), ["negation_lost"])
        self.assertEqual(rules("Examples include but are not limited to valves.", "밸브 등이 포함된다."), [])

    def test_bracketed_note_is_not_a_negation(self):
        self.assertIn("negation_lost", rules("Manager [name omitted] did not sign.", "관리자 [이름 생략]이 서명했다."))

    def test_not_a_and_b(self):
        en = "Procedures are not established and followed."
        self.assertEqual(rules(en, "절차가 수립되어 준수되지 않는다."), ["negation_half"])
        for ko in ("절차가 수립·준수되지 않는다.", "절차가 수립되어 있지 않고 준수되지 않는다."):
            self.assertEqual(rules(en, ko), [], ko)

    def test_flaws_found_in_the_483_review(self):
        for en, ko, rule, hold in (
                ("Repeated from the previous inspection in December 2023.", "2023년 12월 이전 실사에서 반복되었다.", "inspection_time", True),
                ("Tests were run.", "시험을 했다. (아래 표는 원문이 많이 깨져 있으며 일부만 옮겼다)", "translator_remark", True),
                ("[redacted] and [redacted] were used.", "[redacted]를 사용했다.", "mask_count", False),
                ("In 112008 lots were made.", "2008년 1월에 로트를 만들었다.", "unclear_date", False),
                ("Lots were made.", "로트를 만들었다. ------", "form_leftover", False),
                ("Your firm failed to implement and validate the process.", "공정을 시행하고 밸리데이션하지 않았다.", "negation_scope", False),
                ("The Grade A area was used.", "Grade A 구역을 사용했다.", "word:grade", False),
                ("The floor was cleaned.", "바닥을 세척했다.", "word:cleaning_place", False)):
            with self.subTest(rule=rule):
                self.assertIn((rule, hold), [(f["rule"], f["hold"]) for f in c.check(en, ko)])
                self.assertEqual(rule in [f["rule"] for f in c.held(en, ko)], hold)

    def test_allowed_forms_of_the_same_flaws(self):
        for en, ko in (("Repeated from the previous inspection in December 2023.", "2023년 12월에 실시한 지난 실사에서 반복되었다."),
                       ("Lots made before December 2023 were not inspected.", "2023년 12월 이전 실사하지 않은 로트."),
                       ("The name is illegible.", "이름은 (판독 불가)."),
                       ("(6)(4) and [redacted] were used.", "[redacted]와 [redacted]를 사용했다."),
                       ("Failed to implement and validate the process.", "공정을 시행하지도 밸리데이션하지도 않았다."),
                       ("The Grade A area was used.", "A등급 구역을 사용했다.")):
            with self.subTest(ko=ko):
                self.assertEqual(rules(en, ko), [])

    def test_command_lists_held_and_noted_rows(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "b.json")
            rows = [{"finding_id": "a", "finding_text": "Records were not reviewed.", "finding_text_ko": "기록을 검토했다."},
                    {"finding_id": "b", "detail_text": "Lots 7 were made.", "detail_text_ko": "로트를 만들었다. -----"}]
            out = io.StringIO()
            p.write_text(json.dumps(rows), encoding="utf-8")
            with contextlib.redirect_stdout(out):
                self.assertEqual(c.main([str(p)]), 1)
            self.assertEqual(out.getvalue().splitlines(),
                             ["a\t막음\tnegation_lost", "b\t표시\tform_leftover (-----)", "막힌 글 1건"])
            p.write_text(json.dumps(rows[1:]), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(c.main([str(p)]), 0)

    def test_korean_source_is_left_to_the_other_guard(self):
        self.assertEqual(c.check("시험 기록 3건을 보존할 것", "시험 기록을 보존할 것"), [])

    def test_exception_needs_a_reason(self):
        bad = "귀사의 답변은 미흡하다."
        self.assertEqual(rules("Your response is inadequate.", bad, ok={"term:response": "인용문의 표기"}), [])
        for ok in ({"term:response": ""}, True, {"paren": "다른 규칙"}):
            self.assertEqual(rules("Your response is inadequate.", bad, ok=ok), ["term:response"])


class RepairTest(unittest.TestCase):
    EN = "Our investigators saw that 3 samples were not tested."
    OLD = "조사관은 시료 3개가 시험되지 않은 것을 보았다."

    def test_partial_repair_is_allowed_but_new_damage_is_not(self):
        self.assertEqual(c.held(self.EN, "실사관은 시료 3개가 시험되지 않은 것을 보았다.", live_ko=self.OLD), [])
        self.assertEqual([f["rule"] for f in c.held(self.EN, "실사관은 시료 5개가 시험되지 않은 것을 보았다.", live_ko=self.OLD)],
                         ["num_lost", "num_added"])

    def test_first_publication_is_held(self):
        self.assertEqual({f["rule"] for f in c.held(self.EN, self.OLD)}, {"term:investigator", "term:sample"})


class TranslateStepTest(unittest.TestCase):
    def test_only_the_bad_item_is_held_with_a_reason(self):
        item = {"finding_id": "f1", "finding_text": EN, "finding_text_ko": KO.replace("원료", "구성 성분")}
        hold = ft._held_source_check(item, "")
        self.assertEqual((hold["finding_id"], hold["reason"], [f["rule"] for f in hold["found"]]),
                         ("f1", "ko_source_check", ["term:component"]))
        self.assertIsNone(ft._held_source_check(dict(item, finding_text_ko=KO), ""))

    def test_exception_travels_with_the_batch(self):
        item = {"finding_id": "f1", "finding_text": EN, "finding_text_ko": KO, "translation_method": "llm_assisted"}
        self.assertNotIn("ko_check_ok", ft._build_outbox_items([item])[0])
        self.assertEqual(ft._build_outbox_items([dict(item, ko_check_ok={"paren": "고유명사"})])[0]["ko_check_ok"],
                         {"paren": "고유명사"})


class ApplyServiceTest(unittest.TestCase):
    def apply(self, ko, live_ko, **over):
        sent = []

        def send(verb, _b, _k, *, params, json_body=None, timeout=0):
            sent.append(verb)
            return 200, [{"finding_id": "f1"}], ""
        item = {"finding_id": "f1", "finding_text": EN, "finding_text_ko": ko, "translation_method": "llm_assisted", **over}
        live = {"finding_text": EN, "finding_text_ko": live_ko, "translation_method": "llm_assisted"}
        with mock.patch.object(svc, "_send_findings_request", side_effect=send):
            outcome, why = svc._apply_one_finding("https://x.supabase.co", "k", item, live_rows=[live])
        return outcome, why, sent

    def test_bad_first_translation_is_not_written(self):
        bad = KO.replace("3월 3일", "4월 3일")
        outcome, why, sent = self.apply(bad, None)
        self.assertEqual((outcome, sent), ("ko_wording_held", []))
        self.assertIn("num_added (4)", why)
        self.assertEqual(self.apply(KO, None)[0], "succeeded")
        self.assertEqual(self.apply(bad, None, ko_check_ok={"num_added": "원문 표의 날짜"})[0], "succeeded")

    def test_already_published_text_is_not_reported_again(self):
        bad = KO.replace("원료", "구성 성분")
        self.assertEqual(self.apply(bad, bad)[0], "unchanged")


class DetailApplyTest(unittest.TestCase):
    EN = "Specifically, the investigators found lot 7 was not tested. FEI 3001234567"

    def run_one(self, ko, live_ko=None):
        item = {"finding_id": "f1", "finding_text_md5": detail.md5_text("H."), "detail_text": self.EN, "detail_text_ko": ko}
        calls = []

        def send(verb, _b, _k, **_kw):
            calls.append(verb)
            return 200, [{"finding_text": "H.", "detail_text": self.EN, "detail_text_ko": live_ko}], ""
        return detail.apply_item("b", "k", item, send=send), calls

    def test_terms_block_but_form_numbers_do_not(self):
        (outcome, why), calls = self.run_one("구체적으로, 조사관은 로트 7이 시험되지 않은 것을 확인했다.")
        self.assertEqual((outcome, calls), ("ko_held", ["get"]))
        self.assertIn("term:investigator", why)
        self.assertEqual(self.run_one("구체적으로, 실사관은 로트 7이 시험되지 않은 것을 확인했다.")[0][0], "succeeded")

    def test_held_item_fails_the_run(self):
        report = {"errored": 0, "invalid": 0, "ko_changed": 0, "ko_held": 1}
        with mock.patch.object(detail, "run", return_value=report), \
                mock.patch.object(detail, "_resolve_credentials", return_value=("https://x.supabase.co", "k")):
            self.assertEqual(detail.main(["--files"]), 1)


class LedgerTest(unittest.TestCase):
    def test_first_day_is_kept_and_solved_rows_leave(self):
        rows = [{"finding_id": i, "first_held": "2027-01-01", "rules": ["paren"]} for i in ("a", "b", "c", "d")]
        out = ledger.update(rows, held=[{"finding_id": "a", "reason": "ko_source_check", "found": [{"rule": "num_lost"}]},
                                        {"finding_id": "e", "reason": "review"}],
                            waiting={"a", "b", "c", "e"}, applied={"b"}, today=date(2027, 1, 3))
        self.assertEqual([(r["finding_id"], r["first_held"], r["rules"]) for r in out],
                         [("a", "2027-01-01", ["num_lost"]), ("c", "2027-01-01", ["paren"]), ("e", "2027-01-03", ["review"])])

    def test_held_rows_are_picked_first(self):
        items = [{"finding_id": f"f{i}", "published_date": f"2026-12-{i:02d}", "finding_text": "x" * 10} for i in range(1, 10)]
        picked = [x["finding_id"] for x in pick(items, 30, 100, {"f5", "gone"})["items"]]
        self.assertEqual(picked, ["f5", "f9", "f1"])
        self.assertNotIn("f5", [x["finding_id"] for x in pick(items, 30, 100)["items"]])

    def test_overdue_after_three_days(self):
        rows = [{"finding_id": "a", "first_held": "2027-01-01", "rules": []}]
        for day, n in ((4, 0), (5, 1)):
            self.assertEqual(len(ledger.overdue(rows, now=datetime(2027, 1, day, 3, tzinfo=timezone.utc))), n, day)

    def test_repo_file_is_readable_and_carries_no_text(self):
        for r in ledger.load(ROOT / ledger.DEFAULT_PATH):
            self.assertEqual(set(r), {"finding_id", "first_held", "rules"})

    def test_cli_and_broken_file(self):
        with tempfile.TemporaryDirectory() as d:
            put = lambda n, v: (Path(d, n).write_text(json.dumps(v), encoding="utf-8"), str(Path(d, n)))[1]  # noqa: E731
            out = os.path.join(d, "held.json")
            args = ["--plan", put("p", {"items": [{"finding_id": "a"}, {"finding_id": "b"}]}), "--batch", put("b", []),
                    "--path", out, "--review-held", "b"]
            held = [{"finding_id": "a", "reason": "ko_too_short"}]
            self.assertEqual(ledger.main(args + ["--report", put("r", {"ready": False, "held": held})]), 1)
            self.assertFalse(os.path.exists(out))
            self.assertEqual(ledger.main(args + ["--report", put("r", {"ready": True, "held": held})]), 0)
            self.assertEqual([(r["finding_id"], r["rules"]) for r in ledger.load(out)], [("a", ["ko_too_short"]), ("b", ["review"])])
            Path(out).write_text('[{"finding_id": "a"}]', encoding="utf-8")
            with self.assertRaises(ValueError):
                ledger.load(out)

    def _monitor(self, path):
        ok = {"totals": {"findings": 1, "public_findings": 1}, "by_review_status": []}
        pages = {mon._STATS_RPC: ok, mon._EXTRACTION_RPC: {"generated_at": "2027-01-05T00:00:00Z", "sources": []},
                 mon._COUNTRY_UNMAPPED_RPC: []}
        with mock.patch.object(mon, "_post_stats_rpc", side_effect=lambda *_a, rpc=mon._STATS_RPC, **_k: (200, pages[rpc], "")):
            return mon.run_monitor("https://x.supabase.co", "k", ko_held_path=path,
                                   now=datetime(2027, 1, 5, 3, tzinfo=timezone.utc))

    def test_monitor_reports_overdue_rows_and_unreadable_list(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "held.json")
            p.write_text(json.dumps([{"finding_id": "a", "first_held": "2027-01-01", "rules": ["paren"]}]), encoding="utf-8")
            report = self._monitor(str(p))
            self.assertEqual([b["value"] for b in report["breaches"] if b["code"] == "translation-held"], [1])
            p.write_text("{", encoding="utf-8")
            self.assertTrue(any("held translation list unreadable" in e for e in self._monitor(str(p))["errors"]))


class ProcedureTest(unittest.TestCase):
    def test_review_comes_before_the_pull_request(self):
        text = (ROOT / "company/translation/findings-daily.md").read_text(encoding="utf-8")
        self.assertLess(text.index("8-1. **올리기 전 대조"), text.index("\n11. PR("))
        self.assertIn("translations/ko_held.json", text.split("\n10. ", 1)[1].split("\n11. ", 1)[0])


class RedactionNumberTest(unittest.TestCase):
    def test_numbers_inside_redaction_marks_are_not_counted(self):
        for mark in ("<Redacted B4>", "REDACTED B4", "(b)(4)", "[redacted]", "REDAC TED B4"):
            self.assertEqual(c.number_gaps(f"Purity and {mark} limits.", "순도 및 [redacted] 한도."), ([], []), mark)
            self.assertEqual(c.number_gaps("순도", f"{mark}"), ([], []), mark)

    def test_a_real_number_next_to_a_mark_is_still_required(self):
        lost, _ = c.number_gaps("Redacted 4 lots at <Redacted B4> failed in 2019.", "[redacted] 로트가 2019년에 부적합하였다.")
        self.assertEqual(lost, ["4"])
        lost, _ = c.number_gaps("REDACTED B4 samples, 12 of 40 failed.", "[redacted] 검체 중 40개.")
        self.assertEqual(lost, ["12"])


if __name__ == "__main__":
    unittest.main()
