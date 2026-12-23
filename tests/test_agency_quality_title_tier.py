#!/usr/bin/env python3
"""식약처·EMA·WHO 품질 문서가 제목만으로 Tier 2 에 오르는지 본다.

① 낱말마다 걸리는 예·안 걸리는 예 ② Tier 1 이던 306건 앞뒤 대조(오르는 것 22, 경계·'아님'은 0)
③ 수집기 경로 ④ 저장된 문서가 저절로 후보로 되돌아오지 않는다
"""
from __future__ import annotations

import json
import sys
import unittest
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_intake as ci  # noqa: E402
import collect_mfds as mfds  # noqa: E402
import raw_body_followup as rbf  # noqa: E402
from grm_taxonomy import (  # noqa: E402
    AGENCY_QUALITY_TITLE_PATTERNS, agency_quality_title, compute_document_relevance)

# [기관, 문서번호, 날짜, 종류, 저장된 관련도, 사람 판정, 제목] — 2026-05-15~12-22 저장분 중 Tier 1 전수
# 판정: up=올린다 · now=다른 규칙으로 이미 오른다 · edge=경계(이번에 안 올린다) · no=아님
CORPUS = json.loads((ROOT / "tests/fixtures/agency_tier1_titles_2026_05_15.json").read_text(encoding="utf-8"))
AGENCIES = (ci.SOURCE_EMA, ci.SOURCE_WHO, ci.SOURCE_MFDS)
# (기관, 낱말): (걸리는 제목, 걸리면 안 되는 제목)
EXAMPLES = {
    ("EMA", "gmp_mra"): ("Questions and answers on the Mutual Recognition Agreement between the EU and the US",
                         "Contact points for mutual recognition (MRP) and decentralised procedures"),
    ("EMA", "api"): ("Report on the International Active Pharmaceutical Ingredient Inspection Programme",
                     "Inactive ingredients in the product information"),
    ("EMA", "falsified"): ("Guidance for wholesalers in identifying products at risk of falsification",
                           "Guidance for wholesalers on submission dates"),
    ("WHO", "impurity"): ("Updated nitrosamines contamination policy",
                          "Active Pharmaceutical Ingredient (API) Prequalified"),
    ("MFDS", "quality_document"): ("합성 펩타이드 의약품 품질 가이드라인", "의약품 품목 갱신 가이드라인"),
    ("MFDS", "quality_and_safety"): ("유전자재조합의약품의 품질 안전성 및 유효성 평가 가이드라인",
                                     "의약품 안전성·유효성 심사 사례집"),
    ("MFDS", "test_standard"): ("「생물학적제제 기준 및 시험방법」 일부개정고시(안) 행정예고",
                                "의약품동등성시험 가이드라인"),
    ("MFDS", "potency_assay"): ("단클론항체의약품의 역가시험법 개발 시 고려사항", "비교용출시험 사례집"),
    ("MFDS", "cell_bank"): ("세포치료제 세포은행 평가 가이드라인", "줄기세포치료제 종양원성 평가 가이드라인"),
    ("MFDS", "starting_material"): ("사람 및 동물 유래 원료물질 관리 가이드라인",
                                    "「바이오의약품 원료물질 및 원료의약품의 수입절차 특례 등에 관한 규정」 제정고시안"),
    ("MFDS", "manufacturing_site"): ("생균치료제 제조시설 운영 관리 지침", "의약품 심사자문단 구성 및 운영"),
    ("MFDS", "manufacturing_method"): ("한약(생약)제제 제조방법 기재 요령", "의약품의 점자표시 등에 대한 가이드라인"),
}
SKIPPED = [
    ("MFDS", "의약외품 반창고의 기준 및 시험방법 작성을 위한 가이드라인"),
    ("MFDS", "동물용 의약품 품질 가이드라인"),
    ("MFDS", "의약품 품질심사 업무절차"),
    ("MFDS", "의약품 품질자료 처리 절차"),
    ("MFDS", "의약품 품질심사 검토서 작성 요령"),
    ("MFDS", "의약품 품질심사 수수료 안내"),
    ("EMA", "Active pharmaceutical ingredients used in veterinary medicinal products"),
    ("EMA", ""),
]


def tier(source: str, kind: str, title: str) -> str:
    """지금 수집기가 새 문서에 매기는 등급(본문 없이 제목만)."""
    if source == ci.SOURCE_MFDS:
        return mfds._mfds_tier(kind, mfds._mfds_relevance(title, ""), title, "")
    relevance = compute_document_relevance(title)
    if source == ci.SOURCE_WHO and relevance == "Pending":
        relevance = "Possible"
    return ci.compute_signal_tier(source, kind, relevance, "N/A", title, "")


