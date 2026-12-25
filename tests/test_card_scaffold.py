"""card_scaffold golden 테스트 — 같은 입력 → 바이트 동일 출력 회귀 동결 (card_spec §10).

각 유형 대표 fixture(tests/golden/*.input.json)를 build_card_scaffold() 에 넣어
기대 마크다운/JSON(*.expected.md·*.expected.json)과 바이트 비교한다. 양식 변경은
문서 + golden 갱신으로만(우연한 변형 차단). 사용자 제약:
  1) Notion 렌더 가능 문법만 — LV-15.7a 폴백 금지 문법 부재 assert.
  2) 카드 1장 / 페이지 조립 분리(build_card_scaffold vs assemble_brief_skeleton).
  3) W2 에 문서번호 행 포함.
"""
import io
import json
import os
import re
import unittest

import card_scaffold as cs

# 양식 변경 시 golden 갱신(§10.5): GRM_GOLDEN_UPDATE=1 로 expected.* 재기록 후 커밋.
_UPDATE = bool(os.environ.get("GRM_GOLDEN_UPDATE"))
GOLDEN = os.path.join(os.path.dirname(__file__), "golden")
FIXTURES = [
    # 기존 5종
    "admin_action_chemical",
    "recall_quality_chemical",
    "gmp_inspection_biologic",
    "warning_letter_chemical",
    "guidance_fr",
    # K2.5 — 활성 소스 전 유형 확장(openfda·HC·WHO 3종·ICH·RSS·MFDS RSS 4종)
    "openfda_recall_chemical",
    "hc_recall_chemical",
    "hc_recall_biologic",
    "mhra_recall_chemical",
    "who_noc",
    "who_inspection",
    "who_news",
    "ich_guideline",
    "rss_news_mhra",
    "safety_letter",
    "legislative_notice",
    "regulation_final",
    "mfds_notice",
]

# P1 web-card golden 대상 = 기존 카드 fixture 전체 + excerpt 2 + fda-483(병합은 별도 클래스).
# watch 섹션(legislative_notice)은 v1 카드 아님(§3.3) → per-card web 골든 미동결(to_web_card
# 는 watch 로 호출되지 않음; brief 제외는 WebBriefGoldenTest 가 검증).
WEBCARD_FIXTURES = [f for f in FIXTURES if f != "legislative_notice"] + [
    "who_inspection_excerpt", "warning_letter_excerpt", "fda_483", "fda_483_observations",
    # [상세보기 결정론 승격 2026-07-02 · spec §16] gmp-inspection deterministic_detail —
    # periodic(지적 표 有 → deterministic_detail) + pre_market(표 無 → 필드 부재). web-card 전용
    # (FIXTURES 미포함 → brief golden·intake_total 불변).
    "gmp_inspection_periodic", "gmp_inspection_pre_market",
    # [EU GMP NCR 2026-07-23] EudraGMDP GMP 비준수 — Evidence A(위반내용 인용) + 결정론
    # 상세슬롯(eu_gmp_ncr_statement) + 아카이브 PDF official. web-card 전용(FIXTURES 미포함
    # → brief golden·intake_total 불변).
    "eu_gmp_ncr",
    # [MHRA GMP NCR 2026-07-23] MHRA GMDP 비준수 — EU NCR 의 영국판. Evidence A + 결정론
    # 상세슬롯(mhra_gmp_ncr_statement) + 세션독립 상세페이지 official(아카이브 없음).
    "mhra_gmp_ncr",
    # ★[상세 커버리지 2026-08-12] 아래 둘은 **결함이 숨은 자리를 메우려고** 추가했다.
    # `who-inspection`·`warning-letter` 는 결정론 상세 producer 가 있는데 그 상세를 실은
    # 골든이 하나도 없어, 그 경로가 어떤 테스트에서도 렌더된 적이 없었다. 그래서
    # `whopir_report` 본문 키가 `_SOURCE_BODY_KEYS` 에서 빠진 것을 아무도 못 잡았고,
    # WHOPIR 11장이 "세부 내용은 확보하지 못해"라는 거짓 문장을 달고 실제로 발행됐다.
    # web-card 전용(FIXTURES 미포함 → brief golden·intake_total 불변 — eu_gmp_ncr 선례 동형).
    "who_inspection_report", "warning_letter_violations",
    # [MHRA 알림 본문 2026-08-26] gov.uk Content API 로 확보한 알림 전문을 실은 회수 카드.
    # 피드 단독 골든(`mhra_recall_chemical`)은 그대로 두어 **상세 없는 종전 동작**도 계속
    # 검사한다 — 둘이 쌍으로 있어야 "본문이 있을 때만 상세가 난다"가 고정된다.
    # web-card 전용(FIXTURES 미포함 → brief golden·intake_total 불변 — eu_gmp_ncr 선례 동형).
    "mhra_recall_alert_body",
]

# assemble_web_brief golden 의 결정론 brief 메타(코드 소유 — LLM tldr 은 placeholder []).
WEB_BRIEF_META = {
    "run_date_kst": "2026-06-22",
    "window": "2026-06-15 ~ 2026-06-22",
    "publish_date": "2026-06-22",
    "intake_total": len(FIXTURES),
}


def _read(path: str) -> str:
    with io.open(path, encoding="utf-8") as f:
        return f.read()


def _load_input(name: str) -> dict:
    return json.loads(_read(os.path.join(GOLDEN, f"{name}.input.json")))


def _write(path: str, content: str) -> None:
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(content)


class GoldenScaffoldTest(unittest.TestCase):
    def test_each_fixture_byte_identical(self) -> None:
        for name in FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                got_json_str = json.dumps(card.to_dict(), ensure_ascii=False,
                                          indent=2, sort_keys=True)
                if _UPDATE:
                    _write(os.path.join(GOLDEN, f"{name}.expected.md"), card.markdown)
                    _write(os.path.join(GOLDEN, f"{name}.expected.json"), got_json_str)
                    continue
                expected_md = _read(os.path.join(GOLDEN, f"{name}.expected.md"))
                self.assertEqual(card.markdown, expected_md,
                                 f"{name}: scaffold 마크다운이 golden 과 다름")
                expected_json = json.loads(_read(os.path.join(GOLDEN, f"{name}.expected.json")))
                self.assertEqual(json.loads(got_json_str), expected_json,
                                 f"{name}: scaffold JSON 이 golden 과 다름")

    def test_determinism_byte_for_byte(self) -> None:
        # 같은 입력 두 번 → 바이트 동일 (순수 함수 §12G)
        for name in FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                a = cs.build_card_scaffold(fx["row"], fx["raw"]).markdown
                b = cs.build_card_scaffold(fx["row"], fx["raw"]).markdown
                self.assertEqual(a, b)

    def test_no_forbidden_markdown(self) -> None:
        # 제약 1: LV-15.7a 폴백 금지 문법([!WARNING]/[!NOTE]/[TOC]/+++/<toggle>) 부재
        for name in FIXTURES:
            with self.subTest(fixture=name):
                md = _read(os.path.join(GOLDEN, f"{name}.expected.md"))
                self.assertEqual(cs.assert_no_forbidden_markdown(md), [])

    def test_w2_has_document_number_row(self) -> None:
        # 제약 3: W2 에 문서번호 행 포함
        for name in FIXTURES:
            with self.subTest(fixture=name):
                md = _read(os.path.join(GOLDEN, f"{name}.expected.md"))
                self.assertIn("**문서번호**", md)

    def test_evidence_quote_consistency(self) -> None:
        # P1-1 불변식: Evidence A ⟺ W3 원문 인용(`> `) 존재. "A 인데 quote 없음" 0건.
        for name in FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                has_quote = "\n> " in card.markdown
                self.assertEqual(card.evidence == "A", has_quote,
                                 f"{name}: evidence={card.evidence}, has_quote={has_quote}")

    def test_title_follows_frozen_index_form(self) -> None:
        # P1-1 / §13.1-1·8: 제목 = "### [유형 · 기관] 핵심대상 — **{{TITLE_ISSUE}}**".
        # 제목 라인에 prefix 색사각형 이모지·DocID·site_country 부재.
        prefix_emojis = ("🟧", "🟦", "🟫", "⬜")
        for name in FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                title = card.markdown.splitlines()[0]
                self.assertTrue(title.startswith("### ["), f"{name}: 제목 인덱스 형식")
                self.assertIn("**{{TITLE_ISSUE}}**", title)
                for e in prefix_emojis:
                    self.assertNotIn(e, title, f"{name}: 제목에 prefix 이모지 잔존")
                self.assertNotIn(fx["row"]["document_id"], title)  # DocID 부재
                sc = fx["row"].get("site_country")
                if sc:
                    self.assertNotIn(sc, title)  # site_country 부재

    def test_uses_only_notion_callout_and_quote_syntax(self) -> None:
        # 제약 1 보강: 색 callout 은 허용 색만, > 는 원문 인용에만
        allowed_colors = {"blue_bg", "gray_bg", "yellow_bg", "green_bg"}
        for name in FIXTURES:
            with self.subTest(fixture=name):
                md = _read(os.path.join(GOLDEN, f"{name}.expected.md"))
                for color in _callout_colors(md):
                    self.assertIn(color, allowed_colors, f"{name}: 비허용 callout 색 {color}")

    def test_output_matrix_evidence_b_has_no_quote(self) -> None:
        # §6: Evidence B 카드는 W3 원문 인용(>) 없음
        fx = _load_input("warning_letter_chemical")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertEqual(card.evidence, "B")
        self.assertNotIn("\n> ", card.markdown)
        self.assertNotIn("{{W4", card.markdown)

    def test_ko_card_has_no_translation_token(self) -> None:
        # §13.1-4: KO 항목은 번역 없이 한글 원문 quote
        fx = _load_input("admin_action_chemical")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertIn("\n> ", card.markdown)       # 원문 quote 있음
        self.assertNotIn("{{W4", card.markdown)    # 번역 토큰 없음

    def test_recall_group_key_present(self) -> None:
        # §12(E): recall 은 recall_group_key 산출(card_id 는 유지)
        fx = _load_input("recall_quality_chemical")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertTrue(card.recall_group_key)
        self.assertEqual(card.card_id, "MFDS::recall-2026003474")

    def test_normative_guidance_omits_modality_badge(self) -> None:
        # §4: 규범문서(guidance)는 제품군 배지 생략
        fx = _load_input("guidance_fr")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertNotIn("합성의약품", card.markdown)
        self.assertNotIn("바이오의약품", card.markdown)

    def test_graceful_degrade_forces_evidence_b(self) -> None:
        # 단계 B 연계: raw_fetch_ok=False → Evidence B 강등 + status_hint
        fx = _load_input("admin_action_chemical")
        row = dict(fx["row"])
        row["raw_fetch_ok"] = False
        row["status_hint"] = "Error"
        card = cs.build_card_scaffold(row, None)
        self.assertEqual(card.evidence, "B")
        self.assertEqual(card.status_hint, "Error")
        self.assertNotIn("\n> ", card.markdown)  # B → quote 없음


class BriefSkeletonTest(unittest.TestCase):
    def _all_cards(self) -> list:
        return [cs.build_card_scaffold(_load_input(n)["row"], _load_input(n)["raw"])
                for n in FIXTURES]

    def test_page_byte_identical(self) -> None:
        page = cs.assemble_brief_skeleton(self._all_cards())
        if _UPDATE:
            _write(os.path.join(GOLDEN, "page.expected.md"), page)
            return
        expected = _read(os.path.join(GOLDEN, "page.expected.md"))
        self.assertEqual(page, expected)

    def test_page_has_toc_and_disclaimer_and_no_forbidden(self) -> None:
        # 제약 2: 페이지 수준 요소(목차·면책)는 assemble_brief_skeleton 책임
        page = cs.assemble_brief_skeleton(self._all_cards())
        self.assertIn("<table_of_contents/>", page)
        self.assertIn("AI", page)  # 면책 푸터
        self.assertEqual(cs.assert_no_forbidden_markdown(page), [])

    def test_build_card_scaffold_is_single_card_only(self) -> None:
        # 제약 2: 카드 1장 함수는 목차/면책/섹션 H2 를 만들지 않는다
        fx = _load_input("recall_quality_chemical")
        md = cs.build_card_scaffold(fx["row"], fx["raw"]).markdown
        self.assertNotIn("<table_of_contents/>", md)
        # 섹션 H2 없음(카드 제목은 ### H3) — 줄 시작 기준 검사
        self.assertFalse(any(ln.startswith("## ") for ln in md.splitlines()))


class NegDateSortKeyTest(unittest.TestCase):
    """C1 — _neg_date 정수 튜플 키: 비ASCII date 무크래시 + ASCII 순서 동치.

    종전 chr(255-ord) 문자열 키는 ord>255(한글 등) date 에서 chr(음수) ValueError
    로 _sort_key→assemble_brief_skeleton 전체를 중단시켰다. date 는 row.get("date")
    무검증 유입이라 입력 기인 크래시였다.
    """

    def test_ascii_order_identical_to_legacy_chr_key(self) -> None:
        def legacy(d: str) -> str:  # 종전 키(레퍼런스, ASCII 전용)
            return "".join(chr(255 - ord(ch)) for ch in d) if d else "\xff"
        dates = ["2026-06-08", "2026-06-01", "2025-12-31", "", "2026-06-08",
                 "2026-1-2", "2026-06"]   # 중복·빈 값·prefix 변형 포함
        self.assertEqual(sorted(dates, key=legacy),
                         sorted(dates, key=cs._neg_date))
        # 의미 자체도 고정: 큰 날짜 먼저(desc), 빈 date 최후순.
        self.assertEqual(
            sorted(["2026-06-01", "", "2026-06-08", "2025-12-31"],
                   key=cs._neg_date),
            ["2026-06-08", "2026-06-01", "2025-12-31", ""])

    def test_non_ascii_date_does_not_crash_skeleton(self) -> None:
        fx = _load_input("guidance_fr")
        bad_row = dict(fx["row"])
        bad_row["date"] = "이천이십육년 유월"          # 종전: ValueError 크래시
        bad_row["document_id"] = "fr-nonascii-date"
        cards = [cs.build_card_scaffold(bad_row, fx["raw"]),
                 cs.build_card_scaffold(dict(fx["row"]), fx["raw"])]
        page = cs.assemble_brief_skeleton(cards)
        self.assertIsInstance(page, str)
        self.assertIn("<table_of_contents/>", page)   # 정상 조립까지 완주


def _build_cards_from_rows(rows: list[dict]) -> list:
    return [cs.build_card_scaffold(item["row"], item["raw"]) for item in rows]


def _openfda_recall_rows(firm: str, reason: str, products: list[str],
                         *, event_id: str = "", pub: str = "2026-07-01",
                         start: int = 589) -> list[dict]:
    """OpenFDA 회수 fan-out row 생성 — 하나의 사건이 SKU/유통사별 개별 recall_number 로
    쪼개진 상황(PAI/Keystone/Dabur 재현). event_id 지정 시 정본 그룹핑 경로."""
    out = []
    for i, prd in enumerate(products):
        raw = {"recalling_firm": firm, "reason_for_recall": reason,
               "product_description": prd}
        if event_id:
            raw["event_id"] = event_id
        out.append({
            "row": {"date": pub, "document_id": f"D-{start + i:04d}-2026", "firm": firm,
                    "headline": prd, "language": "EN", "modality": "Chemical",
                    "raw_fetch_ok": True, "signal_tier": "Tier 2",
                    "source": "OpenFDA Recall", "type_or_class": "Class II"},
            "raw": raw,
        })
    return out


def _rss_news_rows(headlines: list[dict]) -> list[dict]:
    """rss-news row 생성 — headlines = [{doc, headline, pub}] (ECA TGA 중복 재현)."""
    out = []
    for h in headlines:
        out.append({
            "row": {"date": h["pub"], "document_id": h["doc"], "firm": "",
                    "headline": h["headline"], "language": "EN", "modality": "Other",
                    "raw_fetch_ok": True, "signal_tier": "Tier 2", "source": "ECA",
                    "type_or_class": "news"},
            "raw": {"description": h.get("body", "")},
        })
    return out


def _all_fixture_cards() -> list:
    return [cs.build_card_scaffold(_load_input(n)["row"], _load_input(n)["raw"])
            for n in FIXTURES]


def _recall_rows(entrps: str, reason: str, pub: str,
                 products: list[str]) -> list[dict]:
    """동일 키(병합 대상) recall 3요소 + 품목별 row 생성 — card_id 오름차순 = 입력 순서."""
    out = []
    for i, prd in enumerate(products):
        out.append({
            "row": {"date": pub, "document_id": f"recall-{i:04d}", "firm": entrps,
                    "headline": "회수", "language": "KO", "modality": "Chemical",
                    "raw_fetch_ok": True, "signal_tier": "Tier 2", "source": "MFDS",
                    "type_or_class": "recall-quality"},
            "raw": {"ENTRPS": entrps, "PRDUCT": prd, "RTRVL_RESN": reason},
        })
    return out


class DomesticGroupingTest(unittest.TestCase):
    """국내 구역 카드유형 소제목 (2026-09-21).

    실측: 글로벌 8장에는 제품군 소제목이 3개인데 **국내 28장에는 0개**였다. 가장 큰
    구역이 구분 없이 통으로 흘렀다 — 묶기 조건이 `sec == "global"` 로 박혀 있었다.
    """

    def test_domestic_order_is_declared_not_count_based(self):
        """건수로 순서가 정해지면 주차마다 자리가 바뀐다 — 선언 순서로 고정한다."""
        self.assertEqual(cs._DOMESTIC_GROUP_ORDER, ("GMP실사", "행정처분", "지침·안내서"))

    def test_unknown_card_type_is_kept_at_the_end(self):
        """선언에 없는 유형이 조용히 사라지면 안 된다."""
        order = cs._DOMESTIC_GROUP_ORDER
        self.assertNotIn("새로운유형", order)


