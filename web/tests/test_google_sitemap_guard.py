#!/usr/bin/env python3
"""구글용 sitemap.xml 재발 방지 게이트 (2026-12-08 구글 품질 대응).

구글이 사이트 단위로 "얇은 자동 생성 페이지가 대부분"이라 판정하는 일을 되풀이하지 않도록,
구글용 sitemap.xml 에 들어가는 페이지 유형을 **등록제**로 막는다.

  1. 등록되지 않은 새 페이지 유형이 구글 sitemap 에 나타나면 실패한다.
  2. 대량 유형(임계 초과)은 품질 규칙(googlebot noindex 판정 함수)이 연결돼 있어야 하고,
     그 규칙이 실제로 sitemap.xml 에서 일부를 빼고 있어야 한다(sitemap-full.xml 보다 적다).
  3. 유형별·전체 URL 수에 상한이 있다 — 상한을 올리는 변경은 이 파일 diff 로 눈에 띈다.

입력은 골든(web/tests/golden/sitemap*.expected.xml) — test_render 가 빌드 결과와 같음을 보장한다.
상한은 의도적으로 넉넉하지 않다. 정당한 증가면 이 표를 같이 고친다(그 PR 에서 품질 규칙도 확인).
"""
from __future__ import annotations

import pathlib
import re
import sys
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
import clause_text_page  # noqa: E402
import render  # noqa: E402

GOLDEN = pathlib.Path(__file__).resolve().parent / "golden"
LOC = re.compile(r"<loc>https?://[^/]+/([^<]*)</loc>")

#: 이 수를 넘는 유형은 "대량"이다 — 반드시 품질 규칙을 가져야 한다.
BULK_THRESHOLD = 100
#: 품질 규칙 없이 등록하는 유형의 상한(대량으로 몰래 키우지 못하게).
UNRULED_MAX = 300
#: 구글 sitemap 전체 URL 상한(급증 방지). 올리려면 이유를 PR 에 쓴다.
TOTAL_MAX = 7300

