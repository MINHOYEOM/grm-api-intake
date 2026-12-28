"""조항 '핵심 용어' 탐색의 거르기 — 결과는 정규식만 쓴 것과 같고, 없는 용어에는 정규식을 돌리지 않는다."""
from __future__ import annotations

import json
import pathlib
import re
import sys
import unittest
from unittest import mock

WEB_DIR = pathlib.Path(__file__).resolve().parents[1] / "web"
if str(WEB_DIR) not in sys.path:
    sys.path.insert(0, str(WEB_DIR))

import clause_text_page as ctp  # noqa: E402

# 영문 탐색은 대소문자를 가리지 않는다. 터키어 I·긴 s·켈빈 기호는 정규식만 ASCII 와 같다고 본다.
TEXTS = ["Risk assessment shall be documented.", "RISK ASSESSMENTS are not a match", "no hit here",
         "R\u0130SK assessment", "ri\u017fk assessment", "ris\u212a assessment", "r\u0131sk assessment",
         "caf\u00e9 risk assessment", "CAF\u00c9 control", "무균 공정과 밸리데이션", "비무균 공정", "밸리데이션"]
SURFACES = {"risk": {"risk assessment", "Risk Assessment"}, "cafe": {"caf\u00e9 control"},
            "valid": {"밸리데이션"}, "aseptic": {"무균 공정"}, "absent": {"lyophilization"}}
TERMS = [{"id": k, "easy_ko": "뜻", "easy_en": "gist"} for k in SURFACES]


def _brute(texts, lang):
    out = []
    for i, txt in enumerate(texts):
        found = {}
        for t in TERMS:
            ss = sorted(SURFACES[t["id"]], key=len, reverse=True)
            m = re.search("|".join(r"(?<![A-Za-z0-9가-힣])" + re.escape(s) + r"(?![A-Za-z0-9가-힣])" for s in ss),
                          txt, 0 if lang == "ko" else re.I)
            if m:
                found[t["id"]] = (m.start(), t)
        out.append((f"p{i}", found))
    return out


class KeyTermScanTest(unittest.TestCase):
    def _scan(self, texts, lang):
        with (mock.patch.object(ctp, "pages", lambda _v: [({}, {"href": f"p{i}", "t": t}) for i, t in enumerate(texts)]),
              mock.patch.object(ctp, "_clause_plain", lambda _d, c, _l: c["t"]),
              mock.patch.object(ctp, "_term_surfaces", lambda t, _l: SURFACES[t["id"]])):
            return ctp._key_term_hits({}, TERMS, lang)

    def test_same_as_plain_regex(self):
        for lang in ("ko", "en"):
            got = self._scan(TEXTS, lang)
            self.assertEqual(got, _brute(TEXTS, lang), lang)
            self.assertTrue(any(f for _, f in got), "일치가 0건 — 시험이 공회전")

    def test_regex_runs_only_where_the_word_appears(self):
        """거르기가 사라지면 사이트 빌드(시험·배포)가 다시 1/3 느려진다."""
        calls = []
        real = re.compile

        class Counting:
            def __init__(self, rx):
                self.rx = rx

            def search(self, txt):
                calls.append(txt)
                return self.rx.search(txt)

            def finditer(self, txt):
                calls.append(txt)
                return self.rx.finditer(txt)

        with mock.patch.object(ctp.re, "compile", lambda *a, **k: Counting(real(*a, **k))):
            for lang in ("ko", "en"):
                self._scan(["nothing relevant in this clause"] * 5, lang)
            # 영문 트리의 비ASCII 표기(cafe·valid·aseptic) 3개만 늘 정규식을 돈다.
            self.assertEqual(len(calls), 3 * 5)
            # 낱말이 있는 글에서는 그 용어의 정규식만 한 번 돈다.
            calls.clear()
            self._scan(["밸리데이션을 한다. 밸리데이션 보고서", "관련 없는 글"], "ko")
            self.assertEqual(calls, ["밸리데이션을 한다. 밸리데이션 보고서"])


class GistTest(unittest.TestCase):
    """긴 풀이는 첫 문장만 쓴다. "(e.g. " 를 문장 끝으로 읽으면 풀이가 괄호 안에서 끊긴다."""

    def test_no_gist_ends_at_an_abbreviation(self):
        terms = json.loads((WEB_DIR / "data" / "glossary.json").read_text(encoding="utf-8"))
        terms = terms if isinstance(terms, list) else terms["terms"]
        for t in terms:
            for lang in ("ko", "en"):
                g = ctp._gist(t, lang)
                self.assertNotRegex(g, r"\b(?:e\.g|i\.e|vs)\.$", (t["id"], lang))
                self.assertEqual(g.count("("), g.count(")"), (t["id"], lang))
        strength = next(t for t in terms if t["id"] == "strength")
        self.assertTrue(ctp._gist(strength, "en").endswith("shown by appropriate tests."))


if __name__ == "__main__":
    unittest.main()