class RssNewsTypeTagTest(unittest.TestCase):
    """rss-news 유형태그 — 매체가 GMP 전담인가로 가른다 (2026-09-21).

    계기: "9월 CHMP 허가권고 12건" 카드가 `GMP News` 태그로 발행됐다. CHMP 는 허가
    권고 위원회라 GMP 와 무관한데, `rss-news` kind 전체가 레지스트리에서 `GMP News`
    로 고정돼 있어 "RSS 로 들어왔다"는 이유만으로 붙었다.

    가르는 축은 **매체**다. ECA·PIC/S·MHRA Inspectorate·ISPE 는 매체 자체가 GMP
    전담이라 그대로 두고, 한 소스에 실사와 일반 뉴스가 섞인 EMA 만 피드로 가른다.

    ★제목 키워드로 가르면 안 된다 — 발행 13주 실측에서 ECA 의
    "FDA adopts updated ICH Q8/Q9/Q10 Questions & Answers (R5)" 와
    "BioPhorum Publishes a Roadmap for QC Sample Test Execution" 는 GMP 문서인데
    제목에 gmp 가 없다. 아래 검사가 그 두 제목을 그대로 들고 있는 이유다.
    """

    def test_gmp_dedicated_media_keep_the_gmp_tag(self):
        """기존 동작 보존 — EMA 외 매체는 태그가 바뀌지 않는다."""
        for source in ("ECA", "PIC/S", "MHRA Inspectorate", "ISPE"):
            self.assertEqual(cs._rss_news_type_tag({"source": source}, {}),
                             "GMP News", source)

    def test_ema_inspection_feed_is_gmp(self):
        self.assertEqual(
            cs._rss_news_type_tag({"source": "EMA"}, {"feed": "inspections"}),
            "GMP News")

    def test_ema_general_news_is_not_gmp(self):
        """CHMP 허가권고·CVMP 회의결과가 오는 피드."""
        for feed in ("news", "scientific-guidelines", "regulatory-guidelines", ""):
            self.assertEqual(
                cs._rss_news_type_tag({"source": "EMA"}, {"feed": feed}),
                "규제 소식", feed)

    def test_tag_does_not_depend_on_title_wording(self):
        """매체가 같으면 제목이 무엇이든 태그가 흔들리지 않아야 한다.

        제목 키워드 방식으로 회귀하면 아래 ECA 두 건이 갈라지면서 깨진다.
        """
        for title in ("FDA adopts updated ICH Q8/Q9/Q10 Questions & Answers (R5)",
                      "BioPhorum Publishes a Roadmap for QC Sample Test Execution"):
            self.assertEqual(
                cs._rss_news_type_tag({"source": "ECA", "headline": title},
                                      {"title": title}),
                "GMP News", title)

    def test_missing_raw_payload_does_not_raise(self):
        self.assertEqual(cs._rss_news_type_tag({"source": "EMA"}, None), "규제 소식")


class WarningLetterTypeTagTest(unittest.TestCase):
    """2026-12-22 실측: 인터넷 약국 경고서한 4통의 유형이 `CGMP` 로 나왔다. 제목은 2026-08~12 저장분 그대로."""

    def _card(self, subject, **raw):
        row = {"source": cs.SOURCE_FDA_WL, "document_id": "x", "headline": subject, "firm": "Acme", "date": "2026-12-22",
               "signal_tier": "Tier 1", "type_or_class": "Center for Drug Evaluation and Research (CDER)", "language": "EN"}
        return cs.build_card_scaffold(row, {"firm": "Acme", "subject": subject, **raw})

    def test_not_a_manufacturing_letter_has_no_cgmp(self):
        for subject in ("Unapproved New Drug/Misbranded (Internet Pharmacy)", "Unapproved New Drugs/Misbranded",
                        "False & Misleading Claims/Misbranded (Telehealth)", "Clinical Investigator",
                        "Good Laboratory Practice (GLP) for Nonclinical Laboratory Studies"):
            card = self._card(subject)
            self.assertNotIn("`CGMP`", card.markdown, subject)
            web = card.to_web_card({})
            self.assertIsNone(web["type_tag"], subject)
            self.assertEqual(web["card_type"], "Warning Letter")

    def test_manufacturing_letter_keeps_cgmp(self):
        for subject in ("CGMP/Finished Pharmaceuticals/Adulterated", "Request for Records/CGMP/API/Adulterated",
                        "CGMP/Finished Pharmaceuticals/Unapproved New Drug/Misbranded/Adulterated",
                        "Compounding Pharmacy/Adulterated Drug Products", ""):
            card = self._card(subject)
            self.assertIn("`CGMP`", card.markdown, subject)
            self.assertEqual(card.to_web_card({})["type_tag"], "CGMP", subject)

    def test_firm_name_standing_in_for_a_missing_subject_is_not_a_subject(self):
        """수집기는 제목이 비면 headline 에 업체명·`FDA Warning Letter` 를 넣는다 — 제목을 모르는 서한이다."""
        for headline in ("Acme", "FDA Warning Letter"):
            row = {"source": cs.SOURCE_FDA_WL, "document_id": "x", "headline": headline, "firm": "Acme",
                   "date": "2026-12-22", "signal_tier": "Tier 1", "type_or_class": "CDER", "language": "EN"}
            card = cs.build_card_scaffold(row, {"firm": "Acme", "subject": ""})
            self.assertEqual(card.to_web_card({})["type_tag"], "CGMP", headline)
            self.assertIn("`CGMP`", card.markdown, headline)

    def test_cited_manufacturing_clause_keeps_cgmp(self):
        v = {"number": "1", "cfr": "21 CFR 211.192", "statement": "Your firm failed to investigate."}
        self.assertEqual(self._card("Unapproved New Drugs", wl_violations=[v]).to_web_card({})["type_tag"], "CGMP")
        v = {"number": "1", "cfr": "21 CFR 312.60", "statement": "You failed to follow the protocol."}
        self.assertIsNone(self._card("Clinical Investigator", wl_violations=[v]).to_web_card({})["type_tag"])

    def test_other_kinds_keep_their_registry_tag(self):
        """이 분기는 rss-news 에만 붙는다 — 다른 kind 의 태그는 그대로다."""
        self.assertEqual(cs._kind_meta("guidance")[2], "Guidance")
        self.assertEqual(cs._kind_meta("rss-news")[2], "GMP News")


class MergeRecallCardsTest(unittest.TestCase):
    """card_spec §14 — recall 다품목 1카드 병합 렌더 (K3 G1)."""

    def _merged_fixture(self) -> dict:
        return json.loads(_read(os.path.join(GOLDEN, "recall_merged.input.json")))

    def _merged_cards(self) -> list:
        return cs.merge_recall_cards(_build_cards_from_rows(self._merged_fixture()["rows"]))

    def test_representative_byte_identical(self) -> None:
        # 대표(card_id 오름차순 첫) = 3품목 1카드 병합 렌더, golden 과 바이트 동일.
        merged = self._merged_cards()
        rep = merged[0]
        self.assertEqual(rep.card_id, "MFDS::recall-2026003474")
        self.assertFalse(rep.merged_into)
        got_json_str = json.dumps(rep.to_dict(), ensure_ascii=False, indent=2, sort_keys=True)
        if _UPDATE:
            _write(os.path.join(GOLDEN, "recall_merged.expected.md"), rep.markdown)
            _write(os.path.join(GOLDEN, "recall_merged.expected.json"), got_json_str)
            return
        expected_md = _read(os.path.join(GOLDEN, "recall_merged.expected.md"))
        self.assertEqual(rep.markdown, expected_md)
        expected_json = json.loads(_read(os.path.join(GOLDEN, "recall_merged.expected.json")))
        self.assertEqual(json.loads(got_json_str), expected_json)

    def test_members_marked_merged_into(self) -> None:
        # §14(F): 멤버(나머지 2건)는 merged_into=대표 card_id 마킹.
        merged = self._merged_cards()
        self.assertEqual([c.merged_into for c in merged],
                         ["", "MFDS::recall-2026003474", "MFDS::recall-2026003474"])

    def test_merge_preserves_order_and_length(self) -> None:
        cards = _build_cards_from_rows(self._merged_fixture()["rows"])
        merged = cs.merge_recall_cards(cards)
        self.assertEqual(len(merged), len(cards))
        self.assertEqual([c.card_id for c in merged], [c.card_id for c in cards])

    def test_merged_prose_input_enumerates_items(self) -> None:
        # §14(E): 대표 prose_input.product = 품목 전체 나열 · merged_count = N+1.
        rep = self._merged_cards()[0]
        self.assertEqual(rep.prose_input["product"],
                         "아세트아미노펜정 500mg, 아세트아미노펜정 325mg, 이부프로펜정 200mg")
        self.assertEqual(rep.prose_input["merged_count"], 3)

    def test_merged_render_has_toggle_and_count(self) -> None:
        rep = self._merged_cards()[0]
        self.assertIn("<details>", rep.markdown)
        self.assertIn("<summary>전체 품목 (3)</summary>", rep.markdown)
        self.assertIn("외 2품목", rep.markdown)
        # W3/W5/W6/W7/W8 슬롯·인용은 대표 그대로 보존
        self.assertIn("{{W5}}", rep.markdown)
        self.assertIn("\n> 함량부적합", rep.markdown)
        self.assertEqual(cs.assert_no_forbidden_markdown(rep.markdown), [])

    def test_empty_key_not_merged(self) -> None:
        # 빈 recall_group_key(ENTRPS/사유/발행일 결측)는 병합 금지.
        rows = self._merged_fixture()["rows"]
        rows2 = [dict(item, raw=dict(item["raw"])) for item in rows]
        for item in rows2:
            item["raw"].pop("RTRVL_RESN")  # 사유 결측(폴백 없음) → recall_group_key=""
        cards = _build_cards_from_rows(rows2)
        merged = cs.merge_recall_cards(cards)
        self.assertTrue(all(not c.merged_into for c in merged))
        self.assertEqual([c.markdown for c in merged], [c.markdown for c in cards])

    def test_single_member_group_unchanged(self) -> None:
        # 단독 멤버(그룹 1건)는 무변화 — 기존 build 출력과 바이트 동일.
        fx = _load_input("recall_quality_chemical")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        merged = cs.merge_recall_cards([card])
        self.assertEqual(merged[0].markdown, card.markdown)
        self.assertFalse(merged[0].merged_into)

    def test_distinct_reasons_form_separate_groups(self) -> None:
        # 이종 사유(다른 RTRVL_RESN) = 다른 키 → 병합 금지.
        rows = self._merged_fixture()["rows"]
        rows2 = [dict(item, raw=dict(item["raw"])) for item in rows]
        rows2[1]["raw"]["RTRVL_RESN"] = "성상 변화(변색) 확인에 따른 회수"
        cards = _build_cards_from_rows(rows2)
        merged = cs.merge_recall_cards(cards)
        # 동일 사유 2건(0·2)만 병합, 이종 사유(1)는 단독 → 무병합
        self.assertEqual(merged[0].card_id, "MFDS::recall-2026003474")
        self.assertFalse(merged[0].merged_into)
        self.assertFalse(merged[1].merged_into)            # 다른 사유 → 단독
        self.assertEqual(merged[2].merged_into, "MFDS::recall-2026003474")

    def test_non_recall_cards_untouched(self) -> None:
        cards = [cs.build_card_scaffold(_load_input(n)["row"], _load_input(n)["raw"])
                 for n in ("guidance_fr", "warning_letter_chemical", "who_noc")]
        merged = cs.merge_recall_cards(cards)
        self.assertEqual([c.markdown for c in merged], [c.markdown for c in cards])
        self.assertTrue(all(not c.merged_into for c in merged))

    def test_merged_product_guard_caps_300_chars(self) -> None:
        # R1-b: 대표 품목명 자체가 길어 `외 N품목` fallback 도 300자 초과 → 최종 ≤300자.
        rows = _recall_rows("한국제약(주)", "함량부적합 회수", "2026-06-02",
                            ["가" * 300, "나정"])
        rep = cs.merge_recall_cards(_build_cards_from_rows(rows))[0]
        product = rep.prose_input["product"]
        self.assertLessEqual(len(product), 300)
        self.assertTrue(product.endswith("…"))

    def test_merged_product_joined_when_under_limit(self) -> None:
        # R1-b 경계: 나열이 300자 이하면 전체 나열 그대로(축약 안 함).
        rows = _recall_rows("한국제약(주)", "함량부적합 회수", "2026-06-02",
                            ["가정", "나정", "다정"])
        rep = cs.merge_recall_cards(_build_cards_from_rows(rows))[0]
        self.assertEqual(rep.prose_input["product"], "가정, 나정, 다정")

    def test_c2_blank_member_counts_unified_to_named(self) -> None:
        # C2: 멤버 1건 빈 PRDUCT → 제목/W2/toggle summary/merged_count 전부
        # 비공란 수(2)로 일치 — 종전 "전체 품목 (3)" vs 불릿 2개 불일치 차단.
        rows = _recall_rows("한국제약(주)", "함량부적합 회수", "2026-06-02",
                            ["가정", "", "다정"])
        rep = cs.merge_recall_cards(_build_cards_from_rows(rows))[0]
        md = rep.markdown
        self.assertIn("<summary>전체 품목 (2)</summary>", md)
        self.assertNotIn("전체 품목 (3)", md)
        bullets = [ln for ln in md.splitlines() if ln.startswith("- ")]
        self.assertEqual(len(bullets), 2)                       # summary 수 == 불릿 수
        self.assertIn("가정 외 1품목", md)                       # 제목·W2 의 '외 N'
        self.assertNotIn("외 2품목", md)
        self.assertEqual(rep.prose_input["merged_count"], 2)
        self.assertEqual(rep.prose_input["product"], "가정, 다정")

    def test_c2_blank_representative_counts_named_only(self) -> None:
        # C2 경계: 대표(card_id 첫) 자신이 빈 PRDUCT — '외 N' = 비공란 전체 수.
        rows = _recall_rows("한국제약(주)", "함량부적합 회수", "2026-06-02",
                            ["", "나정", "다정"])
        rep = cs.merge_recall_cards(_build_cards_from_rows(rows))[0]
        md = rep.markdown
        self.assertIn("<summary>전체 품목 (2)</summary>", md)
        bullets = [ln for ln in md.splitlines() if ln.startswith("- ")]
        self.assertEqual(len(bullets), 2)
        self.assertIn("한국제약(주) 외 2품목", md)               # 대표 품목명 없이
        self.assertEqual(rep.prose_input["merged_count"], 2)

    def test_merged_title_truncates_at_60(self) -> None:
        # R1-c: 구두점 없는 60자 초과 핵심대상 — _truncate_at_sentence 경계 동작 스냅샷.
        rows = _recall_rows("한국제약(주)", "함량부적합 회수", "2026-06-02",
                            ["아세트아미노펜정" * 10, "나정"])
        rep = cs.merge_recall_cards(_build_cards_from_rows(rows))[0]
        title = rep.markdown.splitlines()[0]
        target = title.partition("] ")[2].partition(" — ")[0]
        self.assertTrue(target.endswith("…"))      # 절단 마커
        self.assertLessEqual(len(target), 61)       # 60자 + '…'

    def test_assemble_skeleton_excludes_merged_members(self) -> None:
        # §14(F): 페이지 렌더는 대표 1카드만(멤버 markdown 미포함).
        merged = self._merged_cards()
        page = cs.assemble_brief_skeleton(merged)
        self.assertIn("외 2품목", page)
        self.assertNotIn("아세트아미노펜정 325mg</td>", page)  # 멤버 W2 미렌더
        self.assertEqual(page.count("<details>"), 1)             # 병합 toggle 1회


class OpenFdaRecallMergeTest(unittest.TestCase):
    """§14A 확장 — OpenFDA(openfda-recall) 회수도 병합. 하나의 실제 회수 사건이
    SKU/유통사/함량별 개별 recall_number 로 쪼개져 들어오는 실데이터(PAI/Keystone/Dabur)
    를 대표 1카드 + '외 N품목' 으로 접는다(2026-07-06 회귀)."""

    def test_openfda_group_key_uses_event_id(self) -> None:
        rows = _openfda_recall_rows(
            "Keystone Industries", "Container closure failure",
            ["Gel A", "Gel B"], event_id="93765")
        card = _build_cards_from_rows(rows)[0]
        self.assertEqual(card.recall_group_key, "RECALL|event|93765")

    def test_openfda_group_key_firm_reason_fallback(self) -> None:
        # event_id 부재 시 recalling_firm|reason_for_recall 폴백.
        rows = _openfda_recall_rows(
            "PAI Holdings", "USP monograph nonconformance", ["25g", "50g"])
        card = _build_cards_from_rows(rows)[0]
        self.assertEqual(card.recall_group_key,
                         "RECALL|PAI Holdings|USP monograph nonconformance")

    def test_openfda_fanout_merges_to_one_card(self) -> None:
        # Dabur 재현: 동일 event_id 14 SKU → 대표 1 + 멤버 13 merged_into.
        prods = [f"OTC Product {i}" for i in range(14)]
        rows = _openfda_recall_rows("Dabur India Limited", "CGMP deviations",
                                    prods, event_id="90001", start=629)
        merged = cs.merge_recall_cards(_build_cards_from_rows(rows))
        reps = [c for c in merged if not c.merged_into]
        members = [c for c in merged if c.merged_into]
        self.assertEqual(len(reps), 1)
        self.assertEqual(len(members), 13)
        self.assertEqual(reps[0].card_id, "OpenFDA Recall::D-0629-2026")
        self.assertTrue(all(m.merged_into == "OpenFDA Recall::D-0629-2026"
                            for m in members))
        self.assertIn("외 13품목", reps[0].markdown)
        self.assertIn("<summary>전체 품목 (14)</summary>", reps[0].markdown)

    def test_openfda_and_mfds_do_not_cross_merge(self) -> None:
        # 소스 네임스페이스: 우연히 firm|reason 이 같아도 교차 병합 금지.
        of = _openfda_recall_rows("한국제약(주)", "함량부적합 회수", ["A", "B"])
        mf = _recall_rows("한국제약(주)", "함량부적합 회수", "2026-07-01", ["다정", "라정"])
        merged = cs.merge_recall_cards(_build_cards_from_rows(of + mf))
        reps = [c for c in merged if not c.merged_into]
        self.assertEqual(len(reps), 2)                       # OpenFDA 대표 1 + MFDS 대표 1
        of_rep = next(c for c in reps if c.kind == "openfda-recall")
        mf_rep = next(c for c in reps if c.kind == "recall-quality")
        self.assertTrue(of_rep.recall_group_key.startswith("RECALL|"))
        self.assertTrue(mf_rep.recall_group_key.startswith("MFDS|"))