def tier_without_rule(source: str, kind: str, title: str) -> str:
    with mock.patch.object(ci, "agency_quality_title", return_value=False), \
            mock.patch.object(mfds, "agency_quality_title", return_value=False):
        return tier(source, kind, title)


class AgencyQualityTitleTest(unittest.TestCase):
    def test_each_word_has_a_hit_and_a_miss(self):
        self.assertEqual(set(EXAMPLES), {(s, n) for s, p in AGENCY_QUALITY_TITLE_PATTERNS.items() for n in p})
        for (source, name), (hit, miss) in EXAMPLES.items():
            with self.subTest(f"{source}/{name}"):
                self.assertEqual([n for n, p in AGENCY_QUALITY_TITLE_PATTERNS[source].items() if p.search(hit)],
                                 [name])
                self.assertTrue(agency_quality_title(source, hit))
                self.assertFalse(agency_quality_title(source, miss))

    def test_titles_that_must_not_rise(self):
        for source, title in SKIPPED:
            self.assertFalse(agency_quality_title(source, title), title)
        self.assertFalse(agency_quality_title(ci.SOURCE_MHRA, EXAMPLES[("EMA", "falsified")][0]))

    def test_corpus_before_and_after(self):
        self.assertEqual(len(CORPUS), 306)
        rose = Counter()
        for source, doc, _date, kind, _rel, verdict, title in CORPUS:
            if source not in AGENCIES:
                continue
            before, after = tier_without_rule(source, kind, title), tier(source, kind, title)
            with self.subTest(doc, title=title):
                if verdict == "up":
                    self.assertEqual((before, after), ("Tier 1", "Tier 2"))
                    rose[source] += 1
                else:   # 경계·아님·이미 오르는 것은 이 규칙으로 달라지지 않는다
                    self.assertEqual(after, before)
        self.assertEqual(rose, {ci.SOURCE_MFDS: 17, ci.SOURCE_EMA: 4, ci.SOURCE_WHO: 1})

    def test_never_lowers_and_keeps_excluded_domains(self):
        title = EXAMPLES[("EMA", "falsified")][0]
        self.assertEqual(ci.compute_signal_tier(ci.SOURCE_EMA, "news", "Unrelated", "N/A", title), "Tier 1")
        self.assertEqual(ci.compute_signal_tier(ci.SOURCE_EMA, "news", "Pending", "N/A", title), "Tier 2")
        # 제목이 아니라 본문에만 있으면 오르지 않는다
        self.assertEqual(ci.compute_signal_tier(ci.SOURCE_EMA, "news", "Pending", "N/A", "Notice", title), "Tier 1")
        kind, good = "guidance-industry", "합성 펩타이드 의약품 품질 가이드라인"
        self.assertEqual(mfds._mfds_tier(kind, "Possible", good, ""), "Tier 2")
        self.assertEqual(mfds._mfds_tier(kind, "Pending", good, ""), "Tier 1")
        self.assertEqual(mfds._mfds_tier(kind, "Possible", "화장품 품질 가이드라인", ""), "Tier 1")
        self.assertEqual(mfds._mfds_tier(mfds.TYPE_SAFETY_LETTER, "Possible", good, ""), "Tier 3")

    def test_reason_is_recorded(self):
        with mock.patch.object(ci, "record_tier_decision") as rec:
            ci.compute_signal_tier(ci.SOURCE_WHO, "who-news", "Possible", "N/A", EXAMPLES[("WHO", "impurity")][0])
        self.assertEqual((rec.call_args[0][0].tier, rec.call_args[0][0].reason), ("Tier 2", "agency_quality_title"))

    def test_stored_documents_do_not_come_back(self):
        for source, doc, day, kind, rel, verdict, title in CORPUS:
            if verdict != "up" or source not in AGENCIES:
                continue
            item = ci.IntakeItem(source=source, document_id=doc, date_iso=day, headline=title, official_url="",
                                 type_or_class=kind, body="", api_query="", qa_relevance=rel, osd_relevance="N/A",
                                 source_type="", signal_tier=tier(source, kind, title), raw_payload={})
            queue: list = []
            got = ci.insert_items([item], datetime(2026, 12, 24, tzinfo=timezone.utc), {f"{source}::{doc}"},
                                  False, queue_new_items=queue, queue_on_store=True)
            self.assertEqual((got, queue), ((0, 1, 0), []), doc)
            self.assertIsNone(rbf.reclassified_row_json(source, {"title": title}, {"signal_tier": "Tier 1"}))


if __name__ == "__main__":
    unittest.main()
