"""EU GMP·ICH 조항 인용 매처 + 구글 noindex 판정 연동 가드 (2026-11-27).

정밀도 우선: 문서 이름과 조항 번호가 함께 적힌 표기만 잇고, 애매하면 잇지 않는다.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "web"))

import clause_text_page as ctp  # noqa: E402

POSITIVE = [
    ("per EU GMP Chapter 5, 5.21 was not met", [("eu_gmp", "ch5", "5.21")]),
    ("EU GMP Part I, Chapter 4 paragraph 4.1 requires", [("eu_gmp", "ch4", "4.1")]),
    ("EudraLex Vol. 4 Part I Chapter 1: 1.4 (vi)", [("eu_gmp", "ch1", "1.4")]),
    ("not compliant with Annex 1 of the EU GMP, 4.20", [("eu_gmp", "annex1", "4.20")]),
    ("Annex 1 §8.123 states", [("eu_gmp", "annex1", "8.123")]),
    ("ICH Q7 section 6.5 requires", [("ich", "q7", "6.5")]),
    ("ICH Q10 paragraph 3.2.1 is vague", []),  # 세 단계 번호는 잇지 않는다
]
# 오연결 0 — 실제 지적에서 뽑은 문서 단위 표기·번호가 우연히 붙은 표기
NEGATIVE = [
    "Annex 1 of the EU GMP does not comply",
    "fail to meet the limits set out in Annex 1 of the EU GMP.",
    "e.g. Annex1 gap assessment and the contamination control strategy",
    "FDA considers the expectations outlined in ICH Q7 when determining",
    "ICH Q10 Pharmaceutical Quality System at https://www.fda.gov/media/71553/download",
    "EU GMP Chapter 5 3.2",          # 장과 번호가 어긋남 + 구분자 없음
    "EU GMP Chapter 5, 3.2",         # 장 5 인데 번호는 3.x
    "Annex 10 4.2",                  # Annex 1 이 아님
    "Annex 1 5.2 mg",                # 구분자 없는 숫자
    "ICH Q7A 5.1",
    "ICH Q9 4.1",                    # Q9 는 일부러 제외(R1 개정으로 번호가 갈린다)
    "Part II EU GMP guidelines 3.1",
    "",
]


class MatcherTest(unittest.TestCase):
    def test_positive(self):
        for text, want in POSITIVE:
            self.assertEqual(ctp.eu_ich_clause_refs(text), want, text)

    def test_negative_no_mislink(self):
        for text in NEGATIVE:
            self.assertEqual(ctp.eu_ich_clause_refs(text), [], text)


class CitingWiringTest(unittest.TestCase):
    def setUp(self):
        self.view = ctp.build(ctp.load_sources())

    def _docs(self, text, n=1):
        return [{"document_id": f"d{i}", "slug": f"d{i}", "agency": "X", "published_date": "2026-01-01",
                 "findings": [{"finding_id": f"f{i}", "text_orig": text, "text_ko": text}]}
                for i in range(n)]

    def test_cited_clause_gets_block_and_leaves_bare(self):
        text = "The site did not comply with EU GMP Chapter 5, 5.21 on cross-contamination."
        out = ctp.citing_findings(self._docs(text), self.view, lambda f: f["text_orig"])
        c = ctp._find(self.view, "eu_gmp", "ch5", "5.21")
        self.assertIn(c["href"], out)
        self.assertEqual(out[c["href"]]["documents"], 1)
        # 같은 판정 함수: 인용이 있으면 bare 가 아니다
        d = self.view["index"][("eu_gmp", "ch5")]
        n = out[c["href"]]["documents"]
        self.assertTrue(ctp.has_grm_addition(n, None, ""))
        self.assertNotEqual(ctp.google_noindex_reason(d, c, "en", n, bare=not ctp.has_grm_addition(n, None, "")), "bare")
        self.assertEqual(ctp.google_noindex_reason(d, c, "en", 0, bare=not ctp.has_grm_addition(0, None, "")) in ("bare", "short"), True)

    def test_nonexistent_clause_not_linked(self):
        out = ctp.citing_findings(self._docs("EU GMP Chapter 5, 5.999 x"), self.view, lambda f: f["text_orig"])
        self.assertEqual(out, {})

    def test_document_level_mention_not_linked(self):
        out = ctp.citing_findings(self._docs("Annex 1 of the EU GMP was not implemented"), self.view,
                                  lambda f: f["text_orig"])
        self.assertEqual(out, {})


if __name__ == "__main__":
    unittest.main()


class KeyTermsAndTopicTest(unittest.TestCase):
    """[조항 덧붙임 2026-11-27] 핵심 용어(3개 미만이면 비움) · 같은 주제 지적(고정 표만) · 같은 판정 함수."""

    @classmethod
    def setUpClass(cls):
        import json
        src = ctp.load_sources()
        cls.view = ctp.build(src)
        # 영문 트리는 MFDS(국문 원문) 원천을 뺀 뷰로 판정한다(render 의 clause_text_view_en 과 같다).
        cls.view_en = ctp.build(ctp.for_lang(src, "en"))
        gp = pathlib.Path(__file__).resolve().parent.parent / "web" / "data" / "glossary.json"
        cls.gloss = json.loads(gp.read_text(encoding="utf-8"))

    def test_min_terms_rule(self):
        out = ctp.key_terms_by_href(self.view, self.gloss, "en")
        self.assertTrue(out)
        for href, rows in out.items():
            self.assertGreaterEqual(len(rows), ctp.KEY_TERMS_MIN, href)
            self.assertLessEqual(len(rows), ctp.KEY_TERMS_MAX, href)
            for r in rows:
                self.assertTrue(r["gist"], (href, r["id"]))

    def test_common_phrase_is_not_a_cleanroom_state(self):
        """'포장 작업 시'는 보통 말이다. 청정실 운영 상태('비 작업 시'·'작업 시')로 잇지 않는다."""
        out = ctp._key_term_hits(self.view, self.gloss, "ko")
        got = {h for h, found in out if "cleanroom-occupancy-state" in found and "/mfds-gmp/" in h}
        # 9.3 은 한계기준 표의 머리칸이 '비 작업 시'·'작업 시'다(2026-12-23 표가 본문 제자리로 돌아오면서 잡힘).
        self.assertEqual(got, {f"clauses/mfds-gmp/byl1/{n}/" for n in ("4", "4-2", "8-12", "9-3")})
        for text, reject in (("모든 포장 작업 시 구획", True), ("표시 작업 시(예: 튜브)", True),
                             ("“작업 시” 상태는", False), ("작업 시 상태에서", False),
                             ("비 작업 시 및 작업 시에", False), ("공정관리 시", False)):
            i = text.find("작업 시")
            s0, e0 = (i, i + 4) if i >= 0 else (0, 4)
            self.assertIs(ctp.common_phrase_reject(text, s0, e0), reject, text)

    def test_material_extract_is_not_an_extractable(self):
        """'알러젠 추출물'·'생약 추출물'은 원료 이름이다. 용기 평가 용어(추출물·침출물)로 잇지 않는다."""
        out = ctp._key_term_hits(self.view, self.gloss, "ko")
        got = {h for h, found in out if "extractables-leachables" in found and "/mfds-gmp/" in h}
        self.assertEqual(got, {f"clauses/mfds-gmp/{n}/" for n in ("byl1/8-15", "byl1/11", "byl2-2/6-2")})
        for text, reject in (("변형 알러젠 추출물(예: 알레고이드)", True), ("침출물 및 추출물", False),
                             ("“추출물(Extractables)”이란", False)):
            i = text.find("추출물", 0)
            self.assertIs(ctp.common_phrase_reject(text, i, i + 3), reject, text)

    def test_common_terms_not_counted(self):
        out = ctp.key_terms_by_href(self.view, self.gloss, "en")
        ids = {r["id"] for rows in out.values() for r in rows}
        self.assertNotIn("quality", {i.lower() for i in ids})

    def test_common_terms_are_a_fixed_list_not_a_moving_ratio(self):
        """[12-21] 원천을 더해도 기존 조항의 핵심 용어가 바뀌지 않는다 — 흔한 용어는 고정 목록이라서.

        한 원천을 통째로 뺀 뷰와 전체 뷰에서, 남은 조항의 핵심 용어가 같아야 한다(종전 비율 규칙에선 FDA 가이던스
        3건 추가로 'contamination' 이 흔한 용어로 넘어가 다른 원천 영문 조항 27장이 핵심 용어를 잃었다)."""
        import copy
        part = copy.copy(self.view_en)
        part["sources"] = [sv for sv in self.view_en["sources"] if sv["key"] != "fda_guidance"]
        self.assertLess(len(part["sources"]), len(self.view_en["sources"]))
        # 영문만 본다(국문 고정 목록은 비어 있어 같은 성질이 자명하다 — 시험 시간을 아낀다).
        full = ctp.key_terms_by_href(self.view_en, self.gloss, "en")
        sub = ctp.key_terms_by_href(part, self.gloss, "en")
        kept = {h: v for h, v in full.items() if h in {c["href"] for _, c in ctp.pages(part)}}
        self.assertTrue(sub)
        self.assertEqual(sub, kept)

    def test_no_unlisted_term_is_very_common(self):
        """흔한 용어 목록 밖 용어가 조항의 COMMON_TERM_GUARD_RATIO 를 넘으면 멈춘다 — 목록에 넣을지 사람이 정한다."""
        for lang, view in (("en", self.view_en), ("ko", self.view)):
            self.assertEqual(ctp.common_term_overflow(view, self.gloss, lang), [], lang)
        self.assertTrue(set(ctp.COMMON_TERMS["en"]) <= {t["id"] for t in self.gloss})

    def test_pages_dropped_by_fda_guidance_keep_key_terms(self):
        """[12-21] FDA 가이던스 3건 추가 때 핵심 용어를 잃고 구글 sitemap 에서 빠졌던 영문 조항(27장 중 셋)이
        핵심 용어를 갖는다. 'contamination' 을 흔한 용어에 넣거나 비율 규칙으로 되돌리면 다시 빠진다."""
        out = ctp.key_terms_by_href(self.view_en, self.gloss, "en")
        for href in ("clauses/cfr21/211/211-46/", "clauses/cfr21/211/211-80/", "clauses/cfr21/600/600-10/"):
            self.assertIn(href, out)

    def test_term_ids_filter(self):
        out = ctp.key_terms_by_href(self.view, self.gloss, "en", term_ids={"nonexistent"})
        self.assertEqual(out, {})

    def test_topic_table_is_fixed_and_unmapped_is_empty(self):
        self.assertEqual(ctp.topic_labels("eu_gmp", "ch8", "8.5"), ["불만/회수"])
        self.assertEqual(ctp.topic_labels("eu_gmp", "annex1", "9.3"), ["환경모니터링"])
        self.assertEqual(ctp.topic_labels("eu_gmp", "annex1", "1"), [])        # 범위 — 비움
        self.assertEqual(ctp.topic_labels("eu_gmp", "ch9", "9.1"), [])         # 표에 없음
        self.assertEqual(ctp.topic_labels("ich", "q9", "4.1"), [])
        self.assertEqual(ctp.topic_labels("mfds_gmp", "rule", "제4조"), [])

    def test_topic_cases_deterministic_distinct_firms(self):
        docs = [{"document_id": f"d{i}", "slug": f"d{i}", "agency": "X", "firm_name": f"F{i}",
                 "published_date": "2026-01-0%d" % (i % 9 + 1),
                 "findings": [{"finding_id": f"f{i}", "category_label_ko": "불만/회수", "text_orig": f"Complaint {i}."}]}
                for i in range(10)]
        a = ctp.topic_cases_by_href(docs, self.view, lambda f: f["text_orig"])
        b = ctp.topic_cases_by_href(docs, self.view, lambda f: f["text_orig"])
        self.assertEqual(a, b)
        href = ctp._find(self.view, "eu_gmp", "ch8", "8.5")["href"]
        self.assertEqual(len(a[href]), ctp.TOPIC_CASES_N)
        self.assertEqual(len({r["firm_name"] for r in a[href]}), ctp.TOPIC_CASES_N)
        self.assertNotIn(ctp._find(self.view, "eu_gmp", "ch9", "9.1")["href"], a)

    def test_topic_cases_need_n(self):
        docs = [{"document_id": "d", "slug": "d", "firm_name": "F", "findings": [
            {"finding_id": "f", "category_label_ko": "불만/회수", "text_orig": "x"}]}]
        self.assertEqual(ctp.topic_cases_by_href(docs, self.view, lambda f: f["text_orig"]), {})

    # [시안 1 2026-12-20] 기관별 한 건(EU 맨 앞) · 긴 보고서는 화면에서만 발췌 · 저장값 무절단
    def _agency_docs(self):
        long_eu = ("Several critical deficiencies were raised during the inspection. " * 12
                   + "The complaint handling system did not trend repeated customer complaints. "
                   + "Further deficiencies concerned the warehouse. " * 6)
        rows = [("EMA", "EuFirm", long_eu), ("HC", "CaFirm", "Complaint records were incomplete."),
                ("FDA", "UsFirm1", "Complaint files lacked investigation."),
                ("FDA", "UsFirm2", "Complaint trending was not done."),
                ("MFDS", "KrFirm", "Complaint log missing.")]
        return [{"document_id": f"d{i}", "slug": f"d{i}", "agency": a, "firm_name": fn,
                 "published_date": f"2026-01-0{i + 1}",
                 "findings": [{"finding_id": f"f{i}", "category_label_ko": "불만/회수", "text_orig": t}]}
                for i, (a, fn, t) in enumerate(rows)], long_eu

    def test_topic_cases_one_per_agency_eu_first(self):
        docs, long_eu = self._agency_docs()
        out = ctp.topic_cases_by_href(docs, self.view, lambda f: f["text_orig"])
        href = ctp._find(self.view, "eu_gmp", "ch8", "8.5")["href"]
        ags = [r["agency"] for r in out[href]]
        self.assertEqual(ags, ["EMA", "HC", "MFDS", "FDA"])   # 기관마다 한 건, 고정 순서
        eu = out[href][0]
        self.assertEqual(eu["body"], long_eu.strip())          # 저장값은 그대로(자르지 않는다)
        ex = eu["excerpt"]
        self.assertIsNotNone(ex)
        self.assertEqual(ex["hit"].lower(), "complaint")
        joined = ex["before"] + ex["hit"] + ex["after"]
        self.assertIn(joined, long_eu)                         # 발췌는 원문의 연속 구간(글자 무변형)
        self.assertLessEqual(len(joined), ctp.TOPIC_EXCERPT_MAX)
        self.assertEqual((ex["pre"], ex["post"]), ("…", "…"))
        for r in out[href][1:]:
            self.assertIsNone(r["excerpt"])                    # 짧은 지적은 전문

    def test_topic_long_without_keyword_is_not_forced(self):
        docs, _ = self._agency_docs()
        docs[0]["findings"][0]["text_orig"] = "Unrelated warehouse deficiency text. " * 40
        out = ctp.topic_cases_by_href(docs, self.view, lambda f: f["text_orig"])
        href = ctp._find(self.view, "eu_gmp", "ch8", "8.5")["href"]
        self.assertNotIn("EMA", [r["agency"] for r in out[href]])

    def test_blocks_lift_bare_via_same_function(self):
        self.assertTrue(ctp.has_grm_addition(0, None, "", [{"id": "a"}], None))
        self.assertTrue(ctp.has_grm_addition(0, None, "", None, [{"b": 1}]))
        self.assertFalse(ctp.has_grm_addition(0, None, "", None, None))
        self.assertFalse(ctp.has_grm_addition(0, None, ""))                    # 종전 호출 불변
        d = self.view["index"][("eu_gmp", "ch8")]
        c = ctp._find(self.view, "eu_gmp", "ch8", "8.5")
        long_c = dict(c, chars=999)
        self.assertEqual(ctp.google_noindex_reason(d, long_c, "en", 0, bare=True), "bare")
        self.assertEqual(ctp.google_noindex_reason(
            d, long_c, "en", 0, bare=not ctp.has_grm_addition(0, None, "", None, [1])), "en_verbatim")
        # [구글 회복] 영문은 GRM 영문 산문(핵심 용어)이 있어야 색인 대상으로 돌아온다
        # [2026-12-22] 기대값 변경: 핵심 용어만으로는 부족 — 직접 인용 문서가 GOOGLE_MIN_CITED_DOCS 건 이상이어야 한다
        # (용어사전 풀이가 여러 조항에 반복돼 원문 재게시와 구별되지 않았다. clause_text_page.EN_KEY_TERMS_NEED_CITES)
        self.assertEqual(ctp.google_noindex_reason(
            d, long_c, "en", 0, bare=False, grm_prose=True), "en_verbatim")
        self.assertEqual(ctp.google_noindex_reason(
            d, long_c, "en", ctp.GOOGLE_MIN_CITED_DOCS, bare=False, grm_prose=True), "")