class MfdsRecallCrossDateMergeTest(unittest.TestCase):
    """§12(E) 회귀 — 발행일을 그룹키에서 제외. 같은 사건이 다른 날 재등록돼도 병합
    (대일제약 클린방수밴드 06-26/06-29 2026-07-06 회귀)."""

    def test_same_event_different_pub_dates_merge(self) -> None:
        r1 = _recall_rows("대일제약(주)", "사전예방적 자율회수", "2026-06-26",
                          ["클린방수밴드(1회용)"])
        r2 = _recall_rows("대일제약(주)", "사전예방적 자율회수", "2026-06-29",
                          ["클린방수밴드(1회용)"])
        r2[0]["row"]["document_id"] = "recall-9b17bd1aed29"
        r1[0]["row"]["document_id"] = "recall-60a00ffadd4c"
        merged = cs.merge_recall_cards(_build_cards_from_rows(r1 + r2))
        reps = [c for c in merged if not c.merged_into]
        self.assertEqual(len(reps), 1)                       # 날짜 달라도 1군으로 병합

    def test_group_key_has_no_date(self) -> None:
        rows = _recall_rows("대일제약(주)", "사전예방적 자율회수", "2026-06-26",
                            ["클린방수밴드"])
        card = _build_cards_from_rows(rows)[0]
        self.assertNotIn("2026-06-26", card.recall_group_key)
        self.assertEqual(card.recall_group_key, "MFDS|대일제약(주)|사전예방적 자율회수")


class DedupeNewsCardsTest(unittest.TestCase):
    """§14A 확장 — 동일 rss-news 기사(doc_id·발행일만 상이) 중복 제거
    (ECA 'Should TGA publish GMP Certificates?' 07-01/06-29 2026-07-06 회귀)."""

    def test_duplicate_headline_folds_to_one(self) -> None:
        rows = _rss_news_rows([
            {"doc": "93182856dcda", "headline": "Should TGA publish GMP Certificates?",
             "pub": "2026-07-01"},
            {"doc": "df29a15eaaf1", "headline": "Should TGA publish GMP Certificates?",
             "pub": "2026-06-29"},
        ])
        deduped = cs.dedupe_news_cards(_build_cards_from_rows(rows))
        reps = [c for c in deduped if not c.merged_into]
        members = [c for c in deduped if c.merged_into]
        self.assertEqual(len(reps), 1)
        self.assertEqual(len(members), 1)
        # 대표 = card_id 사전식 첫 (ECA::93182856dcda < ECA::df29a15eaaf1)
        self.assertEqual(reps[0].card_id, "ECA::93182856dcda")
        self.assertEqual(members[0].merged_into, "ECA::93182856dcda")

    def test_distinct_headlines_untouched(self) -> None:
        rows = _rss_news_rows([
            {"doc": "a", "headline": "TGA transparency consultation", "pub": "2026-07-01"},
            {"doc": "b", "headline": "EMA annual report published", "pub": "2026-07-01"},
        ])
        deduped = cs.dedupe_news_cards(_build_cards_from_rows(rows))
        self.assertTrue(all(not c.merged_into for c in deduped))

    def test_headline_normalization_whitespace_case(self) -> None:
        rows = _rss_news_rows([
            {"doc": "a", "headline": "Should TGA  publish GMP Certificates?", "pub": "2026-07-01"},
            {"doc": "b", "headline": "should tga publish gmp certificates?", "pub": "2026-06-29"},
        ])
        deduped = cs.dedupe_news_cards(_build_cards_from_rows(rows))
        self.assertEqual(len([c for c in deduped if not c.merged_into]), 1)

    def test_recall_kinds_not_touched_by_news_dedup(self) -> None:
        # 회수 유형은 news dedup 대상 아님(merge_recall_cards 소관).
        rows = _recall_rows("한국제약(주)", "함량부적합 회수", "2026-06-02", ["가정", "나정"])
        deduped = cs.dedupe_news_cards(_build_cards_from_rows(rows))
        self.assertTrue(all(not c.merged_into for c in deduped))


class RenderPlanTest(unittest.TestCase):
    """R1-d(fork A안): compute_render_plan == assemble_brief_skeleton 순서 공유."""

    def test_render_order_matches_page_card_order(self) -> None:
        cards = cs.merge_recall_cards(_all_fixture_cards())
        plan = cs.compute_render_plan(cards)
        page = cs.assemble_brief_skeleton(cards)
        visible = [c for c in cards if not c.merged_into]
        # render_order 는 0..N-1 연속, 가시 카드 전원에 부여(멤버 제외).
        self.assertEqual(sorted(p["render_order"] for p in plan.values()),
                         list(range(len(visible))))
        # render_order 오름차순 == 페이지 등장 순서(동일 정렬 helper 공유 검증).
        by_order = sorted(visible, key=lambda c: plan[c.card_id]["render_order"])
        positions = [page.index(c.markdown) for c in by_order]
        self.assertEqual(positions, sorted(positions))

    def test_members_get_no_render_order(self) -> None:
        rows = _recall_rows("한국제약(주)", "함량부적합 회수", "2026-06-02",
                            ["가정", "나정", "다정"])
        cards = cs.merge_recall_cards(_build_cards_from_rows(rows))
        plan = cs.compute_render_plan(cards)
        member_ids = [c.card_id for c in cards if c.merged_into]
        self.assertEqual(len(member_ids), 2)
        for mid in member_ids:
            self.assertNotIn(mid, plan)

    def test_group_label_threshold_on_off(self) -> None:
        # 글로벌 ≥4 → 제품군 group_label 부여, ≤3 → 전부 빈 라벨(평면).
        glob = [n for n in FIXTURES
                if cs.build_card_scaffold(_load_input(n)["row"],
                                          _load_input(n)["raw"]).section == "global"]
        self.assertGreaterEqual(len(glob), 4)
        many = [cs.build_card_scaffold(_load_input(n)["row"], _load_input(n)["raw"])
                for n in glob]
        plan_many = cs.compute_render_plan(many)
        self.assertTrue(any(p["group_label"] for p in plan_many.values()))
        few = many[:3]
        plan_few = cs.compute_render_plan(few)
        self.assertTrue(all(not p["group_label"] for p in plan_few.values()))


class ForbiddenMarkdownGuardTest(unittest.TestCase):
    """A2 — 금지 마크다운 가드: raw 입력에 금지 토큰이 있어도 최종 markdown 에 0."""

    def _admin_row_with_forbidden(self, expose_cont: str) -> tuple[dict, dict]:
        """admin-action 기반, EXPOSE_CONT 에 금지 토큰을 심은 (row, raw)."""
        return (
            {"date": "2026-06-01", "document_id": "adm-forbidden-01",
             "firm": "테스트제약", "headline": "행정처분",
             "language": "KO", "modality": "Chemical",
             "raw_fetch_ok": True, "signal_tier": "Tier 2",
             "source": "MFDS", "type_or_class": "admin-action",
             "evidence_candidate": "A"},
            {"EXPOSE_CONT": expose_cont,
             "ADM_DISPS_SEQ": "99999",
             "ADM_DISPS_NAME": "업무정지"},
        )

    def _recall_row_with_forbidden(self, rtrvl_resn: str) -> tuple[dict, dict]:
        """recall-quality 기반, RTRVL_RESN 에 금지 토큰을 심은 (row, raw)."""
        return (
            {"date": "2026-06-01", "document_id": "recall-forbidden-01",
             "firm": "테스트제약", "headline": "회수",
             "language": "KO", "modality": "Chemical",
             "raw_fetch_ok": True, "signal_tier": "Tier 2",
             "source": "MFDS", "type_or_class": "recall-quality"},
            {"ENTRPS": "테스트제약", "PRDUCT": "위반약정",
             "RTRVL_RESN": rtrvl_resn},
        )

    def test_admin_expose_cont_with_all_forbidden_tokens(self) -> None:
        """W2 표·W3 인용 경로: EXPOSE_CONT 에 금지 토큰 전종 → 최종 markdown 0."""
        poison = "위반 [!WARNING] 내용 [!NOTE] 사항 +++ <toggle> 중간 </toggle> 끝 [TOC] [!IMPORTANT] [!TIP] [!CAUTION] <toggle x>"
        row, raw = self._admin_row_with_forbidden(poison)
        card = cs.build_card_scaffold(row, raw)
        found = cs.assert_no_forbidden_markdown(card.markdown)
        self.assertEqual(found, [], f"금지 토큰 잔존: {found}")
        for tok in cs.FORBIDDEN_MARKDOWN:
            self.assertNotIn(tok, card.markdown)

    def test_recall_rtrvl_resn_with_forbidden_tokens(self) -> None:
        """W3 인용 경로: RTRVL_RESN 에 금지 토큰 → 최종 markdown 0."""
        poison = "함량부적합 [!WARNING] 회수 +++ <toggle>위험</toggle>"
        row, raw = self._recall_row_with_forbidden(poison)
        card = cs.build_card_scaffold(row, raw)
        found = cs.assert_no_forbidden_markdown(card.markdown)
        self.assertEqual(found, [], f"금지 토큰 잔존: {found}")

    def test_w2_table_value_with_forbidden_tokens(self) -> None:
        """W2 표 경로: firm 에 금지 토큰이 있어도 최종 markdown 0."""
        row, raw = self._admin_row_with_forbidden("정상 내용")
        raw["firm"] = "제약 [!WARNING] 회사"
        row["firm"] = "제약 [!WARNING] 회사"
        card = cs.build_card_scaffold(row, raw)
        found = cs.assert_no_forbidden_markdown(card.markdown)
        self.assertEqual(found, [], f"금지 토큰 잔존: {found}")

    def test_neutralize_is_noop_on_clean_input(self) -> None:
        """clean 입력 → _neutralize_forbidden 은 no-op (golden 안정성 전제)."""
        clean = "정상 텍스트 <callout> > 인용 <details> <table> ### H3 ---"
        self.assertEqual(cs._neutralize_forbidden(clean), clean)

    def test_neutralize_preserves_allowed_syntax(self) -> None:
        """허용 문법(<callout>·>·<details>·<table>·<table_of_contents/>·### H3·---)은
        금지 토큰 정화 후에도 그대로."""
        allowed = [
            "<callout icon=\"📌\" color=\"blue_bg\">", "</callout>",
            "> 원문 인용", "<details>", "</details>",
            "<table>", "</table>", "<table_of_contents/>",
            "### 제목", "---",
            "{{W1}}", "{{W5}}", "{{TITLE_ISSUE}}",
        ]
        for token in allowed:
            mixed = f"before {token} after [!WARNING] end"
            result = cs._neutralize_forbidden(mixed)
            self.assertIn(token, result, f"허용 토큰 손상: {token}")
            self.assertNotIn("[!WARNING]", result)

    def test_merged_recall_with_forbidden_tokens(self) -> None:
        """병합 경로: 품목명에 금지 토큰 → 병합 후 markdown 0."""
        rows = _recall_rows("테스트제약", "함량부적합 [!WARNING] 회수", "2026-06-02",
                            ["가정 +++ 이상", "나정 <toggle>위험</toggle>", "다정"])
        cards = _build_cards_from_rows(rows)
        merged = cs.merge_recall_cards(cards)
        rep = merged[0]
        found = cs.assert_no_forbidden_markdown(rep.markdown)
        self.assertEqual(found, [], f"병합 대표 금지 토큰 잔존: {found}")

    def test_recall_rtrvl_resn_overlong_quote_is_truncated(self) -> None:
        """A3: 2000자+ 무종결 RTRVL_RESN 의 '>' 인용 라인이 형제 분기처럼 250자
        절단돼 Notion rich-text 한도(2000자)를 넘지 않는다. 옛 무절단 분기는 전체
        회수사유를 그대로 '>' 한 줄로 내보내 한도 초과 가능했다."""
        # 종결부호 없는 한국어 장문(>2000자) — _split_sentences 가 통째 반환하던 경로.
        long_resn = "회수사유 " + "가나다라마바사아자차카타파하" * 200
        self.assertGreater(len(long_resn), 2000)
        row, raw = self._recall_row_with_forbidden(long_resn)
        card = cs.build_card_scaffold(row, raw)
        quote_lines = [ln for ln in card.markdown.splitlines() if ln.startswith("> ")]
        self.assertTrue(quote_lines, "W3 인용 라인이 생성돼야 함(recall-quality=Evidence A)")
        for ln in quote_lines:
            # '> ' 접두(2) + 250자 + '…'(1) = 최대 253. 2000 한도 대비 충분히 짧다.
            self.assertLessEqual(len(ln), 253, f"인용 라인 과길이: {len(ln)}")
        # A2 불변식: 입력 기인 금지 토큰 부재(가드가 이 경로에서도 [] 를 반환).
        self.assertEqual(cs.assert_no_forbidden_markdown(card.markdown), [])


class SplitSentencesKoreanDateTest(unittest.TestCase):
    """D6 2026-09-11 — `_split_sentences`/`_truncate_at_sentence` 가 한국어 날짜
    "2026. 4. 1." 의 내부 마침표를 문장 경계로 오인하지 않는다(08-31
    admin-2026006476 실사례 — 인용에 "4." 한 조각만 남는 사고)."""

    def test_korean_date_kept_whole_inside_first_sentence(self) -> None:
        text = "동 업체는 2026. 4. 1. 처분을 받았다. 이후 회수를 진행했다."
        segs = cs._split_sentences(text)
        self.assertEqual(len(segs), 2, segs)
        self.assertIn("2026. 4. 1. 처분을 받았다.", segs[0])
        self.assertEqual(segs[1], "이후 회수를 진행했다.")

    def test_digit_led_second_sentence_still_splits(self) -> None:
        # ★트레이드오프: 마침표 뒤가 숫자라는 이유만으로(순수 lookahead) 전부 막으면
        # 이 문장처럼 앞 토큰이 숫자가 아닌 정상 2문장까지 합쳐진다 — 그래서 규칙은
        # "앞 토큰도 숫자(≤4자리)일 때만" 막도록 좁혔다(_is_protected_period 참조).
        # 문장이 숫자로 시작하는 경우는 드물어 이 좁힌 규칙으로도 날짜 사고는 막힌다.
        text = "기준 98% 미만. 2차 시험 실시."
        segs = cs._split_sentences(text)
        self.assertEqual(segs, ["기준 98% 미만.", "2차 시험 실시."])

    def test_english_sentences_unaffected(self) -> None:
        segs = cs._split_sentences("The firm failed. It recalled lots.")
        self.assertEqual(segs, ["The firm failed.", "It recalled lots."])

    def test_truncate_at_sentence_does_not_cut_inside_korean_date(self) -> None:
        # limit(20)이 날짜 한가운데("2026. 4." 뒤·"1." 앞)에 떨어진다 — 옛 구현은 헤드
        # 안의 마지막 마침표(날짜 내부)에서 잘라 "…2026. 4." 처럼 날짜가 끊긴 채 남았다.
        # 날짜 내부 마침표는 경계가 아니므로 유효한 문장 경계가 head 안에 없고, 결과는
        # 문장부호 없이 "…" 로만 끝나야 한다.
        text = "동 업체는 2026. 4. 1. 처분을 받았다. 이후 회수를 진행했다."
        truncated = cs._truncate_at_sentence(text, 20)
        self.assertEqual(truncated, "동 업체는 2026. 4. 1. 처분…")
        self.assertNotIn("…2026.", truncated)
        self.assertNotIn("…2026. 4.", truncated)
        # 대조: limit 이 첫 문장 전체(26자)를 담을 만큼 넉넉하되 둘째 문장까진 못 담으면
        # 문장 경계(온전한 날짜 포함)에서 정확히 자른다.
        truncated_full = cs._truncate_at_sentence(text, 30)
        self.assertEqual(truncated_full, "동 업체는 2026. 4. 1. 처분을 받았다.")


