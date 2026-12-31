#!/usr/bin/env python3
"""web/wl_anatomy.py 테스트 — 경고서한 국문 지적을 회신·판단·요구로 나누는 순수 함수.

CI(`unittest discover -s tests`)는 `tests/test_web_wl_anatomy.py` shim 으로 순회. 직접:
  python web/tests/test_wl_anatomy.py
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
import wl_anatomy  # noqa: E402

# 실제 서한(Jabil 2026-09-01) 국문 번역의 문형을 줄여 옮긴 표본 — 소제목 3개, 소제목마다
# 회신·판단 한 주기, 꼬리에 요구 블록. "결함."(명사형 '함' 종결) 소제목과 판단 뒤에 이어지는
# "또한 귀사의 답변은 …않았다." 문장이 함정이다.
SAMPLE = (
    "귀사는 무균 의약품의 미생물 오염을 방지하는 절차를 수립하지 못하였다. "
    "또한 귀사는 건물을 양호한 상태로 유지관리하지 못하였다(21 CFR 211.113(b) 및 21 CFR 211.58). "
    "기류 가시화(AFV) 스모크 스터디의 결함. "
    "당국의 실사에서 스모크 스터디가 미흡한 것이 확인되었다. "
    "답변서에서 귀사는 AFV 시험을 재수행하겠다고 밝혔다. "
    "그러나 귀사의 답변은 향후 스모크 스터디를 어떻게 보증할 것인지 설명하지 않았으므로 미흡하다. "
    "철저한 스모크 스터디는 필수적이다. "
    "시설 유지관리의 결함. "
    "조사관은 다음을 관찰하였다. "
    "벗겨진 벽면 페인트. "
    "바닥의 플라스틱 부스러기. "
    "답변서에서 귀사는 시설을 보수하겠다고 약속하였다. "
    "그러나 귀사의 답변은 근거를 설명하지 않았으므로 미흡하다. "
    "또한 귀사의 답변은 페인트가 벗겨진 원인을 적절히 평가하지 않았다. "
    "본 서한에 대한 답변으로 다음을 제출하라. "
    "독립적 오염 위험평가. "
    "일정이 포함된 시정 계획."
)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


class SplitWlFindingTest(unittest.TestCase):
    def setUp(self):
        self.parts = wl_anatomy.split_wl_finding(SAMPLE)
        self.assertIsNotNone(self.parts)

    def test_rejoin_is_lossless(self):
        # FDA 문장만 쓴다 — 나눈 조각을 이으면 원문이어야 한다(한 글자도 고치지 않는다).
        self.assertEqual(_norm(wl_anatomy.rejoin(self.parts)), _norm(SAMPLE))

    def test_lead_takes_the_citation_sentence(self):
        self.assertIn("21 CFR 211.58", self.parts["lead"])
        self.assertTrue(self.parts["lead"].startswith("귀사는 무균"))

    def test_headings_including_noun_ending(self):
        heads = [it["heading"] for it in self.parts["issues"]]
        self.assertEqual(heads, ["기류 가시화(AFV) 스모크 스터디의 결함.", "시설 유지관리의 결함."])

    def test_response_and_judgment_per_issue(self):
        a, b = self.parts["issues"]
        self.assertTrue(a["response"].startswith("답변서에서 귀사는 AFV"))
        self.assertTrue(a["judgment"].startswith("그러나 귀사의 답변은"))
        self.assertIn("철저한 스모크 스터디", a["judgment"])
        # 판단 뒤 "또한 귀사의 답변은 …않았다."는 새 회신이 아니라 판단의 연속이다.
        self.assertIn("원인을 적절히 평가하지 않았다", b["judgment"])
        self.assertNotIn("원인을", b["response"])

    def test_list_items_after_intro_are_not_headings(self):
        b = self.parts["issues"][1]
        self.assertIn("벗겨진 벽면 페인트.", b["observed"])
        self.assertIn("바닥의 플라스틱 부스러기.", b["observed"])

    def test_requests(self):
        self.assertEqual(self.parts["request_head"], "본 서한에 대한 답변으로 다음을 제출하라.")
        self.assertEqual(self.parts["requests"], ["독립적 오염 위험평가.", "일정이 포함된 시정 계획."])


# 같은 서한의 영어 원문 문형 — 소제목이 마침표 없이 다음 문장에 붙어 있고("…Deficiencies Our
# inspection…"), 괄호 약어가 낀 소제목과 "e.g." 약어 마침표가 함정이다.
SAMPLE_EN = (
    "Your firm failed to establish appropriate written procedures. "
    "Your firm also failed to maintain buildings in a good state of repair (21 CFR 211.113(b) and 21 CFR 211.58). "
    "Airflow Visualization (AFV) Smoke Study Deficiencies Our inspection noted deficient smoke studies. "
    "In your response, you state you will re-execute AFV studies. "
    "Your response is inadequate because you do not explain how you will ensure satisfactory smoke studies. "
    "Thorough smoke studies (e.g. under dynamic conditions) are essential. "
    "Facility Maintenance Deficiencies Your firm did not properly maintain classified areas. "
    "In your response, you commit to repair the facility. "
    "Your response is inadequate because you do not explain the basis for your assertion. "
    "In addition, your response does not adequately evaluate the cause of the peeling paint. "
    "In response to this letter, provide: An independent risk assessment. A remediation plan with timelines."
)


class SplitWlFindingEnglishTest(unittest.TestCase):
    """영어판 문서 페이지 — 규제기관 원문을 원문 표지어로 나눈다."""

    def setUp(self):
        self.parts = wl_anatomy.split_wl_finding(SAMPLE_EN, "en")
        self.assertIsNotNone(self.parts)

    def test_rejoin_is_lossless(self):
        self.assertEqual(_norm(wl_anatomy.rejoin(self.parts)), _norm(SAMPLE_EN))

    def test_run_in_headings_are_peeled(self):
        heads = [it["heading"] for it in self.parts["issues"]]
        self.assertEqual(heads, ["Airflow Visualization (AFV) Smoke Study Deficiencies",
                                 "Facility Maintenance Deficiencies"])
        self.assertTrue(self.parts["issues"][0]["observed"].startswith("Our inspection noted"))

    def test_response_judgment_and_abbreviation(self):
        a, b = self.parts["issues"]
        self.assertTrue(a["response"].startswith("In your response, you state"))
        self.assertIn("(e.g. under dynamic conditions)", a["judgment"])   # e.g. 에서 자르지 않는다
        self.assertIn("does not adequately evaluate the cause", b["judgment"])

    def test_requests(self):
        self.assertTrue(self.parts["request_head"].startswith("In response to this letter, provide:"))


class WhoSaidItTest(unittest.TestCase):
    """[2026-12-22] 회사가 한 말과 FDA 가 한 말이 서로의 칸에 들어가지 않는다. 문장은 공개된 경고서한에서 옮겼다."""

    LEAD = "Your firm failed to thoroughly investigate any unexplained discrepancy (21 CFR 211.192). You did not investigate a batch. "

    def _cells(self, text, lang="en"):
        parts = wl_anatomy.split_wl_finding(text, lang)
        self.assertIsNotNone(parts)
        self.assertEqual(_norm(wl_anatomy.rejoin(parts)), _norm(text))
        return parts

    def test_request_with_your_is_not_the_company_reply(self):
        p = self._cells(self.LEAD + "In your response, you commit to retrain staff. Your response is inadequate because no data was provided. "
                        "In your response to this letter, provide: A comprehensive assessment of your laboratory. Based on this review, provide a plan.")
        self.assertEqual([it["response"] for it in p["issues"]], ["In your response, you commit to retrain staff."])
        self.assertTrue(p["request_head"].startswith("In your response to this letter, provide:"))
        self.assertEqual(p["requests"], ["Based on this review, provide a plan."])

    def test_request_followed_by_another_observation_stays_in_its_issue(self):
        p = self._cells(self.LEAD + "In your response, you commit to retrain staff. Your response is inadequate because no data was provided. "
                        "In your response to this letter, provide: An assessment of your laboratory. "
                        "Your firm failed to control computer systems. In your response, you state access was removed. "
                        "Your response is inadequate because it lacked a retrospective review.")
        a, b = p["issues"]
        self.assertTrue(a["request"].startswith("In your response to this letter"))
        self.assertTrue(b["observed"].startswith("Your firm failed to control"))
        self.assertEqual(b["response"], "In your response, you state access was removed.")

    def test_company_claim_after_bare_verdict(self):
        # /findings/doc/8b9b6af44436/ 4번 지적
        p = self._cells(self.LEAD + "In your response you commit to enhancing your visual inspection program. Your response is inadequate. "
                        "You indicate that data from retain sample reviews confirm that your controls remain effective. "
                        "However, you have identified particulate matter in retain samples after product was released.")
        a, b = p["issues"]
        self.assertEqual(a["judgment"], "Your response is inadequate.")
        self.assertTrue(b["response"].startswith("You indicate that data"))
        self.assertTrue(b["judgment"].startswith("However, you have identified"))

    def test_claim_and_rebuttal_in_one_sentence_stays_a_judgment(self):
        p = self._cells(self.LEAD + "In your response, you commit to retrain staff. Your response is inadequate. "
                        "You commit to documenting interventions but do not provide information regarding how you will determine them.")
        self.assertEqual(len(p["issues"]), 1)
        self.assertIn("You commit to documenting", p["issues"][0]["judgment"])

    def test_quoted_reply_is_not_glued_to_the_verdict(self):
        p = self._cells(self.LEAD + "In your response, you state that you would “audit our vendors.” Your response is inadequate. You failed to provide details.")
        self.assertTrue(p["issues"][0]["response"].endswith("“audit our vendors.”"))
        self.assertTrue(p["issues"][0]["judgment"].startswith("Your response is inadequate."))

    def test_self_admitted_inadequacy_is_the_reply(self):
        p = self._cells(self.LEAD + "In your response, you attribute the root cause to inadequate documentation. Your response is inadequate because no plan was included.")
        self.assertTrue(p["issues"][0]["response"].startswith("In your response, you attribute"))

    KO = "귀사는 불일치를 철저히 조사하지 않았다(21 CFR 211.192). 귀사는 배치 1건을 조사하지 않았다. "

    def test_korean_claim_admission_and_request(self):
        p = self._cells(self.KO + "귀사는 회신에서 직원 교육이 불충분했음을 인정했다. 귀사의 회신은 부적절하다. "
                        "귀사는 보관검체 검토 데이터가 관리가 여전히 효과적임을 확인한다고 기술했다. "
                        "그러나 귀사는 제품 출하 후 보관검체에서 미립자를 확인했다. "
                        "회신에서 다음을 제출하라. 독립적 평가.", "ko")
        a, b = p["issues"]
        self.assertIn("불충분했음을 인정했다", a["response"])
        self.assertEqual(a["judgment"], "귀사의 회신은 부적절하다.")
        self.assertIn("여전히 효과적임", b["response"])
        self.assertTrue(b["judgment"].startswith("그러나 귀사는"))
        # 뒤의 짧은 명사구는 소제목과 구별되지 않는다 — 요구 머리만은 회신 칸에 남지 않는다.
        self.assertNotIn("제출하라", a["response"] + b["response"])

    def test_korean_reply_does_not_address_is_a_judgment(self):
        p = self._cells(self.KO + "귀사는 회신에서 절차를 개정하겠다고 밝혔다. 그러나 귀사의 회신은 재고의 처분 계획을 다루지 않았다. 귀사의 회신은 미흡하다.", "ko")
        self.assertIn("다루지 않았다", p["issues"][0]["judgment"])
        self.assertNotIn("다루지 않았다", p["issues"][0]["response"])

    def test_request_head_that_says_warning_letter(self):
        p = self._cells(self.KO + "귀사는 회신에서 절차를 개정하겠다고 밝혔다. 귀사의 회신은 미흡하다. 이 경고서한에 대한 회신으로 다음을 제출하라. 변경관리 시스템에 대한 독립적인 평가.", "ko")
        self.assertIn("다음을 제출하라", p["request_head"])
        self.assertEqual(p["requests"], ["변경관리 시스템에 대한 독립적인 평가."])

    def test_admitted_shortfall_is_the_firms_words(self):
        p = self._cells(self.KO + "귀사는 회신에서 프로토콜이 여러 면에서 불충분했음을 인정하고 새 프로토콜을 실행하겠다는 계획을 공유했다. 귀사의 회신은 적절하지 않다. 일정을 제시하지 않았다.", "ko")
        self.assertIn("불충분했음을 인정하고", p["issues"][0]["response"])
        self.assertNotIn("인정하고", p["issues"][0]["judgment"])


class SplitWlFindingCorpusTest(unittest.TestCase):
    """실제 자료 전수 — 원문을 잃지 않고, 요구문이 회사 회신 칸에 남지 않는다."""

    def test_no_request_in_reply_cell(self):
        docs = json.loads((WEB_DIR / "data" / "findings_docs.json").read_text(encoding="utf-8"))["documents"]
        ask = re.compile(r"\b(?:in|to) your response to this letter|In your response, provide|response to this letter, provide", re.I)
        ask_ko = re.compile(r"(?:회신|답변)(?:에서|으로)\s*다음을\s*(?:제출|제공)하라")
        seen = 0
        for doc in docs:
            if doc.get("source") != "FDA Warning Letter":
                continue
            for f in doc.get("findings") or []:
                for lang, key, rx in (("en", "text_orig", ask), ("ko", "text_ko", ask_ko)):
                    parts = wl_anatomy.split_wl_finding(f.get(key) or "", lang)
                    if parts is None:
                        continue
                    seen += 1
                    self.assertEqual(_norm(wl_anatomy.rejoin(parts)), _norm(f[key]), f["finding_id"])
                    for it in parts["issues"]:
                        self.assertIsNone(rx.search(it["response"]), (doc["slug"], f["finding_id"], lang))
        self.assertGreater(seen, 500)


class SplitWlFindingDeclinesTest(unittest.TestCase):
    """확신이 없으면 나누지 않는다 — 화면은 종전 한 문단을 낸다."""

    def test_no_response_cycle(self):
        text = ("귀사는 시험을 수행하지 않았다(21 CFR 211.84). 조사관은 기록이 없음을 확인하였다. "
                "이는 중대한 위반이다.")
        self.assertIsNone(wl_anatomy.split_wl_finding(text))

    def test_response_without_inadequacy(self):
        text = ("귀사는 시험을 수행하지 않았다(21 CFR 211.84). 조사관은 기록이 없음을 확인하였다. "
                "답변서에서 귀사는 시험을 수행하겠다고 밝혔다.")
        self.assertIsNone(wl_anatomy.split_wl_finding(text))

    def test_empty_and_short(self):
        self.assertIsNone(wl_anatomy.split_wl_finding(""))
        self.assertIsNone(wl_anatomy.split_wl_finding("귀사는 위반하였다."))

    def test_truncated_text_keeps_ellipsis(self):
        # 480자 절단 잔여분처럼 "…"로 끝나도 나뉠 수 있으면 나누고, 표시는 그대로 남는다.
        parts = wl_anatomy.split_wl_finding(SAMPLE + "…")
        self.assertIsNotNone(parts)
        self.assertTrue(wl_anatomy.rejoin(parts).endswith("…"))


class KoreanAbbreviationTest(unittest.TestCase):
    """국문 번역문에 남은 영문 약어·생략 표시에서 문장을 가르지 않는다(라이브 5be8bc90ad7c: 점만 있는 목록 17줄)."""

    ASK = (' 이 서한에 대한 회신으로 다음을 제출하라. 라벨 문구는 "HAND WIPES . . . Drug Facts . . . Uses" 이다. '
           "이 제품은 21 U.S.C. 352(a)에 따라 허위표시이다. 시정 계획을 제출하라.")

    def test_ellipsis_and_usc_stay_in_one_item(self):
        parts = wl_anatomy.split_wl_finding(SAMPLE.split("이 서한에 대한 회신으로")[0].strip() + self.ASK)
        self.assertEqual(parts["requests"][-3:],
                         ['라벨 문구는 "HAND WIPES . . . Drug Facts . . . Uses" 이다.',
                          "이 제품은 21 U.S.C. 352(a)에 따라 허위표시이다.", "시정 계획을 제출하라."])

    def test_published_letters_have_no_broken_pieces(self):
        data = json.loads((WEB_DIR / "data" / "findings_docs.json").read_text(encoding="utf-8"))
        seen = 0
        for doc in data.get("docs") or data.get("documents") or []:
            for f in doc.get("findings") or []:
                parts = wl_anatomy.split_wl_finding(f.get("text_ko") or "")
                if not parts:
                    continue
                seen += 1
                for s in parts["requests"] + [it["heading"] for it in parts["issues"] if it["heading"]]:
                    self.assertRegex(s, r"[^\s.…]", f["finding_id"])
                    self.assertNotRegex(s, r"U\.S\.C\.$", f["finding_id"])
        self.assertGreater(seen, 500)


class RequestBlockOnPage(unittest.TestCase):
    """나눈 글이 화면에서 사라지지 않는다 — 요구가 한 문장뿐이면 목록 없이 머리 문장만 남는다."""

    def _block(self, requests: list[dict]) -> str:
        import jinja2
        src = (WEB_DIR / "templates" / "findings_doc.html").read_text(encoding="utf-8")
        block = src[src.index("{%- if an.request_head %}"):src.index("{%- elif an %}")]
        env = jinja2.Environment(autoescape=True)
        env.globals["_"] = lambda s: s
        return env.from_string(block).render(an={"request_head": "이 서한에 대한 회신으로 규격 목록을 제출하라.", "requests": requests})

    def test_single_sentence_request_is_shown(self):
        out = self._block([])
        self.assertIn("규격 목록을 제출하라.", out)
        self.assertNotIn("<ul>", out)

    def test_list_request_is_shown_with_items(self):
        out = self._block([{"text": "시정 계획."}])
        self.assertIn("규격 목록을 제출하라.", out)
        self.assertIn("<li>시정 계획.</li>", out)


if __name__ == "__main__":
    unittest.main()
