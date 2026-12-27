"""용어 페이지의 '실제 지적 사례'는 그 용어가 정말 나온 문장이어야 한다.

2026-12-24: 영문 약어를 글자 일부로 찾아 IQ 사례에 technique, TOC 사례에 protocol 문장이 실렸고,
오염관리전략(CCS) 사례에 용기·마개 시스템(CCS) 문장이 실려 있었다.
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))
import render  # noqa: E402

HIT = render._glossary_token_in


class TokenRuleTest(unittest.TestCase):
    def test_acronym_is_a_whole_word_with_the_same_case(self):
        for tok, bad in (("IQ", "무균조작(aseptic technique)이 미흡했다."), ("TOC", "시험계획서(protocol)가 없다."),
                         ("URS", "Protect yourself from viruses."), ("PQ", "불만 기록 PQC-21-001 은 개시되었다."),
                         ("CSA", "귀사는 DSCSA 요건을 지키지 않았다."), ("BE", "표시기재(labeling)가 없다."),
                         ("ANDA", "독립형(standalone) 설비")):
            self.assertFalse(HIT(bad, tok), (tok, bad))
        for tok, good in (("IQ", "설치 적격성평가(IQ)를 제출했다."), ("TOC", "총유기탄소(TOC) 측정"),
                          ("API", "모든 API를 시험하지 않았다."), ("SOP", "The SOPs were not followed."),
                          ("OQ", "적격성평가(IQ/OQ) 요건")):
            self.assertTrue(HIT(good, tok), (tok, good))

    def test_homonym_acronym_needs_the_term_name(self):
        ccs = {"term_ko": "오염관리전략", "term_en": "Contamination Control Strategy (CCS)"}
        names = render._glossary_term_names(ccs)
        self.assertFalse(HIT("용기·마개 시스템(CCS)의 효과성을 시험할 것.", "CCS", names))
        self.assertTrue(HIT("시설의 오염관리전략(CCS)이 미흡하다.", "CCS", names))
        self.assertTrue(HIT("The contamination control strategy (CCS) was incomplete.", "CCS", names))

    def test_words_keep_inflection_but_not_other_words(self):
        self.assertTrue(HIT("The line was decommissioned.", "Decommission"))
        self.assertFalse(HIT("hazardous drug 을 생산했다.", "Hazard"))
        self.assertFalse(HIT("any individual unspecified impurity", "Specified Impurity"))
        self.assertTrue(HIT('데이터를 "조작(falsified)"했다.', "falsif"))            # 사람이 정한 어간 q
        self.assertFalse(HIT("Qualified personnel did not", "qualified person", ["qualified person"]))

    def test_korean_compound_is_another_term(self):
        self.assertFalse(HIT("PPQ(공정성능적격성평가) 배치", "성능적격성평가"))
        self.assertFalse(HIT("오염관리전략이 미흡하다.", "관리전략"))
        self.assertFalse(HIT("위탁 제3자가 사용하는 절차", "자가 사용"))
        self.assertFalse(HIT("비멸균 제형", "멸균"))
        self.assertTrue(HIT("귀사의 성능적격성평가는", "성능적격성평가"))

    def test_parenthesis_that_fixes_the_meaning_is_not_stripped(self):
        self.assertEqual(render._glossary_ko_heads({"term_ko": "책임자(responsible person)"}), ["책임자(responsible person)"])
        self.assertEqual(render._glossary_ko_heads({"term_ko": "중요공정변수(CPP)"}), ["중요공정변수"])
        self.assertEqual(render._glossary_ko_heads({"term_ko": "회수 등급 (Class I·II·III)"}), ["회수 등급 (Class I·II·III)"])
        self.assertNotIn("Korea", render.glossary_case_probes({"term_ko": "영업자 회수", "term_en": "Recall by the Business Operator (Korea)"}))


class PickRuleTest(unittest.TestCase):
    """인용 고르기 — 업체 이름이 든 문장은 빼고, 같은 기관 두 건보다 다른 기관 인용을 먼저 쓴다."""

    def test_sentences_naming_any_firm_are_not_quoted(self):
        firms = ["Acme Cord Bank LLC dba Acme Cell Bank", "Advanced Inc.", "Novo &amp; Sons Ltd.", "(주)가나다라제약"]
        named = render._glossary_firm_matcher([{"firm_name": f} for f in firms])
        for text in ("귀사들, 즉 Acme Cord Bank LLC(이하 귀사)", "Acme Cell Bank가 만든 제품", "ACME CORD BANK 시설",
                     "Advanced의 회신", "Novo & Sons 의 시험", "및 가나다라제약 제1공장"):
            self.assertTrue(named(text), text)
        for text in ("an advanced cell bank system", "세포은행(cell bank) 관리", "NonAdvanced", ""):
            self.assertFalse(named(text), text)

        body = "품질시스템이 문서화된 감독 없이 운영되어 일탈 조사와 시정조치가 누락되고 {}번 현장 배치가 출하된 것이 확인되었습니다."
        rows = [("Acme Cord Bank LLC dba Acme Cell Bank", ""), ("Other Co.", "Acme Cell Bank 의 "), ("Third Co.", "")]
        docs = {"documents": [
            {"document_id": f"d{i}", "slug": f"d{i}", "agency": "FDA", "source": "483", "firm_name": firm,
             "published_date": f"2026-02-0{i}", "findings": [{"finding_id": f"f{i}", "text_ko": pre + body.format(i)}]}
            for i, (firm, pre) in enumerate(rows, 1)]}
        term = {"id": "qs", "term_ko": "품질시스템", "term_en": "Quality System"}
        got = render.build_glossary_case_excerpts([term], docs, {"qs": {"q": "품질시스템", "findings": 3}})["qs"]
        self.assertEqual({c["finding_id"] for c in got}, {"f1", "f3"})      # f2 는 다른 문서의 업체를 적었다

    def test_other_agency_quote_goes_to_the_term_that_would_repeat_one(self):
        def c(fid, agency):
            return {"finding_id": fid, "quote": "q" + fid, "agency": agency}
        m1, m2, e1, e2 = c("m1", "MFDS"), c("m2", "MFDS"), c("e1", "EMA"), c("e2", "EMA")
        f1, h1 = c("f1", "FDA"), c("h1", "HC")

        def run(owner, owner_pool, first=None):
            picked = {"owner": list(owner), "t": [m1, m2]}
            render._glossary_spread_agencies(picked, {"owner": owner_pool, "t": [m1, m2, e1]}, first or {})
            ids = [r["finding_id"] for rows in picked.values() for r in rows]
            self.assertEqual(len(ids), len(set(ids)), "한 지적이 두 용어에 실렸다")
            return [[r["finding_id"] for r in picked[k]] for k in ("owner", "t")]
        self.assertEqual(run([f1, e1], [f1, e1, e2]), [["f1", "e2"], ["m1", "e1"]])       # 같은 기관 다음 후보로 바꾼다
        self.assertEqual(run([f1, e1, h1], [f1, e1, h1]), [["f1", "h1"], ["m1", "e1"]])   # 내줘도 최소 건수가 남는다
        self.assertEqual(run([f1, e1], [f1, e1]), [["f1", "e1"], ["m1", "m2"]])           # 내주면 모자란다 — 그대로
        self.assertEqual(run([f1, e1, h1], [f1, e1, h1], {"owner": ["e1"]})[1], ["m1", "m2"])   # 사람이 앞세운 인용


class RealDataTest(unittest.TestCase):
    """커밋된 사전·지적 데이터 전부에서 실제로 뽑히는 문장을 본다."""
    @classmethod
    def setUpClass(cls):
        cls.terms = render.load_glossary()
        docs = json.loads((ROOT / "web/data/findings_docs.json").read_text(encoding="utf-8"))
        cls.picked = render.build_glossary_case_excerpts(cls.terms, docs, render.load_glossary_cases())

    def test_every_english_token_stands_as_a_word(self):
        n = 0
        for tid, rows in self.picked.items():
            for c in rows:
                if c["token"].isascii():
                    n += 1
                    self.assertRegex(c["quote"], r"(?i)(?<![A-Za-z0-9])" + re.escape(c["token"]), tid)
        self.assertGreater(n, 50)

    def test_ccs_page_talks_about_contamination_control(self):
        rows = self.picked["contamination-control-strategy"]
        self.assertGreaterEqual(len(rows), 2)
        for c in rows:
            self.assertIn("오염관리전략", c["quote"].replace(" ", ""))

    def test_curated_quotes_name_real_terms_and_findings(self):
        """사람이 정한 인용 목록 — 없는 용어·지적을 가리키지 않고, 뺀 문장은 그 용어에 실리지 않는다."""
        docs = json.loads((ROOT / "web/data/findings_docs.json").read_text(encoding="utf-8"))["documents"]
        ids = {f["finding_id"] for d in docs for f in d["findings"]}
        cur = render.load_glossary_case_curation()
        self.assertTrue(cur["drop"] and cur["first"])
        for kind, by_term in cur.items():
            self.assertEqual(set(by_term) - {t["id"] for t in self.terms}, set(), kind)
        for tid, drop in cur["drop"].items():
            self.assertFalse(set(drop) & set(cur["first"].get(tid) or ()), tid)
            self.assertFalse(set(drop) & {c["finding_id"] for c in self.picked.get(tid) or ()}, tid)
        listed = [i for m in cur.values() for v in m.values() for i in v]
        self.assertGreater(len(set(listed) & ids), len(set(listed)) * 0.8)    # 지적 자료가 갱신돼 몇 건 빠지는 것은 괜찮다

    def test_star_drop_shows_no_quote(self):
        self.assertTrue([t for t, v in render.load_glossary_case_curation()["drop"].items() if v == ["*"]])
        self.assertNotIn("range", {t for t, v in self.picked.items() if v})

    def test_korean_lookalikes_are_not_the_term(self):
        self.assertFalse(HIT("시약의 사용기한 설정 근거를 마련할 것.", "용기"))
        self.assertTrue(HIT("의약품 용기와 마개를 시험하지 않았다.", "용기"))
        for s in ("준수를 보장하기 위해 책임을 진다.", "품질을 위해 관리한다."):
            self.assertFalse(HIT(s, "위해"), s)
        self.assertTrue(HIT("환자에게 위해가 될 수 있다.", "위해"))

    def test_performance_qualification_is_not_ppq(self):
        self.assertFalse(HIT("Timelines for completed process performance qualification.", "Performance Qualification"))
        self.assertTrue(HIT("Performance Qualification validation was not completed.", "Performance Qualification"))

    def test_homonym_list_covers_acronyms_with_another_korean_name(self):
        """'한글(약어)' 표기가 다른 뜻으로 쓰인 것이 확인된 약어는 목록에서 빠지면 안 된다."""
        docs = json.loads((ROOT / "web/data/findings_docs.json").read_text(encoding="utf-8"))["documents"]
        text = "\n".join(f.get("text_ko") or "" for d in docs for f in d["findings"])
        for acronym, other in (("CCS", "마개 시스템"), ("PM", "모니터링"), ("SPF", "차단지수"), ("VMP", "동물용 의약품")):
            self.assertIn(f"{other}({acronym}", text)
            self.assertIn(acronym, render._GLOSSARY_HOMONYM_ACRONYMS)


if __name__ == "__main__":
    unittest.main()