class ExcerptProseInputGoldenTest(unittest.TestCase):
    """WHY-1 #1/#2 — WHOPIR/WL excerpt 가 prose_input 에 반영되되 Evidence 는 불변(B).

    신규 golden 2종(기존 16종과 분리 — page.expected.md·16-count 불변 유지). 두 키는
    _prose_input 의 issue_or_reason·body_excerpt _first 폴백에만 추가됐으므로:
      - issue_or_reason 이 링크텍스트(anchor_text)/subject 대신 excerpt 를 가리킨다.
      - markdown(슬롯 {{W5}})·Evidence 판정은 불변(인용 승격 아님 → 여전히 B·무 '>').
    """

    _EXCERPT_FIXTURES = ("who_inspection_excerpt", "warning_letter_excerpt")

    def test_excerpt_fixtures_byte_identical(self) -> None:
        for name in self._EXCERPT_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                got_json_str = json.dumps(card.to_dict(), ensure_ascii=False,
                                          indent=2, sort_keys=True)
                if _UPDATE:
                    _write(os.path.join(GOLDEN, f"{name}.expected.md"), card.markdown)
                    _write(os.path.join(GOLDEN, f"{name}.expected.json"), got_json_str)
                    continue
                expected_md = _read(os.path.join(GOLDEN, f"{name}.expected.md"))
                self.assertEqual(card.markdown, expected_md)
                expected_json = json.loads(_read(os.path.join(GOLDEN, f"{name}.expected.json")))
                self.assertEqual(json.loads(got_json_str), expected_json)

    def test_whopir_excerpt_feeds_issue_or_reason_and_body(self) -> None:
        fx = _load_input("who_inspection_excerpt")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        excerpt = fx["raw"]["whopir_excerpt"]
        # excerpt 가 링크텍스트(anchor_text "WHOPIR: Site Z…") 대신 issue_or_reason 선두.
        self.assertTrue(excerpt.startswith(card.prose_input["issue_or_reason"][:30]))
        self.assertNotEqual(card.prose_input["issue_or_reason"], fx["raw"]["anchor_text"])
        self.assertTrue(card.prose_input["body_excerpt"])

    def test_wl_body_excerpt_feeds_issue_or_reason_over_subject(self) -> None:
        fx = _load_input("warning_letter_excerpt")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        excerpt = fx["raw"]["wl_body_excerpt"]
        # excerpt 가 subject("CGMP/Finished…") 대신 issue_or_reason 선두.
        self.assertTrue(excerpt.startswith(card.prose_input["issue_or_reason"][:30]))
        self.assertNotEqual(card.prose_input["issue_or_reason"], fx["raw"]["subject"])

    def test_excerpt_does_not_promote_to_evidence_a(self) -> None:
        # §6: prose_input(W5/W6/W7)만 보강 — W3 인용(Evidence A) 승격 아님.
        for name in self._EXCERPT_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                self.assertEqual(card.evidence, "B")
                self.assertNotIn("\n> ", card.markdown)

    def test_excerpt_key_does_not_change_rendered_markdown(self) -> None:
        # excerpt 는 prose_input(JSON 슬롯 입력)만 바꾸고 렌더 markdown 은 안 바꾼다.
        # 동일 fixture 에서 excerpt 키만 제거 → markdown 바이트 동일(슬롯 {{W5}} 렌더).
        keys = {"who_inspection_excerpt": "whopir_excerpt",
                "warning_letter_excerpt": "wl_body_excerpt"}
        for name, key in keys.items():
            with self.subTest(fixture=name):
                fx = _load_input(name)
                with_excerpt = cs.build_card_scaffold(fx["row"], fx["raw"])
                raw_without = {k: v for k, v in fx["raw"].items() if k != key}
                without_excerpt = cs.build_card_scaffold(fx["row"], raw_without)
                self.assertEqual(with_excerpt.markdown, without_excerpt.markdown)
                self.assertNotEqual(with_excerpt.prose_input["issue_or_reason"],
                                    without_excerpt.prose_input["issue_or_reason"])


class Fda483GoldenTest(unittest.TestCase):
    """WHY-1 #3 — FDA 483/EIR 신규 kind `fda-483` golden(기존 golden 과 분리, 바이트 불변 유지).

    483 = Tier 3 결함 원본. excerpt(fda483_excerpt)는 prose_input(W5/W6/W7)만 보강하고
    W3 인용(Evidence A) 승격은 아님(§5 — 여전히 Evidence B·무 '>'). W2 에 제조소·FEI·시설/
    유형·실사일이 들어가고, W8 공식원본은 건별 483 PDF(/media/<id>/download)를 가리킨다.
    """

    _NAME = "fda_483"

    def test_fda483_fixture_byte_identical(self) -> None:
        fx = _load_input(self._NAME)
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        got_json_str = json.dumps(card.to_dict(), ensure_ascii=False,
                                  indent=2, sort_keys=True)
        if _UPDATE:
            _write(os.path.join(GOLDEN, f"{self._NAME}.expected.md"), card.markdown)
            _write(os.path.join(GOLDEN, f"{self._NAME}.expected.json"), got_json_str)
            return
        expected_md = _read(os.path.join(GOLDEN, f"{self._NAME}.expected.md"))
        self.assertEqual(card.markdown, expected_md)
        expected_json = json.loads(_read(os.path.join(GOLDEN, f"{self._NAME}.expected.json")))
        self.assertEqual(json.loads(got_json_str), expected_json)

    def test_fda483_kind_section_and_evidence_b(self) -> None:
        fx = _load_input(self._NAME)
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertEqual(card.kind, "fda-483")
        self.assertEqual(card.section, "global")
        self.assertEqual(card.evidence, "B")            # §5 — Evidence B(인용 승격 아님)
        self.assertNotIn("\n> ", card.markdown)         # B → W3 원문 인용 없음
        self.assertNotIn("{{W4", card.markdown)         # 번역 토큰 없음

    def test_fda483_excerpt_feeds_prose_over_meta(self) -> None:
        fx = _load_input(self._NAME)
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        excerpt = fx["raw"]["fda483_excerpt"]
        # excerpt 가 headline/메타가 아니라 issue_or_reason·body_excerpt 선두를 채운다.
        self.assertTrue(excerpt.startswith(card.prose_input["issue_or_reason"][:30]))
        self.assertTrue(excerpt.startswith(card.prose_input["body_excerpt"][:30]))

    def test_fda483_excerpt_key_does_not_change_markdown(self) -> None:
        # excerpt 는 prose_input 만 바꾸고 렌더 markdown 은 안 바꾼다(슬롯 {{W5}} 렌더).
        fx = _load_input(self._NAME)
        with_excerpt = cs.build_card_scaffold(fx["row"], fx["raw"])
        raw_without = {k: v for k, v in fx["raw"].items() if k != "fda483_excerpt"}
        without_excerpt = cs.build_card_scaffold(fx["row"], raw_without)
        self.assertEqual(with_excerpt.markdown, without_excerpt.markdown)
        self.assertNotEqual(with_excerpt.prose_input["issue_or_reason"],
                            without_excerpt.prose_input["issue_or_reason"])

    def test_fda483_w2_and_official_pdf_link(self) -> None:
        fx = _load_input(self._NAME)
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        # W2 에 제조소·FEI·시설/유형·실사일
        self.assertIn("**제조소/업체**", card.markdown)
        self.assertIn("FEI 3015156709", card.markdown)
        self.assertIn("Outsourcing Facility", card.markdown)
        self.assertIn("**실사일**", card.markdown)
        # W8 공식원본 = 건별 483 PDF
        self.assertIn("/media/192439/download", card.markdown)
        # 금지 마크다운 부재
        self.assertEqual(cs.assert_no_forbidden_markdown(card.markdown), [])


class Fda483DeterministicDetailTest(unittest.TestCase):
    """FDA 483 Observation 결정론 상세보기 — raw.fda_483_observations 가 있을 때만 web-card 추가."""

    def test_fda483_observations_emit_detail(self) -> None:
        fx = _load_input("fda_483_observations")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card()
        dd = wc["deterministic_detail"]
        self.assertEqual(dd["type"], "fda_483_observations")
        self.assertEqual(dd["count"], 2)
        self.assertEqual(dd["observations"][0]["number"], "1")
        self.assertIn("failure to thoroughly review", dd["observations"][0]["deficiency"])

    def test_fda483_without_observations_has_no_detail(self) -> None:
        fx = _load_input("fda_483")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card()
        self.assertNotIn("deterministic_detail", wc)

    def test_invalid_observation_rows_yield_no_detail(self) -> None:
        fx = _load_input("fda_483")
        raw = dict(fx["raw"])
        raw["fda_483_observations"] = [{"number": 1, "deficiency": "", "detail": "x"}]
        wc = cs.build_card_scaffold(fx["row"], raw).to_web_card()
        self.assertNotIn("deterministic_detail", wc)

    def test_non_483_ignores_observation_raw(self) -> None:
        fx = _load_input("warning_letter_chemical")
        raw = dict(fx["raw"])
        raw["fda_483_observations"] = [{"number": "1", "deficiency": "Do not render"}]
        wc = cs.build_card_scaffold(fx["row"], raw).to_web_card()
        self.assertNotIn("deterministic_detail", wc)

    # ── [실사관 표기 2026-07-30] raw.fda483_inspectors → deterministic_detail.inspectors ──
    def test_inspectors_pass_through_when_present(self) -> None:
        fx = _load_input("fda_483_observations")
        raw = dict(fx["raw"])
        raw["fda483_inspectors"] = ["Jose F Velez", "Ivis L Negron Torres"]
        wc = cs.build_card_scaffold(fx["row"], raw).to_web_card()
        self.assertEqual(wc["deterministic_detail"]["inspectors"],
                          ["Jose F Velez", "Ivis L Negron Torres"])

    def test_inspectors_key_absent_when_raw_key_missing(self) -> None:
        # 기존 fixture(raw.fda483_inspectors 미보유) → 키 자체가 없다(골든 바이트 불변 근거).
        fx = _load_input("fda_483_observations")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card()
        self.assertNotIn("inspectors", wc["deterministic_detail"])

    def test_inspectors_key_absent_when_raw_value_is_empty_or_invalid(self) -> None:
        fx = _load_input("fda_483_observations")
        for bad in ([], None, "Jose F Velez", 42, {}):
            with self.subTest(bad=bad):
                raw = dict(fx["raw"])
                raw["fda483_inspectors"] = bad
                wc = cs.build_card_scaffold(fx["row"], raw).to_web_card()
                self.assertNotIn("inspectors", wc["deterministic_detail"])


def _callout_colors(md: str) -> list[str]:
    import re
    return re.findall(r'color="([a-z_]+)"', md)


class AdminL1VerifyTest(unittest.TestCase):
    """E2 — admin-action 듀얼링크가 raw.admin_l1_verify 를 존중.

    None(flag off=기본)=현행 seq→L1 단언(골든 불변) · "pass"=검증된 L1 · "fail"=L2 인덱스+⚠️.
    """
    _ROW = {"official_url": "https://www.data.go.kr/data/15058457/openapi.do"}

    def _official(self, raw):
        _info, official, fallback = cs._dual_links("admin-action", self._ROW, raw)
        return official, fallback

    def test_verify_none_is_current_behavior(self):
        official, fb = self._official({"ADM_DISPS_SEQ": "2026004188"})
        self.assertEqual(
            official,
            "https://nedrug.mfds.go.kr/pbp/CCBAO01/getItem?dispsApplySeq=2026004188")
        self.assertFalse(fb)

    def test_verify_pass_is_verified_l1(self):
        official, fb = self._official(
            {"ADM_DISPS_SEQ": "2026004188", "admin_l1_verify": "pass"})
        self.assertIn("getItem?dispsApplySeq=2026004188", official)
        self.assertFalse(fb)  # 검증됨 → ⚠️ 없음

    def test_verify_fail_demotes_to_l2_index(self):
        official, fb = self._official(
            {"ADM_DISPS_SEQ": "2026004188", "admin_l1_verify": "fail"})
        self.assertEqual(official, "https://nedrug.mfds.go.kr/pbp/CCBAO01")
        self.assertTrue(fb)  # 죽은 후보 → L2 인덱스 + ⚠️

    def test_no_seq_is_l2_index(self):
        official, fb = self._official({})
        self.assertEqual(official, "https://nedrug.mfds.go.kr/pbp/CCBAO01")
        self.assertTrue(fb)

    def test_footer_labels_l2_list_fallback(self):
        md = cs._footer_block("admin-action", self._ROW,
                              {"ADM_DISPS_SEQ": "2026004188", "admin_l1_verify": "fail"},
                              cs.DEFAULT_CONFIG)
        self.assertIn("📎 공식원본(목록)", md)

    def test_footer_labels_l2_dataset_fallback(self):
        self.assertEqual(
            cs._official_label("https://www.data.go.kr/data/15058457/openapi.do", True),
            "공식원본(데이터셋)")

    # ── [소스확장 2026-07-02] 검사·실사 결과 PDF 링크 승격 ──────────────────────────────
    def test_who_inspection_promotes_result_pdf(self):
        # WHOPIR 결과 PDF(raw.pdf_url)가 공식원본으로 승격(종전 official_url=HTML 페이지).
        row = {"official_url": "https://who.int/whopir-site-z"}
        raw = {"pdf_url": "https://who.int/files/whopir-z.pdf"}
        _info, official, _fb = cs._dual_links("who-inspection", row, raw)
        self.assertEqual(official, "https://who.int/files/whopir-z.pdf")
        self.assertTrue(cs._official_is_pdf(official))

    def test_who_inspection_falls_back_without_pdf(self):
        # pdf_url 부재 시 official_url 로 graceful 폴백.
        row = {"official_url": "https://who.int/whopir-site-z"}
        _info, official, _fb = cs._dual_links("who-inspection", row, {})
        self.assertEqual(official, "https://who.int/whopir-site-z")

    def test_gmp_inspection_download_url_fallback(self):
        # source_url 부재 시 raw.download_url(결과 PDF)로 폴백(belt-and-suspenders).
        row = {}
        raw = {"download_url": "https://nedrug.mfds.go.kr/download/gmp-0007.pdf"}
        _info, official, _fb = cs._dual_links("gmp-inspection", row, raw)
        self.assertEqual(official, "https://nedrug.mfds.go.kr/download/gmp-0007.pdf")

    def test_who_noc_unchanged_by_inspection_promotion(self):
        # who-noc/who-news 는 else 경로 유지 — pdf_url 이 있어도 official_url 만 노출.
        row = {"official_url": "https://who.int/noc-page"}
        raw = {"pdf_url": "https://who.int/should-not-use.pdf"}
        _info, official, _fb = cs._dual_links("who-noc", row, raw)
        self.assertEqual(official, "https://who.int/noc-page")


class EvidenceUrlQualityGateTest(unittest.TestCase):
    """[정보출처 링크 품질 게이트 2026-09-10] 09-07호 MFDS 카드 9건 재현 — `_dual_links`
    가 api_query(data.go.kr 오픈API, serviceKey= 포함)를 정보출처로 그대로 내보내
    방문자가 SERVICE_KEY_IS_NOT_REGISTERED_ERROR JSON 을 봤다. `grm_findings.
    evidence_url_quality_error`(단일 진실원)를 재사용한 게이트가 api_query/source_url/
    official_url 후보 중 그 분류기를 통과하는 첫 값만 info 로 채택하는지 확인한다.
    official(📎, data.go.kr 데이터셋 폴백 "(데이터셋)" 라벨)은 의도된 설계라 게이트
    대상이 아니다 — 이 클래스가 official 이 무변형인 것도 함께 고정한다."""

    _API_URL = ("https://apis.data.go.kr/1471000/MdcinExaathrService04/"
               "getMdcinExaathrList04?serviceKey=SECRET&pageNo=1&numOfRows=100"
               "&type=json&order=Y")
    _NEDRUG_URL = "https://nedrug.mfds.go.kr/pbp/CCBAO01/getItem?dispsApplySeq=2026009999"

    _ROW = {
        "date": "2026-09-01",
        "document_id": "admin-2026009999",
        "firm": "테스트제약",
        "headline": "판매업무정지 처분",
        "language": "KO",
        "modality": "Chemical",
        "raw_fetch_ok": True,
        "signal_tier": "Tier 2",
        "site_country": "대한민국",
        "source": "MFDS",
        "type_or_class": "admin-action",
        "api_query": _API_URL,
        "source_url": _NEDRUG_URL,
        "official_url": _NEDRUG_URL,
    }
    _RAW = {"ADM_DISPS_SEQ": "2026009999", "ADM_DISPS_NAME": "판매업무정지 1개월",
           "EXPOSE_CONT": "품질부적합 확인"}

    def test_dual_links_drops_service_key_api_query_for_mfds_admin_action(self):
        kind = cs.resolve_kind(self._ROW)
        self.assertEqual(kind, "admin-action")
        info, official, _fallback = cs._dual_links(kind, self._ROW, self._RAW)
        self.assertNotIn("serviceKey", info)
        self.assertNotIn("apis.data.go.kr", info)
        self.assertEqual(info, self._NEDRUG_URL)
        # official 은 raw.ADM_DISPS_SEQ 기반 L1(§ _official_admin) — 게이트 무관 무변형.
        self.assertEqual(official, self._ROW["official_url"])

    def test_to_web_card_drops_service_key_api_query_for_mfds_admin_action(self):
        wc = cs.build_card_scaffold(self._ROW, self._RAW).to_web_card()
        info_url = wc["sources"]["info_url"]
        self.assertNotIn("serviceKey", info_url)
        self.assertNotIn("apis.data.go.kr", info_url)
        self.assertEqual(info_url, self._NEDRUG_URL)
        self.assertEqual(wc["sources"]["official_url"], self._ROW["official_url"])

    def test_footer_block_drops_service_key_api_query_for_mfds_admin_action(self):
        md = cs._footer_block("admin-action", self._ROW, self._RAW, cs.DEFAULT_CONFIG)
        self.assertNotIn("serviceKey", md)
        self.assertNotIn("apis.data.go.kr", md)
        self.assertIn(self._NEDRUG_URL, md)

    def test_non_mfds_clean_source_url_unaffected(self):
        # 비MFDS(FR) + 깨끗한 source_url → 게이트 통과 후보가 그대로 첫 값으로 뽑힌다
        # (종전 `_first(...)` 동작과 바이트 동일 — 대다수 소스는 무변형).
        row = {"source": cs.SOURCE_FR,
              "source_url": "https://www.federalregister.gov/documents/2026/09/01/x"}
        info, official, _fallback = cs._dual_links("guidance", row, {})
        self.assertEqual(info, row["source_url"])
        self.assertEqual(official, "")  # official_url 부재 → 빈 문자열(기존 동작 무변형)