# 규칙 "curated" = 사람이 쓴 정본(용어사전·자료실 등)이라 상한만 둔다.
# (유형 이름, 경로 정규식(언어 접두 `en/` 제거 뒤), 품질 규칙 "(모듈, 함수)" 또는 None, 언어 합산 상한)
TYPES: list[tuple[str, str, "tuple[object, str] | str | None", int]] = [
    ("doc", r"findings/doc/[^/]+/", (render, "google_noindex_doc_page"), 4300),
    ("firm", r"findings/firm/[^/]+/", (render, "google_noindex_firm_page"), 900),
    ("clause_text", r"clauses/[^/]+/(?:[^/]+/)?[^/]+/", (clause_text_page, "google_noindex_reason"), 1400),  # 12-20 FDA·MHRA 가이던스 4종 조항(구글 sitemap 957→1123장) 추가로 1100→1250
    # 12-21 FDA 가이던스 3건(품질 시스템·무균 공정·품질 계약) 조항 페이지 183장(국문 69·영문 114) 추가, 다른 원천 영문 27장은
    # 'risk' 가 흔함 기준(영문 조항의 12%)을 넘어 핵심 용어 3개 미만이 돼 빠짐 → 1123→1279장. 품질 규칙은 그대로, 상한만 1250→1400.
    ("doc_year_index", r"findings/docs/[^/]+/[^/]+/", None, 120),
    # [문서 유형 목록 2026-12-16] FDA 483·경고서한 유형 색인 + 유형×연도(언어 합산 약 40장). 연도 문서 목록과 같은 성격.
    ("doc_type_index", r"findings/type/[^/]+/(?:[^/]+/)?", None, 60),
    ("facet_combo", r"findings/c/[^/]+/(?:[^/]+/)?", None, 250),
    # [식약처 조항 2026-12-16] 식약처 GMP 별표 1·1의2 호 페이지 중 지적 10건 이상 28장(국문 전용) 추가로 130→180.
    # 품질 규칙은 지적 10건 미만 googlebot noindex·구글 sitemap 제외(clause_google_noindex, 기준 그대로).
    # [식약처 실사 지적 460건 공개 2026-12-30] 별표 1·1의2 호 10장이 지적 10건을 넘겨 171→181장 → 상한 200. 품질 규칙(10건)은 그대로.
    ("facet_clause", r"findings/clause/[^/]+/", (render, "clause_google_noindex"), 200),
    ("facet_country", r"findings/country/[^/]+/", None, 70),
    ("facet_agency", r"findings/agency/[^/]+/", None, 30),
    ("facet_examples", r"findings/examples/[^/]+/", None, 20),
    ("facet_citations", r"findings/citations/[^/]+/", None, 10),
    # [용어사전 확대 2026-12-16] 271→344어(언어 합산 688장). 사람이 쓴 정본이라 상한만 올린다.
    # [같은 날 2차] 가이드라인(식약처 별표·ICH·EU GMP) 정의 용어 편입으로 403어(806장) → 상한 1000(약 500어).
    #   0건 카드도 린트 ZERO_CASE_SOURCE 가 공식 원문 출처를 요구하므로 얇은 자동 페이지가 아니다.
    ("glossary_term", r"glossary/[^/]+/", "curated", 1000),
    ("inspection_notes", r"inspection-notes/[^/]+/", "curated", 120),
    # [월간 주제 모음 2026-12-11] 영어 전용 월간 모음 — 주제 색인 + 임계(필터 뒤 10건) 넘은 달 1장. 달마다 1장씩 늘어
    # 상한 60 은 약 4년치다. 품질 규칙은 선택 함수 자체(임계 미만 달은 페이지·색인에 없다).
    ("monthly_topic", r"topics/[^/]+/(?:[^/]+/)?", None, 60),
    ("library_item", r"library/[^/]+/", "curated", 40),
    ("brief", r"briefs/[^/]+/", None, 300),
    # 목록·도구·소개 등 단일 고정 페이지(깊이 1~2): 한 유형으로 묶고 개수만 막는다.
    ("static_single", r"(?:findings/)?[a-z0-9-]*/?", None, 120),
]


def _paths(name: str) -> list[str]:
    text = (GOLDEN / name).read_text(encoding="utf-8")
    return [p[3:] if p.startswith("en/") else p for p in LOC.findall(text)]


def _classify(path: str) -> str | None:
    for name, pattern, _rule, _cap in TYPES:
        if re.fullmatch(pattern, path):
            return name
    return None


class GoogleSitemapGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.google = _paths("sitemap.expected.xml")
        cls.full = _paths("sitemap_full.expected.xml")

    def _counts(self, paths):
        counts: dict[str, int] = {}
        for p in paths:
            name = _classify(p)
            counts[name] = counts.get(name, 0) + 1
        return counts

    def test_every_url_belongs_to_a_registered_type(self):
        unknown = sorted({p for p in self.google if _classify(p) is None})
        self.assertEqual(
            unknown[:10], [],
            "등록되지 않은 페이지 유형이 구글용 sitemap.xml 에 들어갔다. 품질 규칙(googlebot noindex 판정)을 "
            "연결하고 render._mark_google_noindex 로 sitemap 에서 뺄 수 있게 한 뒤 TYPES 에 등록하라.")

    def test_bulk_types_have_a_quality_rule_that_actually_excludes(self):
        g, f = self._counts(self.google), self._counts(self.full)
        for name, _pat, rule, cap in TYPES:
            n = g.get(name, 0)
            if n > BULK_THRESHOLD or f.get(name, 0) > BULK_THRESHOLD:
                if name in ("static_single",):
                    continue
                if rule == "curated":
                    continue
                if rule is None:
                    self.assertLessEqual(n, UNRULED_MAX, f"{name}: 품질 규칙 없는 대량 유형")
                else:
                    mod, fn = rule
                    self.assertTrue(callable(getattr(mod, fn, None)), f"{name}: 규칙 함수 {fn} 없음")
                    self.assertLess(n, f.get(name, 0), f"{name}: 규칙이 sitemap 에서 아무것도 빼지 않는다")

    def test_per_type_and_total_caps(self):
        g = self._counts(self.google)
        for name, _pat, _rule, cap in TYPES:
            self.assertLessEqual(g.get(name, 0), cap, f"{name} 가 상한 {cap} 초과 — 급증 점검")
        self.assertLessEqual(len(self.google), TOTAL_MAX, "구글용 sitemap 전체 URL 급증")

    def test_en_verbatim_trees_are_out_of_the_google_sitemap(self):
        """[구글 회복 2026-12-11 조치 1] 영문 문서·업체는 구글 sitemap.xml 에 0건, 영문 조항은 GRM 영문 산문(핵심 용어)이
        있는 것만 남는다(sitemap-full.xml 에는 전부). GRM 이 쓴 영문 면(월간 주제·용어사전·사례 모음)은 그대로 남는다."""
        g = LOC.findall((GOLDEN / "sitemap.expected.xml").read_text(encoding="utf-8"))
        f = LOC.findall((GOLDEN / "sitemap_full.expected.xml").read_text(encoding="utf-8"))
        en = lambda xs, pat: [x for x in xs if x.startswith("en/") and re.fullmatch(pat, x[3:])]
        allow = {f"en/findings/doc/{s}/" for s in render.load_en_search_demand()}   # K1 허용목록(상한 50)만 열려 있다
        self.assertEqual([x for x in en(g, r"findings/doc/[^/]+/") if x not in allow], [])
        self.assertEqual(en(g, r"findings/firm/[^/]+/"), [])
        self.assertGreater(len(en(f, r"findings/doc/[^/]+/")), 0)   # 전체 목록(IndexNow)에는 있다
        self.assertGreater(len(en(f, r"findings/firm/[^/]+/")), 0)
        clause = r"clauses/[^/]+/(?:[^/]+/)?[^/]+/"
        self.assertLess(len(en(g, clause)), len(en(f, clause)))
        # 유지되는 영문 면
        self.assertTrue(en(g, r"topics/[^/]+/(?:[^/]+/)?"), "영문 월간 주제 모음이 구글 sitemap 에서 빠졌다")
        self.assertTrue(en(g, r"glossary/[^/]+/"))
        self.assertTrue(en(g, r"findings/clause/[^/]+/"))

    def test_ko_trees_are_not_swept_up_by_the_en_rule(self):
        """영문 규칙이 국문 트리를 같이 쓸어내지 않는다 — 국문 문서·업체는 구글 sitemap 에 남아 있다."""
        g = LOC.findall((GOLDEN / "sitemap.expected.xml").read_text(encoding="utf-8"))
        self.assertTrue([x for x in g if re.fullmatch(r"findings/doc/[^/]+/", x)])
        self.assertTrue([x for x in g if re.fullmatch(r"findings/firm/[^/]+/", x)])

    def test_monthly_topic_count_bounded_by_rolling_window(self):
        import monthly_topics_page
        n = self._counts(self.google).get("monthly_topic", 0)
        self.assertLessEqual(n, len(monthly_topics_page.TOPICS) * (monthly_topics_page.WINDOW_MONTHS + 1))
        self.assertLessEqual(monthly_topics_page.WINDOW_MONTHS + 1, 60)   # 상한 60 은 올리지 않는다

    def test_google_is_subset_without_duplicates(self):
        # 언어 접두를 뗀 뒤라 ko/en 이 겹친다 — 접두 포함 원본으로 중복만 본다.
        raw = LOC.findall((GOLDEN / "sitemap.expected.xml").read_text(encoding="utf-8"))
        self.assertEqual(len(raw), len(set(raw)))
        self.assertTrue(set(self.google) <= set(self.full))


if __name__ == "__main__":
    unittest.main()
