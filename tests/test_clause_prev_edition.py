"""조항 화면 '바뀐 내용'·'이전 판 보기'(2026-12-25) — 자료와 현재 본문의 정합, 문단 짝 빠짐없음, 무절단, 화면(네트워크 0)."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
import clause_prev_edition as pe  # noqa: E402
import clause_text_page as ct  # noqa: E402

DATA = ROOT / "web" / "data"
CLAUSES = {}
for _f in ("cfr21", "mfds_gmp", "eu_gmp"):
    for _c in json.loads((DATA / "clauses" / f"{_f}.json").read_text(encoding="utf-8"))["clauses"]:
        CLAUSES[(_f, _c["doc"], _c["number"])] = _c
ITEMS = pe.load()


def _plain(html: str) -> str:
    import html as h
    return h.unescape(re.sub(r"<[^>]+>", "", html))


class DataTest(unittest.TestCase):
    def test_every_item_matches_the_current_text(self):
        """본문이 다시 개정되면 여기서 알린다 — 그때까지 화면은 그 조항의 비교를 그리지 않는다."""
        self.assertGreaterEqual(len(ITEMS), 50)
        for key, it in ITEMS.items():
            self.assertIn(key, CLAUSES)
            self.assertEqual(it["sha"], CLAUSES[key]["sha"], key)
            self.assertEqual(pe.text_sha(CLAUSES[key]["text"]), it["sha"], key)

    def test_pairs_cover_every_paragraph(self):
        """짝에 안 들어간 문단은 두 판이 같은 말이어야 한다 — 놓친 변화가 없게."""
        for key, it in ITEMS.items():
            if not it["pairs"]:
                continue
            old = pe.paras(it["prior"]["text"]) + pe.paras((it["prior"].get("also") or {}).get("text", ""))
            now = pe.paras(CLAUSES[key]["text"])
            b = {i for x, _ in it["pairs"] for i in x}
            a = {i for _, x in it["pairs"] for i in x}
            rest_old = [old[i] for i in range(len(old)) if i not in b]
            rest_now = [now[i] for i in range(len(now)) if i not in a]
            self.assertEqual(len(rest_old), len(rest_now), key)
            for x, y in zip(rest_old, rest_now):
                self.assertTrue(pe.same_wording(x, y), (key, x[:60], y[:60]))

    def test_annex11_renumbering(self):
        moved = {k[2]: i["prior"]["number"] for k, i in ITEMS.items() if k[1] == "byl11" and i["kind"] == "이동"}
        self.assertEqual(moved, {"3.1": "6.3", "6.3": "6.4", "6.4": "6.5", "6.5": "6.6", "7.5": "7.6", "12.3": "13", "13": "2"})
        self.assertEqual({k[2] for k, i in ITEMS.items() if k[1] == "byl11" and i["kind"] == "신설"}, {"2", "10"})
        self.assertEqual(ITEMS[("mfds_gmp", "byl11", "6.4")]["prior"]["also"]["number"], "7.5")

    def test_early_ecfr_reflection_is_not_shown(self):
        """2024-02-02 에 잘못 반영됐다가 되돌아간 4.2·4.4 는 2026-02-02 시행분만 담는다."""
        for n in ("4.2", "4.4"):
            self.assertEqual(ITEMS[("cfr21", "4", n)]["effective"], "2026-02-02")

    def test_english_line_where_there_is_an_english_page(self):
        for key, it in ITEMS.items():
            self.assertTrue(it["summary_ko"], key)
            if key[0] != "mfds_gmp":
                self.assertTrue(it["summary_en"] and not re.search(r"[가-힣]", it["summary_en"]), key)


class ViewTest(unittest.TestCase):
    def test_revised_again_hides_the_comparison(self):
        it = ITEMS[("cfr21", "211", "211.94")]
        self.assertIsNone(pe.view(it, "0" * 16, "x", "ko"))
        self.assertIsNone(pe.view(None, "", "", "ko"))

    def test_marks_keep_the_text_verbatim(self):
        for key, it in ITEMS.items():
            v = pe.view(it, it["sha"], CLAUSES[key]["text"], "ko")
            self.assertIsNotNone(v, key)
            old = pe.paras((it["prior"] or {}).get("text", "")) + pe.paras(((it["prior"] or {}).get("also") or {}).get("text", ""))
            for r in v["pairs"]:
                for p in _plain(str(r["before"])).split("\n\n"):
                    self.assertTrue(not p or p in old, (key, p[:80]))
                for p in _plain(str(r["after"])).split("\n\n"):
                    self.assertTrue(not p or p in CLAUSES[key]["text"], (key, p[:80]))
            if it["prior"]:
                self.assertTrue(v["pairs"] or v["full"], key)

    def test_wording_only_paragraphs_are_not_listed(self):
        it = ITEMS[("mfds_gmp", "byl11", "13")]
        v = pe.view(it, it["sha"], CLAUSES[("mfds_gmp", "byl11", "13")]["text"], "ko")
        self.assertFalse([r for r in v["pairs"] if "대조약(Comparator" in str(r["before"])])
        self.assertTrue([r for r in v["pairs"] if "캠페인 생산" in str(r["after"]) and not r["before"]])

    def test_mark(self):
        b, a = pe.mark("in parts 211, 225, and <226>", "in parts 211, 213, 225, and <226>")
        self.assertEqual(str(a), "in parts 211, <ins>213,</ins> 225, and &lt;226&gt;")
        self.assertEqual(str(b), "in parts 211, 225, and &lt;226&gt;")
        b, a = pe.mark("가. 기록을 보관하여야 한다.", "다. 기록을 5년 보관해야 한다.")
        self.assertEqual((str(b), str(a)), ("가. 기록을 보관하여야 한다.", "다. 기록을 <ins>5년</ins> 보관해야 한다."))


class RenderTest(unittest.TestCase):
    def _html(self, src: str, doc: str, num: str, lang: str = "ko") -> str:
        import render
        v = ct.build(ct.for_lang(ct.load_sources(), lang))
        d = v["index"][(src, doc)]
        c = next(c for c in d["clauses"] if c["number"] == num)
        return render._make_env(lang).get_template("partials/clause_prev_edition.html").render(doc=d, clause=c, lang=lang)

    def test_korean_block(self):
        h = self._html("mfds_gmp", "byl11", "6.4")
        self.assertIn("바뀐 내용", h)
        self.assertIn("<details>", h)
        self.assertNotIn("<details open", h)
        self.assertIn("6.5 포장지시서", h)
        self.assertIn("7.5 무작위배정 코드", h)
        self.assertNotIn("data-find-block", h)

    def test_english_block_has_no_korean(self):
        for src, doc, num in (("cfr21", "211", "211.94"), ("eu_gmp", "annex19", "9.4")):
            h = self._html(src, doc, num, "en")
            self.assertIn("What changed", h)
            self.assertIn("Show the earlier edition", h)
            self.assertNotRegex(h.split("</style>")[1], r"[가-힣]")

    def test_unchanged_clause_draws_nothing(self):
        self.assertEqual(self._html("cfr21", "211", "211.22").strip(), "")

    def test_page_places_it_after_the_text(self):
        page = (ROOT / "web/templates/clause_text.html").read_text(encoding="utf-8")
        i = page.index('{% include "partials/clause_prev_edition.html" %}')
        self.assertLess(page.index("_('각주·출처 표기')"), i)
        self.assertLess(i, page.index("_('이 조항을 인용한 지적')"))


if __name__ == "__main__":
    unittest.main()
