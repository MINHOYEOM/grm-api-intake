"""캐나다 자료 출처 문장(Open Government Licence – Canada)이 자료가 보이는 화면에 있고 없는 화면에는 없는지."""
from __future__ import annotations

import pathlib
import re
import sys
import unittest

WEB = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB.parent))

import render  # noqa: E402

SENTENCE = "Contains information licensed under the Open Government Licence – Canada."
LICENCE = 'href="https://open.canada.ca/en/open-government-licence-canada"'
INC = '{% include "partials/ogl_canada_credit.html" %}'
#: 화면이 실행 중에 자료를 불러와 늘 다는 곳 / 캐나다 자료가 실렸을 때만 다는 곳.
ALWAYS = ("findings", "firm", "trends", "search")
WHEN_PRESENT = ("findings_doc", "findings_clause", "findings_facet", "findings_firm_page",
                "findings_doc_list", "monthly_topic", "brief", "landing")


def _condition(name: str) -> str:
    src = (WEB / "templates" / f"{name}.html").read_text(encoding="utf-8")
    return re.search(r"\{% if ((?:(?!%\}).)+) %\}" + re.escape(INC) + r"\{% endif %\}</main>", src).group(1)


class OglCanadaCreditTest(unittest.TestCase):
    def test_sentence_is_the_licence_wording_with_link(self):
        for lang in ("ko", "en"):
            html = render._make_env(lang).get_template("partials/ogl_canada_credit.html").render()
            self.assertIn(SENTENCE, re.sub(r"<[^>]+>", "", html))
            self.assertIn(LICENCE, html)

    def test_runtime_screens_always_carry_it(self):
        for name in ALWAYS:
            src = (WEB / "templates" / f"{name}.html").read_text(encoding="utf-8")
            self.assertIn("\n" + INC + "</main>", src, name)

    def test_static_screens_carry_it_only_with_canadian_material(self):
        hc, fda = "Health Canada Inspection", "FDA 483"
        cases = {
            "findings_doc": lambda on: {"doc": {"source": hc if on else fda}},
            "findings_clause": lambda on: {"clause": {"by_source": [{"source": fda}] + ([{"source": hc}] if on else [])}},
            "findings_facet": lambda on: {"item": {"slug": "x", "samples": [{"agency": "HC" if on else "FDA"}]}},
            "findings_firm_page": lambda on: {"firm": {"groups": [{"documents": [{"agency": "FDA"}]},
                                                                  {"documents": [{"agency": "HC" if on else "MFDS"}]}]}},
            "findings_doc_list": lambda on: {"mode": "list", "documents": [{"source": hc if on else fda}]},
            "monthly_topic": lambda on: {"m": {"has_hc": on}},
            "brief": lambda on: {"sections": [{"cards": [{"ogl_canada": False}]}, {"cards": [{"ogl_canada": on}]}]},
            "landing": lambda on: {"showcase": {"new_docs": [{"src_cls": "hc" if on else "fda"}], "case": None}},
        }
        self.assertEqual(set(cases), set(WHEN_PRESENT))
        for name, ctx in cases.items():
            expr = render._make_env("ko").compile_expression(_condition(name))
            self.assertTrue(expr(**ctx(True)), name)
            self.assertFalse(expr(**ctx(False)), name)


if __name__ == "__main__":
    unittest.main()
