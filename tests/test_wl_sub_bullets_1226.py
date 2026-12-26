"""경고서한 요구 목록에서 원문의 둘째 단계 글머리표 'o' 를 글자가 아니라 목록 줄로 보인다 (2026-12-26)."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "web")]

import render  # noqa: E402
import wl_anatomy  # noqa: E402


def _rejoin(rows):
    return re.sub(r"\s+", " ", " ".join(("o " if r["sub"] else "") + r["text"] for r in rows))


class RequestRowsTest(unittest.TestCase):
    def test_marker_at_the_start_or_after_a_full_stop(self):
        self.assertEqual(render.request_rows(["평가를 제출하라.", "o 절차의 적절성.", "to: o Lab methods. o A final review."]),
                         [{"text": "평가를 제출하라.", "sub": False}, {"text": "절차의 적절성.", "sub": True},
                          {"text": "to:", "sub": False}, {"text": "Lab methods.", "sub": True}, {"text": "A final review.", "sub": True}])

    def test_a_row_with_unclear_ends_is_left_alone(self):
        row = "o 독성이 더 높은 의약품 o 세척 전 최대 방치 시간 새로운 설비의 세척 계획"
        self.assertEqual(render.request_rows([row]), [{"text": row, "sub": False}])

    def test_every_published_letter_keeps_its_words(self):
        docs = json.loads((ROOT / "web/data/findings_docs.json").read_text(encoding="utf-8"))["documents"]
        subs = 0
        for doc in docs:
            for f in doc.get("findings") or []:
                for lang, key in (("ko", "text_ko"), ("en", "text_orig")):
                    parts = wl_anatomy.split_wl_finding(f.get(key) or "", lang)
                    if not parts:
                        continue
                    rows = render.request_rows(parts["requests"])
                    subs += sum(r["sub"] for r in rows)
                    self.assertEqual(_rejoin(rows), re.sub(r"\s+", " ", " ".join(parts["requests"])), f["finding_id"])
        self.assertGreater(subs, 500)

    def test_view_marks_sub_rows(self):
        text = ("귀사는 시험을 하지 않았다(21 CFR 211.84). 조사관은 기록이 없음을 확인하였다. 답변서에서 귀사는 시험하겠다고 밝혔다. "
                "그러나 귀사의 답변은 근거를 설명하지 않았으므로 미흡하다. 이 서한에 대한 회신으로 다음을 제출하라. 평가 계획. o 시험 방법.")
        an = render.doc_finding_anatomy({"source": "FDA Warning Letter"}, {"text_ko": text, "text_orig": ""}, "ko", str)
        self.assertEqual(an["requests"], [{"text": "평가 계획.", "sub": False}, {"text": "시험 방법.", "sub": True}])


if __name__ == "__main__":
    unittest.main()
