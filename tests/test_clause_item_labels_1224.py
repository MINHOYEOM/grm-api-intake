"""별표의 목 번호는 가…하, 거…허, 고…호, 구…후, 그… 로 이어진다. 허·호·후는 글자 순서가 '하' 뒤라
`가-하` 범위에서 빠져, 그 항목이 앞 항목 끝에 붙어 나왔다."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import clause_reading  # noqa: E402
import clause_text_collect as collect  # noqa: E402
import render  # noqa: E402

BASE = "가나다라마바사아자차카타파하"
ORDER = [chr(ord(ch) + vowel * 28) for vowel in (0, 4, 8, 13, 18) for ch in BASE]


class ItemLabelTest(unittest.TestCase):
    def test_order_is_the_official_one(self) -> None:
        self.assertEqual("".join(ORDER[:28]), "가나다라마바사아자차카타파하거너더러머버서어저처커터퍼허")
        self.assertEqual((ORDER[41], ORDER[55]), ("호", "후"))

    def test_every_label_up_to_hu_opens_an_item(self) -> None:
        for ch in ORDER[:56]:
            line = f'{ch}. "용어(Term)"란 뜻을 말한다.'
            with self.subTest(ch):
                self.assertTrue(collect._KO_ITEM.match(line))
                self.assertTrue(render._CLAUSE_LABEL_RE.match(line))
                self.assertEqual(clause_reading.mfds_rows(line)[0]["label"], f"{ch}.")

    def _paras(self, *rows: "tuple[str, float]") -> list[str]:
        full = [("이 별표에서 쓰는 말의 뜻은 다음과 같", 500.0)] * 3   # 오른쪽 끝을 정하는 꽉 찬 줄
        lines = [collect.Line(0, 0, 0, 0, 10, t, x1=x) for t, x in [("1. 용어", 100.0), *full, *rows]]
        return collect.split_kor_byl(lines)["clauses"][0]["text"].split("\n\n")

    def test_new_labels_open_a_paragraph_when_collected(self) -> None:
        got = self._paras(("다.", 60.0), ('퍼. "가"란 말이다.', 200.0), ('허. "나"란 말이다.', 200.0),
                          ('고. "다"란 말이다.', 200.0))
        self.assertEqual([p[:2] for p in got[-3:]], ["퍼.", "허.", "고."])

    def test_wrapped_word_end_is_not_an_item(self) -> None:
        self.assertEqual(len(self._paras(("이는 제2", 500.0), ("호. 에 따른다.", 200.0))), 1)
        self.assertEqual(len(self._paras(("위험을 막기 위한 보", 500.0), ("호. 이다.", 200.0))), 1)

    def test_definition_lists_skip_no_label(self) -> None:
        data = json.loads((ROOT / "web/data/clauses/mfds_gmp.json").read_text(encoding="utf-8"))
        seen = 0
        for clause in data["clauses"]:
            if clause["title"] != "용어":
                continue
            labels = re.findall(r"(?m)^([가-힣])\. ", clause["text"])
            for a, b in zip(labels, labels[1:]):
                seen += 1
                with self.subTest(clause=clause["id"], after=a):
                    self.assertIn(ORDER.index(b) - ORDER.index(a), (0, 1))
        self.assertGreater(seen, 150)


if __name__ == "__main__":
    unittest.main()
