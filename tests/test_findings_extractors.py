#!/usr/bin/env python3
"""FIND-1 M1d raw_signal -> findings extractor tests."""

from __future__ import annotations

import json
import os
import unittest

import findings_extractors as extractors
import grm_findings as gf
import source_text_policy


GOLDEN = os.path.join(os.path.dirname(__file__), "golden")


def _load_input(name: str) -> dict:
    with open(os.path.join(GOLDEN, f"{name}.input.json"), encoding="utf-8") as f:
        return json.load(f)


def _raw_signal(name: str) -> dict:
    fx = _load_input(name)
    return gf.raw_signal_from_row(fx["row"], fx["raw"])


def _hc_inspection_input() -> dict:
    """Health Canada 실사 리포트카드 입력(골든 파일 대신 인라인 -- 이 소스는 아직 수집기가
    없어 tests/golden 에 실측 fixture 를 둘 근거가 없다).

    값은 실측 리포트카드(insNumber=88818)의 관찰 2건 그대로다: 조항 태그(regulation)와 요약
    (summaryList 를 공백 1칸으로 합친 문자열)이 함께 온다.
    """
    return {
        "row": {
            "date": "2026-05-21",
            "document_id": "88818",
            "firm": "Sample Pharma Inc.",
            "headline": "Sample Pharma Inc. — Health Canada GMP inspection (88818)",
            "language": "EN",
            "official_url": "https://www.drug-inspections.canada.ca/gmp/",
            "site_country": "Canada",
            "source": "Health Canada Inspection",
            "type_or_class": "hc-inspection",
        },
        "raw": {
            "insNumber": "88818",
            "hc_inspection_observations": [
                {
                    "no": "1",
                    "regulation": "C.02.015 - Quality control department",
                    "summary": (
                        "The investigation, handling, and/or reporting of test results that "
                        "was out-of-specification was inadequate."
                    ),
                },
                {
                    "no": "2",
                    "regulation": "C.02.020 - Records",
                    "summary": (
                        "The controls were inadequate for creating, modifying, reviewing, "
                        "storing, and/or retrieving records."
                    ),
                },
            ],
        },
    }


def _hc_inspection_raw_signal() -> dict:
    fx = _hc_inspection_input()
    return gf.raw_signal_from_row(fx["row"], fx["raw"])


