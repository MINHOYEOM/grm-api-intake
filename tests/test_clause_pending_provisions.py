"""부칙 단서로 시행 시점이 다른 조항 — 식약처 고시 제2026-89호 별표 11 7.6(2026-12-23).

부칙(국가법령정보센터 admRulSeq=2100000289860, 2026-12-23 대조)
  제1조 단서: 별표 11 제7호의 7.6 개정규정은 "고시 후 6개월이 경과한 날부터" 시행.
  제2조: 그 개정규정은 이 고시 시행 이후 임상시험계획 승인을 신청해 승인받은 임상시험의 의약품부터 적용.
같은 부칙에 다른 단서는 없다(제1조 단서 1개·제2조 적용례 1개). 라이브 화면은 별표 전체를 "시행 2026. 12. 18."로만
적고 7.6 화면에는 시행 시점 안내가 없었다 — 조항 화면·문서 목차에 부칙 문구 그대로와 이전 판 7.7 본문을 싣는다.
날짜는 계산하지 않고, 어느 판이 누구에게 적용되는지도 판정하지 않는다(부칙 제1조·제2조를 함께 보라고만 적는다).
적용례(제2조)가 있어 시행일이 지나도 항목을 지우지 않는다."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
sys.path.insert(0, str(ROOT))

import clause_text_page as ct  # noqa: E402

DATA = ROOT / "web" / "data"
ADDENDA_1 = ("제1조(시행일) 이 고시는 고시한 날부터 시행한다. 다만, 별표 11 제7호의 7.6의 개정규정은 "
             "고시 후 6개월이 경과한 날부터 시행한다.")
ADDENDA_2 = ("제2조(임상시험용의약품 표시기재에 관한 적용례) 별표 11 제7호의 7.6의 개정규정은 이 고시 시행 이후 "
             "식품의약품안전처장에게 임상시험계획 승인을 신청하여 승인을 받은 임상시험에 사용되는 의약품부터 적용한다.")


def _sha(text: str) -> str:
    import clause_text_collect as m
    return m._sha(text)


class PendingDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = ct.load_pending()
        cls.mfds = json.loads((DATA / "clauses" / "mfds_gmp.json").read_text(encoding="utf-8"))

    def test_only_the_one_proviso_of_notice_2026_89(self):
        # 제2026-89호 부칙의 단서는 7.6 하나뿐(2026-12-23 공식 화면 대조). 늘면 부칙 원문부터 다시 본다.
        got = [(i["source"], i["doc"], i["number"]) for i in self.items if "제2026-89호" in i["notice"]]
        self.assertEqual(got, [("mfds_gmp", "byl11", "7.6")])

    def test_addenda_verbatim_and_no_computed_date(self):
        it = self.items[0]
        self.assertEqual(it["addenda"], [ADDENDA_1, ADDENDA_2])
        self.assertIn("admRulSeq=2100000289860", it["addenda_url"])
        self.assertFalse(re.search(r"20\d\d\s*[.-]\s*\d", " ".join(it["addenda"])), "부칙 문구에 계산한 날짜를 섞지 않는다")

    def test_target_clause_is_the_current_labelling_clause(self):
        c = [c for c in self.mfds["clauses"] if c["doc"] == "byl11" and c["number"] == "7.6"]
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["title"], "표시기재")
        doc = next(d for d in self.mfds["docs"] if d["key"] == "byl11")
        self.assertIn("제2026-89호", doc["version"])

    def test_application_rule_items_are_kept_after_effective_date(self):
        # 제2조 적용례: 시행일 뒤에도 그 전에 신청한 임상시험의 의약품은 개정 7.6 적용 대상이 아닐 수 있다 → 지우지 않는다.
        for it in self.items:
            if any("적용례" in a for a in it["addenda"]):
                self.assertIn("지우지 않는다", it.get("keep_after_effective") or "", it["number"])
        raw = (DATA / "clause_pending_provisions.json").read_text(encoding="utf-8")
        self.assertIn("적용례(부칙 제2조 등)가 있는 항목은 시행일이 지나도 지우지 않는다", raw)
        self.assertNotIn("시행 뒤 항목을 지운다", raw)

    def test_prior_text_checked_against_the_official_file(self):
        pr = self.items[0]["prior"]
        self.assertIn("law.go.kr/LSW/flDownload.do?flSeq=147684507", pr["official_url"])
        self.assertRegex(pr["official_sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("공식 별표 11(제2024-87호) PDF 와 대조", pr["official_check"])

    def test_prior_text_is_whole_and_hash_matches(self):
        pr = self.items[0]["prior"]
        self.assertEqual((pr["number"], pr["title"]), ("7.7", "표시기재"))
        self.assertIn("제2024-87호", pr["notice"])
        self.assertEqual(_sha(pr["text"]), pr["sha"])        # 저장소에 실렸던 이전 판 그대로(자르지 않음)
        self.assertEqual(len(pr["text"]), 2988)
        self.assertTrue(pr["text"].rstrip().endswith("적절히 수행하고 문서화하여야 한다."))


class PendingViewTest(unittest.TestCase):
    def test_attached_to_clause_and_doc_in_korean_tree_only(self):
        v = ct.build(ct.load_sources())
        d = v["index"][("mfds_gmp", "byl11")]
        self.assertEqual([p["number"] for p in d["pending"]], ["7.6"])
        c = next(c for c in d["clauses"] if c["number"] == "7.6")
        self.assertEqual(c["pending"]["href"], "clauses/mfds-gmp/byl11/7-6/")
        self.assertEqual(len(c["pending"]["prior_paras"]), 32)
        self.assertTrue(all(x["pending"] is None for x in d["clauses"] if x["number"] != "7.6"))
        en = ct.build(ct.for_lang(ct.load_sources(), "en"))
        self.assertNotIn(("mfds_gmp", "byl11"), en["index"])     # 영문 트리는 식약처 고시를 싣지 않는다

    def test_missing_target_clause_fails_loudly(self):
        v = ct.build(ct.load_sources())
        bad = [{"source": "mfds_gmp", "doc": "byl11", "number": "99.9", "addenda": [], "notice": ""}]
        with self.assertRaises(ValueError):
            ct._attach_pending(v["index"], bad)


class PendingRenderTest(unittest.TestCase):
    """조항 화면(부칙 문구·시행 전 이전 판 본문)과 문서 목차(시행 시점 줄·목차 표시)."""

    @classmethod
    def setUpClass(cls):
        import render
        cls.env = render._make_env("ko")
        v = ct.build(ct.load_sources())
        cls.doc = v["index"][("mfds_gmp", "byl11")]

    def test_clause_block_shows_addenda_and_prior_text(self):
        p = self.doc["pending"][0]
        html = self.env.get_template("partials/clause_pending.html").render(p=p, rel_root="../../../../")
        self.assertIn("이 조항은 시행 시점이 다릅니다", html)
        self.assertIn("고시 후 6개월이 경과한 날부터 시행한다.", html)
        self.assertIn("승인을 받은 임상시험에 사용되는 의약품부터 적용한다.", html)
        self.assertIn("이전 판 7.7 표시기재 본문 보기", html)
        self.assertIn("어느 판이 적용되는지는 위 부칙 제1조·제2조를 함께 보세요.", html)
        for judged in ("시행 전 기준", "시행 전까지", "고시일이 아니라", "적용됩니다."):
            self.assertNotIn(judged, html)        # 어느 판이 적용되는지 우리가 판정하지 않는다
        self.assertIn("어린이의 손이 닿지 않는 곳에 보관한다.", html)       # 이전 판 본문 중간
        self.assertIn("적절히 수행하고 문서화하여야 한다.", html)            # 이전 판 본문 끝
        # 이전 판은 '조항 원문' 상자 모양(.ct-text·항 번호·깊이 들여쓰기) — 글자는 그대로
        self.assertIn('class="ct-text ct-prior-text"', html)
        self.assertIn('<p class="ct-p d1 has-lab"><span class="ct-lab">가.</span>', html)
        self.assertIn('<p class="ct-p d2 has-lab"><span class="ct-lab">1)</span>', html)
        self.assertNotIn("data-find-block", html)

    def test_clause_page_includes_the_block(self):
        src = (ROOT / "web" / "templates" / "clause_text.html").read_text(encoding="utf-8")
        self.assertIn('{%- if clause.pending %}{% with p=clause.pending %}{% include "partials/clause_pending.html" %}', src)

    def test_doc_page_line_and_toc_tag(self):
        html = self.env.get_template("clauses_doc.html").render(
            doc=self.doc, rel_root="../../../", lang="ko", guideline_links=[], page_title="x", description="x")
        flat = re.sub(r"\s+", " ", html)
        self.assertIn("7.6 표시기재 — 부칙에 따라 시행 시점이 다릅니다. 별표 11 제7호의 7.6의 개정규정은 "
                      "고시 후 6개월이 경과한 날부터 시행한다.", flat)
        self.assertIn('class="ct-pending-a" href="../../../clauses/mfds-gmp/byl11/7-6/">시행 시점·적용 대상 보기', flat)
        self.assertEqual(flat.count("시행 시점 다름"), 1)


if __name__ == "__main__":
    unittest.main()