class WebCardGoldenTest(unittest.TestCase):
    """P1 — `grm-web-card/v1` 카드 직렬화 골든 + 필드 소유권/verbatim/불변식.

    per-card 골든은 render_entry={} 로 직렬화(render_order/group_label=null) — 카드 고유
    필드만 동결한다. 브리프 단위 정렬(render_order/group_label)은 WebBriefGoldenTest 가 동결.
    """

    def test_each_webcard_byte_identical(self) -> None:
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                wc = card.to_web_card({})
                got = json.dumps(wc, ensure_ascii=False, indent=2, sort_keys=True)
                path = os.path.join(GOLDEN, f"{name}.expected.webcard.json")
                if _UPDATE:
                    _write(path, got)
                    continue
                self.assertEqual(json.loads(got), json.loads(_read(path)),
                                 f"{name}: web-card JSON 이 golden 과 다름")

    def test_determinism_byte_for_byte(self) -> None:
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                a = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({"render_order": 3})
                b = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({"render_order": 3})
                self.assertEqual(json.dumps(a, ensure_ascii=False, sort_keys=True),
                                 json.dumps(b, ensure_ascii=False, sort_keys=True))

    def test_llm_slots_empty_code_fields_set(self) -> None:
        # 필드 소유권: LLM 슬롯만 빈 placeholder, 코드 필드는 결정값.
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({})
                self.assertEqual(wc["title_issue"], "")
                self.assertEqual(wc["summary"], "")
                self.assertEqual(wc["key_facts"], [])
                self.assertEqual(wc["implication"], "")
                self.assertEqual(wc["checks"], [])
                # 코드 필드는 채워짐
                self.assertTrue(wc["agency"])
                self.assertTrue(wc["card_type"])
                self.assertIn(wc["category"],
                              {"Warning Letter", "Guidance", "Guideline", "Other"})
                self.assertIn(wc["evidence_level"], {"A", "B", "C"})
                self.assertIn(wc["signal_label"], {"High", "Med", "Low"})
                self.assertIsInstance(wc["signal_tier"], int)
                self.assertTrue(wc["facts"])

    def test_facts_verbatim_no_markup(self) -> None:
        # facts[].value = _w2_rows 값에서 백틱만 벗긴 verbatim. 마크업 부재(불변식 #6).
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                wc = card.to_web_card({})
                expected = [{"label": l, "value": cs._plain(v)}
                            for l, v in cs._w2_rows(card.kind, fx["row"], fx["raw"])]
                self.assertEqual(wc["facts"], expected)
                for f in wc["facts"]:
                    self.assertNotIn("`", f["value"])

    def test_headline_target_verbatim(self) -> None:
        # 비병합 headline_target = _headline_target(row) (제목과 동일 단일원천).
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({})
                self.assertEqual(wc["headline_target"], cs._headline_target(fx["row"]))

    def test_sources_match_dual_links(self) -> None:
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                info, official, _fb = cs._dual_links(card.kind, fx["row"], fx["raw"])
                wc = card.to_web_card({})
                self.assertEqual(wc["sources"]["info_url"], info)
                self.assertEqual(wc["sources"]["official_url"], official)
                self.assertEqual(wc["sources"]["link_check"],
                                 {"info": "pending", "official": "pending"})

    def test_id_is_document_id_not_card_id(self) -> None:
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({})
                self.assertEqual(wc["id"], fx["row"].get("document_id", ""))
                self.assertNotIn("::", wc["id"])

    def test_evidence_quote_invariant(self) -> None:
        # A ⟺ quotes 비지 않음(quote 소스 있을 때) · B/C → quotes==[].
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                wc = card.to_web_card({})
                if card.evidence == "A":
                    quote = cs._quote_source(card.kind, fx["raw"])
                    self.assertEqual(bool(wc["quotes"]), bool(quote))
                else:
                    self.assertEqual(wc["quotes"], [])

    def test_ko_translation_null_nonko_empty(self) -> None:
        # KO(MFDS) Evidence A → translation null. 비KO Evidence A → translation "".
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                if not (card.evidence == "A" and card.to_web_card({})["quotes"]):
                    continue
                lang = cs._language(fx["row"], card.kind)
                wc = card.to_web_card({})
                for q in wc["quotes"]:
                    if lang == "KO":
                        self.assertIsNone(q["translation"])
                    else:
                        self.assertEqual(q["translation"], "")

    def test_no_card_markup(self) -> None:
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({})
                self.assertEqual(cs.assert_no_card_markup(wc), [])

    def test_modality_null_for_normative_kinds(self) -> None:
        for name in WEBCARD_FIXTURES:
            with self.subTest(fixture=name):
                fx = _load_input(name)
                card = cs.build_card_scaffold(fx["row"], fx["raw"])
                wc = card.to_web_card({})
                if card.kind in cs._NORMATIVE_KINDS:
                    self.assertIsNone(wc["modality"])

    def test_render_entry_passthrough(self) -> None:
        fx = _load_input("guidance_fr")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card(
            {"render_order": 7, "group_label": "💊 합성의약품"})
        self.assertEqual(wc["render_order"], 7)
        self.assertEqual(wc["group_label"], "💊 합성의약품")
        # 빈 group_label → null
        wc2 = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card(
            {"render_order": 7, "group_label": ""})
        self.assertIsNone(wc2["group_label"])


class WebMergedRecallTest(unittest.TestCase):
    """P1 §3.7 — 병합 대표 카드 web-card 골든 + merged_count/items/headline."""

    def _rep(self):
        rows = json.loads(_read(os.path.join(GOLDEN, "recall_merged.input.json")))["rows"]
        cards = cs.merge_recall_cards(_build_cards_from_rows(rows))
        return cards[0]

    def test_merged_webcard_byte_identical(self) -> None:
        wc = self._rep().to_web_card({})
        got = json.dumps(wc, ensure_ascii=False, indent=2, sort_keys=True)
        path = os.path.join(GOLDEN, "recall_merged.expected.webcard.json")
        if _UPDATE:
            _write(path, got)
            return
        self.assertEqual(json.loads(got), json.loads(_read(path)))

    def test_merged_fields(self) -> None:
        wc = self._rep().to_web_card({})
        self.assertEqual(wc["merged_count"], 3)
        self.assertEqual(wc["merged_items"],
                         ["아세트아미노펜정 500mg", "아세트아미노펜정 325mg",
                          "이부프로펜정 200mg"])
        self.assertIn("외 2품목", wc["headline_target"])
        prod = [f for f in wc["facts"] if f["label"] == "제품"]
        self.assertEqual(prod, [{"label": "제품", "value": "아세트아미노펜정 500mg 외 2품목"}])
        self.assertEqual(cs.assert_no_card_markup(wc), [])

    def test_non_merged_merged_count_one(self) -> None:
        fx = _load_input("recall_quality_chemical")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({})
        self.assertEqual(wc["merged_count"], 1)
        self.assertEqual(wc["merged_items"], [])


class WebBriefGoldenTest(unittest.TestCase):
    """P1 §3.2 — assemble_web_brief 골든 + 브리프 불변식(정렬·제외·집계)."""

    def _cards(self) -> list:
        return cs.merge_recall_cards(
            [cs.build_card_scaffold(_load_input(n)["row"], _load_input(n)["raw"])
             for n in FIXTURES])

    def _brief(self) -> dict:
        return cs.assemble_web_brief(self._cards(), WEB_BRIEF_META)

    def test_brief_web_byte_identical(self) -> None:
        brief = self._brief()
        got = json.dumps(brief, ensure_ascii=False, indent=2, sort_keys=True)
        path = os.path.join(GOLDEN, "brief_web.expected.json")
        if _UPDATE:
            _write(path, got)
            return
        self.assertEqual(json.loads(got), json.loads(_read(path)))

    def test_schema_and_brief_meta(self) -> None:
        brief = self._brief()
        self.assertEqual(brief["schema_version"], "grm-web-card/v1")
        b = brief["brief"]
        self.assertEqual(b["run_date_kst"], "2026-06-22")
        self.assertEqual(b["window"], "2026-06-15 ~ 2026-06-22")
        self.assertEqual(b["tldr"], [])           # LLM placeholder
        self.assertTrue(b["ai_disclosure"])
        self.assertEqual(b["coverage"]["intake_total"], len(FIXTURES))
        self.assertEqual(b["coverage"]["rendered"], len(brief["cards"]))
        # 면책 정식 문안은 JSON 에 미포함(렌더러 보유)
        self.assertNotIn("disclaimer", json.dumps(brief, ensure_ascii=False))

    def test_render_order_monotonic(self) -> None:
        ro = [c["render_order"] for c in self._brief()["cards"]]
        self.assertEqual(ro, sorted(ro))
        self.assertTrue(all(isinstance(x, int) for x in ro))

    def test_watch_and_merged_members_excluded(self) -> None:
        cards = self._cards()
        brief = cs.assemble_web_brief(cards, WEB_BRIEF_META)
        ids = {c["id"] for c in brief["cards"]}
        # watch(legislative) 제외
        self.assertNotIn(_load_input("legislative_notice")["row"]["document_id"], ids)
        # 병합 멤버 제외 — recall_merged 멤버 추가해 확인
        merged_rows = json.loads(
            _read(os.path.join(GOLDEN, "recall_merged.input.json")))["rows"]
        merged = cs.merge_recall_cards(_build_cards_from_rows(merged_rows))
        brief2 = cs.assemble_web_brief(merged, WEB_BRIEF_META)
        self.assertEqual(len(brief2["cards"]), 1)  # 대표 1장만

    def test_brief_order_matches_render_plan(self) -> None:
        # 단일원천: assemble_web_brief 카드의 render_order 가 compute_render_plan 의
        # (watch 제외) render_order 집합과 일치하고 엄격 증가(중복 없음).
        cards = self._cards()
        plan = cs.compute_render_plan(cards)
        non_watch_orders = sorted(
            plan[c.card_id]["render_order"] for c in cards
            if not c.merged_into and c.section != "watch")
        brief = cs.assemble_web_brief(cards, WEB_BRIEF_META)
        ro = [c["render_order"] for c in brief["cards"]]
        self.assertEqual(ro, non_watch_orders)        # plan 순서와 동일(단일원천)
        self.assertEqual(ro, sorted(set(ro)))         # 엄격 증가(중복 없음)

    def test_no_card_markup_in_brief(self) -> None:
        for c in self._brief()["cards"]:
            self.assertEqual(cs.assert_no_card_markup(c), [])


