"""[2026-12-29] 국문 업체 화면의 국문 이름 — 식약처 자료로 확인한 것만, 국문 화면에만."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
sys.path.insert(0, str(ROOT))
import render  # noqa: E402

DATA = json.loads((ROOT / "web" / "data" / "firm_names_ko.json").read_text(encoding="utf-8"))
PAIRS = json.loads((ROOT / "web" / "data" / "firm_ko_en.json").read_text(encoding="utf-8"))
TEMPLATE = (ROOT / "web" / "templates" / "findings_firm_page.html").read_text(encoding="utf-8")


class ScreenNames(unittest.TestCase):
    def test_every_row_has_mfds_evidence(self):
        paired = {k for r in PAIRS["firms"] for k in r["en_keys"]}
        seen: set[str] = set()
        for r in DATA["screens"]:
            self.assertRegex(r["ko"], r"^[가-힣]+$")
            self.assertRegex(r["entp_seq"], r"^\d{8}$")
            self.assertIn(r["evidence"], ("address", "city", "english_name"))
            self.assertTrue(r["fda"], r["ko"])
            if r["evidence"] != "english_name":
                self.assertTrue(r["mfds"], r["ko"])
            for k in r["keys"]:
                self.assertEqual(k, k.lower())
                self.assertNotIn(k, seen | paired)   # 같은 키에 이름이 둘이면 어느 쪽인지 모른다
                seen.add(k)

    def test_no_business_number_in_public_file(self):
        self.assertIsNone(re.search(r"\d{3}-\d{2}-\d{5}", json.dumps(DATA, ensure_ascii=False)))

    def test_reported_firms_and_unknown_firm(self):
        m = render.firm_screen_names_ko()
        for key, ko in (("hanlim pharm", "한림제약"), ("huons", "휴온스"), ("samsung biologics", "삼성바이오로직스"),
                        ("celltrion", "셀트리온"), ("natuzen", "나투젠")):
            self.assertEqual(m.get(key), ko)
        self.assertNotIn("first cah", m)      # 식약처에서 확인되지 않은 업체는 영문 그대로

    def test_title_puts_korean_first_and_keeps_english_alone(self):
        h1 = re.search(r'<h1 class="ff-h1">.*?</h1>', TEMPLATE).group(0)
        t = render.Environment(autoescape=True).from_string(h1)
        firm = {"name": "Natuzen Co., Ltd."}
        self.assertEqual(t.render(firm=firm, firm_name_ko="나투젠"),
                         '<h1 class="ff-h1">나투젠 <span class="ff-h1-en">Natuzen Co., Ltd.</span></h1>')
        self.assertEqual(t.render(firm=firm, firm_name_ko=""), '<h1 class="ff-h1">Natuzen Co., Ltd.</h1>')

    def test_titles_stay_unique_and_visible(self):
        """국문 이름을 앞에 두어도 제목은 서로 다르고, 두 이름이 검색 결과 폭(60) 안에 다 보인다."""
        docs = render.load_findings_docs()
        pages = render.build_firm_pages(docs["documents"], docs["firm_records"], set())["firm_pages"]
        names = render.firm_screen_names_ko()
        full = [f"{names.get(p['key'], '')} {p['name']}".strip() for p in pages]
        self.assertEqual(len(full), len(set(full)))
        shown = [n for n, p in zip(full, pages) if p["key"] in names]
        self.assertGreaterEqual(len(shown), 5)
        for n in shown:
            self.assertLessEqual(render.serp_width(n), 60, n)


if __name__ == "__main__":
    unittest.main()
