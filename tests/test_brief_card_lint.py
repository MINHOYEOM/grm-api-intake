"""카드 틀·문장 점검기(brief_card_lint) — 경고만 낸다(발행 차단 아님). 2026-12-22.

오탐을 줄이는 규칙마다 근거 테스트를 둔다:
  · 해석 맺음은 문장 끝에서만 — 문장 중간 '…수 있다는'·'필요가 있다는' 은 걸지 않는다.
  · 사실 칸(key_facts)·점검(checks)·인용(quotes)은 말투 검사를 하지 않는다(원자료 표기).
  · 삼단 나열은 세 낱말이 모두 추상 접미(성·화·력)일 때만, 사실 칸에 같은 나열이 있으면 원문 표기라 뺀다.
  · '효과적' 은 FDA 원문 'effective' 의 번역이라 상투어로 세지 않는다.
  · 출처 번호 요구는 사실 칸에 번호 항목이 있을 때만. 묶음 카드는 단건 틀을 대지 않는다.
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import brief_card_lint as bcl  # noqa: E402

BRIEFS = ROOT / "web" / "data" / "briefs"


def _codes(card):
    return [f.code for f in bcl.lint_card(card)]


def _card_483(**over):
    c = {"id": "fda483-1", "card_type": "FDA 483 실사 관찰",
         "title_issue": "동결건조기 이탈 조사 중 설비 계속 사용",
         "hook_line": "조사가 열린 동안 같은 동결건조기로 8개 배치를 추가 생산",
         "summary": "FDA가 미국의 백신 제조소에 Form 483(관찰사항 2건)을 발행했다.",
         "key_facts": ["관찰 1: 설비 유지관리 프로그램이 항상 효과적이지는 않음",
                       "관찰 2: 고장 조사를 마치지 않은 채 같은 설비로 제조 지속"],
         "implication": "2024-06-05 범위 이탈 조사가 열린 동안 그 설비는 8개 배치 생산에 더 쓰였다(관찰 2).",
         "checks": ["조사가 끝나기 전 같은 설비를 다시 쓸 때 승인 근거를 남기는가? (관찰 2)"]}
    c.update(over)
    return c


class CleanNewFormatTest(unittest.TestCase):
    def test_new_format_card_has_no_findings(self):
        self.assertEqual(bcl.lint_card(_card_483()), [])

    def test_recall_mfds_uses_division_label(self):
        card = {"id": "r1", "card_type": "회수·판매중지", "title_issue": "형상(끈) 품질부적합 회수",
                "hook_line": "KF94 방역마스크 대형, 형상(끈) 품질부적합으로 회수명령(강제)",
                "summary": "좋은날황사방역마스크가 품질부적합(형상_끈)으로 회수됐다.",
                "key_facts": ["사유: 품질부적합(형상_끈)", "제품·범위: 좋은날황사방역마스크(KF94)(대형)",
                              "구분: 회수명령(강제)"], "implication": "", "checks": []}
        self.assertEqual(bcl.lint_card(card), [])


class InterpretiveEndingTest(unittest.TestCase):
    def test_sentence_final_interpretation_caught(self):
        for text, label in [("알람을 개별 사건으로만 처리하는 관행이 문제라는 신호다.", "신호다"),
                            ("알람 처리 기록을 점검해 둘 필요가 있다.", "필요가 있다"),
                            ("추적성 관점의 지적으로 읽힌다.", "읽힌다"),
                            ("우리 현장에서 확인할 차례다.", "차례다"),
                            ("통보 경로가 쟁점이 된다는 점을 보여준다.", "보여 준다")]:
            found = [f.detail for f in bcl.lint_card(_card_483(implication=text))
                     if f.code == "STYLE-END"]
            self.assertTrue(any(label in d for d in found), text)

    def test_mid_sentence_phrase_not_caught(self):
        # 문장 중간의 '필요가 있다는'·'수 있다는' 은 사실 서술(회사 회신 인용 등)일 수 있다 — 끝에서만 센다.
        text = "회사는 추가 조사가 필요가 있다는 내부 의견을 기록했다(관찰 2)."
        self.assertNotIn("STYLE-END", _codes(_card_483(implication=text)))

    def test_facts_and_checks_not_style_checked(self):
        card = _card_483(key_facts=["관찰 1: 회사는 조사할 필요가 있다고 기록함 — 신호다"],
                         checks=["재검토할 필요가 있다는 기록이 있는가? (관찰 1)"])
        self.assertFalse([c for c in _codes(card) if c.startswith("STYLE")])


class ClicheTest(unittest.TestCase):
    def test_connective_cliches_caught(self):
        for text in ["함께 지적된 만큼 충전 구역 유지관리를 봤다.",
                     "품질부서 검토가 거론된 점에서 외부 시험 결과도 본다.",
                     "중금속 부적합은 일반적으로 원료 재배 환경과 연관된다."]:
            self.assertIn("STYLE-CLICHE", _codes(_card_483(implication=text)), text)

    def test_fda_wording_translation_not_cliche(self):
        # 483·경고서한의 'effective'·'systematically' 는 원문 번역 — 세지 않는다(11-16·11-23호 실제 문장).
        for text in ["실사관은 업체가 효과적인 밸리데이션 통제를 시행하지 않았다고 지적했다(관찰 1).",
                     "CAPA 절차는 모든 출처의 품질 자료를 체계적으로 분석하는 방법을 정하지 않았다(관찰 1)."]:
            self.assertNotIn("STYLE-CLICHE", _codes(_card_483(implication=text)), text)


class TriadTest(unittest.TestCase):
    def test_abstract_triad_caught(self):
        self.assertTrue(bcl.triads("품질 체계의 신뢰성·투명성·일관성을 높인다."))
        self.assertTrue(bcl.triads("표준화, 고도화, 그리고 체계화가 필요하다."))

    def test_concrete_list_not_caught(self):
        # 실제 발행 문장 — 구체 항목 나열은 AI 티가 아니다.
        self.assertEqual(bcl.triads("저울·작업실 온도·시간 등 시설관리 자료를 요구했다."), [])
        self.assertEqual(bcl.triads("기기 적격성평가, 시험기록 Audit trail, 세척밸리데이션 등 7건"), [])

    def test_triad_copied_from_facts_not_caught(self):
        facts = "지적: 설비의 청결성·적합성·유지관리성 절차 미준수"
        self.assertEqual(bcl.triads("설비의 청결성·적합성·유지관리성 절차를 지적했다.", facts), [])

    def test_english_style_and_triad(self):
        self.assertTrue(bcl.triads("원료, 공정, 그리고 출하 단계를 본다."))


class FrameTest(unittest.TestCase):
    def test_missing_fact_label(self):
        card = _card_483(key_facts=["실사일: 2023-11-10"], checks=[])
        self.assertIn("FRAME-FACTS", _codes(card))

    def test_admin_without_violation(self):
        card = {"id": "a1", "card_type": "행정처분", "title_issue": "2품목 제조업무정지 3개월",
                "hook_line": "", "summary": "식약처가 2품목 제조업무정지 3개월을 처분했다.",
                "key_facts": ["처분: 해당 2품목 제조업무정지 3개월", "근거: 약사법 제62조제1호"]}
        details = [f.detail for f in bcl.lint_card(card)]
        self.assertTrue(any("'위반:'" in d for d in details))
        self.assertIn("FRAME-HOOK", _codes(card))

    def test_483_summary_needs_count(self):
        card = _card_483(summary="FDA가 Janssen Biologics B.V.에 Form 483을 발행했다.",
                         deterministic_detail={"observations": [{"number": "1"}, {"number": "2"}]})
        self.assertIn("FRAME-483-SUMMARY", _codes(card))

    def test_483_count_not_required_for_partial_disclosure(self):
        # 11-30호: 관찰 14만 공개된 483 — 전체 건수를 알 수 없으니 요구하지 않는다.
        partial = _card_483(summary="FDA가 Par Sterile Products LLC에 Form 483을 발행했다.",
                            deterministic_detail={"observations": [{"number": "14"}]})
        self.assertNotIn("FRAME-483-SUMMARY", _codes(partial))
        gap = dict(partial, deterministic_detail={"observations": [{"number": n} for n in "1235"]})
        self.assertNotIn("FRAME-483-SUMMARY", _codes(gap))
        full = dict(partial, deterministic_detail={"observations": [{"number": "1"}]})
        self.assertIn("FRAME-483-SUMMARY", _codes(full))

    def test_source_less_row_notice_needs_no_facts(self):
        # 원문을 못 받은 표 한 줄 고시는 사실 칸이 빈 게 정상 — 편집 경고를 내지 않는다.
        row = {"id": "n", "card_type": "고시·개정법령", "card_weight": "row",
               "summary": "식약처가 규정 일부개정을 고시했다.", "key_facts": []}
        self.assertEqual(bcl.lint_card(row), [])
        self.assertIn("FRAME-FACTS", _codes(dict(row, card_weight="standard")))

    def test_checks_must_be_questions(self):
        card = _card_483(checks=["반복 알람의 경향 분석·근본원인 조사"])
        self.assertIn("FRAME-CHECK-Q", _codes(card))

    def test_check_source_tag_required_only_with_numbered_facts(self):
        self.assertIn("FRAME-CHECK-TAG", _codes(_card_483(checks=["설비 승인 근거를 남기는가?"])))
        recall = {"id": "r", "card_type": "Recall", "hook_line": "x",
                  "key_facts": ["사유: 이물", "제품·범위: 정제", "등급: Class II"],
                  "checks": ["포장 라인 잔류 정제를 확인하는가?"]}
        self.assertNotIn("FRAME-CHECK-TAG", _codes(recall))

    def test_bundle_card_skips_single_frame(self):
        card = {"id": "g", "card_type": "GMP실사", "title_issue": "지적 없는 GMP 실사 결과 4건",
                "key_facts": ["건수: 4건 (평가 결과 지적(보완)사항 없음)"], "checks": []}
        self.assertEqual(bcl.lint_card(card), [])

    def test_unknown_type_only_style(self):
        self.assertEqual(bcl.lint_card({"id": "x", "card_type": "새 유형", "summary": "사실을 적었다."}), [])


class DuplicateDocTest(unittest.TestCase):
    def _rule(self, cid, summary):
        return {"id": cid, "card_type": "고시·개정법령", "title_issue": "", "summary": summary,
                "key_facts": ["시행일: 2026-12-10"]}

    def test_same_notice_number_flagged_once_per_extra_card(self):
        cards = [self._rule("a", "식약처가 고시를 제정했다(식품의약품안전처고시 제2026-82호)."),
                 self._rule("b", "식약처가 고시 전문(제2026-82호)을 공개했다."),
                 self._rule("c", "식약처가 제정 고시(제2026-82호) 자료를 게시했다.")]
        dup = [f for f in bcl.lint_cards(cards).findings if f.code == "DUP-DOC"]
        self.assertEqual([f.card_id for f in dup], ["b", "c"])

    def test_different_docs_and_non_rule_cards_ignored(self):
        cards = [self._rule("a", "고시(제2026-87호)를 냈다."), self._rule("b", "고시(제2026-88호)를 냈다."),
                 {"id": "w", "card_type": "Warning Letter", "summary": "고시(제2026-87호)"}]
        self.assertFalse([f for f in bcl.lint_cards(cards).findings if f.code == "DUP-DOC"])


class PublishedIssuesTest(unittest.TestCase):
    """실제 발행본 — 옛 틀(11-02)은 해석 맺음이 잡히고, 새 편집팀 틀(12-07)은 말투 경고가 없어야 한다."""

    def _cards(self, date):
        path = BRIEFS / f"brief_web_{date}.json"
        if not path.exists():
            self.skipTest(f"{path.name} 없음")
        return json.loads(path.read_text(encoding="utf-8"))["cards"]

    def test_old_format_issue_caught(self):
        rep = bcl.lint_cards(self._cards("2026_11_02"))
        self.assertTrue(any(f.code == "STYLE-END" for f in rep.findings))

    def test_new_format_issue_has_no_style_findings(self):
        rep = bcl.lint_cards(self._cards("2026_12_07"))
        self.assertEqual([str(f) for f in rep.findings if f.code.startswith("STYLE")], [])


class RefMismatchTest(unittest.TestCase):
    """점검 질문 번호 ↔ 화면 지적 목록(28호 189945: 헹굼액 질문이 벽 손상 C2 를 가리켰다)."""

    def setUp(self) -> None:
        cards = json.loads((BRIEFS / "brief_web_2026_12_28.json").read_text(encoding="utf-8"))["cards"]
        self.card = copy.deepcopy(next(c for c in cards if c["id"] == "189945"))

    def test_published_card_matches(self) -> None:
        self.assertEqual(bcl.ref_mismatches(self.card), [])

    def test_wrong_and_missing_numbers_are_reported(self) -> None:
        self.card["checks"] = [c.replace("(C21)", "(C2)").replace("(C24)", "(C99)") for c in self.card["checks"]]
        got = bcl.ref_mismatches(self.card)
        self.assertEqual(len(got), 2, got)
        self.assertIn("(C21) 인지 확인", got[0])
        self.assertIn("(C99) 은 지적 목록에 없는 번호", got[1])
        self.assertIn("REF-MISMATCH", _codes(self.card))


class AssemblerWiringTest(unittest.TestCase):
    def test_warns_but_does_not_block(self):
        import assemble_publish_brief as apb
        from test_assemble_publish_brief import DELTA_PATH, TRUTH_PATH, _blank_scaffold_from
        truth = json.loads(TRUTH_PATH.read_text(encoding="utf-8"))
        d = copy.deepcopy(json.loads(DELTA_PATH.read_text(encoding="utf-8")))
        for c in d["cards"].values():
            c["checks"] = ["근본원인 조사 기록", "시정조치 완료 확인"]   # 질문형 아님 → 경고(2~3개 규칙은 지킨다)
        out, report = apb.assemble_publish_brief(_blank_scaffold_from(truth), d, strict=True)
        self.assertTrue(out["cards"])
        self.assertTrue(any(w.startswith("[카드틀]") and "FRAME-CHECK-Q" in w for w in report.warnings))
        self.assertFalse(any("[카드틀]" in e for e in report.errors))


class AssemblerFailSafeTest(unittest.TestCase):
    """점검기가 예외를 내거나 불러오지 못해도 조립 결과는 그대로이고, 경고 한 줄이 남아야 한다."""

    @classmethod
    def setUpClass(cls):
        import assemble_publish_brief as apb
        from test_assemble_publish_brief import DELTA_PATH, TRUTH_PATH, _blank_scaffold_from
        cls.apb = apb
        cls.scaffold = _blank_scaffold_from(json.loads(TRUTH_PATH.read_text(encoding="utf-8")))
        cls.delta = json.loads(DELTA_PATH.read_text(encoding="utf-8"))

    def _assemble(self):
        return self.apb.assemble_publish_brief(copy.deepcopy(self.scaffold), copy.deepcopy(self.delta),
                                               strict=True)

    def _without_card_lines(self, warnings):
        return [w for w in warnings if not w.startswith("[카드틀]")]

    def test_lint_exception_keeps_output_and_warns(self):
        base_out, base_rep = self._assemble()

        def boom(cards):
            raise KeyError("예상 못 한 카드 모양")

        orig = bcl.lint_cards
        bcl.lint_cards = boom
        try:
            out, rep = self._assemble()
        finally:
            bcl.lint_cards = orig
        self.assertEqual(out, base_out)                                  # 조립 결과 그대로
        self.assertEqual(rep.errors, base_rep.errors)
        self.assertIn("[카드틀] 점검을 실행하지 못했습니다: KeyError", rep.warnings)   # 조용히 삼키지 않는다
        self.assertEqual(self._without_card_lines(rep.warnings), self._without_card_lines(base_rep.warnings))

    def test_import_failure_keeps_output_and_warns(self):
        base_out, _ = self._assemble()
        orig_mod, orig_err = self.apb.brief_card_lint, self.apb._CARD_LINT_IMPORT_ERROR
        self.apb.brief_card_lint, self.apb._CARD_LINT_IMPORT_ERROR = None, "ModuleNotFoundError"
        try:
            out, rep = self._assemble()
        finally:
            self.apb.brief_card_lint, self.apb._CARD_LINT_IMPORT_ERROR = orig_mod, orig_err
        self.assertEqual(out, base_out)
        self.assertIn("[카드틀] 점검을 실행하지 못했습니다: ModuleNotFoundError", rep.warnings)

    def test_bad_card_shapes_do_not_raise(self):
        # 실제로 들어올 수 있는 이상한 모양 — 점검기 자체도 죽지 않아야 한다.
        odd = [None, "문자열", {"id": 1, "card_type": None, "key_facts": "문자열", "checks": [None, 3],
                                "implication": ["목록"], "deterministic_detail": {"observations": [None, "x"]}},
               {"card_type": "FDA 483 실사 관찰", "key_facts": [None, 5, "관찰 1: x"], "quotes": None,
                "summary": 7, "hook_line": ["목록"], "deterministic_detail": {"observations": [None, "x", 3]}},
               {"card_type": "FDA 483 실사 관찰", "key_facts": ["관찰 1: x"], "deterministic_detail": "문자열"},
               {"card_type": "고시·개정법령", "title_issue": None, "summary": {"x": 1}}]
        lines = self.apb.card_frame_warnings(odd)
        self.assertFalse(any("실행하지 못했습니다" in l for l in lines), lines)


class CliTest(unittest.TestCase):
    def test_cli_exit_zero_and_table(self):
        import io
        from contextlib import redirect_stdout
        path = BRIEFS / "brief_web_2026_12_21.json"
        if not path.exists():
            self.skipTest("발행본 없음")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = bcl.main([str(path), "--detail"])
        self.assertEqual(rc, 0)
        self.assertIn("카드 틀·문장 점검", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