class Brief2026_06_22WebFixtureTest(unittest.TestCase):
    """P1 §4-1 — 실-6/22 web-card 픽스처(`brief_web_2026_06_22.json`) 회귀.

    빌더(`build_brief_web_2026_06_22.py`)가 36 동결 scaffold markdown 을 파싱한 결과를
    동결한다. 핵심 보증: 각 카드의 facts 가 scaffold W2 셀과 **글자 단위 동일**(PL18 의미 보존).
    """

    _FIX = os.path.join(os.path.dirname(__file__), "fixtures", "brief_web_2026_06_22.json")
    _HANDOFF = os.path.join(os.path.dirname(__file__), "fixtures",
                            "handoff_rows_2026_06_22.json")

    def _load(self) -> dict:
        return json.loads(_read(self._FIX))

    def _builder(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "fixtures",
                            "build_brief_web_2026_06_22.py")
        spec = importlib.util.spec_from_file_location("build_brief_web", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_fixture_matches_builder_output(self) -> None:
        # 동결된 픽스처 == 빌더 재실행 결과(결정론 freeze).
        fixture = self._load()
        built = self._builder().build()
        self.assertEqual(built, fixture, "brief_web_2026_06_22.json 이 빌더 출력과 다름")

    def test_schema_and_card_count(self) -> None:
        d = self._load()
        self.assertEqual(d["schema_version"], "grm-web-card/v1")
        self.assertEqual(len(d["cards"]), 36)
        self.assertEqual(d["brief"]["coverage"]["intake_total"], 36)
        ro = [c["render_order"] for c in d["cards"]]
        self.assertEqual(ro, list(range(36)))   # 6/22 = watch/병합 없음 → 0..35 연속

    def test_no_card_markup(self) -> None:
        for c in self._load()["cards"]:
            self.assertEqual(cs.assert_no_card_markup(c), [],
                             f"{c['id']}: 표현 틀 마크업 잔존")

    def test_facts_verbatim_match_scaffold_cells(self) -> None:
        # PL18 보증: web facts[].value == scaffold W2 셀(백틱 제거) 글자 단위 동일.
        scaffolds = {r["document_id"]: r["card_scaffold"]
                     for r in json.loads(_read(self._HANDOFF))}
        for c in self._load()["cards"]:
            with self.subTest(doc=c["id"]):
                md = scaffolds[c["id"]]
                expected = []
                for ln in md.split("\n"):
                    m = re.match(r"<tr><td>\*\*(.+?)\*\*</td><td>(.*)</td></tr>$", ln)
                    if m:
                        expected.append({"label": m.group(1),
                                         "value": cs._plain(m.group(2))})
                self.assertEqual(c["facts"], expected)

    def test_evidence_matches_scaffold_badge(self) -> None:
        scaffolds = {r["document_id"]: r["card_scaffold"]
                     for r in json.loads(_read(self._HANDOFF))}
        for c in self._load()["cards"]:
            with self.subTest(doc=c["id"]):
                badge = re.search(r"`Evidence ([ABC])`", scaffolds[c["id"]]).group(1)
                self.assertEqual(c["evidence_level"], badge)

    def test_quotes_verbatim_present_in_scaffold(self) -> None:
        # 인용 원문(마커 제거)의 각 줄이 scaffold 에 그대로 존재(전사 무결성, 비순환 가드).
        scaffolds = {r["document_id"]: r["card_scaffold"]
                     for r in json.loads(_read(self._HANDOFF))}
        for c in self._load()["cards"]:
            md = scaffolds[c["id"]]
            for q in c["quotes"]:
                self.assertIsInstance(q["original"], str)
                for line in q["original"].split("\n"):
                    if line.strip():
                        self.assertIn(line, md,
                                      f"{c['id']}: 인용 줄이 scaffold 에 없음: {line!r}")

    def test_source_urls_verbatim_present_in_scaffold(self) -> None:
        # info/official URL 이 scaffold 링크에 글자 단위 존재 — URL 조기 절단 회귀 차단.
        scaffolds = {r["document_id"]: r["card_scaffold"]
                     for r in json.loads(_read(self._HANDOFF))}
        for c in self._load()["cards"]:
            md = scaffolds[c["id"]]
            for key in ("info_url", "official_url"):
                url = c["sources"][key]
                if url:
                    self.assertIn(f"]({url})", md,
                                  f"{c['id']}: {key} 가 scaffold 와 불일치(절단?): {url}")


class MhraRecallPositionTest(unittest.TestCase):
    """[MHRA 회수 포지션 정렬 2026-07-22] gov.uk drug-device-alerts 로 인입된 의약품
    회수/결함이 FDA·HC·MFDS 회수와 동일 포지션(Recall 섹션·Evidence A·회수 태그)으로
    라우팅되고, 인스펙터 블로그(비회수)는 rss-news(글로벌·Evidence B) 로 남는지 고정."""

    def _row(self, toc: str) -> dict:
        return {"source": cs.SOURCE_MHRA, "type_or_class": toc,
                "document_id": "el26a34", "date": "2026-07-13",
                "headline": "recall", "signal_tier": "Tier 2"}

    def test_recall_and_defect_route_to_mhra_recall(self) -> None:
        for toc in ("Class 2 Medicines Recall", "Class 3 Medicines Recall",
                    "Class 4 Medicines Defect Notification"):
            with self.subTest(toc=toc):
                self.assertEqual(cs.resolve_kind(self._row(toc)), "mhra-recall")

    def test_blog_stays_rss_news_global(self) -> None:
        # 비회수(인스펙터 블로그·기타 category)는 기존대로 rss-news 유지
        for toc in ("Blog", "GMP", "Field Safety Notice", ""):
            with self.subTest(toc=toc):
                self.assertEqual(cs.resolve_kind(self._row(toc)), "rss-news")

    def test_position_matches_peer_recall_sources(self) -> None:
        # 실 alert payload 로 카드 생성 → Recall 섹션·Evidence A·회수 인용 존재
        fx = _load_input("mhra_recall_chemical")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertEqual(card.section, "recall_table")   # → group "Recall"
        self.assertEqual(card.evidence, "A")             # peer(FDA/HC/MFDS)와 동일
        self.assertIn("\n> ", card.markdown)             # A → W3 인용 렌더
        # merge 는 recall-quality·openfda-recall 만 대상 → HC 와 동일하게 단독(빈 group_key).
        self.assertEqual(card.recall_group_key, "")

    def test_web_card_group_is_recall(self) -> None:
        fx = _load_input("mhra_recall_chemical")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({})
        self.assertEqual(wc["group"], "Recall")
        self.assertEqual(wc["type_tag"], "Recall")


def _emergeable_kinds() -> tuple[frozenset, tuple]:
    """`resolve_kind` 소스를 AST 로 훑어 **실제 발현 가능한 내부 kind 전집합**을 파생한다.

    반환 `(kinds, opaque)` — `opaque` 는 문자열 리터럴이 아닌 return 의 줄번호. 비어 있어야
    수확이 완전하므로 호출측이 이를 적색 처리한다(수확기가 조용히 과소계수하지 않게).

    ★원천이 `_REGISTRY` 가 **아닌** 이유: `_CATEGORY_MAP` 이 이미 레지스트리 파생이고
    `_category(kind)` == `_spec(kind).category` 다. 레지스트리에서 파생하면 아래 값 검사도
    죽은-키 가드도 구성상 **항진명제**가 되어 가드가 통째로 소멸한다. AST 수확이 그 커플링
    밖에 있는 유일한 원천이다.
    """
    import ast
    tree = ast.parse(_read(cs.__file__))
    fns = [n for n in ast.walk(tree)
           if isinstance(n, ast.FunctionDef) and n.name == "resolve_kind"]
    assert len(fns) == 1, f"resolve_kind 정의 {len(fns)}개 — 수확 대상이 모호하다"
    kinds, opaque = set(), []
    for node in ast.walk(fns[0]):
        if not isinstance(node, ast.Return):
            continue
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            kinds.add(node.value.value)
        else:
            opaque.append(node.lineno)
    return frozenset(kinds), tuple(sorted(opaque))


class CategoryMappingTest(unittest.TestCase):
    """Codex 보정 #1 — _category 전 발현 kind 망라(커버리지는 `resolve_kind` AST 파생으로
    잠금) + 휴면 gmp-guideline 가드(죽은 매핑 금지)."""

    # `resolve_kind` 가 실제 낼 수 있는 전 내부 kind → 기대 Notion 카테고리.
    # ★이 표는 **의도적 복식부기**다(값은 파생 금지) — `_category(kind)` == `_spec(kind).category`
    #   이므로 `_REGISTRY` 에서 파생하면 아래 값 검사가 항진명제가 된다. **커버리지만**
    #   AST 파생으로 잠근다 → test_expected_covers_every_emergeable_kind.
    _EXPECTED = {
        "warning-letter": "Warning Letter",
        "guidance": "Guidance", "mfds-notice": "Guidance",
        "regulation": "Guidance", "legislative": "Guidance",
        "ich": "Guideline",
        "openfda-recall": "Other", "hc-recall": "Other", "mhra-recall": "Other",
        "fda-483": "Other",
        # [2026-08-12] EudraGMDP·MHRA GMP 비준수. #426(07-23)이 resolve_kind 분기와 _REGISTRY·
        # 골든은 넣었지만 이 표는 남겨둬 **21종 중 19종만 선언**돼 있었다("전 발현 kind 망라"
        # 라는 주석이 그 시점부터 거짓이었다). 값 "Other" 는 두 SourceSpec 이 category= 를
        # 지정하지 않은 기본값이며 webcard 골든 2종이 이미 동결한 현재값이다.
        "eu-gmp-ncr": "Other", "mhra-gmp-ncr": "Other", "import-alert": "Other",
        "who-noc": "Other", "who-inspection": "Other", "who-news": "Other",
        "admin-action": "Other", "recall-quality": "Other",
        "gmp-inspection": "Other", "gmp-certificate": "Other",
        "safety-letter": "Other", "rss-news": "Other",
    }

    def test_expected_covers_every_emergeable_kind(self) -> None:
        """커버리지 잠금 — resolve_kind 에 분기가 늘면 이 표에 선언하기 전까지 적색."""
        kinds, opaque = _emergeable_kinds()
        self.assertEqual(opaque, (),
                         f"resolve_kind 에 리터럴 아닌 return(줄 {opaque}) — "
                         "발현집합 수확기 `_emergeable_kinds` 를 함께 갱신하라")
        self.assertGreaterEqual(len(kinds), 15, "발현집합 수확이 비정상적으로 작다")
        self.assertEqual(kinds, frozenset(self._EXPECTED),
                         f"미선언 발현 kind={sorted(kinds - set(self._EXPECTED))} / "
                         f"발현 불가 선언={sorted(set(self._EXPECTED) - kinds)}")

    def test_all_emergeable_kinds_map_to_notion_set(self) -> None:
        for kind, expected in self._EXPECTED.items():
            with self.subTest(kind=kind):
                self.assertEqual(cs._category(kind), expected)
                self.assertIn(cs._category(kind),
                              {"Warning Letter", "Guidance", "Guideline", "Other"})

    def test_no_dead_gmp_guideline_key(self) -> None:
        # §3.4 표기와 달리 죽은 매핑을 넣지 않는다(휴면 Type + resolve_kind 분기 부재).
        self.assertNotIn("gmp-guideline", cs._CATEGORY_MAP)

    def test_dormant_gmp_guideline_type_absorbs_to_mfds_notice_guidance(self) -> None:
        # 휴면 Type 이 인입돼도 Other 로 새지 않고 mfds-notice→Guidance 로 흡수됨을 고정.
        row = {"source": cs.SOURCE_MFDS, "type_or_class": "gmp-guideline",
               "document_id": "mfds-gmpg-1", "date": "2026-06-01"}
        self.assertEqual(cs.resolve_kind(row), "mfds-notice")
        self.assertEqual(cs._category("mfds-notice"), "Guidance")

    def test_category_keys_subset_of_emergeable_kinds(self) -> None:
        # _CATEGORY_MAP 의 모든 키는 실제 발현 가능한 kind 여야 한다(죽은 키 0).
        # ★대조 원천은 `_EXPECTED`(손목록)가 아니라 `resolve_kind` 파생이다 — 손목록으로 재면
        #   "발현하는데 표에 없는" kind(08-12 이전의 eu-gmp-ncr·mhra-gmp-ncr)에 비-Other
        #   카테고리를 배선하는 **정당한 변경**이 사실과 정반대인 "발현 불가" 메시지로 죽는다.
        emergeable, _ = _emergeable_kinds()
        for k in cs._CATEGORY_MAP:
            self.assertIn(k, emergeable, f"발현 불가 kind 가 _CATEGORY_MAP 에: {k}")


class OfficialIsPdfTest(unittest.TestCase):
    """Codex 보정 #2 — _official_is_pdf 쿼리/프래그먼트 경계 고정(코드 무변경, 테스트만)."""

    def test_true_cases(self) -> None:
        for u in (
            "https://www.fda.gov/media/192438/download",
            "https://x/doc.pdf",
            "https://x/doc.pdf?download=1",
            "https://x/doc.pdf#page=2",
            "https://x/file/download?x=1",
            "https://x/DOC.PDF",
        ):
            self.assertTrue(cs._official_is_pdf(u), u)

    def test_false_cases(self) -> None:
        for u in (
            "https://nedrug.mfds.go.kr/pbp/CCBAO01/getItem?dispsApplySeq=2026004434",
            "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-"
            "investigations/compliance-actions-and-activities/warning-letters",
            "https://x/doc.pdfx",      # 꼬리 오탐 방지
            "https://x/downloadx",
            "",
            None,
        ):
            self.assertFalse(cs._official_is_pdf(u), repr(u))


class SignalDerivationTest(unittest.TestCase):
    """_signal_level(단일원천 _signal_badge 파생)·_signal_tier_num 경계 고정."""

    def test_signal_level(self) -> None:
        self.assertEqual(cs._signal_level("Tier 3"), "High")
        self.assertEqual(cs._signal_level("Tier 2"), "Med")
        self.assertEqual(cs._signal_level("Tier 1"), "Low")
        self.assertEqual(cs._signal_level("bogus"), "Low")   # 폴백 = Signal Low (T1)
        self.assertEqual(cs._signal_level(""), "Low")

    def test_signal_tier_num(self) -> None:
        self.assertEqual(cs._signal_tier_num("Tier 3"), 3)
        self.assertEqual(cs._signal_tier_num("Tier 1"), 1)
        self.assertEqual(cs._signal_tier_num(""), 1)
        self.assertEqual(cs._signal_tier_num("bogus"), 1)


class DeepAnalysisReadyTest(unittest.TestCase):
    """[WL 심층분석 fan-out 2026-07-01] 7번째·선택 슬롯 additive 회귀.

    deep_analysis_ready/deep_analysis 는 warning-letter + raw.wl_body_full 확보 시만
    True/키존재이고, 그 외 모든 카드(전 유형·전문 미확보 WL 포함)는 기존 20+ golden
    fixture 와 완전히 동일한 출력을 낸다(이 클래스는 golden 비교를 건드리지 않는다 —
    신규 동작만 별도로 확인).
    """

    def test_warning_letter_without_body_full_is_not_ready(self) -> None:
        fx = _load_input("warning_letter_chemical")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertFalse(card.deep_analysis_ready)
        webcard = card.to_web_card()
        self.assertNotIn("deep_analysis", webcard)          # 대다수 카드 — 키 자체 부재
        self.assertNotIn("deep_analysis_ready", card.to_dict())
        self.assertNotIn("deep_analysis_input", card.to_dict())

    def test_warning_letter_with_body_full_is_ready(self) -> None:
        fx = _load_input("warning_letter_excerpt")
        raw = dict(fx["raw"])
        raw["wl_body_full"] = ("During our inspection, we observed violations of 21 CFR "
                               "211.192. Required remediation: respond within 15 days.")
        card = cs.build_card_scaffold(fx["row"], raw)
        self.assertTrue(card.deep_analysis_ready)

        webcard = card.to_web_card()
        self.assertIn("deep_analysis", webcard)
        self.assertIsNone(webcard["deep_analysis"])          # 병합 전 placeholder

        d = card.to_dict()
        self.assertTrue(d["deep_analysis_ready"])
        self.assertEqual(d["deep_analysis_input"]["body_full"], raw["wl_body_full"])
        # 6종 동결 슬롯 토큰 목록(needs_llm_slots)은 이 신규 필드로 오염되지 않는다.
        self.assertNotIn("deep_analysis", card.needs_llm_slots)

    def test_non_deep_kinds_never_ready(self) -> None:
        # recall/gmp 등 비대상 유형은 raw 에 wl_body_full 이 있어도(방어적 입력) False.
        fx = _load_input("recall_quality_chemical")
        raw = dict(fx["raw"])
        raw["wl_body_full"] = "irrelevant"
        card = cs.build_card_scaffold(fx["row"], raw)
        self.assertFalse(card.deep_analysis_ready)
        self.assertNotIn("deep_analysis", card.to_web_card())

    # ── [소스확장 2026-07-02] MFDS 행정처분(admin-action) — WL 과 동형(admin_body_full 게이트) ──
    def test_admin_action_without_body_full_is_not_ready(self) -> None:
        fx = _load_input("admin_action_chemical")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])   # 픽스처엔 admin_body_full 없음
        self.assertFalse(card.deep_analysis_ready)
        self.assertNotIn("deep_analysis", card.to_web_card())  # golden 불변(키 부재)
        self.assertNotIn("deep_analysis_ready", card.to_dict())

    def test_admin_action_with_body_full_is_ready(self) -> None:
        fx = _load_input("admin_action_chemical")
        raw = dict(fx["raw"])
        raw["admin_body_full"] = ("제조기록서를 사실과 다르게 작성해 약사법 제38조제1항을 위반함. "
                                  "처분명: 제조업무정지 1개월. 적용법령: [별표8] 행정처분 기준.")
        card = cs.build_card_scaffold(fx["row"], raw)
        self.assertTrue(card.deep_analysis_ready)

        webcard = card.to_web_card()
        self.assertIn("deep_analysis", webcard)
        self.assertIsNone(webcard["deep_analysis"])            # 병합 전 placeholder

        d = card.to_dict()
        self.assertTrue(d["deep_analysis_ready"])
        self.assertEqual(d["deep_analysis_input"]["body_full"], raw["admin_body_full"])
        self.assertNotIn("deep_analysis", card.needs_llm_slots)

    def test_admin_action_with_wrong_body_key_not_ready(self) -> None:
        # admin 은 admin_body_full 이 있어야 함 — wl_body_full(오키) 만으론 False.
        fx = _load_input("admin_action_chemical")
        raw = dict(fx["raw"])
        raw["wl_body_full"] = "irrelevant"
        card = cs.build_card_scaffold(fx["row"], raw)
        self.assertFalse(card.deep_analysis_ready)

    # ── [483 분석층 2026-07-02] FDA 483 — WL 과 동형(fda483_body_full 게이트) ──
    def test_fda483_without_body_full_is_not_ready(self) -> None:
        fx = _load_input("fda_483")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])   # 픽스처엔 fda483_body_full 없음
        self.assertFalse(card.deep_analysis_ready)
        self.assertNotIn("deep_analysis", card.to_web_card())  # golden 불변(키 부재)
        self.assertNotIn("deep_analysis_ready", card.to_dict())

    def test_fda483_with_body_full_is_ready(self) -> None:
        fx = _load_input("fda_483")
        raw = dict(fx["raw"])
        raw["fda483_body_full"] = ("During an inspection of your firm we observed that OOS "
                                   "results were invalidated without scientific justification.")
        card = cs.build_card_scaffold(fx["row"], raw)
        self.assertTrue(card.deep_analysis_ready)

        webcard = card.to_web_card()
        self.assertIn("deep_analysis", webcard)
        self.assertIsNone(webcard["deep_analysis"])            # 병합 전 placeholder

        d = card.to_dict()
        self.assertTrue(d["deep_analysis_ready"])
        self.assertEqual(d["deep_analysis_input"]["body_full"], raw["fda483_body_full"])
        self.assertNotIn("deep_analysis", card.needs_llm_slots)

    def test_fda483_deep_and_deterministic_detail_coexist(self) -> None:
        # 층 혼용 완성형: 483 은 결정론 상세(Observation)와 분석층(deep)을 동시에 가질 수 있다.
        fx = _load_input("fda_483")
        raw = dict(fx["raw"])
        raw["fda483_body_full"] = "During an inspection we observed OBSERVATION 1 sterile defect."
        raw["fda_483_observations"] = [
            # 표제는 실측과 같은 문장 형태여야 한다 — 기호 파편 차단 기준
            # (`_is_legible_deficiency`)이 한두 글자 합성값을 관찰로 세지 않는다.
            {"number": "1", "deficiency": "Aseptic processing areas are deficient.",
             "detail": ""}]
        wc = cs.build_card_scaffold(fx["row"], raw).to_web_card()
        self.assertIn("deep_analysis", wc)                     # 분석층 placeholder
        self.assertIn("deterministic_detail", wc)              # 결정론 층
        self.assertEqual(wc["deterministic_detail"]["type"], "fda_483_observations")

    def test_fda483_with_wrong_body_key_not_ready(self) -> None:
        # 483 은 fda483_body_full 이 있어야 함 — wl/admin body_full 만으론 False(유형 격리).
        fx = _load_input("fda_483")
        raw = dict(fx["raw"])
        raw["wl_body_full"] = "irrelevant"
        raw["admin_body_full"] = "irrelevant"
        card = cs.build_card_scaffold(fx["row"], raw)
        self.assertFalse(card.deep_analysis_ready)


class EcaArticleExcerptCardTest(unittest.TestCase):
    """[전문지 브리핑 v2 §4] `raw.eca_article_excerpt` 배선 — prose_input 풍부화 +
    웹카드 `source_body_captured` boolean(정직성 신호). [2026-07-20] 구 키
    `source_excerpt_present`(ECA/ISPE 전용)를 전 소스 공통 신호로 일반화하면서 이름이 바뀌었다 —
    같은 결함이 다른 소스에서 재발했기 때문에 소스별 반창고를 걷어냈다.

    rss_news_mhra fixture(kind='rss-news', collect_eca_rss 와 동일 kind 공유 — §3 배경 참조)
    를 재사용해 raw 에 키만 추가/제거한 대조로 검증한다. 실제 raw 키는 ECA 수집기만 채우지만
    (collect_intake._fetch_eca_article_excerpt), 이 배선 자체는 kind='rss-news' 공통이라
    fixture 의 agency 는 무관하다.
    """

    def test_source_body_captured_when_key_set(self) -> None:
        fx = _load_input("rss_news_mhra")
        raw = dict(fx["raw"])
        raw["eca_article_excerpt"] = ("Should TGA publish GMP certificates? The debate "
                                      "over transparency has intensified.")
        card = cs.build_card_scaffold(fx["row"], raw)
        webcard = card.to_web_card()
        self.assertIs(webcard["source_body_captured"], True)

    def test_source_body_captured_absent_without_key(self) -> None:
        # golden 불변 하드 요구(§4) — 키 부재 시 웹카드에 이 필드 자체가 없다.
        fx = _load_input("rss_news_mhra")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertNotIn("source_body_captured", card.to_web_card())

    def test_eca_article_excerpt_feeds_issue_or_reason_and_body(self) -> None:
        fx = _load_input("rss_news_mhra")
        raw = dict(fx["raw"])
        excerpt = ("Should TGA publish GMP certificates? The debate over transparency "
                   "in regulatory disclosure has intensified in recent months.")
        raw["eca_article_excerpt"] = excerpt
        card = cs.build_card_scaffold(fx["row"], raw)
        # excerpt 가 RSS 요약(raw['summary'])보다 우선해 issue_or_reason/body_excerpt 선두.
        self.assertTrue(excerpt.startswith(card.prose_input["issue_or_reason"][:30]))
        self.assertNotEqual(card.prose_input["issue_or_reason"], fx["raw"]["summary"])
        self.assertTrue(card.prose_input["body_excerpt"])

    def test_eca_article_excerpt_does_not_change_rendered_markdown(self) -> None:
        # excerpt 는 prose_input(JSON 슬롯 입력)만 바꾸고 렌더 markdown 은 불변(§4 골든 불변).
        fx = _load_input("rss_news_mhra")
        without_excerpt = cs.build_card_scaffold(fx["row"], fx["raw"])
        raw_with = dict(fx["raw"])
        raw_with["eca_article_excerpt"] = "Some fetched article body excerpt text."
        with_excerpt = cs.build_card_scaffold(fx["row"], raw_with)
        self.assertEqual(with_excerpt.markdown, without_excerpt.markdown)
        self.assertNotEqual(with_excerpt.prose_input["issue_or_reason"],
                            without_excerpt.prose_input["issue_or_reason"])


class IspeArticleExcerptCardTest(unittest.TestCase):
    """[전문지 브리핑 소스확장 2026-07-13] `raw.article_excerpt`(제네릭 키 — 설계 결정 §3,
    ECA 의 "eca_article_excerpt" 와 별개) 배선 — EcaArticleExcerptCardTest 와 동형이나
    비ECA 전문지(ISPE 등)가 쓰는 제네릭 키를 검증한다. 실제로는 collect_ispe_rss 만
    채우지만 배선 자체는 kind='rss-news' 공통이라 fixture agency 는 무관.
    """

    def test_source_body_captured_when_generic_key_set(self) -> None:
        fx = _load_input("rss_news_mhra")
        raw = dict(fx["raw"])
        raw["article_excerpt"] = ("Pharmaceutical water systems require a lifecycle "
                                  "approach to GMP compliance.")
        card = cs.build_card_scaffold(fx["row"], raw)
        webcard = card.to_web_card()
        self.assertIs(webcard["source_body_captured"], True)

    def test_source_body_captured_absent_without_any_key(self) -> None:
        # golden 불변 하드 요구 — eca_article_excerpt/article_excerpt 둘 다 없으면
        # 웹카드에 이 필드 자체가 없다.
        fx = _load_input("rss_news_mhra")
        card = cs.build_card_scaffold(fx["row"], fx["raw"])
        self.assertNotIn("source_body_captured", card.to_web_card())

    def test_article_excerpt_feeds_issue_or_reason_and_body(self) -> None:
        fx = _load_input("rss_news_mhra")
        raw = dict(fx["raw"])
        excerpt = ("Pharmaceutical water systems require a lifecycle approach to GMP "
                   "compliance, from design qualification through ongoing monitoring.")
        raw["article_excerpt"] = excerpt
        card = cs.build_card_scaffold(fx["row"], raw)
        # excerpt 가 RSS 요약(raw['summary'])보다 우선해 issue_or_reason/body_excerpt 선두.
        self.assertTrue(excerpt.startswith(card.prose_input["issue_or_reason"][:30]))
        self.assertNotEqual(card.prose_input["issue_or_reason"], fx["raw"]["summary"])
        self.assertTrue(card.prose_input["body_excerpt"])

    def test_eca_key_still_takes_priority_over_generic_key(self) -> None:
        # _first 체인 순서 — eca_article_excerpt 가 article_excerpt 보다 앞(§3 설계 결정,
        # ECA 전용 키 이름 유지 요구와 일관).
        fx = _load_input("rss_news_mhra")
        raw = dict(fx["raw"])
        raw["eca_article_excerpt"] = "ECA excerpt text takes priority."
        raw["article_excerpt"] = "Generic excerpt text should not win."
        card = cs.build_card_scaffold(fx["row"], raw)
        self.assertTrue(card.prose_input["issue_or_reason"].startswith("ECA excerpt text"))

    def test_article_excerpt_does_not_change_rendered_markdown(self) -> None:
        # excerpt 는 prose_input(JSON 슬롯 입력)만 바꾸고 렌더 markdown 은 불변(골든 불변).
        fx = _load_input("rss_news_mhra")
        without_excerpt = cs.build_card_scaffold(fx["row"], fx["raw"])
        raw_with = dict(fx["raw"])
        raw_with["article_excerpt"] = "Some fetched ISPE article body excerpt text."
        with_excerpt = cs.build_card_scaffold(fx["row"], raw_with)
        self.assertEqual(with_excerpt.markdown, without_excerpt.markdown)
        self.assertNotEqual(with_excerpt.prose_input["issue_or_reason"],
                            without_excerpt.prose_input["issue_or_reason"])