class FindingsExtractorsTest(unittest.TestCase):
    def assertValidFindings(self, findings: list[dict]) -> None:
        self.assertTrue(findings)
        for finding in findings:
            self.assertEqual(gf.validate_finding(finding), [])

    def test_wl_strong_violation_heading_is_anchored_at_start(self) -> None:
        self.assertTrue(extractors.wl_strong_violation_heading_present(
            "Failure to establish an adequate written quality unit procedure for batch release."
        ))
        self.assertTrue(extractors.wl_strong_violation_heading_present(
            " Your firm failed to establish a quality system that assures CGMP compliance."
        ))
        self.assertFalse(extractors.wl_strong_violation_heading_present(
            "We observed a failure to establish an adequate written procedure."
        ))

    def test_mfds_finding_signal_is_korean_specific(self) -> None:
        self.assertTrue(extractors.mfds_finding_signal_present(
            "\ud3c9\uac00 \uacb0\uacfc: \uc9c0\uc801(\ubcf4\uc644)\uc0ac\ud56d — "
            "\uc81c\uc870\uc2dc\uc124\uc744 \uc801\uc808\ud788 \uad00\ub9ac\ud560 \uac83"
        ))
        self.assertTrue(extractors.mfds_finding_signal_present(
            "\uc791\uc5c5\uc7a5 \uccad\uc18c \uad00\ub9ac\uac00 \ubbf8\ud761\ud558\uc5ec "
            "\ubcf4\uc644\uc644\ub8cc\uac00 \ud544\uc694\ud568"
        ))
        self.assertFalse(extractors.mfds_finding_signal_present(
            "\uc801\uc6a9 \ubc95\ub839\uc740 [\ubcc4\ud45c 1] \uc81c9\ud638\ub97c \ub530\ub978\ub2e4."
        ))

    def test_fda_483_observations_become_accepted_findings(self) -> None:
        raw_signal = _raw_signal("fda_483_observations")

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 2)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["agency"], "FDA")
        self.assertEqual(findings[0]["document_type"], "483")
        self.assertEqual(findings[0]["finding_text"], "There is a failure to thoroughly review any unexplained discrepancy.")
        self.assertEqual(findings[0]["category_code"], "deviation_capa")
        self.assertEqual(findings[0]["evidence_level"], "A")
        self.assertEqual(findings[0]["finding_language"], "EN")
        self.assertEqual(findings[0]["review_status"], "accepted")
        self.assertEqual(findings[0]["confidence"], 0.95)
        self.assertEqual(findings[0]["evidence_url"], "https://www.fda.gov/media/192439/download")
        # fixture 에 fda483_inspectors 키 자체가 없음 -- 기존 동작(빈 리스트) 불변.
        self.assertEqual(findings[0]["inspector_names"], [])
        self.assertEqual(findings[1]["inspector_names"], [])

        again = extractors.findings_from_raw_signal(raw_signal)
        self.assertEqual(
            [f["finding_id"] for f in findings],
            [f["finding_id"] for f in again],
        )

    def test_fda_483_inspector_names_are_shared_across_all_observations(self) -> None:
        # 실사관 명단은 483 PDF(raw_signal) 단위 사실 -- 같은 문서에서 나온 모든 finding 이
        # 동일한 리스트를 공유해야 한다(observation 개별 필드가 아님).
        fx = _load_input("fda_483_observations")
        raw = dict(fx["raw"])
        raw["fda483_inspectors"] = ["Jose F Velez", "Ivis L Negron"]
        raw_signal = gf.raw_signal_from_row(fx["row"], raw)

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 2)
        self.assertValidFindings(findings)
        for finding in findings:
            self.assertEqual(finding["inspector_names"], ["Jose F Velez", "Ivis L Negron"])

    def test_fda_483_inspector_names_normalization_is_defensive(self) -> None:
        cases = [
            (None, []),
            ("Jose F Velez", []),  # 문자열 자체(리스트 아님) -- 통째로 버림
            ({"a": 1}, []),  # dict -- 리스트 아님
            ([1, 2], []),  # 원소가 문자열이 아님
            (["", "  "], []),  # 빈 문자열·공백만 있는 원소는 버림
            (["  Jose  F   Velez  ", "Ivis L Negron"], ["Jose F Velez", "Ivis L Negron"]),  # 공백 정규화
            (["A"] * 20, ["A"] * 6),  # 최대 6개로 절단
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(extractors._inspector_names(value), expected)

    def test_fda_483_finding_id_is_invariant_to_inspector_names(self) -> None:
        # 회귀 핵심: inspector_names 는 finding_id 해시 입력(raw_signal_id/ordinal/
        # finding_text)에 포함되지 않는 non-key 필드다 -- 값이 있든 없든 finding_id 는
        # 동일해야 한다.
        fx = _load_input("fda_483_observations")
        raw_signal_no_inspectors = gf.raw_signal_from_row(fx["row"], dict(fx["raw"]))
        baseline = extractors.findings_from_raw_signal(raw_signal_no_inspectors)

        raw_with_inspectors = dict(fx["raw"])
        raw_with_inspectors["fda483_inspectors"] = ["Jose F Velez", "Ivis L Negron"]
        raw_signal_with_inspectors = gf.raw_signal_from_row(fx["row"], raw_with_inspectors)
        with_inspectors = extractors.findings_from_raw_signal(raw_signal_with_inspectors)

        self.assertEqual(len(baseline), len(with_inspectors))
        self.assertEqual(
            [f["finding_id"] for f in baseline],
            [f["finding_id"] for f in with_inspectors],
        )
        # 값 자체는 실제로 달라졌음을 함께 증명(해시만 우연히 같은 게 아님).
        self.assertEqual([f["inspector_names"] for f in baseline], [[], []])
        self.assertEqual(
            [f["inspector_names"] for f in with_inspectors],
            [["Jose F Velez", "Ivis L Negron"], ["Jose F Velez", "Ivis L Negron"]],
        )

    def test_eu_gmp_ncr_becomes_accepted_finding(self) -> None:
        raw_signal = _raw_signal("eu_gmp_ncr")

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)      # 1 NCR = 1 finding
        self.assertValidFindings(findings)
        f = findings[0]
        self.assertEqual(f["agency"], "EMA")
        self.assertEqual(f["evidence_level"], "A")
        self.assertEqual(f["review_status"], "accepted")
        self.assertEqual(f["finding_language"], "EN")
        self.assertEqual(f["firm_name"], "Laboratorios Eurisko S.L.")
        self.assertEqual(f["site_country"], "Spain")
        self.assertEqual(f["published_date"], "2026-07-13")
        # finding_text = 위반내용(Nature) + 당국조치(Action) 병기
        self.assertIn("critical and major deficiencies", f["finding_text"])
        self.assertIn("Action taken/proposed by the NCA", f["finding_text"])
        # evidence_url = 아카이브한 공식 Statement PDF(품질필터 통과)
        self.assertTrue(f["evidence_url"].endswith("/ncr/186339.pdf"))
        self.assertEqual(gf.evidence_url_quality_error(f["evidence_url"]), "")

        again = extractors.findings_from_raw_signal(raw_signal)
        self.assertEqual(
            [x["finding_id"] for x in findings],
            [x["finding_id"] for x in again],
        )

    def test_eu_gmp_ncr_additional_appended_after_action(self) -> None:
        fx = _load_input("eu_gmp_ncr")
        additional = " ".join(str(fx["raw"]["ncr_additional"]).split())
        self.assertTrue(additional)
        f = extractors.findings_from_raw_signal(
            gf.raw_signal_from_row(fx["row"], fx["raw"]))[0]
        self.assertTrue(f["finding_text"].endswith("\n\nAdditional information: " + additional))
        self.assertLess(f["finding_text"].index("Action taken/proposed by the NCA"),
                        f["finding_text"].index("Additional information:"))

    def test_eu_gmp_ncr_without_additional_is_unchanged(self) -> None:
        fx = _load_input("eu_gmp_ncr")
        for empty in ("", None, "   "):
            raw = dict(fx["raw"], ncr_additional=empty)
            f = extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], raw))[0]
            self.assertNotIn("Additional information", f["finding_text"])
            self.assertTrue(f["finding_text"].startswith(" ".join(str(raw["ncr_nature"]).split())))
        raw = dict(fx["raw"]); raw.pop("ncr_additional")
        self.assertEqual(
            extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], raw))[0]["finding_text"],
            extractors.findings_from_raw_signal(
                gf.raw_signal_from_row(fx["row"], dict(fx["raw"], ncr_additional="")))[0]["finding_text"])

    def test_eu_gmp_ncr_additional_does_not_change_category(self) -> None:
        fx = _load_input("eu_gmp_ncr")
        base = dict(fx["raw"], ncr_additional="")
        long_add = dict(fx["raw"], ncr_additional="Sterility assurance failure; data integrity; contamination. " * 20)
        a = extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], base))[0]
        b = extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], long_add))[0]
        self.assertEqual(a["category_code"], b["category_code"])
        self.assertNotEqual(a["finding_id"], b["finding_id"])

    def test_mhra_gmp_ncr_ignores_additional_key(self) -> None:
        fx = _load_input("mhra_gmp_ncr")
        a = extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], fx["raw"]))[0]
        b = extractors.findings_from_raw_signal(
            gf.raw_signal_from_row(fx["row"], dict(fx["raw"], ncr_additional="x extra")))[0]
        self.assertNotIn("Additional information", b["finding_text"])
        self.assertEqual(a["finding_text"], b["finding_text"])

    def test_eu_source_constant_matches_grm_common(self) -> None:
        import grm_common
        self.assertEqual(extractors.SOURCE_EU_GMP_NCR, grm_common.SOURCE_EU_GMP_NCR)

    def test_eu_gmp_ncr_without_nature_extracts_nothing(self) -> None:
        # 게이트 = ncr_nature. 없으면(수집 실패·구조변경) finding 0건(침묵 아님 — 상위에서 error).
        fx = _load_input("eu_gmp_ncr")
        fx["raw"].pop("ncr_nature", None)
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_mhra_gmp_ncr_becomes_accepted_finding(self) -> None:
        raw_signal = _raw_signal("mhra_gmp_ncr")

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)      # 1 NCR = 1 finding
        self.assertValidFindings(findings)
        f = findings[0]
        self.assertEqual(f["agency"], "MHRA")
        self.assertEqual(f["evidence_level"], "A")
        self.assertEqual(f["review_status"], "accepted")
        self.assertEqual(f["finding_language"], "EN")
        self.assertEqual(f["firm_name"], "Genovior Biotech Corporation")
        self.assertEqual(f["site_country"], "TAIWAN")
        self.assertEqual(f["published_date"], "2023-08-30")
        # [2026-12-29 · MHRA 이용 조건] 공개 글 = 우리가 쓴 요약(영문·국문). 위반내용·조치 원문은 싣지 않는다.
        self.assertNotIn("critical finding regarding sterility assurance", f["finding_text"])
        self.assertNotIn("Action taken/proposed by the NCA", f["finding_text"])
        self.assertIn("sterility assurance", f["finding_text"])
        self.assertTrue(f["finding_text_ko"].strip())
        self.assertEqual(f["translation_method"], "manual")
        self.assertFalse(source_text_policy.leaks(f["finding_text"]))
        # finding_id 는 원문 해시 그대로 — 이미 저장된 행과 같아야 한 문서가 두 행이 되지 않는다.
        nature = " ".join(str(_load_input("mhra_gmp_ncr")["raw"]["ncr_nature"]).split())
        action = " ".join(str(_load_input("mhra_gmp_ncr")["raw"]["ncr_action"]).split())
        old = gf.finding_from_raw_signal(
            raw_signal, finding_text=f"{nature}\n\nAction taken/proposed by the NCA: {action}", ordinal=1)
        self.assertEqual(f["finding_id"], old["finding_id"])
        # evidence_url = 세션 독립 상세 페이지(품질필터 통과)
        self.assertTrue(f["evidence_url"].endswith("/mhra/gmp/insp-gmp-5174718953344-0001-ncr"))
        self.assertEqual(gf.evidence_url_quality_error(f["evidence_url"]), "")

        again = extractors.findings_from_raw_signal(raw_signal)
        self.assertEqual(
            [x["finding_id"] for x in findings],
            [x["finding_id"] for x in again],
        )

    def test_mhra_gmp_ncr_without_nature_extracts_nothing(self) -> None:
        # 게이트 = ncr_nature. 없으면 finding 0건(침묵 아님 — 상위에서 error).
        fx = _load_input("mhra_gmp_ncr")
        fx["raw"].pop("ncr_nature", None)
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_hc_inspection_observations_become_accepted_findings(self) -> None:
        raw_signal = _hc_inspection_raw_signal()

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 2)      # 관찰 1개 = finding 1건
        self.assertValidFindings(findings)
        for finding in findings:
            # ★source 문자열은 불가침이다 -- raw_signal_id/finding_id 해시 입력이자
            # card_scaffold.resolve_kind 가 SOURCE_HC("Health Canada")면 type_or_class 를
            # 안 보고 hc-recall 로 단정하는 것을 피하는 값이다.
            self.assertEqual(finding["source"], "Health Canada Inspection")
            self.assertEqual(finding["agency"], "HC")
            self.assertEqual(finding["document_type"], "hc-inspection")
            self.assertEqual(finding["evidence_level"], "A")
            self.assertEqual(finding["confidence"], 0.9)
            self.assertEqual(finding["finding_language"], "EN")
            # 신규 소스는 자동승격 대상이 아니다 -- needs_review 로 만들면 영구 적체한다.
            self.assertEqual(finding["review_status"], "accepted")
            self.assertEqual(gf.evidence_url_quality_error(finding["evidence_url"]), "")
        self.assertEqual(findings[0]["firm_name"], "Sample Pharma Inc.")
        self.assertEqual(findings[0]["published_date"], "2026-05-21")

        again = extractors.findings_from_raw_signal(raw_signal)
        self.assertEqual(
            [f["finding_id"] for f in findings],
            [f["finding_id"] for f in again],
        )

    def test_hc_inspection_finding_text_is_verbatim_summary_only(self) -> None:
        # 조항(regulation)을 본문 앞에 붙이지 않는다: 원문 무결성 + 조항 제목 어휘가
        # 텍스트 분류기를 오염시키는 것을 막기 위해서다(조항은 raw_json 에 남는다).
        fx = _hc_inspection_input()
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])

        findings = extractors.findings_from_raw_signal(raw_signal)

        summaries = [obs["summary"] for obs in fx["raw"]["hc_inspection_observations"]]
        self.assertEqual([f["finding_text"] for f in findings], summaries)
        for finding in findings:
            self.assertNotIn("C.02.", finding["finding_text"])
            self.assertNotIn("Quality control department", finding["finding_text"])

    def test_hc_inspection_without_observations_extracts_nothing(self) -> None:
        # 게이트 = raw.hc_inspection_observations. 부재/빈 배열이면 0건(기존 관례).
        fx = _hc_inspection_input()
        fx["raw"].pop("hc_inspection_observations", None)
        self.assertEqual(
            extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], fx["raw"])),
            [],
        )

        fx = _hc_inspection_input()
        fx["raw"]["hc_inspection_observations"] = []
        self.assertEqual(
            extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], fx["raw"])),
            [],
        )

    def test_hc_inspection_no_deficiency_placeholder_is_not_a_finding(self) -> None:
        # 12-22: "No deficiencies were recorded." 는 지적이 아니라 '지적 없음' 표기다(공개 151행이 있었다).
        fx = _hc_inspection_input()
        fx["raw"]["hc_inspection_observations"] = [
            {"no": "1", "regulation": "C.02.000 - GMP Sections", "summary": "No deficiencies were recorded."},
        ]
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_hc_inspection_placeholder_next_to_real_observation_keeps_the_real_one(self) -> None:
        fx = _hc_inspection_input()
        fx["raw"]["hc_inspection_observations"].append(
            {"no": "3", "regulation": "C.02.000 - GMP Sections", "summary": "no deficiencies were recorded"})
        findings = extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], fx["raw"]))
        self.assertEqual(len(findings), 2)

    def test_hc_inspection_sentence_with_extra_text_is_still_a_finding(self) -> None:
        # 문장 전체가 표기일 때만 건너뛴다. 뒤에 내용이 붙으면 지적일 수 있다.
        fx = _hc_inspection_input()
        fx["raw"]["hc_inspection_observations"] = [
            {"no": "1", "regulation": "C.02.015 - Quality control department",
             "summary": "No deficiencies were recorded. However the sampling plan was inadequate."},
        ]
        findings = extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], fx["raw"]))
        self.assertEqual(len(findings), 1)

    def test_hc_inspection_summary_list_contract_break_is_absorbed(self) -> None:
        # 수집기 계약은 "summaryList 를 공백 1칸 join 한 문자열"이지만, 배열이 그대로 오면
        # _compact 는 "['a', 'b']" 라는 쓰레기 문자열을 만든다(건수는 정상이라 침묵 오염).
        # 같은 join 규칙으로 흡수하는지 검사한다.
        fx = _hc_inspection_input()
        fx["raw"]["hc_inspection_observations"] = [
            {
                "no": "1",
                "regulation": "C.02.020 - Records",
                "summary": ["The controls were inadequate.", "Records were not retrievable."],
            }
        ]
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(
            findings[0]["finding_text"],
            "The controls were inadequate. Records were not retrievable.",
        )

    def test_hc_inspection_evidence_url_prefers_document_level_raw_link(self) -> None:
        # 건별 리포트카드 링크가 raw 에 있으면 그것을, 없으면 raw_signal 레벨 링크로
        # degrade 한다(어느 경로든 사람이 열 수 있는 화면이어야 한다).
        fx = _hc_inspection_input()
        fx["raw"]["report_card_url"] = (
            "https://www.drug-inspections.canada.ca/gmp/#/inspection/88818"
        )
        with_link = extractors.findings_from_raw_signal(
            gf.raw_signal_from_row(fx["row"], fx["raw"]))
        self.assertEqual(
            with_link[0]["evidence_url"],
            "https://www.drug-inspections.canada.ca/gmp/#/inspection/88818",
        )

        fx = _hc_inspection_input()
        degraded = extractors.findings_from_raw_signal(
            gf.raw_signal_from_row(fx["row"], fx["raw"]))
        self.assertEqual(
            degraded[0]["evidence_url"], "https://www.drug-inspections.canada.ca/gmp/")

    def test_mfds_gmp_deficiency_table_becomes_accepted_findings(self) -> None:
        raw_signal = _raw_signal("gmp_inspection_periodic")

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 3)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["agency"], "MFDS")
        self.assertEqual(findings[0]["document_type"], "gmp-inspection")
        self.assertEqual(findings[0]["finding_text"], "시설장비 기타 [별표1] 2.1호 제품 교차오염 방지 제조시설 운영할 것")
        self.assertEqual(findings[0]["category_code"], "contamination_control")
        self.assertEqual(findings[0]["mfds_refs"], ["[별표1] 2.1호"])
        self.assertEqual(findings[0]["evidence_level"], "A")
        self.assertEqual(findings[0]["review_status"], "accepted")
        self.assertEqual(findings[0]["confidence"], 0.90)
        self.assertEqual(findings[0]["evidence_url"], "https://nedrug.mfds.go.kr/cmn/edms/down/1PyJBfLEtwC")

    def test_mfds_gmp_excerpt_fallback_enters_needs_review_queue(self) -> None:
        raw_signal = _raw_signal("gmp_inspection_biologic")

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["category_code"], "aseptic_sterility_assurance")
        self.assertEqual(findings[0]["evidence_level"], "B")
        self.assertEqual(findings[0]["finding_language"], "KO")
        self.assertEqual(findings[0]["review_status"], "needs_review")
        self.assertEqual(findings[0]["confidence"], 0.72)

    # ── MFDS GMP 실사 정형문 게이트 (2026-08-05 전량 실측 626문서 기반) ────────────
    # 옛 실사결과 PDF 는 지적 표의 헤더행이 표로 인식되지 않아 발췌 경로로 폴백하는데,
    # 그때 남는 게 표 헤더 + 결재란 부서명뿐인 경우가 많다(실측 128건 중 89건).
    # 서식은 지적사항이 아니다 — ★건수로는 절대 안 걸러진다(정상적인 1건으로 보인다).

    def test_gmp_excerpt_of_only_table_header_is_not_a_finding(self) -> None:
        fx = _load_input("gmp_inspection_biologic")
        fx["raw"].pop("gmp_deficiencies", None)
        fx["raw"]["attachment_deficiency_excerpt"] = (
            "지적(보완)사항 분류 : 분야 구분 근거 법령 지적(보완)사항 요약 한약정책과")
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_gmp_excerpt_of_only_vertical_department_stamp_is_not_a_finding(self) -> None:
        # 결재란 부서명은 세로쓰기라 한 글자씩 추출된다.
        fx = _load_input("gmp_inspection_biologic")
        fx["raw"].pop("gmp_deficiencies", None)
        fx["raw"]["attachment_deficiency_excerpt"] = (
            "평가 결과: 지적(보완)사항 요약 - 2 - 의 료 제 품 안 전 과")
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_gmp_excerpt_with_real_deficiency_survives_the_gate(self) -> None:
        # ★역방향 보호: 헤더·부서명이 붙어 있어도 실질 지적이 있으면 반드시 남는다
        # (라이브 117건 중 이 모양이 실제로 있다).
        fx = _load_input("gmp_inspection_biologic")
        fx["raw"].pop("gmp_deficiencies", None)
        fx["raw"]["attachment_deficiency_excerpt"] = (
            "평가 결과: 지적(보완)사항 있음 분야 구분 근거 법령 지적(보완)사항 요약 "
            "제조 기타 [별표 1의2] 제6.1호 제조기록서를 작업과 동시에 작성하지 않았음 "
            "보완완료 한 약 정 책 과")
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        findings = extractors.findings_from_raw_signal(raw_signal)
        self.assertEqual(len(findings), 1)
        self.assertIn("제조기록서를 작업과 동시에 작성하지 않았음", findings[0]["finding_text"])

    # ── MFDS 별표 인용의 흩어진 꼴 (2026-09-10 needs_review 13건 실측) ─────────────
    # 실사결과 PDF 텍스트 추출이 표 셀을 재배열하면 `[별표 1의2] 제11.1호` 가
    # `별표 의 [ 1 2] 11.1` 처럼 흩어진다. 정형만 알던 정규식은 mfds_refs 를 비웠고,
    # 자동승격(P-C)이 mfds_refs 를 요구해 그 지적은 영구 needs_review 였다.

    def test_mfds_refs_scattered_pdf_forms_are_normalized(self) -> None:
        cases = {
            "시설장비 기타 별표 [ 1] 9.3 제조설비에 대하여 청결을 유지할 것 보완완료":
                ["[별표 1] 제9.3호"],
            "시험실 기타 별표 의 [ 1 2] 11.1 시험에서 얻은 모든 기록을 보존할 것":
                ["[별표 1의2] 제11.1호"],
            "품질경영 기타 별표 의 제 호 [ 1 2] 2.1 데이터 완전성(DI) 정책문서 제출":
                ["[별표 1의2] 제2.1호"],
            "품질 중요 별표 제 호 [ 1] 6.3 주성분 미생물한도시험 관련 자료를 제출할 것":
                ["[별표 1] 제6.3호"],
            "시설장비 기타 [별표 1의 2] 제4호 나목 차압 관리 미흡":
                ["[별표 1의2] 제4호 나목"],
            "품질경영 기타 [별표 1의 2] 제 2.1호 데이터 완전성(DI) 정책문서 작성":
                ["[별표 1의2] 제2.1호"],
            # 조항 번호가 뒤따르지 않는 '별표 [ 1]' 만으로는 인용으로 보지 않는다.
            "근거 법령 별표 [ 1] 비고 보완완료": [],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(extractors._extract_mfds_refs(text), expected)

    def test_mfds_refs_scattered_forms_keep_order_and_dedupe(self) -> None:
        text = (
            "평가 결과지적보완사항 있음 시설장비 기타 별표 [ 1] 9.3 세척 절차를 검토할 것 보완완료 "
            "시설장비 기타 별표 [ 1] 2.1 저울의 점검항목 근거를 마련할 것 보완완료 "
            "제조 기타 별표 [ 1] 6.4 세척 방법 점검 절차를 마련할 것 보완완료 "
            "제조 기타 별표 [ 1] 6.4 모든 장비에 대하여 세척 밸리데이션을 실시할 것")
        self.assertEqual(
            extractors._extract_mfds_refs(text),
            ["[별표 1] 제9.3호", "[별표 1] 제2.1호", "[별표 1] 제6.4호"])

    def test_mfds_refs_canonical_form_output_is_unchanged(self) -> None:
        # 정형은 종전 출력 그대로다(라이브 mfds_refs 실측값과 동일) — 흩어진 꼴 지원이
        # 기존 저장값의 모양을 바꾸면 안 된다.
        # (정형 정규식은 종전부터 '.' 에서 끊는다 — 표 경로의 legal_basis 셀과 달리 발췌
        #  경로의 정형 인용은 '[별표1] 2' 로 저장돼 왔고, 이 수리는 그 모양을 건드리지 않는다.)
        self.assertEqual(
            extractors._extract_mfds_refs("시설장비 기타 [별표1] 2.1호 제품 교차오염 방지"),
            ["[별표1] 2"])
        self.assertEqual(
            extractors._extract_mfds_refs("[별표 1의2] 제6.1호 제조기록서를 작업과 동시에"),
            ["[별표 1의2] 제6"])
        self.assertEqual(
            extractors._extract_mfds_refs("품질 기타 [별표 1] 제14호 나목 작업원이 맡은 업무를"),
            ["[별표 1] 제14호 나목"])

    def test_gmp_excerpt_with_scattered_refs_now_reaches_auto_promotion(self) -> None:
        # ★닫힌 고리: 발췌 폴백 → mfds_refs 채워짐 → P-C(자동승격) 가 accepted 를 낸다.
        # 09-10 이전에는 mfds_refs=[] 라 review_verdict 가 None(영구 needs_review)이었다.
        import findings_review_promote_service as promote

        fx = _load_input("gmp_inspection_biologic")
        fx["raw"].pop("gmp_deficiencies", None)
        fx["raw"]["attachment_deficiency_excerpt"] = (
            "평가 결과지적보완사항 있음 분야1) 구분2) 근거 법령 지적보완사항 요약 ( ) 3) 비고 "
            "시설장비 기타 별표 [ 1] 9.3 제조설비에 대하여 청결 을 유지할 수 있도록 세 척 절차 및 "
            "세척 후 점 검 방법을 검토하여 적 절히 관리할 것 보완완료 "
            "제조 기타 별표 [ 1] 6.4 세척 방법에 대하여 주 기적으로 점검하는 절차 를 마련할 것 "
            "보완완료 의 료 제 품 안 전 과")
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        findings = extractors.findings_from_raw_signal(raw_signal)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["review_status"], "needs_review")
        self.assertEqual(findings[0]["mfds_refs"], ["[별표 1] 제9.3호", "[별표 1] 제6.4호"])
        row = {
            "finding_id": findings[0]["finding_id"],
            "finding_text": findings[0]["finding_text"],
            "cfr_refs": [],
            "mfds_refs": findings[0]["mfds_refs"],
            "source": "MFDS",
            "review_status": "needs_review",
        }
        self.assertEqual(promote.review_verdict(row, enable_reject=False), "accepted")

    def test_gmp_table_row_with_empty_cells_is_skipped(self) -> None:
        # 표에서 왔다는 사실이 내용을 보장하지 않는다(실측: summary 가 'b' / '-' 인 1글자
        # finding 2건). 같은 실질내용 기준을 표 경로에도 적용한다.
        fx = _load_input("gmp_inspection_periodic")
        fx["raw"]["gmp_deficiencies"] = [
            {"area": "", "severity": "", "legal_basis": "", "summary": "b"},
            {"area": "", "severity": "", "legal_basis": "", "summary": "-"},
            {"area": "시험실", "severity": "중요", "legal_basis": "[별표 1] 7.1",
             "summary": "품질에 관한 기록은 사실대로 작성할 것"},
        ]
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        findings = extractors.findings_from_raw_signal(raw_signal)
        self.assertEqual(len(findings), 1)
        self.assertIn("사실대로 작성할 것", findings[0]["finding_text"])

    def test_gmp_masked_summary_is_not_a_finding(self) -> None:
        """요약이 '*****'·'- -' 뿐인 줄은 지적으로 내지 않고, 뒤 지적의 번호는 그대로 둔다."""
        row = {"area": "품질관리", "severity": "기타",
               "legal_basis": "의약품 등의 안전에 관한 규칙 [별표 1] 제7호"}
        real = {**row, "summary": "시험기록서에 근거자료를 첨부할 것"}
        part = {**row, "summary": "***** 의 세척 절차를 마련할 것"}

        def build(rows: list[dict]) -> list[dict]:
            fx = _load_input("gmp_inspection_periodic")
            fx["raw"]["gmp_deficiencies"] = rows
            return extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], fx["raw"]))

        masked = [{**row, "summary": s} for s in ("*" * 30, "****** ****", "- - -")]
        self.assertEqual(build(masked), [])
        found = build([*masked, real, part])
        self.assertEqual(len(found), 2)
        self.assertIn("근거자료를 첨부할 것", found[0]["finding_text"])
        self.assertIn("세척 절차를 마련할 것", found[1]["finding_text"])
        plain = build([{**row, "summary": f"제조기록서 {n}권을 사실대로 작성할 것"} for n in (1, 2, 3)]
                      + [real, part])
        self.assertEqual([f["finding_id"] for f in found],
                         [f["finding_id"] for f in plain[3:]])

    def test_gmp_table_row_content_is_judged_by_summary_not_length(self) -> None:
        """짧은 지적은 싣고, 내용이 아닌 말은 근거 법령이 길어도 싣지 않는다."""
        def build(summaries: tuple[str, ...], basis: str) -> list[str]:
            fx = _load_input("gmp_inspection_periodic")
            fx["raw"]["gmp_deficiencies"] = [
                {"area": "품질경영", "severity": "기타", "legal_basis": basis, "summary": s}
                for s in summaries]
            return [f["finding_text"] for f in extractors.findings_from_raw_signal(
                gf.raw_signal_from_row(fx["row"], fx["raw"]))]

        short, long = "[별표 1] 제5.1호", "의약품 등의 안전에 관한 규칙 [별표 1] 제7호"
        real = ("차압 관리 미흡", "절차서를 적절하게 관리할 것", "시험 기록 없음", "문서 이상",
                "품질 기준 미흡", "지적사항 조치 미흡")
        empty = ("해당 없음", "해당없음", "해당사항 없음", "지적사항 없음", "지적(보완)사항 없음.",
                 "지적 사항 없음", "특이사항 없습니다", "없음", "-", "- - -", "b", "",
                 "지적(보완)사항 요약", "지적 (보완) 사항 요약", "분야 구분 근거 법령",
                 "품질경영 기타", "0000 0000000")
        for basis in (short, long):
            for text in real:
                with self.subTest(basis=basis, text=text):
                    self.assertEqual(build((text,), basis), [f"품질경영 기타 {basis} {text}"])
            for text in empty:
                with self.subTest(basis=basis, text=text):
                    self.assertEqual(build((text,), basis), [])
        # 한글이 없는 요약은 전과 같은 기준으로 본다.
        self.assertEqual(build(("QC",), short), [])
        self.assertEqual(len(build(("Calibration records missing",), short)), 1)

    def test_gmp_table_labels_alone_are_not_content(self) -> None:
        """★표가 비면 **칸 이름만** 줄줄이 남는다 — 분야·중대도는 열거형 라벨이지 지적이 아니다.

        2026-08-05 실적재 후 실측에서 이 모양이 63건 살아 있었다(첫 게이트가 라벨을 실질
        내용으로 셌다). 마스킹된 해외 실사분(`0000…`)도 같은 부류.
        """
        for text in (
            "지적(보완)사항 분류 : 분야 구분 근거 법령 지적(보완)사항 요약 "
            "품질경영 품질경영 시설장비 - 2 - 원자재 z 시험실 제조 의 료 제 품 안 전 과",
            "평가 결과: 지적(보완)사항 있음 - 지적(보완)사항 분류 : 기타 분야 구분 근거 법령 "
            "지적(보완)사항 요약 품질경영 기타 [별표 1의2] 제2.1호, 제2.4호 의 료 제 품 안 전 과",
            "0000 0000 0000 0000000000000000 000000000000000 00000 00000000000000000000",
        ):
            with self.subTest(text=text[:40]):
                self.assertTrue(extractors._gmp_is_boilerplate(text))

    def test_gmp_label_removal_is_token_exact_not_substring(self) -> None:
        """★부분문자열로 지우면 '제조'가 '제조기록서'를, '품질'이 '품질관리'를 갉아먹는다.

        어절이 라벨과 **정확히 같을 때만** 버려야 진짜 지적이 살아남는다.
        """
        text = ("지적(보완)사항 분류 : 기타 3건 분야 구분 근거 법령 지적(보완)사항 요약 "
                "품질 기타 [별표 1의2] 제6호 제조기록서 서식에 실제 공정사항 반영 필요 한약정책과")
        self.assertFalse(extractors._gmp_is_boilerplate(text))
        residual = extractors._gmp_substantive_residual(text)
        self.assertIn("제조기록서", residual)
        # 라벨로 쓰인 '품질'·'기타'·'분야'는 사라진다.
        self.assertNotIn("분야", residual)

    def test_gmp_boilerplate_predicate_is_content_based_not_length_based(self) -> None:
        # 짧아도 내용이면 통과, 길어도 서식이면 차단 — 길이 컷이 아니라 실질내용 컷이다.
        self.assertFalse(extractors._gmp_is_boilerplate(
            "기타 시험방법에 대한 기준서를 마련할 것"))
        self.assertTrue(extractors._gmp_is_boilerplate(
            "평가 결과: 지적(보완)사항 분류 : 분야 구분 근거 법령 지적(보완)사항 요약 "
            "- - - - - - - - 2 - [별표 1의2] 제4호 의 약 품 관 리 과"))

    def test_mfds_admin_action_becomes_accepted_finding(self) -> None:
        # [findings DB 구멍 수리 2026-07-12] MFDS 행정처분(admin-action) -- 지금까지
        # findings 로 안 나가던 소스. EXPOSE_CONT(위반사유 요약)가 원문 그대로 finding_text,
        # BEF_APPLY_LAW 에서 mfds_refs 를 뽑는다.
        raw_signal = _raw_signal("mfds_admin_action")

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["agency"], "MFDS")
        self.assertEqual(findings[0]["document_type"], "admin-action")
        self.assertEqual(findings[0]["finding_text"], "제조기록서 및 시험성적서 거짓 작성, 기준서 미준수")
        self.assertEqual(findings[0]["category_code"], "documentation_records")
        self.assertEqual(findings[0]["mfds_refs"], ["[별표1의2] 3"])
        self.assertEqual(findings[0]["evidence_level"], "A")
        self.assertEqual(findings[0]["finding_language"], "KO")
        self.assertEqual(findings[0]["review_status"], "accepted")
        self.assertEqual(findings[0]["confidence"], 0.88)
        # 원본 확인 링크 = 행정처분 개별 레코드 L1(ADM_DISPS_SEQ 기반). data.go.kr 데이터셋
        # 페이지가 아니라 nedrug 행정처분정보 레코드여야 실제 사건 열람이 된다.
        self.assertEqual(
            findings[0]["evidence_url"],
            "https://nedrug.mfds.go.kr/pbp/CCBAO01/getItem?dispsApplySeq=20260512",
        )

    def test_mfds_admin_action_evidence_url_falls_back_to_index_without_seq(self) -> None:
        # ADM_DISPS_SEQ 는 트리거라 없으면 finding 자체가 안 나오지만(위 missing 테스트),
        # admin_body_full 경로에서 seq 가 유지되면 개별 레코드 L1 이 구성된다 — 방어적으로
        # seq 존재 시 항상 getItem L1 을 쓴다는 계약을 명시.
        fx = _load_input("mfds_admin_action")
        raw = dict(fx["raw"])
        raw_signal = gf.raw_signal_from_row(fx["row"], raw)
        findings = extractors.findings_from_raw_signal(raw_signal)
        self.assertIn("CCBAO01/getItem?dispsApplySeq=", findings[0]["evidence_url"])
        self.assertNotIn("data.go.kr", findings[0]["evidence_url"])

    def test_mfds_admin_action_falls_back_to_admin_body_full_first_line(self) -> None:
        # EXPOSE_CONT 가 비어 있으면(플래그 ENABLE_MFDS_ADMIN_BODY_FULL on 시 노출되는)
        # admin_body_full 첫 줄을 finding_text 로 쓴다.
        fx = _load_input("mfds_admin_action")
        raw = dict(fx["raw"])
        raw["EXPOSE_CONT"] = ""
        raw["admin_body_full"] = "위반상세 첫 줄 요약\n처분명: 제조업무정지 15일\n적용법령: 약사법 제49조"
        raw_signal = gf.raw_signal_from_row(fx["row"], raw)

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["finding_text"], "위반상세 첫 줄 요약")

    def test_mfds_admin_action_without_violation_never_uses_a_labelled_line(self) -> None:
        # [2026-12-29] 위반내용이 빈 채 수집된 8건의 첫 줄 '처분명: …'이 지적으로 공개됐다.
        import collect_mfds_admin_action as adm

        fx = _load_input("mfds_admin_action")
        full = {**dict(fx["raw"]), "EXPOSE_CONT": "", "ADM_DISPS_NAME": "제조업무정지 1개월", "BEF_APPLY_LAW": "약사법 제38조",
                "LAST_SETTLE_DATE": "20261210", "RLS_END_DATE": "20270623", "ADDR": "서울특별시", "ENTP_NO": "1",
                "BIZRNO": "2", "ITEM_SEQ": "3"}
        lines = adm._body(full).split("\n")
        self.assertEqual(len(lines), 8)      # 수집기가 새 이름을 붙이면 여기서 안다
        for i in range(len(lines)):
            raw = {**full, "admin_body_full": "\n".join(lines[i:])}
            self.assertEqual(extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], raw)), [], lines[i])
        # 위반내용이 채워지면 지적이 나온다.
        raw = {**full, "EXPOSE_CONT": "기준서 미준수", "admin_body_full": "기준서 미준수\n" + "\n".join(lines)}
        got = extractors.findings_from_raw_signal(gf.raw_signal_from_row(fx["row"], raw))
        self.assertEqual([f["finding_text"] for f in got], ["기준서 미준수"])

    def test_mfds_admin_action_missing_required_fields_returns_no_findings(self) -> None:
        fx = _load_input("mfds_admin_action")
        raw = dict(fx["raw"])
        raw["ADM_DISPS_SEQ"] = ""
        raw_signal = gf.raw_signal_from_row(fx["row"], raw)

        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_mfds_recall_becomes_accepted_finding(self) -> None:
        # [findings DB 구멍 수리 2026-07-12] MFDS 회수(recall-quality) -- admin-action 과
        # 같은 원인(추출기 부재)으로 검색 DB에 안 들어가던 소스.
        raw_signal = _raw_signal("mfds_recall_quality")

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["agency"], "MFDS")
        self.assertEqual(findings[0]["document_type"], "recall-quality")
        self.assertEqual(findings[0]["finding_text"], "가나정 10mg: 제조 중 이물혼입 확인으로 자진회수")
        self.assertEqual(findings[0]["evidence_level"], "A")
        self.assertEqual(findings[0]["finding_language"], "KO")
        self.assertEqual(findings[0]["review_status"], "accepted")
        self.assertEqual(findings[0]["confidence"], 0.85)
        # 원본 확인 링크 = 회수·폐기 공표 목록(건별 안정 URL 부재 — 브리프도 목록 인덱스 사용).
        self.assertEqual(
            findings[0]["evidence_url"],
            "https://nedrug.mfds.go.kr/pbp/CCBAI01",
        )

    def test_mfds_recall_missing_reason_returns_no_findings(self) -> None:
        fx = _load_input("mfds_recall_quality")
        raw = dict(fx["raw"])
        raw["RTRVL_RESN"] = ""
        raw_signal = gf.raw_signal_from_row(fx["row"], raw)

        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_warning_letter_excerpt_enters_needs_review_queue(self) -> None:
        # [FIND-1 M11] 이 픽스처(Acme, 단일 문단·번호/헤딩 앵커 없음)는 새 WL 분해 로직의
        # degrade 경로(앵커 전무 -> 통짜 1건, 기존과 동일)도 함께 검증한다.
        raw_signal = _raw_signal("warning_letter_excerpt")

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["agency"], "FDA")
        # v3 taxonomy: "written procedures for production and process controls" now
        # classifies as process_validation, not documentation_records -- the audit-
        # identified "written procedure" catch-all keyword was removed in v3 (see
        # archive/findings_classification_audit_2026-07-12.md case 3df6f81c, the same
        # 211.100(a) CFR phrasing this fixture models).
        self.assertEqual(findings[0]["category_code"], "process_validation")
        self.assertEqual(findings[0]["evidence_level"], "B")
        self.assertEqual(findings[0]["finding_language"], "EN")
        self.assertEqual(findings[0]["review_status"], "needs_review")
        self.assertEqual(findings[0]["confidence"], 0.72)
        self.assertEqual(
            findings[0]["evidence_url"],
            "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/acme-660124",
        )

    def _wl_findings(self, raw_overrides: dict, row_overrides: dict | None = None) -> list[dict]:
        fx = _load_input("warning_letter_excerpt")
        raw = dict(fx["raw"])
        raw.update(raw_overrides)
        row = dict(fx["row"])
        if row_overrides:
            row.update(row_overrides)
        raw_signal = gf.raw_signal_from_row(row, raw)
        return extractors.findings_from_raw_signal(raw_signal)

    def test_warning_letter_numbered_list_decomposes_into_one_finding_per_violation(self) -> None:
        # [FIND-1 M11] "1. ... 2. ..." 번호 리스트는 위반 1건당 finding 1건으로 분해되고,
        # 각 블록의 법조항만 그 블록의 cfr_refs 에 들어간다(교차오염 없음).
        body = (
            "During our inspection, our investigators observed specific violations "
            "including, but not limited to, the following. 1. Your firm failed to "
            "establish written procedures for cleaning and maintenance of equipment "
            "(21 CFR 211.67). Investigators observed residue on shared equipment "
            "surfaces after cleaning was documented as complete. 2. Your firm failed "
            "to thoroughly investigate a customer complaint related to product "
            "contamination (21 CFR 211.198). The complaint file did not include a "
            "documented root cause or corrective action."
        )

        findings = self._wl_findings({"wl_body_excerpt": body, "wl_body_full": ""})

        self.assertEqual(len(findings), 2)
        self.assertValidFindings(findings)
        self.assertNotIn("the following", findings[0]["finding_text"])  # 서두(preamble) 절단
        self.assertTrue(findings[0]["finding_text"].startswith("Your firm failed to establish"))
        self.assertEqual(findings[0]["cfr_refs"], ["21 CFR 211.67"])
        self.assertTrue(findings[1]["finding_text"].startswith("Your firm failed to thoroughly investigate"))
        self.assertEqual(findings[1]["cfr_refs"], ["21 CFR 211.198"])
        self.assertEqual([f["evidence_level"] for f in findings], ["B", "B"])
        self.assertEqual([f["review_status"] for f in findings], ["needs_review", "needs_review"])

    def test_warning_letter_section_headings_decompose_and_drop_footer(self) -> None:
        # [FIND-1 M11] LyfeUnit 실측 스타일(섹션 헤딩형) 축약 픽스처. 헤딩("... Violations")
        # 으로 분해되고, 서두("FDA Review Violations were identified..." -- 뒤에 소문자
        # "were"가 와서 진짜 헤딩이 아님)와 푸터(Conclusion/Sincerely/...)는 반드시 빠진다.
        body = (
            "FDA Review Violations were identified during a review of your website. "
            "Unapproved New Drug Violations Certain products offered for sale are "
            "unapproved new drugs under section 201(g) of the FD&C Act. You failed to "
            "obtain approved applications for these products. "
            "Misbranded Drug Violations Your product labeling fails to bear adequate "
            "directions for use under section 502(f)(1) of the FD&C Act. This causes "
            "the product to be misbranded. "
            "Conclusion Send your written response to FDA within 15 business days. "
            "Sincerely, /S/ Jane Doe Director Content current as of: 07/07/2026 "
            "Regulated Product(s) Drugs"
        )

        findings = self._wl_findings({"wl_body_full": body, "wl_body_excerpt": ""})

        self.assertEqual(len(findings), 2)
        self.assertValidFindings(findings)
        for finding in findings:
            text = finding["finding_text"]
            self.assertNotIn("Conclusion", text)
            self.assertNotIn("Sincerely", text)
            self.assertNotIn("Regulated Product", text)
            self.assertNotIn("FDA Review Violations", text)
        self.assertTrue(findings[0]["finding_text"].startswith("Certain products offered for sale"))
        self.assertEqual(findings[0]["cfr_refs"], ["section 201(g)"])
        self.assertTrue(findings[1]["finding_text"].startswith("Your product labeling fails"))
        self.assertEqual(findings[1]["cfr_refs"], ["section 502(f)(1)"])

    def test_warning_letter_single_narrative_degrades_to_one_finding(self) -> None:
        # [FIND-1 M11] YHC 실측 스타일: 번호 리스트도 헤딩도 없는 단일 위반 서술. 본문 중
        # "Refusal to Provide Records"(Title Case 이지만 "Violations" 로 끝나지 않음 + 뒤에
        # 오는 단어가 대문자로 시작하는 새 문장 첫 단어라 해도)가 헤딩으로 오탐되지 않는지가
        # 핵심 -- degrade 로 통짜 1건, 본문 그대로 유지돼야 한다.
        body = (
            "This Warning Letter advises you of significant violations of the FD&C "
            "Act for XYZ Pharma, FEI 1234567, located at Some Address. Refusal to "
            "Provide Records According to FDA records, your firm initially registered "
            "as a drug manufacturer in 2016."
        )

        findings = self._wl_findings({"wl_body_excerpt": body, "wl_body_full": ""})

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["finding_text"], body)

    def test_warning_letter_short_truncated_final_block_is_dropped(self) -> None:
        # [FIND-1 M11] excerpt 절단으로 마지막 번호 항목이 문장 중간에서 짧게 끊기면
        # (문장부호 없음 + <40자) 미완결 조각으로 버려진다 -- 빈 결과가 되진 않는다(item 1은
        # 유효하므로 그대로 남는다).
        body = (
            "During inspection we found issues. 1. Your firm failed to maintain "
            "equipment logs as required by 21 CFR 211.68. The logs were incomplete "
            "for several batches inspected in detail. 2. Your firm failed to invest"
        )

        findings = self._wl_findings({"wl_body_excerpt": body, "wl_body_full": ""})

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertTrue(findings[0]["finding_text"].startswith("Your firm failed to maintain"))
        self.assertEqual(findings[0]["cfr_refs"], ["21 CFR 211.68"])
        self.assertNotIn("invest", findings[0]["finding_text"])

    def test_warning_letter_lowercase_conclusion_prose_is_not_cut_as_footer(self) -> None:
        # [FIND-1 M11 회귀] 위반 본문 산문의 소문자 "at the conclusion of the inspection"
        # (Genzyme 실측)을 편지 푸터 "Conclusion" 으로 오인해 뒷부분+조항을 잘라내던 버그 방어.
        # 푸터 마커는 대소문자 구분(Title-Case 제목형만) 이므로 소문자 산문은 보존돼야 하고,
        # 그 뒤의 위반 서술과 21 CFR 211.22 조항이 살아 있어야 한다.
        body = (
            "During the inspection, FDA documented significant CGMP violations. At the "
            "conclusion of the inspection, FDA investigators issued a Form FDA-483. "
            "Your firm's quality control unit failed to exercise its responsibility as "
            "required by 21 CFR 211.22 for the drug products manufactured at your site."
        )

        findings = self._wl_findings({"wl_body_excerpt": body, "wl_body_full": ""})

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["finding_text"], body)  # 산문 소문자 conclusion 보존
        self.assertIn("21 CFR 211.22", findings[0]["cfr_refs"])  # 잘리지 않아 조항 살아있음

    def test_wl_block_is_regulatory_signal_gate(self) -> None:
        # [FIND-1 P1 A-S1] 품질 게이트 헬퍼 직접 검증. 제품 라벨 사용법·2인칭 명령형 인용은
        # 조항도 위반 문형도 없어 False(드랍), 실제 위반/조항 신호는 True(유지).
        for label_quote in (
            "Use thick amount of the cream on the treatment area.",  # SeeNext 실측
            "Allow to absorb for 5-10 minutes.",
            "Use plastic wrap to cover the area overnight.",
            "Massage gently until fully absorbed.",
        ):
            self.assertFalse(
                extractors._wl_block_is_regulatory(label_quote),
                f"라벨 인용이 규제 신호로 오판정됨: {label_quote!r}",
            )
        for regulatory in (
            "Your firm failed to establish written procedures.",   # 위반 문형
            "These products are unapproved new drugs and misbranded.",
            "The drug products were not validated for sterility.",
            "See 21 CFR 211.22 for the quality unit's responsibilities.",  # 조항 인용만
            "Your firm did not investigate the deviation.",
            # GMP 환경/시설 조건 신호(문형 없이 상태만 서술 — 라이브 accepted WL 실측 패턴)
            "An operator blocked first air by placing gloved hands over open containers.",
            "Your aseptic processing areas had difficult to clean and visibly dirty surfaces.",
            "Vermin were observed in an area immediately adjacent to the production area.",
            "One of your ISO 5 classified areas contained HEPA filters that were stained.",
            "Production areas and equipment were visibly dirty.",
        ):
            self.assertTrue(
                extractors._wl_block_is_regulatory(regulatory),
                f"규제 신호가 누락 판정됨: {regulatory!r}",
            )

    def test_warning_letter_label_instruction_block_is_dropped(self) -> None:
        # [FIND-1 P1 A-S1] 번호 리스트에 실제 위반(조항+문형)과 제품 라벨 사용법 인용이 섞이면
        # 라벨 인용 블록만 드랍되고 실제 위반은 그대로 남는다("Use thick amount..." = SeeNext
        # 실측 오추출 패턴). 문서가 전부 사라지지 않는다.
        body = (
            "During our inspection, our investigators observed the following. "
            "1. Your firm failed to establish written procedures for cleaning and "
            "maintenance of equipment (21 CFR 211.67). Residue was observed on shared "
            "equipment surfaces. "
            "2. Use thick amount of the cream on the treatment area and allow to absorb."
        )

        findings = self._wl_findings({"wl_body_excerpt": body, "wl_body_full": ""})

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertTrue(findings[0]["finding_text"].startswith("Your firm failed to establish"))
        self.assertEqual(findings[0]["cfr_refs"], ["21 CFR 211.67"])
        self.assertNotIn("thick amount", findings[0]["finding_text"])  # 라벨 인용 드랍

    def test_warning_letter_all_label_blocks_degrade_to_document_fallback(self) -> None:
        # [FIND-1 P1 A-S1] 분해된 블록이 전부 신호 없는 라벨 인용이면(유효 위반 0) 통짜 1건
        # 폴백으로 되돌아간다 — 정당 문서를 통째로 잃지 않는 안전망(회귀 0 우선). 이 통짜는
        # needs_review 로 남아 P2 자동승격에서 신호 부재로 accepted 되지 않는다.
        body = (
            "Product application guidance. 1. Use thick amount of the cream on the "
            "affected area. 2. Allow to absorb for five to ten minutes before dressing."
        )

        findings = self._wl_findings({"wl_body_excerpt": body, "wl_body_full": ""})

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        self.assertEqual(findings[0]["finding_text"], body)  # 통짜 폴백(전체 본문 보존)
        self.assertEqual(findings[0]["review_status"], "needs_review")

    def test_extract_us_legal_refs_covers_cfr_usc_and_fdc_sections(self) -> None:
        # [FIND-1 M11] 21 CFR(범위 전개 포함) / 21 U.S.C.(§ 유무) / FD&C section(콤마+and 목록
        # 전개) 3계열을 모두 잡고 정규화·dedup 한다.
        self.assertEqual(
            extractors._extract_us_legal_refs("21 CFR 211.194(a)"),
            ["21 CFR 211.194(a)"],
        )
        self.assertEqual(
            extractors._extract_us_legal_refs("21 CFR parts 210 and 211"),
            ["21 CFR 210", "21 CFR 211"],
        )
        self.assertEqual(
            extractors._extract_us_legal_refs("21 U.S.C. § 351(a)(2)(B)"),
            ["21 U.S.C. § 351(a)(2)(B)"],
        )
        self.assertEqual(
            extractors._extract_us_legal_refs("sections 301(a), 301(d)"),
            ["section 301(a)", "section 301(d)"],
        )

    def test_extract_us_legal_refs_wl_clause_fixes_1227(self) -> None:
        # [2026-12-27] 경고서한 조항칸 전수 대조(1,103건)에서 나온 꼴 — 편지 원문 그대로의 문장들.
        ref = extractors._extract_us_legal_refs
        cases = [
            # 목록 뒤 항목(앞의 21 CFR 를 이어받음) · 같은 부의 두 자리 부 · 붙여 쓴 and
            ("intervals (21 CFR 211.84(d)(1) and 211.84(d)(2)).", ["21 CFR 211.84(d)(1)", "21 CFR 211.84(d)(2)"]),
            ("except as provided in 21 CFR 50.23 and 50.24, no", ["21 CFR 50.23", "21 CFR 50.24"]),
            ("intervals (21 CFR 211.84(d)(1) and211.84(d)(2)).", ["21 CFR 211.84(d)(1)", "21 CFR 211.84(d)(2)"]),
            ("21 CFR 211.84 and 2.5 mL of", ["21 CFR 211.84"]),
            # 띄어 쓴 괄호 — 가림 표시 (b)(4) 는 조항 끝이 아니다
            ("possess (21 CFR 211.100 (a)). Lack", ["21 CFR 211.100(a)"]),
            ("raw data of the study [21 CFR 58.35 (b)(6)]. The", ["21 CFR 58.35(b)(6)"]),
            ("cleaned per 21 CFR 211.67 (b)(4) times", ["21 CFR 211.67"]),
            # 번호 뒤 글자(서로 다른 조항)
            ("conditions of section 503A of the FDCA [21 U.S.C. § 353a] for", ["21 U.S.C. § 353a", "section 503A"]),
            ("section 582 of the FD&C Act [21 U.S.C. § 360eee-1] if", ["21 U.S.C. § 360eee-1", "section 582"]),
            ("marketed under section 505G of the FD&C Act cannot", ["section 505G"]),
            # 권고 문장의 211.34 는 빼고, 위반으로 든 211.34 는 남긴다
            ("you should engage a consultant qualified as set forth in 21 CFR 211.34 to assist your firm.", []),
            ("Because you failed to correct repeat violations, we strongly recommend engaging a consultant as set "
             "forth in 21 CFR 211.34 to assist your firm.", []),
            ("Your firm failed to ensure that consultants had sufficient training (21 CFR 211.34).", ["21 CFR 211.34"]),
            # 절차서·의정서·이 편지의 절 번호는 법 조항이 아니다 · 다른 법 조항은 남는다
            ("Section 18.2 of the protocol states", []),
            ("Specifically, Section 1 of the informed consent form (ICF) stated", []),
            ("(discussed in more detail in section 2 below) to", []),
            ("violates section 5 of the FTC Act", ["section 5"]),
            ("under section 19(b) of the FTC Act", ["section 19(b)"]),
            # 절 번호로 쓴 CFR · 붙여 쓴 CFR · C.F.R. · 21 CFR 없이 괄호만 쓴 GMP 조항
            ("under section 310.305 of title 21, CFR (or any", ["21 CFR 310.305"]),
            ("regulation under section 310.305 of21 CFR. *DATES OF INSPECTION", ["21 CFR 310.305"]),
            ("under section 310.305(c) of 21 C.F.R. and", ["21 CFR 310.305(c)"]),
            ("SOP 01027, section 6.3.3 of 21 days", []),
            ("under 21 CFR 312.2 (see 21 CFR 312.20 and 312.40(a)). Section 312.2(b)(1) provides",
             ["21 CFR 312.2", "21 CFR 312.20", "21 CFR 312.40(a)", "21 CFR 312.2(b)(1)"]),
            ("see 21 CFR211.22.", ["21 CFR 211.22"]),
            ("as required by [21 CFR § 312.60].", ["21 CFR 312.60"]),
            ("in compliance with 21 C.F.R. 314.81(b)(1)(ii), as", ["21 CFR 314.81(b)(1)(ii)"]),
            ("quality, and purity (211.160(b)). You", ["21 CFR 211.160(b)"]),
            ("under 21 CFR parts 211.192 and 211.22 and", ["21 CFR 211.192", "21 CFR 211.22"]),
        ]
        for text, want in cases:
            with self.subTest(text=text):
                self.assertEqual(ref(text), want)

    def test_wl_block_gate_keeps_legacy_ref_test_1227(self) -> None:
        # 블록을 지적으로 내보낼지 가리는 판정은 조항 추출 수리 전 그대로다 — 서한 나누기·글 번호가 흔들리지 않게.
        gate = extractors._legacy_has_legal_ref
        self.assertTrue(gate("you should engage a consultant qualified as set forth in 21 CFR 211.34."))
        self.assertTrue(gate("Section 18.2 of the protocol states"))
        self.assertFalse(gate("quality, and purity (211.160(b)). You"))
        self.assertFalse(gate("in compliance with 21 C.F.R. 314.81(b)(1)(ii), as"))
        # 옛 추출의 parts 목록 갈래 — 이 표현만 있는 블록도 지적으로 남는다.
        self.assertTrue(gate("These violations are in violation of 21 CFR parts 210 and 211."))
        self.assertTrue(gate("21 U.S.C. § 351(a)(2)(B)"))
        self.assertFalse(gate("Please respond within 15 working days."))

    def test_wl_block_gate_equals_legacy_extraction_1227(self) -> None:
        # 옛 판정 = "옛 추출 결과가 비어 있지 않은가" = 옛 네 갈래 식 가운데 하나라도 맞는가.
        texts = [
            "in violation of 21 CFR parts 210 and 211", "21 CFR Parts 210, 211, and 212 apply",
            "See 21 CFR 211.22(d).", "21CFR211.84", "section 501(a)(2)(B) of the FD&C Act",
            "sections 301(a) and 301(k)", "21 U.S.C. § 331(a), 351", "Section 18.2 of the protocol",
            "21 CFR (211.160(b))", "(211.160(b))", "21 C.F.R. 211.198", "21 CFR § 312.60", "no reference here",
        ]
        for t in texts:
            with self.subTest(text=t):
                legacy = extractors._LEGACY_CFR_PARTS_LIST_RE.search(t) or extractors._LEGACY_CFR_RE.search(t) \
                    or extractors._LEGACY_USC_RE.search(t) or extractors._LEGACY_SECTION_RE.search(t)
                self.assertEqual(extractors._legacy_has_legal_ref(t), bool(legacy))
        # 얼린 식이 옛 코드의 식과 글자 그대로 같다.
        self.assertEqual(extractors._LEGACY_CFR_RE.pattern, r"\b21\s*CFR\s*(?:Part\s*)?\d+(?:\.\d+)?(?:\([a-z0-9]+\))*")
        self.assertEqual(extractors._LEGACY_CFR_PARTS_LIST_RE.pattern,
                         r"21\s*CFR\s*parts\s+(\d+(?:\s*(?:,\s*and\s+|,\s*|and\s+)\d+)*)")

    def test_new_list_and_spacing_rules_do_not_misread_1227(self) -> None:
        ex = extractors._extract_us_legal_refs
        self.assertEqual(ex("tested per 21 CFR 211.84 and 100.5 mg of the sample"), ["21 CFR 211.84"])
        self.assertEqual(ex("as required by 21 CFR 211.100 (1) written procedures; (2) review"), ["21 CFR 211.100"])
        self.assertEqual(ex("21 CFR (21 U.S.C. 360(j)(1), 21 CFR 207.17 and 207.41), all"),
                         ["21 CFR 207.17", "21 CFR 207.41", "21 U.S.C. § 360(j)(1)"])
        self.assertEqual(ex("(21 CFR 211.137 and 211.166."), ["21 CFR 211.137", "21 CFR 211.166"])
        self.assertEqual(ex("(21 CFR 211.84(d)(1) and 211.84 (d)(2))."), ["21 CFR 211.84(d)(1)", "21 CFR 211.84(d)(2)"])
        self.assertEqual(ex("(21 CFR 211.113(b) and 212.70)."), ["21 CFR 211.113(b)"])
        # 옛 483 OCR 오독: 503B(a) 뒤 (l0)·(I0)·(lO)·(IO)·(1O) 는 (10) · 가운데가 띄어진 "50 3B"·"5 03B" — 조항만 고친다
        for bad in ("l0", "I0", "lO", "IO", "1O"):
            self.assertEqual(ex(f"required by section 503B(a)({bad})(A) of the Act"), ["section 503B(a)(10)(A)"], bad)
        self.assertEqual(ex("section 503B(a)(l0)(A) and section 503B(a)(10)(A) of the FD&C Act"), ["section 503B(a)(10)(A)"])
        self.assertEqual(ex("21 U.S.C. § 353b(a)(l0)(A)"), ["21 U.S.C. § 353b(a)(10)(A)"])
        self.assertEqual(ex("section 502(f)(l) of the Act"), ["section 502(f)(l)"])        # 다른 조항의 (l) 은 그대로
        self.assertEqual(ex("section 503B(a)(11) and section 503B(a)(1)"), ["section 503B(a)(11)", "section 503B(a)(1)"])
        self.assertEqual(ex("required by section 50 3B(a)(10)(A) and (b)."), ["section 503B(a)(10)(A)"])
        self.assertEqual(ex("as required by section 5 03B(a)(10)(A):"), ["section 503B(a)(10)(A)"])
        self.assertEqual(ex("see section 6 03 of SOP"), [])
        # 새 값 전수 꼴 점검(2026-12-27): 문서 절 번호 + 글자 · U.S.C. 소문자 · OCR (bX2XA)·(S)·(8)·(to)·(0)·503(B)(d)
        self.assertEqual(ex("(p4, section 2d). Ceilings (p4 section 2e). The modified contract section 2c states"), [])
        self.assertEqual(ex("per section XIll, sub section 3B. Chromatogram"), [])
        self.assertEqual(ex("under 505G of the FD&C Act, 21 U.S.C. 355G."), ["21 U.S.C. § 355g"])
        self.assertEqual(ex("under 21 U.S.C. 356C(b) and"), ["21 U.S.C. § 356c(b)"])
        self.assertEqual(ex("21 U.S.C. § 355h and 21 U.S.C. 355H"), ["21 U.S.C. § 355h"])      # 소문자로 맞춘 뒤 한 번만
        self.assertEqual(ex("as required by section 503B(bX2XA). Specifically"), ["section 503B(b)(2)(A)"])
        self.assertEqual(ex("within the meaning of sections 503B(a)(S) and 503B(d)(2)."),
                         ["section 503B(a)(5)", "section 503B(d)(2)"])
        self.assertEqual(ex("within the meaning of sections 503B(a)(5) and 503(B)(d)(2)."),
                         ["section 503B(a)(5)", "section 503B(d)(2)"])
        self.assertEqual(ex("required by section 503B(a)(10)(8) of the FD&C Act"), ["section 503B(a)(10)(B)"])
        self.assertEqual(ex("required by section 503B(a)(to)(A) of the FD&C Act"), ["section 503B(a)(10)(A)"])
        self.assertEqual(ex("section 502(o) of the Act (21 U.S.C. § 352(0)), in"), ["21 U.S.C. § 352(o)", "section 502(o)"])
        self.assertEqual(ex("section 503(b)(1) of the Act"), ["section 503(b)(1)"])           # 진짜 503(b) 는 그대로
        self.assertEqual(ex("section 503B(a)(8) and section 503B(a)(10)(A)"), ["section 503B(a)(8)", "section 503B(a)(10)(A)"])
        self.assertEqual(ex("21 U.S.C. § 331(a) and 21 U.S.C. § 352"), ["21 U.S.C. § 331(a)", "21 U.S.C. § 352"])  # 뒤 21 은 항목 아님
        self.assertEqual(ex("violates section 5 of the FTC Act"), ["section 5"])
        # "§§" 복수 표기(2026-12-27): 목록의 각 번호를 하나씩. 괄호만 이어진 항목·through 범위·다른 편(42 U.S.C.)은 읽지 않는다
        self.assertEqual(ex("21 U.S.C. §§ 331(a) and 352(o)"), ["21 U.S.C. § 331(a)", "21 U.S.C. § 352(o)"])
        self.assertEqual(ex("21 U.S.C. §§ 351(a)(2)(B), 352(a), and 355(a)"),
                         ["21 U.S.C. § 351(a)(2)(B)", "21 U.S.C. § 352(a)", "21 U.S.C. § 355(a)"])
        self.assertEqual(ex("[21 U.S.C. §§ 331(a), 352(a)(1) and (f)(1)]"), ["21 U.S.C. § 331(a)", "21 U.S.C. § 352(a)(1)"])
        self.assertEqual(ex("21 U.S.C. §§ 360eee through 360eee-4"), ["21 U.S.C. § 360eee"])
        self.assertEqual(ex("21 U.S.C. §§ 331(a) and 42 U.S.C. § 262"), ["21 U.S.C. § 331(a)"])
        self.assertEqual(ex("21 U.S.C. §§ 353a or 353b"), ["21 U.S.C. § 353a", "21 U.S.C. § 353b"])
        self.assertEqual(ex("21 U.S.C. §§ 352(n), 321(n), & 331(a); cf. 21 CFR § 202.1(e)(1)"),
                         ["21 CFR 202.1(e)(1)", "21 U.S.C. § 352(n)", "21 U.S.C. § 321(n)", "21 U.S.C. § 331(a)"])
        self.assertEqual(ex("21 U.S.C. § 331(a) or section 502(f)"), ["21 U.S.C. § 331(a)", "section 502(f)"])
        self.assertEqual(ex("21 U.S.C. §§ 331(d), 355(a); and 21 U.S.C. § 331(d)"), ["21 U.S.C. § 331(d)", "21 U.S.C. § 355(a)"])
        self.assertEqual(ex("under section 510of the FD&C Act"), ["section 510"])
        self.assertEqual(ex("sections 503B and 505G of the Act"), ["section 503B", "section 505G"])

    def test_who_whopir_yields_no_findings(self) -> None:
        # [계약 변경 2026-08-10] 종전 이 테스트는 WHOPIR excerpt 가 needs_review finding
        # 1건으로 들어오는 것을 고정했다(`test_who_whopir_excerpt_enters_needs_review_queue`).
        # 그 계약을 뒤집는다 — WHOPIR 은 지적을 싣지 않는 문서라 excerpt 가 있어도 finding 은
        # 0건이어야 한다(사유는 findings_extractors 의 `_from_whopir` 제거 주석).
        raw_signal = _raw_signal("who_inspection_excerpt")

        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_who_whopir_boilerplate_is_not_a_finding(self) -> None:
        # 반례 고정 — 실제 WHOPIR 8건 표본에서 채록한 두 문장(비순응 해소 진술 + 적합 판정문).
        # 이것이 종전 추출기가 문서당 1건씩 findings 로 올리던 바로 그 텍스트다.
        fx = _load_input("who_inspection_excerpt")
        for excerpt in (
            "All the non-compliances observed during the inspection that were listed in "
            "the full report as well as those reflected in the WHOPIR, were addressed by "
            "the manufacturer, to a satisfactory level, prior to the publication of the "
            "WHOPIR.",
            "was considered to be operating at an acceptable level of the WHO guideline "
            "on Good Manufacturing Practices (GMP) for finished pharmaceutical products.",
        ):
            with self.subTest(excerpt=excerpt[:40]):
                raw = dict(fx["raw"], whopir_excerpt=excerpt)
                raw_signal = gf.raw_signal_from_row(fx["row"], raw)

                self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_invalid_raw_signal_or_empty_payload_returns_no_findings(self) -> None:
        self.assertEqual(extractors.findings_from_raw_signal({}), [])

        fx = _load_input("warning_letter_excerpt")
        raw_signal = gf.raw_signal_from_row(fx["row"], {})
        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_duplicate_finding_texts_are_deduped(self) -> None:
        fx = _load_input("fda_483_observations")
        fx["raw"]["fda_483_observations"].append(dict(fx["raw"]["fda_483_observations"][0]))
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 2)
        self.assertEqual(len({f["finding_text"] for f in findings}), 2)

    def test_with_report_clean_extraction_has_zero_drops(self) -> None:
        raw_signal = _raw_signal("fda_483_observations")

        findings, report = extractors.findings_from_raw_signal_with_report(raw_signal)

        self.assertEqual(len(findings), 2)
        self.assertEqual(
            report,
            {
                "extracted": 2,
                "kept": 2,
                "dropped_invalid": 0,
                "dropped_duplicate_text": 0,
                "invalid_errors": [],
            },
        )

    def test_with_report_counts_invalid_drop_when_evidence_url_is_missing(self) -> None:
        fx = _load_input("warning_letter_excerpt")
        fx["row"] = dict(fx["row"])
        fx["row"].pop("official_url", None)
        fx["row"].pop("source_url", None)
        fx["row"].pop("api_query", None)
        fx["raw"] = dict(fx["raw"])
        fx["raw"].pop("url", None)
        fx["raw"].pop("source_url", None)
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])
        self.assertEqual(gf.validate_raw_signal(raw_signal), [])

        findings, report = extractors.findings_from_raw_signal_with_report(raw_signal)

        self.assertEqual(findings, [])
        self.assertEqual(report["extracted"], 1)
        self.assertEqual(report["kept"], 0)
        self.assertEqual(report["dropped_invalid"], 1)
        self.assertEqual(report["dropped_duplicate_text"], 0)
        self.assertEqual(report["invalid_errors"], ["findings.evidence_url required"])

        # Unchanged public function still returns an empty list for this case.
        self.assertEqual(extractors.findings_from_raw_signal(raw_signal), [])

    def test_fda_483_page_header_contamination_is_scrubbed_on_reextraction(self) -> None:
        # FIND-1 M10a — 저장된 raw 가 이미 오염된 채로 있어도(백필 경로) 페이지 넘김 헤더
        # 라벨-값 인터리브가 여기서 제거되고, finding_id 는 깨끗한 텍스트 기준으로 계산된다.
        fx = _load_input("fda_483_observations")
        raw = dict(fx["raw"])
        raw["establishment_type"] = "Producer of Sterile Drug Products"
        raw["fei_number"] = "2071629"
        raw["firm"] = "VA San Diego Healthcare Systems"
        raw["fda_483_observations"] = [
            {
                "number": "1",
                "deficiency": (
                    "STREET ADDRESS 4/27/26-5/1/26, 5/4/26-5/6/26, 5/8/26 FEI NUMBER 2071629 "
                    "3350 La Jolla Village Dr TYPE OF ESTABLISHMENT INSPECTED Producer of "
                    "Sterile Drug Products Personnel engaged in aseptic processing were "
                    "observed wearing non-sterile gloves."
                ),
                "detail": "",
            }
        ]
        row = dict(fx["row"])
        row["firm"] = ""  # firm_name 힌트가 raw.firm 폴백 경로를 타도록 row 쪽은 비움
        raw_signal = gf.raw_signal_from_row(row, raw)
        # raw_signal_from_row 는 raw.firm 도 firm_name 후보로 보므로 여기선 그대로 채워짐 —
        # extractor 는 raw_signal.get("firm_name") 우선, 없으면 raw.get("firm") 폴백을 쓴다.

        findings = extractors.findings_from_raw_signal(raw_signal)

        self.assertEqual(len(findings), 1)
        self.assertValidFindings(findings)
        clean_text = "Personnel engaged in aseptic processing were observed wearing non-sterile gloves."
        self.assertEqual(findings[0]["finding_text"], clean_text)

        expected = gf.finding_from_raw_signal(
            raw_signal,
            finding_text=clean_text,
            ordinal=1,
            evidence_level="A",
            evidence_url=findings[0]["evidence_url"],
            finding_language="EN",
            confidence=0.95,
            review_status="accepted",
        )
        self.assertEqual(findings[0]["finding_id"], expected["finding_id"])

    def test_with_report_counts_duplicate_text_drop(self) -> None:
        fx = _load_input("fda_483_observations")
        fx["raw"]["fda_483_observations"].append(dict(fx["raw"]["fda_483_observations"][0]))
        raw_signal = gf.raw_signal_from_row(fx["row"], fx["raw"])

        findings, report = extractors.findings_from_raw_signal_with_report(raw_signal)

        self.assertEqual(len(findings), 2)
        self.assertEqual(report["extracted"], 3)
        self.assertEqual(report["kept"], 2)
        self.assertEqual(report["dropped_invalid"], 0)
        self.assertEqual(report["dropped_duplicate_text"], 1)
        self.assertEqual(report["invalid_errors"], [])


if __name__ == "__main__":
    unittest.main()