class DeterministicDetailTest(unittest.TestCase):
    """[상세보기 결정론 승격 2026-07-02 · spec §16] 결정론 상세 슬롯 additive 회귀.

    deterministic_detail 은 gmp-inspection + raw.gmp_deficiencies 확보 시만 키가 존재하고,
    그 외 모든 카드(전 유형·표 미확보 gmp 포함)는 키 자체가 없어 기존 20+ golden 바이트 불변.
    WL deep_analysis(LLM 분석층)와 완전 별개 필드 — 서로 오염시키지 않는다.
    """

    def test_periodic_emits_deterministic_detail(self):
        fx = _load_input("gmp_inspection_periodic")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card()
        self.assertIn("deterministic_detail", wc)
        dd = wc["deterministic_detail"]
        self.assertEqual(dd["type"], "gmp_deficiencies")
        self.assertEqual(dd["count"], 3)
        self.assertEqual(dd["severity_summary"], {"기타": 2, "중요": 1})
        self.assertEqual([r["area"] for r in dd["rows"]], ["시설장비", "제조", "품질"])
        # 결정론 층은 deep_analysis(LLM 분석층)와 상호 오염 없음.
        self.assertNotIn("deep_analysis", wc)

    def test_pre_market_has_no_detail(self):
        fx = _load_input("gmp_inspection_pre_market")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card()
        self.assertNotIn("deterministic_detail", wc)

    def test_gmp_without_deficiencies_has_no_detail(self):
        # 기존 gmp fixture(gmp_deficiencies 키 부재) → 필드 없음(golden 불변 근거).
        fx = _load_input("gmp_inspection_biologic")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card()
        self.assertNotIn("deterministic_detail", wc)

    def test_empty_or_invalid_rows_yield_no_detail(self):
        fx = _load_input("gmp_inspection_periodic")
        # 빈 배열 → 필드 없음.
        raw = dict(fx["raw"]); raw["gmp_deficiencies"] = []
        self.assertNotIn("deterministic_detail",
                         cs.build_card_scaffold(fx["row"], raw).to_web_card())
        # 근거법령·지적내용 둘 다 빈 행만 → 방어 필터로 제거 → 필드 없음.
        raw2 = dict(fx["raw"])
        raw2["gmp_deficiencies"] = [{"area": "제조", "severity": "기타",
                                     "legal_basis": "", "summary": "", "followup": "x"}]
        self.assertNotIn("deterministic_detail",
                         cs.build_card_scaffold(fx["row"], raw2).to_web_card())

    def test_gmp_detail_never_leaks_into_another_kind(self):
        """방어적 입력 — 다른 유형 raw 에 `gmp_deficiencies` 를 꽂아도 그 상세는 안 난다.

        종전엔 `recall_quality_chemical` 카드에 상세가 **아예 없다**로 검사했는데, 회수
        계열에 자체 상세를 배선한 2026-08-25 부터 그 전제가 깨졌다(카드가 자기 상세를 낸다).
        검사하려던 것은 "상세가 없다"가 아니라 **"gmp 상세가 다른 유형으로 새지 않는다"**
        이므로 type 을 직접 본다 — 유형이 늘어도 낡지 않는다."""
        fx = _load_input("recall_quality_chemical")
        raw = dict(fx["raw"])
        raw["gmp_deficiencies"] = [{"area": "제조", "severity": "중대",
                                    "legal_basis": "[별표1] 1호",
                                    "summary": "x", "followup": ""}]
        detail = cs.build_card_scaffold(fx["row"], raw).to_web_card().get(
            "deterministic_detail") or {}
        self.assertEqual(detail.get("type"), "mfds_recall_detail")
        self.assertNotIn("rows", detail)          # gmp 상세의 표가 새지 않았다

    def test_deterministic_detail_row_keys_exact(self):
        fx = _load_input("gmp_inspection_periodic")
        dd = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card()["deterministic_detail"]
        for r in dd["rows"]:
            self.assertEqual(set(r), {"area", "severity", "legal_basis",
                                      "summary", "followup"})


class FrDetailTest(unittest.TestCase):
    """[FR 상세보기 철회 2026-07-02] Federal Register 는 요약보강(6슬롯+듀얼링크)으로 복귀 —
    결정론 상세보기(fr_summary)를 제거했다(마감일/시행일은 API 메타, 전문은 abstract=요약이라
    증분 가치 없음). guidance 카드는 abstract 유무와 무관하게 deterministic_detail 미부착."""

    def test_guidance_card_has_no_detail(self) -> None:
        # abstract 가 있어도 guidance 는 상세보기 미부착(요약카드) — FR 상세보기 철회 확인.
        fx = _load_input("guidance_fr")
        wc = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({})
        self.assertNotIn("deterministic_detail", wc)
        self.assertNotIn("detail", wc)

    def test_no_abstract_no_detail(self) -> None:
        fx = _load_input("guidance_fr")
        raw = dict(fx["raw"]); raw.pop("abstract", None)
        wc = cs.build_card_scaffold(fx["row"], raw).to_web_card({})
        self.assertNotIn("deterministic_detail", wc)

    def test_detail_appears_only_for_kinds_wired_in_registry(self) -> None:
        """★상세 블록은 `_REGISTRY` 에 `detail=` 이 배선된 kind 에서만 난다.

        종전 이 검사는 **fixture 이름 손목록**이었다("mfds_notice·ich_guideline·
        openfda_recall_chemical·warning_letter_chemical·admin_action_chemical 은 상세가
        없다"). 손목록이라 회수 계열에 상세를 배선한 2026-08-25 에 곧바로 낡아 적색이 됐고,
        더 나쁘게는 목록에 든 `warning_letter_chemical` 이 **이미 detail 이 배선된 kind**
        인데도 그 fixture 의 raw 에 위반항목이 없어서 우연히 통과하고 있었다 — 검사가
        뜻하던 바("이 유형엔 상세가 없다")와 실제로 재던 바("이 픽스처엔 값이 없다")가
        달랐다. 이제 레지스트리에서 파생한다: 배선을 늘리면 자동으로 대상이 되고, 배선
        없는 kind 에서 상세가 새면 그 즉시 적색이다."""
        wired = {k for k, s in cs._REGISTRY.items() if s.detail}
        self.assertGreaterEqual(len(wired), 5, "파생 대상이 소수 — 레지스트리 파싱이 깨졌다")
        leaked = []
        for name in WEBCARD_FIXTURES:
            fx = _load_input(name)
            card = cs.build_card_scaffold(fx["row"], fx["raw"])
            wc = card.to_web_card({})
            if "deterministic_detail" in wc and card.kind not in wired:
                leaked.append((name, card.kind))
            self.assertNotIn("detail", wc, f"{name}: 옛 `detail` 키가 부활했다")
        self.assertEqual(leaked, [], "레지스트리에 배선이 없는 kind 에서 상세 블록이 났다")


class RecallDetailTest(unittest.TestCase):
    """[회수 계열 결정론 상세 2026-08-25] 회수 4종의 상세 producer 분기 검사.

    회수 4종은 발행 카드 114장(10주 26%)을 차지하면서 부가층이 W3 인용 한 줄뿐이었다.
    수집기가 원천 레코드를 통째로 저장해 두고도(openfda `raw_payload=r`·MFDS `**raw`·
    HC `**rec`) 발행이 5개 필드만 쓰던 것 — 원천이 아니라 **발행이 천장**이었다.

    골든은 "정상 레코드 1건"만 태우므로, 여기서는 골든이 못 보는 경계를 판다:
    통제어휘 미등재(fail-open)·값 없음 표기(N/A)·깨진 날짜·중복 성분·병합 범위 표기.
    ★음성 검사(값이 없으면 블록 자체가 안 난다)를 함께 둔다 — 가드가 실제로 발화하는지
    확인하지 않으면 "항상 통과하는 검사"가 된다."""

    _OPENFDA_MIN = {"status": "Ongoing"}

    def test_controlled_vocabulary_gets_korean(self):
        detail = cs._detail_openfda_recall({}, {
            "status": "Terminated",
            "voluntary_mandated": "FDA Mandated",
            "initial_firm_notification": "Press Release"})
        self.assertEqual(detail["status_ko"], "종결")
        self.assertEqual(detail["initiation_ko"], "FDA 회수명령")
        self.assertEqual(detail["notification_ko"], "보도자료")

    def test_unknown_vocabulary_fails_open(self):
        """미등재 값은 원문 그대로 남고 `_ko` 키만 없다 — 손목록이 낡아도 값이 안 사라진다."""
        detail = cs._detail_openfda_recall({}, {
            "status": "Under Review",                     # 코퍼스에 없던 새 값
            "initial_firm_notification": "Carrier pigeon"})
        self.assertEqual(detail["status"], "Under Review")
        self.assertNotIn("status_ko", detail)
        self.assertEqual(detail["notification"], "Carrier pigeon")
        self.assertNotIn("notification_ko", detail)

    def test_na_and_blank_are_treated_as_absent(self):
        """원천은 "값 없음"을 ""·"N/A" 로 쓴다(실측 각각 91·197건) — 빈 라벨을 만들지 않는다."""
        detail = cs._detail_openfda_recall({}, {
            "status": "Ongoing", "voluntary_mandated": "N/A",
            "initial_firm_notification": "", "product_quantity": "N/A"})
        self.assertNotIn("initiation", detail)
        self.assertNotIn("notification", detail)
        self.assertNotIn("quantity", detail)

    def test_timeline_order_and_malformed_dates_dropped(self):
        detail = cs._detail_openfda_recall({}, {
            **self._OPENFDA_MIN,
            "recall_initiation_date": "20260706",
            "center_classification_date": "2026-07-14",   # 형식 위반 → 제외
            "report_date": "20261332"})                   # 월/일 범위 위반 → 제외
        self.assertEqual(detail["timeline"],
                         [{"label": "회수 착수", "date": "2026-07-06"}])

    def test_timeline_absent_when_no_valid_date(self):
        detail = cs._detail_openfda_recall({}, {**self._OPENFDA_MIN,
                                                "recall_initiation_date": "n/a"})
        self.assertNotIn("timeline", detail)

    def test_substance_dropped_when_same_as_generic_kept_when_not(self):
        same = cs._detail_openfda_recall({}, {**self._OPENFDA_MIN, "openfda": {
            "generic_name": ["LISINOPRIL"], "substance_name": ["lisinopril"]}})
        self.assertEqual([p["label"] for p in same["product"]], ["성분명"])
        diff = cs._detail_openfda_recall({}, {**self._OPENFDA_MIN, "openfda": {
            "generic_name": ["CLEVIPIDINE"], "substance_name": ["CLEVIDIPINE"]}})
        self.assertEqual([p["label"] for p in diff["product"]], ["성분명", "주성분"])

    def test_openfda_list_values_dedupe_and_join(self):
        detail = cs._detail_openfda_recall({}, {**self._OPENFDA_MIN, "openfda": {
            "brand_name": ["ZESTRIL", "ZESTRIL", "PRINIVIL"]}})
        self.assertEqual(detail["product"][0]["value"], "ZESTRIL, PRINIVIL")

    def test_code_info_appends_more_code_info(self):
        detail = cs._detail_openfda_recall({}, {
            **self._OPENFDA_MIN,
            "code_info": "Lot #: A26-0412", "more_code_info": "Exp. Date 04/2028"})
        self.assertEqual(detail["code_info"], "Lot #: A26-0412 Exp. Date 04/2028")

    def test_mfds_enforcement_branches(self):
        base = {"PRDUCT": "x", "ENTRPS": "y", "RTRVL_RESN": "z"}
        self.assertEqual(
            cs._detail_recall_quality({}, {**base, "ENFRC_YN": "Y"})["enforcement"],
            "회수명령 (강제)")
        self.assertEqual(
            cs._detail_recall_quality({}, {**base, "ENFRC_YN": "n"})["enforcement"],
            "자진회수")
        # Y/N 밖의 값은 원문 그대로(fail-open) — 원천이 어휘를 바꿔도 값이 안 사라진다.
        self.assertEqual(
            cs._detail_recall_quality({}, {**base, "ENFRC_YN": "보류"})["enforcement"],
            "보류")

    def test_mfds_detail_excludes_ambiguous_and_unverified_fields(self):
        """라벨을 못 붙이는 날짜·미검증 링크는 싣지 않는다.

        `RTRVL_CMMND_DT` 는 수집기 spec 이 "회수명령일시", `_body` 가 "승인일자"로 서로
        다르게 부른다. `nedrug_item_candidate_url` 은 수집기가 스스로 "미검증 후보"라
        적어 둔 링크다. 둘 다 상세에 실리면 안 된다."""
        detail = cs._detail_recall_quality({}, {
            "PRDUCT": "x", "ENTRPS": "y", "RTRVL_RESN": "z", "ENFRC_YN": "N",
            "RECALL_COMMAND_DATE": "20260602", "RTRVL_CMMND_DT": "20260602093000",
            "nedrug_item_candidate_url": "https://nedrug.mfds.go.kr/x"})
        self.assertEqual(set(detail), {"type", "enforcement"})

    def test_hc_action_ko_only_when_present(self):
        base = {"What you should do": "Stop using the affected lots."}
        self.assertNotIn("action_ko", cs._detail_hc_recall({}, base))
        with_ko = cs._detail_hc_recall({}, {**base,
                                            "what_you_should_do_ko": "해당 로트 사용을 중지한다."})
        self.assertEqual(with_ko["action_ko"], "해당 로트 사용을 중지한다.")

    def test_hc_action_entities_decoded(self):
        """#308: HC 피드 원문의 `&nbsp;` 가 화면까지 글자로 갔다."""
        d = cs._detail_hc_recall({}, {"What you should do": "Report&nbsp;side effects&nbsp;to HC."})
        self.assertEqual(d["action"], "Report side effects to HC.")

    def test_no_usable_field_means_no_block(self):
        """★음성 검사 — 쓸 값이 하나도 없으면 `type` 만 남기지 않고 블록 자체가 없다."""
        for fn, raw in ((cs._detail_openfda_recall, {"recall_number": "Z-1", "classification": "Class II"}),
                        (cs._detail_recall_quality, {"PRDUCT": "x", "ENTRPS": "y", "RTRVL_RESN": "z"}),
                        (cs._detail_hc_recall, {"Issue": "x", "Recall class": "Type II"})):
            with self.subTest(producer=fn.__name__):
                self.assertIsNone(fn({}, raw))

    def test_mhra_recall_detail_only_when_alert_body_collected(self):
        """★[2026-08-26] MHRA 회수는 2026-08-25 시점엔 **의도적 미배선**이었다 — Atom 피드
        5개 키를 카드가 이미 전부 써서 미사용 원천이 실재하지 않았기 때문이다.

        그 전제가 바뀌었다: gov.uk **Content API** 가 알림 전문을 준다(회수 배경·영향 배치·
        판매허가권자). 수집기가 `mhra_alert_body` 를 실어 올 때만 상세가 난다 — 피드 단독
        수집분(기존 골든 포함)은 종전대로 상세 없이 발행된다(additive)."""
        fx = _load_input("mhra_recall_chemical")
        card = cs.build_card_scaffold(fx["row"], fx["raw"]).to_web_card({})
        self.assertNotIn("deterministic_detail", card)      # 피드 단독 = 종전 동작

        body = ("DMRC reference number DMRC - 39754868 Marketing Authorisation Holder "
                "Zentiva Pharma UK Limited Affected Lot Batch Numbers 4L01372H 11/2027 "
                "Background recalling one batch as a precautionary measure.")
        enriched = cs.build_card_scaffold(
            fx["row"], {**fx["raw"], "mhra_alert_body": body}).to_web_card({})
        detail = enriched["deterministic_detail"]
        self.assertEqual(detail["type"], "mhra_recall_alert")
        self.assertEqual(detail["body"], body)              # verbatim — 생성 0
        self.assertNotIn("body_ko", detail)                 # 번역 없으면 키 미추가
        self.assertTrue(enriched["source_body_captured"],
                        "알림 전문을 확보했는데 원문 신호가 꺼져 있다")

    def test_mhra_alert_body_ko_paired_only_when_present(self):
        fx = _load_input("mhra_recall_chemical")
        raw = {**fx["raw"], "mhra_alert_body": "Background: precautionary recall of one batch.",
               "mhra_alert_body_ko": "배경: 한 개 배치의 예방적 회수."}
        detail = cs.build_card_scaffold(fx["row"], raw).to_web_card({})["deterministic_detail"]
        self.assertEqual(detail["body_ko"], "배경: 한 개 배치의 예방적 회수.")

    def test_merged_representative_carries_detail_of_one_record(self):
        """병합 대표의 상세는 **대표 레코드 1건**의 사실이고, 범위 표기의 입력은 최상위
        `merged_count` 다(상세 안에 복제하지 않는다 — 두 번째 원천을 만들면 소급 병합
        CLI 가 둘을 맞춰 줘야 한다). 화면 문구는 렌더 테스트가 검사한다."""
        fx = _load_input("recall_merged")
        cards = [cs.build_card_scaffold(r["row"], {**r["raw"], "ENFRC_YN": "Y"})
                 for r in fx["rows"]]
        rep = [c for c in cs.merge_recall_cards(cards) if not c.merged_into][0]
        wc = rep.to_web_card({})
        self.assertEqual(wc["merged_count"], len(fx["rows"]))
        self.assertEqual(wc["deterministic_detail"]["type"], "mfds_recall_detail")
        self.assertNotIn("merged_count", wc["deterministic_detail"])

    def test_api_recall_kinds_now_carry_source_body_signal(self):
        """★API 회수 3종은 Evidence A(원문 인용 가능)인데 `source_body_captured` 가 False 였다.

        카드는 원문을 인용해 싣는데 LLM 입력은 "원문을 못 받았다"고 말하던 상태 —
        2026-07-20 거짓 요약 사고와 같은 조건이 발행분에 남아 있었다. 이 셋은 API 레코드
        자체가 정본이라(별도 본문 문서가 없다) 사유 필드 확보 = 원문 확보다."""
        for name in ("openfda_recall_chemical", "recall_quality_chemical",
                     "hc_recall_chemical"):
            with self.subTest(fixture=name):
                fx = _load_input(name)
                self.assertTrue(cs._has_source_body(fx["raw"]),
                                f"{name}: 인용 가능한 원문을 갖고도 신호가 꺼져 있다")

    def test_federal_register_abstract_carries_source_body_signal(self):
        """★FR 카드는 초록(`abstract`)을 인용하는데 `source_body_captured` 가 False 였다.

        FR API 의 `abstract` 는 기관이 문서에 붙인 공식 초록(원문 그 자체)이라 회수 계열의
        사유 필드와 같은 처지다. raw_signals 실측(2026-10-28): `abstract` 키는 Federal
        Register 243행에만 있다 — 다른 소스의 같은 이름 키가 뒤집힐 위험이 없다."""
        fx = _load_input("guidance_fr")
        self.assertTrue(cs._has_source_body(fx["raw"]),
                        "FR 초록을 인용하고도 원문 신호가 꺼져 있다")
        self.assertFalse(cs._has_source_body({"abstract": ""}),
                         "빈 초록은 원문 확보가 아니다")

    def test_mhra_recall_source_body_stays_off_on_purpose(self):
        """★MHRA 회수만 신호가 꺼진 채로 남는 것이 **맞다** — 형제와 처지가 다르다.

        위 3종은 API 레코드가 정본이지만, MHRA 회수의 raw 는 gov.uk Atom 피드의
        `summary` 한 문장이고 알림 전문은 우리가 안 받은 상세 페이지에 있다. 즉 여기서는
        "원문 미확보"가 참이다. `summary` 를 `_SOURCE_BODY_KEYS` 에 넣으면 같은 키를 쓰는
        RSS 뉴스(티저 문장·Evidence B)까지 "원문 확보"로 뒤집혀 신호가 거짓이 된다.
        전문을 실으려면 상세 페이지를 수집해야 한다(수집기 과제)."""
        fx = _load_input("mhra_recall_chemical")
        self.assertFalse(cs._has_source_body(fx["raw"]))
        self.assertNotIn("summary", cs._SOURCE_BODY_KEYS)


class SourceBodySignalInvariantTest(unittest.TestCase):
    """★[2026-08-12] **결정론 상세를 실은 카드는 `source_body_captured` 가 True 여야 한다.**

    `_SOURCE_BODY_KEYS` 는 "원문 본문을 확보했다"를 뜻하는 raw 키의 손목록이고, 그 위
    주석이 이미 "새 소스의 본문 키를 안 넣으면 그 소스만 신호가 꺼진다"고 경고해 뒀다.
    그 경고가 그대로 현실이 됐다 — 나중에 붙은 EU/영국 GMP NCR·WHOPIR 구조화 보고서의
    본문 키가 빠져 **카드가 위반내용 전문을 verbatim 으로 싣고 있는데 LLM 입력은
    `source_body_captured=False`**(= "원문을 못 받았다")였다. 이 신호를 만든 2026-07-20
    사고(LLM 이 원문 존재를 추측해 "원문에 명시되지 않았다"는 거짓 요약을 냄)와 정확히
    같은 조건이다. 라이브 발행분 실측: whopir_report 11/11 · eu_gmp_ncr 10/10 ·
    mhra_gmp_ncr 1/1 이 전부 신호 부재였다.

    ★손목록을 손목록으로 검사하지 않는다 — **골든 쌍(실데이터)** 으로 불변식을 건다.
    `tests/golden/*.input.json`(수집기 raw) ↔ `*.expected.webcard.json`(렌더 결과)을
    전수 글롭으로 짝지어, 상세 블록이 실린 카드마다 같은 raw 로 `_has_source_body` 가
    True 인지 본다. 새 상세 유형 fixture 가 추가되면 자동으로 검사 대상이 된다."""

    def _pairs(self):
        import glob as _glob
        out = []
        for path in sorted(_glob.glob(os.path.join(GOLDEN, "*.input.json"))):
            stem = os.path.basename(path)[: -len(".input.json")]
            webcard = os.path.join(GOLDEN, f"{stem}.expected.webcard.json")
            if not os.path.isfile(webcard):
                continue
            with open(path, encoding="utf-8") as fh:
                fixture = json.load(fh)
            with open(webcard, encoding="utf-8") as fh:
                card = json.load(fh)
            out.append((stem, fixture.get("raw") or {}, card))
        return out

    def test_every_detail_kind_has_a_golden_carrying_that_detail(self):
        """★상세 producer 가 있는 kind 는 **그 상세를 실은 골든**을 가져야 한다.

        WHOPIR 구멍이 왜 안 잡혔는가의 답이 이것이다 — `who-inspection` 골든은
        `whopir_excerpt`(구 경로)만 있었고 `whopir_report`(구조화 경로)를 실은 골든이
        하나도 없어, 그 상세 경로가 **어떤 테스트에서도 한 번도 렌더되지 않았다.**
        상세를 실은 골든이 없으면 위 불변식 검사도 그 유형을 못 본다(빈 검사).

        대상 kind 는 `_REGISTRY` 에서 파생하므로, 새 소스에 상세를 배선하면 골든을
        만들 때까지 적색이다(손목록으로 대상을 세지 않는다)."""
        expected = {k for k, s in cs._REGISTRY.items() if s.detail}
        self.assertGreaterEqual(len(expected), 5, "파생 대상 0~소수 — 레지스트리 파싱이 깨졌다")
        covered = set()
        for name in WEBCARD_FIXTURES:
            fx = _load_input(name)
            card = cs.build_card_scaffold(fx["row"], fx["raw"])
            if cs._deterministic_detail(card.kind, fx["row"], fx["raw"]):
                covered.add(card.kind)
        self.assertEqual(
            sorted(expected - covered), [],
            "결정론 상세 producer 는 있는데 그 상세를 실은 골든이 없다 — 미검사 경로다")

    def test_pairs_discovered(self):
        """0건은 성공이 아니다 — 글롭·명명 규약이 깨지면 이 가드가 침묵한다."""
        pairs = self._pairs()
        self.assertGreaterEqual(len(pairs), 5, f"골든 쌍 {len(pairs)}건 — 글롭이 깨졌다")
        with_detail = [s for s, _, c in pairs if c.get("deterministic_detail")]
        self.assertGreaterEqual(
            len(with_detail), 3,
            f"결정론 상세를 가진 골든이 {len(with_detail)}건뿐 — 검사 대상이 사라졌다")

    def test_detail_implies_source_body_captured(self):
        violations = []
        for stem, raw, card in self._pairs():
            detail = card.get("deterministic_detail")
            if not detail:
                continue
            if not cs._has_source_body(raw):
                violations.append(f"{stem}(detail={detail.get('type')})")
        self.assertEqual(
            violations, [],
            "상세 전문을 싣고도 source_body_captured=False 인 카드 — LLM 이 '원문을 못 받았다'로 "
            f"읽어 거짓 부재 서술이 나갈 수 있다: {violations}")

    def test_known_body_keys_are_recognized(self):
        """골든이 없는 유형(WHOPIR 구조화 보고서)까지 직접 확인 — 골든 커버리지의 구멍 보완."""
        for key, value in (("whopir_report", {"sections": [{"t": "x"}]}),
                           ("ncr_nature", "Serious GMP deficiencies were found."),
                           ("ncr_action", "Products were recalled."),
                           ("whopir_excerpt", "text"),
                           ("wl_violations", ["a"])):
            with self.subTest(key=key):
                self.assertTrue(cs._has_source_body({key: value}),
                                f"{key}: 본문을 확보했는데 신호가 꺼져 있다")
        self.assertFalse(cs._has_source_body({}), "빈 raw 가 True 면 신호가 무의미하다")
        self.assertFalse(cs._has_source_body({"site_name": "ACME"}),
                         "본문이 아닌 메타 키가 신호를 켜면 안 된다")


class CardFactsFixTest(unittest.TestCase):
    """[2026-11-03] 카드 사실 불일치 수리 — HC 업체·브랜드·정정일 행, WHOPIR 결론, MHRA 사유."""

    _OUTCOME = ("Site X, located at Y, was considered to be operating at an acceptable level of "
                "compliance with WHO GMP. This WHOPIR will remain valid for three years, provided "
                "that the outcome of any inspection conducted during this period is positive.")

    # ── HC W2 행 ──
    def _hc_rows(self, **raw):
        return dict(cs._w2_rows("hc-recall", {"date": "2026-10-30", "firm": ""}, raw))

    def test_hc_brand_is_its_own_row_not_the_company(self) -> None:
        rows = self._hc_rows(company="Guardian Drug Company Inc.", brand="Equate",
                             Product="Equate Antacid", **{"Recall class": "Type II"})
        self.assertEqual(rows["업체"], "Guardian Drug Company Inc.")
        self.assertEqual(rows["브랜드"], "Equate")

    def test_hc_brand_row_omitted_when_same_as_company_or_absent(self) -> None:
        self.assertNotIn("브랜드", self._hc_rows(company="Apotex Inc.", brand="apotex inc."))
        self.assertNotIn("브랜드", self._hc_rows(company="Apotex Inc."))

    def test_hc_company_missing_is_unknown_not_brand(self) -> None:
        self.assertEqual(self._hc_rows(brand="Aleve")["업체"], cs.VALUE_UNKNOWN)

    def test_hc_correction_date_row_only_when_present(self) -> None:
        rows = self._hc_rows(company="X Inc.", correction_date="2026-11-01",
                             Product="P", **{"Recall class": "Type II"})
        self.assertEqual(rows["정정일"], "2026-11-01")
        self.assertNotIn("정정일", self._hc_rows(company="X Inc."))

    def test_w2_cap_stays_five_for_other_kinds_and_plain_hc(self) -> None:
        plain = cs._w2_rows("hc-recall", {"date": "d"}, {"company": "X", "Product": "P",
                                                          "Recall class": "Type II"})
        self.assertEqual(len(plain), 5)

    # ── WHOPIR 결론 ──
    def test_whopir_outcome_line(self) -> None:
        self.assertEqual(cs.whopir_outcome_line({"outcome": self._OUTCOME}),
                         "결론: 수용 가능 · 3년 유효")

    def test_whopir_outcome_negated_and_unreadable(self) -> None:
        neg = {"outcome": "Site was not considered to be operating at an acceptable level of compliance."}
        self.assertEqual(cs.whopir_outcome_line(neg), "결론: 수용 불가")
        # 정형 어구가 아니면 지어내지 않는다.
        self.assertEqual(cs.whopir_outcome_line({"outcome": "Inspection was conducted."}), "")
        self.assertEqual(cs.whopir_outcome_line(None), "")
        self.assertEqual(cs.whopir_outcome_line({"outcome": ""}), "")

    def test_whopir_non_compliances_word_is_not_a_negation(self) -> None:
        o = {"outcome": self._OUTCOME + " All the non-compliances were addressed."}
        self.assertEqual(cs.whopir_outcome_parts(o)["verdict"], "acceptable")

    def test_whopir_reliance_is_marked_desk_assessment(self) -> None:
        o = {"report_kind": "reliance", "outcome": self._OUTCOME}
        self.assertEqual(cs.whopir_outcome_line(o), "결론: 수용 가능 · 3년 유효 · 서면 평가")

    def test_whopir_outcome_reaches_prose_input(self) -> None:
        raw = {"whopir_report": {"report_kind": "findings", "outcome": self._OUTCOME,
                                 "sections": []}}
        pi = cs._prose_input("who-inspection", {"source": "WHO", "headline": "h"}, raw,
                             "B", "", "EN")
        self.assertIn("결론: 수용 가능 · 3년 유효", pi["issue_or_reason"])
        self.assertIn("결론: 수용 가능 · 3년 유효", pi["body_excerpt"])

    # ── MHRA 회수 배경 ──
    _MHRA_BODY = ("MHRA alert header line.\n\nThe MAH is recalling the batch because a defect was "
                  "identified in the packaging.\n\nPL 12345/0001")

    def test_mhra_background_paragraph_reaches_prose_input(self) -> None:
        raw = {"mhra_alert_body": self._MHRA_BODY, "description": "Precautionary action"}
        pi = cs._prose_input("mhra-recall", {"source": "MHRA", "headline": "h"}, raw,
                             "A", "", "EN")
        self.assertIn("because a defect was identified", pi["issue_or_reason"])
        self.assertNotIn("Precautionary", pi["issue_or_reason"])

    def test_mhra_background_falls_back_to_first_paragraph_and_to_feed(self) -> None:
        self.assertEqual(cs._mhra_background({"mhra_alert_body": "Only a plain sentence."}),
                         "Only a plain sentence.")
        self.assertEqual(cs._mhra_background({}), "")
        pi = cs._prose_input("mhra-recall", {"source": "MHRA", "headline": "h"},
                             {"description": "Feed summary"}, "A", "", "EN")
        self.assertEqual(pi["issue_or_reason"], "Feed summary")


class LegislativePromotionTest(unittest.TestCase):
    """입법·행정예고(data0009) — GMP 관련만 본 카드(domestic), 그 외 watch(웹 비카드). 2026-11-09 누락 사건."""

    _PROMOTE = [
        "「의약품 제조 및 품질관리에 관한 규정」 일부개정고시(안) 행정예고(식품의약품안전처 공고 제2026-500호)",
        "「임상시험용의약품 표시 등에 관한 규정」 제정고시(안) 행정예고(식품의약품안전처 공고 제2026-540호)",
        "의약품 등의 안전에 관한 규칙 일부개정령(안)(제조 및 품질관리 기준 관련)",
        "「무균의약품 제조 및 품질관리 가이드」 행정예고",
        "의약품 교차오염 방지 기준 개정(안)",
    ]
    _WATCH = [
        "「의약품 등의 허가 등에 관한 수수료 규정」 일부고시개정(안)(공고 제2026-544호, 2026.11.6.)",
        "첨단바이오의약품 안전 및 지원에 관한 규칙 일부개정령(안) 입법예고 알림(공고 제2026-533호)",
        "「희귀의약품 지정에 관한 규정」 일부개정고시(안)(공고 제2026-522호, 2026.10.29.)",
        "‘의약외품 범위 지정 검토위원회 구성 및 운영에 관한 규정’제정안 행정예고(식품의약품안전처 공고 제2026-507호)",
        "의약품 등의 안전에 관한 규칙 일부개정령(안)",       # 제목만으로 제조·품질 조항인지 모름
        "「화장품 제조 및 품질관리에 관한 규정」 일부개정(안)",
        "「의료기기 제조 및 품질관리기준」 일부개정고시(안)",
        "식품 제조업 영업등록 기준 개정(안) 입법예고",
    ]

    @staticmethod
    def _row(title: str, n: int = 1) -> dict:
        return {"date": "2026-11-05", "document_id": f"data0009-{44300 + n}",
                "headline": title, "language": "KO", "modality": "",
                "raw_fetch_ok": True, "signal_tier": "Tier 1", "source": "MFDS",
                "type_or_class": "legislative-notice"}

    def test_section_rule(self) -> None:
        for t in self._PROMOTE:
            with self.subTest(title=t):
                self.assertEqual(cs.resolve_section("legislative", self._row(t)), "domestic")
        for t in self._WATCH:
            with self.subTest(title=t):
                self.assertEqual(cs.resolve_section("legislative", self._row(t)), "watch")

    def test_promoted_card_in_web_brief_watch_excluded(self) -> None:
        rows = [self._row(t, i) for i, t in enumerate(self._PROMOTE + self._WATCH)]
        cards = [cs.build_card_scaffold(r, {"title": r["headline"]}) for r in rows]
        brief = cs.assemble_web_brief(cards, {**WEB_BRIEF_META, "intake_total": len(rows)})
        ids = {c["id"] for c in brief["cards"]}
        self.assertEqual(ids, {r["document_id"] for r in rows[:len(self._PROMOTE)]})
        for c in brief["cards"]:
            self.assertEqual(c["group"], "국내")

    def test_facts_rows_have_notice_number(self) -> None:
        r = self._row(self._PROMOTE[0])
        card = cs.build_card_scaffold(r, {"title": r["headline"]})
        self.assertIn("**공고번호**", card.markdown)
        self.assertIn("<td>2026-500</td>", card.markdown)
        self.assertEqual(card.section, "domestic")


if __name__ == "__main__":
    unittest.main()
