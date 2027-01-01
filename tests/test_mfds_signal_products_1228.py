"""식약처 회수·처분 ↔ 허가 제품 연결: 성분 견주기, 처분문에서 제품·범위 꺼내기, 채우기 도구, 223 표.

성분·제품 이름과 처분문은 운영에 저장된 실제 꼴에서 가져왔다(사람 이름은 넣지 않는다).
"""
from __future__ import annotations

import re
import sys
import types
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import grm_ingredient_match as gim
import grm_mfds_signal_products as gsp
import link_mfds_signal_products as tool

ROOT = Path(__file__).resolve().parents[1]


def kind(a: str, b: str, role: str = gim.ROLE_MAIN) -> str:
    return gim.match(gim.make(a, role=role), gim.make(b, role=role))


class IngredientMatchTest(unittest.TestCase):
    def test_different_drugs_never_match(self) -> None:
        for a, b in [
            ("에스오메프라졸마그네슘삼수화물", "오메프라졸"), ("에스오메프라졸마그네슘삼수화물", "오메프라졸마그네슘"),
            ("레보세티리진염산염", "세티리진염산염"), ("에스암로디핀베실산염", "암로디핀베실산염"),
            ("에틸렌글리콜", "디에틸렌글리콜"), ("에틸렌글리콜", "폴리에틸렌글리콜"), ("디에틸렌글리콜", "폴리에틸렌글리콜"),
            ("레보플록사신수화물", "오플록사신"), ("염화나트륨", "염화칼륨"), ("탄산수소나트륨", "탄산칼슘"),
            ("폴리스티렌설폰산칼슘", "폴리스티렌설폰산나트륨"), ("황산마그네슘", "산화마그네슘"),
            ("애엽95%에탄올연조엑스(20→1)", "애엽이소프로판올연조엑스(20→1)"), ("프레드니솔론", "메틸프레드니솔론"),
            ("비스쿰알붐(아종:말리)수용성추출물(1→5)", "비스쿰알붐(아종:아비에티스)수용성추출물(1→5)"),
        ]:
            with self.subTest(a=a, b=b):
                self.assertEqual(kind(a, b), gim.MATCH_NONE)
                self.assertEqual(kind(b, a), gim.MATCH_NONE)

    def test_salt_and_hydrate_are_linked_but_marked(self) -> None:
        for a, b in [
            ("클로피도그렐황산염", "클로피도그렐황산수소염"), ("도세탁셀", "도세탁셀삼수화물"),
            ("아토르바스타틴칼슘", "아토르바스타틴칼슘수화물"), ("암로디핀베실산염", "암로디핀말레산염"),
            ("피마사르탄칼륨", "피마사르탄칼륨삼수화물"), ("카페인무수물", "카페인수화물"),
            ("황산마그네슘", "황산마그네슘칠수화물"), ("시아노코발라민100배산", "시아노코발라민"),
        ]:
            with self.subTest(a=a, b=b):
                self.assertEqual(kind(a, b), gim.MATCH_FORM)

    def test_old_spelling_and_spacing_are_the_same_name(self) -> None:
        for a, b in [
            ("타크로리무스 수화물", "타크로리무스수화물"), ("염산노르트립틸린", "노르트립틸린염산염"),
            ("황산수소클로피도그렐", "클로피도그렐황산수소염"), ("말레인산클로르페니라민", "클로르페니라민말레산염"),
            ("디엘 염산메칠에페드린", "DL-메틸에페드린염산염"), ("초산토코페롤", "토코페롤아세테이트"),
            ("스트렙토키나제ㆍ스트렙토도르나제", "스트렙토키나제·스트렙토도르나제"),
        ]:
            with self.subTest(a=a, b=b):
                self.assertEqual(kind(a, b), gim.MATCH_SAME)

    def test_heptahydrate_is_not_respelled(self) -> None:
        self.assertEqual(gim.name_key("황산아연칠수화물"), "황산아연칠수화물")

    def test_acid_then_alcohol_is_an_ester_not_a_salt(self) -> None:
        # 뒤집으면 '글리콜'만 남아 다른 산의 글리콜 에스테르와 묶였다
        for name in ("살리실산글리콜", "스테아르산글리콜", "살리실산에틸렌글리콜"):
            self.assertEqual(gim.base_key(name), name)
        self.assertEqual(kind("살리실산글리콜", "스테아르산글리콜"), gim.MATCH_NONE)
        self.assertEqual(gim.base_key("말레산클로르페니라민"), "클로르페니라민")   # 염은 그대로 뒤집는다

    def test_excipient_salts_stay_apart(self) -> None:
        self.assertEqual(kind("스테아르산마그네슘", "스테아르산칼슘", gim.ROLE_EXCIPIENT), gim.MATCH_NONE)
        self.assertEqual(kind("유당", "유당수화물", gim.ROLE_EXCIPIENT), gim.MATCH_FORM)

    def test_parse_coded_list(self) -> None:
        got = gim.parse("[M223367]유당수화물|[M254581]유당\r\n수화물|[M223367]유당수화물|[M1]" + "가|나")
        self.assertEqual([(i.code, i.name) for i in got],
                         [("M223367", "유당수화물"), ("M254581", "유당수화물"), ("M1", "가|나")])
        self.assertEqual(gim.match(got[0], got[1]), gim.MATCH_SAME)
        self.assertEqual(gim.group_codes(got), {"유당수화물": ["M223367", "M254581"]})
        self.assertEqual(gim.parse(None), [])

    def test_product_level(self) -> None:
        combo = gim.parse("[M1]암로디핀베실산염|[M2]발사르탄")
        single = gim.parse("[M3]암로디핀말레산염")
        part = gim.match_products(combo, single)
        self.assertEqual(part.status, gim.PRODUCT_PART)
        self.assertTrue(part.differs_in_form)
        self.assertEqual(gim.match_products(combo, list(reversed(combo))).status, gim.PRODUCT_ALL)
        self.assertEqual(gim.match_products(combo, []).status, gim.PRODUCT_UNKNOWN)
        self.assertEqual(gim.match_products(single, gim.parse("[M9]에스암로디핀베실산염")).status, gim.PRODUCT_NONE)


def action(disp: str, cont: str = "", firm: str = "(주)가나제약", **extra: str) -> gsp.SignalProducts:
    return gsp.extract("admin-action", {"ENTP_NAME": firm, "ADM_DISPS_NAME": disp, "EXPOSE_CONT": cont, **extra})


class ExtractTest(unittest.TestCase):
    def names(self, x: gsp.SignalProducts) -> list[str]:
        return [m.text for m in x.mentions]

    def test_circled_list_with_missing_bracket(self) -> None:
        x = action("○ 해당 품목 판매업무정지 6개월(2차 처분)(2026. 4. 16. ~ 2026. 10. 15.)\n"
                   "  * (대상품목) ①스파렌정(애엽95%에탄올연조엑스(20→1))(허가번호: 제5119호, 허가일자: 2015.3.30.)\n"
                   "   ②펠리시움정(펠라고니움시도이데스11%에탄올추출물(1→8~10)(허가번호: 제5230호, 허가일자: 2018.1.8.)")
        self.assertEqual(self.names(x), ["스파렌정(애엽95%에탄올연조엑스(20→1))",
                                         "펠리시움정(펠라고니움시도이데스11%에탄올추출물(1→8~10)"])
        self.assertEqual([m.permit_date for m in x.mentions], ["2015-03-30", "2018-01-08"])
        self.assertEqual(x.scopes, ["items"])

    def test_numbered_list_without_colon(self) -> None:
        x = action("○ 해당품목 판매업무정지 3개월(2026. 12. 10. ~ 2027. 3. 9.)\n\n 1. 더모프레드크림(프레드니카르베이트)\n"
                   " 2. 비보존라베프라졸정10mg(라베프라졸나트륨)\n10. 비보존이트라코나졸정")
        self.assertEqual(self.names(x), ["더모프레드크림(프레드니카르베이트)", "비보존라베프라졸정10mg(라베프라졸나트륨)",
                                         "비보존이트라코나졸정"])

    def test_names_before_the_sanction(self) -> None:
        x = action("○ 설박탐나트륨·세포페라존나트륨(제20170803-150-I-536-09호)에 대하여 해당품목 제조업무정지 4개월 15일, "
                   "세포테탄(제20221117-210-J-1405호) 및 세파제돈나트륨(제20200310-210-J-579호)에 대하여 해당품목 제조업무정지 3개월 15일")
        self.assertEqual(self.names(x), ["설박탐나트륨·세포페라존나트륨", "세포테탄", "세파제돈나트륨"])

    def test_commas_inside_brackets_and_inline_numbers(self) -> None:
        self.assertEqual(gsp.split_names("발사포스정5/80밀리그램(암로디핀베실산염,발사르탄), 콤비플렉스주"),
                         ["발사포스정5/80밀리그램(암로디핀베실산염,발사르탄)", "콤비플렉스주"])
        self.assertEqual(gsp.split_names("1. 2080키즈가글딸기맛, 2. 2080키즈가글바나나맛"),
                         ["2080키즈가글딸기맛", "2080키즈가글바나나맛"])

    def test_shortened_list_is_flagged(self) -> None:
        x = action("○ 해당품목 판매업무정지 10일(2026. 5. 14. ~ 2026. 5. 23.): 숙신환(안중조기환) 등 77품목(별도 공지)")
        self.assertEqual(self.names(x), ["숙신환(안중조기환)"])
        self.assertTrue(x.incomplete)

    def test_dosage_form_scope_and_consignors(self) -> None:
        x = action("해당제형(점비액제) 제조업무정지 15일(2026. 7. 21. ~ 2026. 8. 4.)",
                   "수탁하여 제조하는 의약품 ‘모메원점비액(모메타손푸로에이트)’(제조번호: 25008, 25009)[위탁자: 나다제약(주)], "
                   "‘모베타스프레이(모메타손푸로에이트)’(제조번호: 25023)[위탁자: ㈜라마제약]의 함량시험")
        self.assertEqual((x.scopes, x.forms), (["dosage_form"], ["점비액제"]))
        self.assertEqual([(m.text, m.firm, m.role) for m in x.mentions],
                         [("모메원점비액(모메타손푸로에이트)", "나다제약(주)", "consignor"),
                          ("모베타스프레이(모메타손푸로에이트)", "㈜라마제약", "consignor")])
        y = action("○ 해당 제형 제조업무정지 15일을 갈음한 과징금 19,350,000원",
                   "- 동 업체는 ‘안티카타플라스마’를 ㈜바사제약으로부터 위탁받아 제조하면서")
        self.assertEqual([(m.text, m.firm) for m in y.mentions], [("안티카타플라스마", "㈜바사제약")])

    def test_scopes_without_products(self) -> None:
        for disp, cont, scope in [
            ("○ 전(全) 제조업무정지 1개월(2026. 11. 11. ~ 2026. 12. 10.)", "", "firm"),
            ("의약품 제조업 허가취소(2026. 4. 20.자)", "", "firm"), ("  - 제조소 폐쇄(2025. 12. 9.)", "", "firm"),
            ("○ ‘의약품 제조 및 품질관리기준 적합판정’ 취소를 명함(2026. 12. 8.자)", "‘세포테탄’을 제조하면서", "gmp_cert"),
            ("경고, 1차", "2025년도 의약품 임상시험 실시상황 보고서 미제출", "clinical"),
            ("(마약류제조업자) 경고", "'졸피드정(졸피뎀타르타르산염)(10mg) 등' 26건", "narcotic"),
        ]:
            with self.subTest(disp=disp):
                x = action(disp, cont)
                self.assertEqual((x.scopes, x.mentions), ([scope], []))

    def test_every_item_code_is_kept(self) -> None:
        x = action("해당품목 제조업무정지", ITEM_SEQ="200000001,200000002, 200000001", ITEM_NAME="가정,나정")
        self.assertEqual([(m.item_seq, m.text) for m in x.mentions], [("200000001", "가정"), ("200000002", "나정")])
        # 이름 수와 코드 수가 다르면 짝을 짓지 않는다. 코드는 모두 남긴다.
        y = action("해당품목 제조업무정지", ITEM_SEQ="200000001,200000002", ITEM_NAME="가정(수출명: A, B),나정,다정")
        self.assertEqual([(m.item_seq, m.text) for m in y.mentions], [("200000001", ""), ("200000002", "")])

    def test_recall(self) -> None:
        x = gsp.extract("recall-quality", {"ITEM_SEQ": "200000009", "PRDUCT": "가나정", "ENTRPS": "가나제약(주)",
                                           "RTRVL_RESN": "타사 오메프라졸 혼입"})
        self.assertEqual([(m.item_seq, m.text) for m in x.mentions], [("200000009", "가나정")])

    def test_names_beyond_the_codes_are_read_and_flagged(self) -> None:
        # 코드는 하나인데 처분명은 원료 셋을 적었다: 코드에 없는 둘을 이름 언급으로 더하고 incomplete 를 켠다.
        x = action("○ 해당 품목 수입업무정지 3개월(2026. 1. 1. ~ 2026. 3. 31.)\n"
                   " * 해당 품목: '가상산나트륨(20200101-1-A-1)', '나상염(수1-1-ND(1))'\n"
                   "○ 해당 품목 수입업무정지 1개월(2026. 1. 1. ~ 2026. 1. 31.)\n"
                   " * 해당 품목: '가나원료(원료)(수입)(제1호)'",
                   ITEM_SEQ="200000001", ITEM_NAME="가나원료(원료)(수입)")
        self.assertEqual([(m.item_seq, m.text) for m in x.mentions],
                         [("200000001", "가나원료(원료)(수입)"), ("", "가상산나트륨(20200101-1-A-1)"),
                          ("", "나상염(수1-1-ND(1))")])
        self.assertEqual((x.uncoded_names, x.incomplete), (2, True))

    def test_names_no_more_than_codes_add_nothing(self) -> None:
        # 처분명 이름 수가 코드 수를 넘지 않으면 표기가 달라도 같은 제품으로 본다(새 줄·incomplete 없음).
        for disp, seqs, names in [
            ("해당 품목 판매업무정지 1개월\n ※ 해당 품목 : 가나의료용가스", "200000001", "가나의료용산소"),
            ("해당품목 허가취소: ‘가나정10밀리그램’, ‘가나정20밀리그램’", "200000001,200000002",
             "가나정20밀리그램(가나성분),가나정10밀리그램(가나성분)"),
        ]:
            with self.subTest(disp=disp):
                x = action(disp, ITEM_SEQ=seqs, ITEM_NAME=names)
                self.assertEqual([m.item_seq for m in x.mentions], seqs.split(","))
                self.assertEqual((x.uncoded_names, x.incomplete), (0, False))

    def test_kind_word_before_the_quote_is_not_a_name(self) -> None:
        x = action("의약품 ‘가나정10밀리그램’, ‘가나정20밀리그램’에 대하여 해당품목 허가취소를 명함")
        self.assertEqual(self.names(x), ["가나정10밀리그램", "가나정20밀리그램"])
        y = action("의약품(한약재) ‘가나녹용’에 대하여 해당품목 제조업무정지 1개월")
        self.assertEqual(self.names(y), ["가나녹용"])

    def test_firm_wide_and_item_sanctions_together(self) -> None:
        x = action("가. 전 제조 업무정지 3개월 (2026. 8. 1. ~ 2026. 10. 31.)\n"
                   "나. 해당 *품목 제조업무 정지\n  * ①가나정, ②다라캡슐 (제조업무 정지 5개월)",
                   ITEM_SEQ="200000001,200000002", ITEM_NAME="가나정,다라캡슐")
        self.assertEqual(x.scopes, ["firm", "items"])


class LinkTest(unittest.TestCase):
    INDEX = gsp.PermitIndex([
        gsp.Permit("200000001", "올메텍정20밀리그램(올메사르탄메독소밀)", "(주)가나제약", "2010-01-01"),
        gsp.Permit("200000002", "올메텍플러스정20/12.5밀리그램", "(주)가나제약", "2010-01-02"),
        gsp.Permit("200000003", "인사돌정", "(주)가나제약", "1977-10-06"),
        gsp.Permit("200000004", "인사돌정", "(주)가나제약", "2001-01-01"),
        gsp.Permit("200000005", "인사돌정", "다라제약(주)", "1977-10-06"),
    ])

    def basis(self, text: str, date: str = "", firm: str = "주식회사 가나제약") -> list[tuple[str, str]]:
        x = gsp.SignalProducts(["items"], [], [gsp.Mention(text, firm, permit_date=date)])
        return [(k.item_seq, k.basis) for k in gsp.link(x, self.INDEX).links]

    def test_whole_name_only(self) -> None:
        self.assertEqual(self.basis("올메텍정20밀리그람(올메사탄메독소밀)"), [("200000001", "name")])
        self.assertEqual(self.basis("올메텍플러스정20/12.5mg"), [("200000002", "name")])
        self.assertEqual(self.basis("올메텍정"), [("", "none")])
        self.assertEqual(gsp.product_key("가나패취"), gsp.product_key("가나패치"))
        self.assertEqual(self.basis("올메텍정20밀리그램", firm="다라제약(주)"), [("", "none")])

    def test_code_of_another_firm_is_checked_not_settled(self) -> None:
        # 원천 코드가 허가 자료에서 다른 업체 것이면 holder 로 확정하지 않는다(상호 변경·양도일 수 있어 버리지도 않는다).
        def coded(code: str, firm: str) -> list[tuple[str, str]]:
            x = gsp.SignalProducts(["items"], [], [gsp.Mention("", firm, item_seq=code)])
            return [(k.item_seq, k.basis) for k in gsp.link(x, self.INDEX).links]
        self.assertEqual(coded("200000005", "(주)가나제약"), [("200000005", "check")])
        self.assertEqual(coded("200000001", "가나제약 주식회사"), [("200000001", "code")])
        self.assertEqual(coded("300000001", "(주)가나제약"), [("300000001", "code")])   # 허가 자료에 없는 코드

    def test_permit_date_breaks_ties_but_never_vetoes(self) -> None:
        self.assertEqual(self.basis("인사돌정", "1977-10-06"), [("200000003", "name")])
        self.assertEqual(self.basis("인사돌정"), [("200000003", "check"), ("200000004", "check")])
        self.assertEqual(self.basis("올메텍플러스정20/12.5밀리그램", "1999-09-09"), [("200000002", "name")])


class ActiveIngredientActionTest(unittest.TestCase):
    """v3: '해당 원료의약품 …: 이름(제…호)' 도 이름이 적힌 품목 처분이다."""

    def read(self, text: str):
        got = gsp.extract("admin-action", {"ENTP_NAME": "가나제약(주)", "ADM_DISPS_NAME": text, "EXPOSE_CONT": "시험 일부 미실시"})
        return got.scopes, [m.text for m in got.mentions]

    def test_named_ingredient(self) -> None:
        one = "해당 원료의약품 제조업무정지 1개월(2026. 12. 31. ~ 2027. 1. 30.): 예시나트륨(제20200825-210-J-1호)"
        self.assertEqual(self.read(one), (["items"], ["예시나트륨"]))
        self.assertEqual(self.read("○ 해당 품목 제조업무정지 1개월(2026.11.16.~2026.12.15.)\n * (해당품목) 예시나트륨[원료의약품등록 제20230704-210-J-2호]"),
                         (["items"], ["예시나트륨"]))
        self.assertEqual(self.read("○ 대상 원료의약품: 예시나트륨(제20200825-210-J-1호), 다른염산염(제20200825-210-J-2호)")[1], ["예시나트륨", "다른염산염"])

    def test_attachment_only_makes_no_name(self) -> None:
        self.assertEqual(self.read("○ 해당 품목 제조업무정지 1개월(2026. 12. 31. ~ 2027. 1. 30.) \n    * (대상품목) 붙임 참조"), (["items"], []))
        self.assertEqual(self.read("○ 해당 원료의약품 제조업무정지 1개월(2026. 12. 31. ~ 2027. 1. 30.) \n    * (대상품목) 붙임 참조"), (["items"], []))
        self.assertEqual(self.read("경고"), (["other"], []))


class OwnMissingTest(unittest.TestCase):
    """248 점검: 허가 회사가 받은 회수·처분 가운데 그 회사 화면에 없는 것."""

    @staticmethod
    def pages(*pages: object):
        calls: list[tuple[str, int]] = []
        left = list(pages)

        def call(after: str, limit: int):
            calls.append((after, limit))
            got = left.pop(0)
            if isinstance(got, Exception):
                raise got
            return got
        return call, calls

    @staticmethod
    def page(nxt: str, *missing: dict) -> dict:
        return {"firms": 5, "documents": 9, "missing": list(missing), "next": nxt}

    END = {"firms": 0, "documents": 0, "missing": [], "next": None}

    @staticmethod
    def page1(nxt: str, *missing: dict) -> dict:
        return {"firms": 1, "documents": 2, "missing": list(missing), "next": nxt}

    def see(self, call, plan, took=(), **kw):
        slept: list[float] = []
        ticks, left = [0.0], list(took)

        def timed(after: str, limit: int):
            ticks[0] += left.pop(0) if left else 0.3
            return call(after, limit)
        return tool.own_missing(timed, plan, sleep=slept.append, clock=lambda: ticks[0], **kw), slept

    def test_reads_one_firm_at_a_time_with_rests_and_keeps_numbers_only(self) -> None:
        call, calls = self.pages(self.page1("나", {"why": "not_shown", "days": 0, "doc": "admin-2"}, {"why": "unpublished", "days": 1, "doc": "admin-9"}),
                                 self.page1("다", {"why": "unpublished", "days": 3, "doc": "admin-1"}, {"why": "duplicate", "days": 0, "doc": "admin-3"}),
                                 self.page1("다", {"why": "not_shown", "days": 0, "doc": "admin-1"}), self.END)
        got, slept = self.see(call, [("", "나"), ("나", ""), ("나1", ""), ("다", "")])
        self.assertEqual(got, {"firms": 2, "documents": 4, "missing": ["admin-1", "admin-2", "admin-3"], "waiting": 1, "left": 0, "unmatched": 0})
        self.assertEqual(calls, [("", 1), ("나", 1), ("나1", 1), ("다", 1)])
        self.assertEqual(slept, [tool.OWN_REST_S] * 3)
        self.assertGreaterEqual(tool.OWN_REST_S, 1)

    def test_a_failure_or_a_slow_answer_stops_at_once(self) -> None:
        plan = [("", ""), ("가", ""), ("나", "")]
        call, calls = self.pages(self.page1("가"), RuntimeError("가나제약(주)"))
        got, _ = self.see(call, plan)
        self.assertEqual((got["error"], got["left"], len(calls)), ("1곳까지 보고 멈춤(RuntimeError)", 2, 2))      # 다시 부르지 않는다
        call, calls = self.pages(self.page1("가"))
        got, _ = self.see(call, plan, took=[tool.OWN_SLOW_S + 0.1])
        self.assertEqual((got["error"], got["left"], len(calls)), ("1곳까지 보고 멈춤(한 곳에 3.1초)", 2, 1))
        self.assertLessEqual(tool.OWN_SLOW_S, 3)
        self.assertLessEqual(tool.OWN_TIMEOUT_S, 10)

    def test_a_day_has_a_ceiling(self) -> None:
        pages = [self.page1(f"회사{i:03}") for i in range(200)]
        call, calls = self.pages(*pages)
        got, _ = self.see(call, [(f"자리{i:03}", "") for i in range(200)])
        self.assertEqual((len(calls), got["left"]), (tool.OWN_MAX, 200 - tool.OWN_MAX))

    def test_a_document_told_before_stays_until_its_firm_is_seen_again(self) -> None:
        prior = {"admin-7": "나", "admin-8": "다"}
        call, _ = self.pages(self.page1("나"), RuntimeError("x"))
        got, _ = self.see(call, [("", "나"), ("나", "다")], prior=prior)
        self.assertEqual(got["missing"], ["admin-8"])
        self.assertEqual(tool.prior_docs("앞\n\n문서 번호: admin-2026009495, recall-12\n\n실행: https://x/1"), ["admin-2026009495", "recall-12"])

    def test_plan_names_new_firms_first_and_seven_days_see_every_firm(self) -> None:
        firm_of = {f"r{i}": f"회사{i % 40:02}" for i in range(90)}
        plan = tool.own_plan(firm_of, prior=["r5"], recent=["r7", "r47", "없는줄"], day=date(2027, 1, 4))
        self.assertEqual(plan[:2], [("회사04", "회사05"), ("회사06", "회사07")])
        # DB 가 키를 다른 순서로 늘어놓아도(여기서는 거꾸로) 일곱 요일이면 모든 회사를 지난다
        order = sorted(set(firm_of.values()), reverse=True)
        seen, most = set(), 0
        for day in range(7):
            spots = tool.own_plan(firm_of, prior=[], recent=[], day=date(2027, 1, 4) + timedelta(days=day))
            most = max(most, len(spots))
            for after, want in spots:
                self.assertEqual(want, "")
                later = order if not after else order[order.index(after) + 1:]
                seen |= set(later[:1])
        self.assertEqual(seen, set(order))
        self.assertLess(most, len(order) // 2)
        # 같은 요일이면 보는 자리는 같고 차례만 주마다 다르다
        many = {f"r{i}": f"회사{i:03}" for i in range(377)}
        one, two = (tool.own_plan(many, prior=[], recent=[], day=date(2027, 1, d)) for d in (4, 11))
        self.assertEqual(set(one), set(two))
        self.assertNotEqual(one, two)

    def test_what_to_look_at_comes_from_small_reads(self) -> None:
        reads: list[tuple[str, dict]] = []

        class Db:
            def rows(self, table: str, select: str, order: str, **f: str) -> list[dict]:
                reads.append((table, f))
                return {"mfds_signal_scope": [{"raw_signal_id": "r1", "firm_name": "가"}, {"raw_signal_id": "r2", "firm_name": "나"}],
                        "raw_signals": [{"raw_signal_id": "r2"}], "findings": [{"document_id": "admin-1", "raw_signal_id": "r1"}]}[table]

            def own_missing(self, after: str, limit: int) -> dict:
                return OwnMissingTest.page1({"": "가", "가": "나"}.get(after, "다"))
        stub = types.ModuleType("mfds_permit_sync")
        stub.entp_key = lambda name: name
        with mock.patch.dict(sys.modules, {"mfds_permit_sync": stub}):
            got = tool.check_own(Db(), ["admin-1"], now=datetime(2027, 1, 2, tzinfo=timezone.utc), sleep=lambda _s: None)
        self.assertEqual((got["missing"], got["unmatched"]), ([], 0))
        self.assertEqual(dict(reads)["raw_signals"]["ingested_at"], "gte.2026-12-29T00:00:00Z")

        class Down:
            def rows(self, *_a: str, **_f: str) -> list[dict]:
                raise RuntimeError("가나제약(주)")
        got = tool.check_own(Down(), ["admin-1"], now=datetime(2027, 1, 2, tzinfo=timezone.utc))
        self.assertEqual((got["missing"], got["error"]), (["admin-1"], "볼 회사를 읽지 못했다(RuntimeError)"))

    def test_before_248(self) -> None:
        self.assertEqual(tool.own_missing(lambda _a, _n: None, [("", "")]), "248 없음")

    def test_a_skipped_intake_does_not_link_again(self) -> None:
        text = open(".github/workflows/grm-mfds-signal-products.yml", encoding="utf-8").read()
        intake = open(".github/workflows/grm-intake.yml", encoding="utf-8").read()
        self.assertIn("    name: Collect sources into Supabase\n", intake)
        self.assertIn('.name == "Collect sources into Supabase" and .conclusion == "skipped"', text)
        link = text[text.index("\n  link:\n"):text.index("\n  own-missing-issue:")]
        self.assertIn("    needs: source_run\n", link)
        self.assertIn("!cancelled() && needs.source_run.outputs.skipped != 'true' &&\n      ((", link)

    def test_issue_is_left_alone_when_the_old_one_could_not_be_read(self) -> None:
        text = open(".github/workflows/grm-mfds-signal-products.yml", encoding="utf-8").read()
        self.assertIn("rm -f own_prior.txt", text)
        self.assertRegex(text, r'if not own\.get\("prior_read"\):\n\s+state = ""')
        title = re.search(r"const title = '([^']+)'", text).group(1)
        self.assertIn(f'select(.title == "{title}")', text)
        self.assertIn(".split('\\n').includes(line)", text)

    def test_workflow_opens_one_issue_without_turning_the_run_red(self) -> None:
        text = open(".github/workflows/grm-mfds-signal-products.yml", encoding="utf-8").read()
        job = text[text.index("  own-missing-issue:"):text.index("\n  lookup:")]
        self.assertIn("needs.link.outputs.own_state != ''", job)
        self.assertIn("issues: write", job)
        self.assertNotIn("issues: write", text.replace(job, ""))
        self.assertIn('state = "missing" if docs else "stopped" if own.get("error") else "ok"', text)


class FakeDb:
    """표를 그대로 들고 있는 가짜. 쓰기는 표에 반영해 다시 돌렸을 때를 볼 수 있다."""

    def __init__(self) -> None:
        self.writes = 0
        self.t: dict[str, list[dict]] = {
            "raw_signals": [
                self.sig("s1", "recall-quality", ITEM_SEQ="200000001", PRDUCT="가정", ENTRPS="가나제약(주)"),
                self.sig("s2", "recall-quality", ITEM_SEQ="200000008", PRDUCT="한약환", ENTRPS="가나제약(주)",
                         mfds_item_gubun="한약(생약)제제등", mfds_gubun_lookup="ok"),
                self.sig("s3", "admin-action", ITEM_SEQ="200000001,200000009", ENTP_NAME="가나제약(주)",
                         ADM_DISPS_NAME="해당품목 제조업무정지"),
                self.sig("s4", "admin-action", ENTP_NAME="가나제약(주)",
                         ADM_DISPS_NAME="해당 품목 정지 1개월\n * (대상품목) 가정(허가번호: 제1호)"),
            ],
            "mfds_permit_item": [{"item_seq": "200000001", "item_name": "가정", "entp_name": "가나제약(주)",
                                  "entp_key": "가나제약", "item_permit_date": None}],
            "mfds_ingredient_code": [{"m_code": "M000001", "name_raw": "도세탁셀삼수화물"}],
            "mfds_item_unlisted": [], "mfds_signal_scope": [], "mfds_signal_product": [], "mfds_ingredient_key": [],
        }

    @staticmethod
    def sig(rid: str, source_kind: str, **raw: str) -> dict:
        return {"raw_signal_id": rid, "source_kind": source_kind, "raw_json": raw}

    def rows(self, table: str, select: str, order: str, **filters: str) -> list[dict]:
        out = self.t[table]
        for col in ("item_seq", "entp_key", "basis"):
            if col in filters:
                allowed = set(filters[col][4:-1].replace('"', "").split(","))
                out = [r for r in out if r[col] in allowed]
        return list(out)

    def rpc(self, name: str, body: dict) -> None:
        assert name == "mfds_signal_product_replace"
        self.writes += 1
        ids = {p["raw_signal_id"] for p in body["p_rows"]}
        for table in ("mfds_signal_scope", "mfds_signal_product"):
            self.t[table] = [r for r in self.t[table] if r["raw_signal_id"] not in ids]
        for p in body["p_rows"]:
            self.t["mfds_signal_scope"].append(p)
            self.t["mfds_signal_product"] += [{"raw_signal_id": p["raw_signal_id"], **x} for x in p["products"]]

    def upsert(self, table: str, rows: list[dict]) -> None:
        self.writes += 1
        if table == "mfds_item_unlisted":            # 운영처럼 item_seq 로 합친다(merge-duplicates)
            keys = {r["item_seq"] for r in rows}
            self.t[table] = [r for r in self.t[table] if r["item_seq"] not in keys]
        self.t[table] += rows

    def save_permits(self, rows: list[dict]) -> None:
        self.writes += 1
        self.t["mfds_permit_item"] += rows


class ToolTest(unittest.TestCase):
    def setUp(self) -> None:
        stub = types.ModuleType("mfds_permit_sync")
        stub.entp_key = lambda name: re.sub(r"\(주\)|㈜|주식회사|\s+", "", name or "")
        self.enterContext(mock.patch.dict(sys.modules, {"mfds_permit_sync": stub}))
        self.enterContext(mock.patch("grm_cli.time.sleep"))
        self.asked: list[str] = []

    def lookup(self, code: str, **_kw: object) -> tuple[str, object]:
        self.asked.append(code)
        return "unlisted", "의약외품"

    def run_tool(self, db: FakeDb, **kw: object) -> dict:
        return tool.run(db, lookup=self.lookup, sleep=lambda _s: None, **kw)

    @staticmethod
    def intake(**over: object) -> dict:
        # 실제 기록의 모양(12-30 수집 52639139852): active 는 --sources 토큰뿐이고 식약처 원천은 ran 에만 있다
        rec = {"schema": "grm-intake-counts/v1", "run_id": 7, "created_at": "2026-12-28T18:40:00Z",
               "run_date_kst": "2026-12-29", "dry_run": False, "active": ["eca", "ema", "fr", "mhra", "pics", "recall", "wl"],
               "ran": ["eca", "ema", "fr", "mfds_admin", "mfds_recall", "mhra", "pics", "recall", "wl"],
               "sources": [{"key": "mfds_recall", "fetched": 0, "error": False},
                           {"key": "mfds_admin", "fetched": 3, "error": False},
                           {"key": "wl", "fetched": 0, "error": True}]}
        rec.update(over)
        return rec

    def main_saves(self, argv: list[str], rep: dict, intake: object = None, present: dict | None = None) -> list:
        # 227 회원 화면의 '식약처 회수·행정처분' 확인 시각 — 쓰는 줄만 모은다
        saved: list[tuple[str, list[dict]]] = []
        ran: list[int] = []

        class Db:
            def __init__(self, *_a: object) -> None: ...
            def upsert(self, table: str, rows: list[dict]) -> None: saved.append((table, rows))
            def present(self) -> dict: return present or {"signal_product": True, "own_recalls": True}
            def save_stops(self, rows: list[dict], seen: int) -> None: ...
            def own_missing(self, after: str, limit: int) -> None: ...

        def run(*_a: object, **_k: object) -> dict:
            ran.append(1)
            return dict(rep)

        files = {"r.json": mock.mock_open()()}
        if intake is not None:
            files["c.json"] = mock.mock_open(read_data=__import__("json").dumps(intake))()

        def fake_open(path: str, *_a: object, **_k: object):
            if path not in files:
                raise OSError(path)
            return files[path]

        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with mock.patch.dict("os.environ", env), mock.patch.object(tool, "Db", Db), \
                mock.patch.object(tool, "run", run), mock.patch("builtins.open", fake_open):
            code = tool.main(argv + ["--report", "r.json"] + (["--intake-counts", "c.json"] if intake is not None else []))
        self.last_ran = bool(ran)
        self.last_code = code
        return saved

    OK = {"mode": "apply", "deferred": {}, "lookups_left": 0, "rule_version": "t",
          "counts": {"signals": {"recall-quality": 3, "recall-quality:no_product": 1, "admin-action": 2}}}

    def test_normal_day_with_no_new_recall_moves_the_time_to_the_intake_read(self) -> None:
        saved = self.main_saves(["--apply", "--auto"], self.OK, self.intake())
        table, rows = saved[-1]
        self.assertEqual((table, rows[0]["job"]), ("mfds_permit_sync_state", "signal_link"))
        last = rows[0]["state"]["last_ok"]
        self.assertEqual(last["at"], "2026-12-28T18:40:00Z")      # 연결 시각이 아니라 수집이 읽은 시각
        self.assertEqual((last["intake_run"], last["intake_date"], last["signals"]), (7, "2026-12-29", 5))

    def test_inspection_time_is_its_own_source_read(self) -> None:
        # 227 '식약처 GMP 실사' 확인 시각: 수집이 실사 원천을 오류 없이 읽었을 때만, 회수·처분과 따로 적는다
        with_insp = self.intake(active=["mfds_admin", "mfds_recall", "mfds_gmp_inspection"],
                                sources=[{"key": "mfds_recall", "error": False}, {"key": "mfds_admin", "error": False},
                                         {"key": "mfds_gmp_inspection", "fetched": 0, "error": False}])
        saved = self.main_saves(["--apply", "--auto"], self.OK, with_insp)
        self.assertEqual([rows[0]["job"] for _t, rows in saved], ["signal_link", "gmp_inspection"])
        last = saved[-1][1][0]["state"]["last_ok"]
        self.assertEqual((last["at"], last["intake_run"], last["intake_date"]), ("2026-12-28T18:40:00Z", 7, "2026-12-29"))
        # 연결이 덜 끝나도(시그널 연결을 다음 실행으로 미룸) 실사 시각은 수집이 읽은 사실만 본다
        saved = self.main_saves(["--apply"], dict(self.OK, deferred={"signals": 3}), with_insp)
        self.assertEqual([rows[0]["job"] for _t, rows in saved], ["gmp_inspection"])
        # 실사 원천 오류·안 읽음·미리보기 실행이면 적지 않는다
        broken = dict(with_insp, sources=[{"key": "mfds_recall", "error": False}, {"key": "mfds_admin", "error": False},
                                          {"key": "mfds_gmp_inspection", "error": True}])
        self.assertEqual([rows[0]["job"] for _t, rows in self.main_saves(["--apply", "--auto"], self.OK, broken)],
                         ["signal_link"])
        self.assertEqual([rows[0]["job"] for _t, rows in self.main_saves(["--apply", "--auto"], self.OK, self.intake())],
                         ["signal_link"])
        self.assertEqual(self.main_saves(["--auto"], dict(self.OK, mode="dry-run"), with_insp), [])

    def test_failed_or_partial_intake_keeps_the_time(self) -> None:
        cases = {
            "수집 기록 없음(수집 실패한 날 — 워크플로가 건너뛰거나 아티팩트가 없다)": None,
            "회수 원천 하나만 실패": self.intake(sources=[{"key": "mfds_recall", "error": True},
                                                       {"key": "mfds_admin", "error": False}]),
            "처분 원천을 읽지 않은 부분 실행": self.intake(active=["mfds_recall"], ran=["mfds_recall"]),
            "미리보기 수집": self.intake(dry_run=True),
            "손상된 기록": {"schema": "다른 것"},
        }
        for why, rec in cases.items():
            self.assertEqual(self.main_saves(["--apply", "--auto"], self.OK, rec if rec is not None else None), [], why)
            self.assertEqual(self.last_code, 0, why)
        missing_file = self.main_saves(["--apply", "--auto", "--intake-counts", "없는.json"], self.OK)
        self.assertEqual(missing_file, [])

    def test_only_whole_clean_apply_records(self) -> None:
        for argv, rep in ((["--auto"], dict(self.OK, mode="dry-run")), (["--apply", "--limit", "5"], self.OK),
                          (["--apply"], dict(self.OK, deferred={"signals": 3})), (["--apply"], dict(self.OK, error="x")),
                          (["--apply", "--lookups-only"], dict(self.OK, lookups_only=True))):
            self.assertEqual(self.main_saves(argv, rep, self.intake()), [], argv)

    def test_codes_left_to_look_up_do_not_hold_the_time(self) -> None:
        # 운영 12-29: 조회할 코드 399개가 남아 매일 실행이 확인 시각을 한 번도 못 올릴 뻔했다. 227 은 품목구분을 읽지 않는다.
        for rep in (dict(self.OK, lookups_left=399, remaining={"lookups": 399}),
                    dict(self.OK, deferred={"ingredient_keys": 500}, remaining={"ingredient_keys": 500})):
            saved = self.main_saves(["--apply", "--auto"], rep, self.intake())
            self.assertEqual([rows[0]["job"] for _t, rows in saved], ["signal_link"])
            self.assertEqual(self.last_code, 0)

    def test_auto_does_nothing_without_223_or_227(self) -> None:
        for present in ({"signal_product": False, "own_recalls": False}, {"signal_product": True, "own_recalls": False}):
            self.assertEqual(self.main_saves(["--apply", "--auto"], self.OK, self.intake(), present), [])
            self.assertEqual((self.last_ran, self.last_code), (False, 0))

    def test_intake_ok_reasons(self) -> None:
        self.assertEqual(tool.intake_ok(self.intake()), (True, "ok"))
        insp = self.intake(ran=self.intake()["ran"] + ["mfds_gmp_inspection"],
                           sources=self.intake()["sources"] + [{"key": "mfds_gmp_inspection", "fetched": 0, "error": False}])
        self.assertEqual(tool.intake_ok(insp, tool.INSPECTION_SOURCES), (True, "ok"))   # 0건이어도 돈 원천
        self.assertEqual(tool.intake_ok(self.intake(), tool.INSPECTION_SOURCES), (False, "mfds_gmp_inspection 를 읽지 않음"))
        self.assertEqual(tool.intake_ok(None)[0], False)
        self.assertEqual(tool.intake_ok(self.intake(created_at=None))[0], False)
        self.assertEqual(tool.intake_ok(self.intake(ran=["wl"])), (False, "mfds_recall 를 읽지 않음"))
        bad = self.intake(); bad["sources"][1]["error"] = True
        self.assertEqual(tool.intake_ok(bad), (False, "mfds_admin 오류"))

    def test_old_records_without_ran_read_by_count(self) -> None:
        # 'ran' 칸이 없는 옛 기록(12-30 이전): 오류 없이 1건 이상 받은 원천만 읽은 것으로 본다. 0건은 읽었다고 하지 않는다.
        old = self.intake(sources=self.intake()["sources"] + [{"key": "mfds_gmp_inspection", "fetched": 0, "error": False}])
        del old["ran"]
        self.assertEqual(tool.intake_ok(old), (False, "mfds_recall 를 읽지 않음"))
        old["sources"][0]["fetched"] = 19
        self.assertEqual(tool.intake_ok(old), (True, "ok"))
        self.assertEqual(tool.intake_ok(old, tool.INSPECTION_SOURCES), (False, "mfds_gmp_inspection 를 읽지 않음"))
        old["sources"][3]["fetched"] = 10
        self.assertEqual(tool.intake_ok(old, tool.INSPECTION_SOURCES), (True, "ok"))
        old["sources"][3]["error"] = True
        self.assertEqual(tool.intake_ok(old, tool.INSPECTION_SOURCES), (False, "mfds_gmp_inspection 오류"))

    def test_preview_writes_nothing_and_calls_nothing(self) -> None:
        db = FakeDb()
        rep = self.run_tool(db, apply=False)
        self.assertEqual((db.writes, self.asked), (0, []))
        self.assertEqual(rep["codes"], {"distinct": 3, "in_permit_data": 1, "unlisted_before": 0, "not_found_before": 0, "recheck_due": 0,
                                        "unlisted_from_collected": 1, "to_lookup": 1})
        self.assertEqual(tool.exit_code(rep), 0)

    def test_apply_then_rerun_only_does_what_is_left(self) -> None:
        db = FakeDb()
        rep = self.run_tool(db, apply=True)
        self.assertEqual((tool.exit_code(rep), rep["remaining"]), (0, {"lookups": 1}))   # 조회할 코드가 남았다 = 실패 아님
        self.assertEqual([(p["item_seq"], p["basis"]) for p in db.t["mfds_signal_product"]],
                         [("200000001", "code"), ("200000008", "code"), ("200000001", "code"), ("200000009", "code"),
                          ("200000001", "name")])
        rep = self.run_tool(db, apply=True, max_lookups=5)
        self.assertEqual((self.asked, rep["signals_to_write"], tool.exit_code(rep)), (["200000009"], 0, 0))
        writes = db.writes
        rep = self.run_tool(db, apply=True, max_lookups=5)
        self.assertEqual((self.asked, db.writes), (["200000009"], writes))
        self.assertEqual(db.t["mfds_ingredient_key"][0]["base_key"], "도세탁셀")

    def test_coded_item_of_another_firm_reads_its_permit_firm(self) -> None:
        db = FakeDb()
        db.t["raw_signals"].append(self.sig_other())
        db.t["mfds_permit_item"].append({"item_seq": "200000007", "item_name": "마바원료", "entp_name": "사아제약(주)",
                                         "entp_key": "사아제약", "item_permit_date": None})
        self.run_tool(db, apply=True)
        got = [(p["raw_signal_id"], p["item_seq"], p["basis"]) for p in db.t["mfds_signal_product"]
               if p["raw_signal_id"] in ("s5", "s3")]
        self.assertEqual(got, [("s3", "200000001", "code"), ("s3", "200000009", "code"), ("s5", "200000007", "check")])

    @staticmethod
    def sig_other() -> dict:
        return FakeDb.sig("s5", "admin-action", ITEM_SEQ="200000007", ITEM_NAME="마바원료", ENTP_NAME="가나제약(주)",
                          ADM_DISPS_NAME="(마약류원료사용자) 업무정지 7일")

    def test_changed_source_text_is_linked_again(self) -> None:
        db = FakeDb()
        self.run_tool(db, apply=True)
        db.t["raw_signals"][0]["raw_json"]["PRDUCT"] = "가정20밀리그램"
        self.assertEqual(self.run_tool(db, apply=False)["signals_to_write"], 1)

    def test_empty_permit_table_stops(self) -> None:
        db = FakeDb()
        db.t["mfds_permit_item"] = []
        rep = self.run_tool(db, apply=True)
        self.assertEqual((tool.exit_code(rep), db.writes), (2, 0))

    def test_lookup_error_is_left_for_next_run(self) -> None:
        db = FakeDb()
        rep = tool.run(db, apply=True, max_lookups=5, lookup=lambda c, **k: ("error", "permit_api"), sleep=lambda s: None)
        self.assertEqual((rep["lookups_left"], tool.exit_code(rep)), (1, 1))
        self.assertEqual([u["item_seq"] for u in db.t["mfds_item_unlisted"]], ["200000008"])

    def test_gubun_not_found_is_missing_and_other_gubun_failures_stay_errors(self) -> None:
        import grm_mfds_item_class as mic
        sync = sys.modules["mfds_permit_sync"]
        sync.fetch_page = lambda *a, **k: ([], 0)
        for state, want in ((mic.LOOKUP_NOT_FOUND, ("missing", ("gubun_not_found", None))),
                            (mic.LOOKUP_ERROR, ("error", f"gubun_{mic.LOOKUP_ERROR}")),
                            (mic.LOOKUP_PARSE_FAILED, ("error", f"gubun_{mic.LOOKUP_PARSE_FAILED}"))):
            with self.subTest(state=state), mock.patch.object(mic, "_service_key", return_value="k"), \
                    mock.patch.object(mic, "fetch_item_gubun", return_value={mic.KEY_GUBUN_LOOKUP: state}):
                self.assertEqual(tool.lookup_code("200000009", sleep=lambda s: None, delay=1), want)

    def test_same_not_found_twice_is_kept_with_a_date_and_asked_again_after_a_month(self) -> None:
        from datetime import datetime, timedelta, timezone
        t0 = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)
        for answer, gubun in ((("drug_but_not_returned", "의약품")), ("gubun_not_found", None)):
            with self.subTest(answer=answer):
                db, asked = FakeDb(), []

                def lookup(code: str, **_kw: object) -> tuple[str, object]:
                    asked.append(code)
                    return "missing", (answer, gubun)

                run = lambda at: tool.run(db, apply=True, max_lookups=5, lookup=lookup, sleep=lambda s: None, now=lambda: at)
                rep = run(t0)
                self.assertEqual(asked, ["200000009", "200000009"])                 # 다시 물어 같은 답
                self.assertEqual((rep["lookups"], rep["lookups_left"], tool.exit_code(rep)),
                                 ({f"not_found:{answer}": 1}, 0, 0))                 # 오류가 아니다 — 실행은 성공
                row = [u for u in db.t["mfds_item_unlisted"] if u["item_seq"] == "200000009"]
                self.assertEqual(row, [{"item_seq": "200000009", "gubun": gubun, "checked_at": t0.isoformat()}])
                asked.clear()
                rep = run(t0 + timedelta(days=29))
                self.assertEqual((asked, rep["codes"]["not_found_before"], rep["codes"]["recheck_due"]), ([], 1, 0))
                rep = run(t0 + timedelta(days=31))
                self.assertEqual((asked, rep["codes"]["recheck_due"], tool.exit_code(rep)), (["200000009"] * 2, 1, 0))
                self.assertEqual(db.t["mfds_item_unlisted"][-1]["checked_at"], (t0 + timedelta(days=31)).isoformat())

    def test_new_codes_are_asked_before_monthly_rechecks(self) -> None:
        from datetime import datetime, timezone
        db = FakeDb()
        db.t["raw_signals"].append(FakeDb.sig("s6", "recall-quality", ITEM_SEQ="100000001", PRDUCT="나정", ENTRPS="가나제약(주)"))
        db.t["mfds_item_unlisted"].append({"item_seq": "100000001", "gubun": "의약품", "checked_at": "2026-10-01 00:00:00+00"})
        rep = tool.run(db, apply=False, max_lookups=1, lookup=self.lookup, sleep=lambda s: None,
                       now=lambda: datetime(2026, 12, 30, tzinfo=timezone.utc))
        self.assertEqual((self.asked, rep["codes"]["recheck_due"]), (["200000009"], 1))

    def test_answer_that_changes_on_the_second_ask_is_not_settled(self) -> None:
        db, answers = FakeDb(), iter([("missing", ("gubun_not_found", None)), ("missing", ("drug_but_not_returned", "의약품"))])
        rep = tool.run(db, apply=True, max_lookups=5, lookup=lambda c, **k: next(answers), sleep=lambda s: None)
        self.assertEqual((rep["lookups"], rep["lookups_left"], tool.exit_code(rep)), ({"error:answer_changed": 1}, 1, 1))
        self.assertNotIn("200000009", [u["item_seq"] for u in db.t["mfds_item_unlisted"]])
        db, answers = FakeDb(), iter([("missing", ("gubun_not_found", None)), ("unlisted", "의약외품")])
        rep = tool.run(db, apply=True, max_lookups=5, lookup=lambda c, **k: next(answers), sleep=lambda s: None)
        self.assertEqual((rep["lookups"], tool.exit_code(rep)), ({"unlisted": 1}, 0))   # 두 번째 답이 확정 구분이면 그것을 쓴다

    def test_save_permits_matches_the_222_tool_and_reports_failed_rows(self) -> None:
        seen: dict = {}

        class Store:
            failed = 0

            def __init__(self, url: str, key: str) -> None:
                pass

            def save(self, rows: list, *, record_new: bool, today: str) -> dict:   # mfds_permit_sync.Store.save 와 같은 꼴
                seen.update(rows=rows, record_new=record_new, today=today)
                return {"n_failed": self.failed}

        sys.modules["mfds_permit_sync"].Store = Store
        db = tool.Db.__new__(tool.Db)
        db.url, db._key = "https://x", "k"
        db.save_permits([{"item_seq": "200000001"}])
        self.assertFalse(seen["record_new"])
        self.assertRegex(seen["today"], r"^\d{4}-\d{2}-\d{2}$")
        Store.failed = 1
        with self.assertRaises(RuntimeError):
            db.save_permits([{"item_seq": "200000001"}])

    def test_lookup_code_does_not_settle_a_drug_as_missing(self) -> None:
        import grm_mfds_item_class as mic
        sync = sys.modules["mfds_permit_sync"]
        sync.to_row = lambda item: {"item_seq": item["ITEM_SEQ"]}
        cases = [
            ([{"ITEM_SEQ": "200000009"}], "", ("permit", {"item_seq": "200000009"})),
            ([{"ITEM_SEQ": "200000001"}], "", ("error", "other_item_returned")),
            ([], "의약외품", ("unlisted", "의약외품")),
            ([], "한약(생약)제제등", ("unlisted", "한약(생약)제제등")),
            ([], "의약품", ("missing", ("drug_but_not_returned", "의약품"))),
            ([], "마약류", ("missing", ("drug_but_not_returned", "마약류"))),
        ]
        for items, gubun, want in cases:
            with self.subTest(want=want):
                sync.fetch_page = lambda *a, **k: (items, len(items))
                got = {mic.KEY_GUBUN: gubun, mic.KEY_GUBUN_LOOKUP: mic.LOOKUP_OK}
                with mock.patch.object(mic, "_service_key", return_value="k"), \
                        mock.patch.object(mic, "fetch_item_gubun", return_value=got):
                    self.assertEqual(tool.lookup_code("200000009", sleep=lambda s: None, delay=1), want)

    def test_write_budget_is_reported(self) -> None:
        db = FakeDb()
        db.t["mfds_ingredient_code"] = [{"m_code": f"M{i:06d}", "name_raw": f"성분{i}"} for i in range(2500)]
        rep = self.run_tool(db, apply=True, max_lookups=5)
        self.assertGreater(rep["deferred"]["ingredient_keys"], 0)
        # 2,000줄 상한으로 나뉜 것은 '남은 것 있음'(0)이고 다음 실행이 잇는다
        self.assertEqual((tool.exit_code(rep), rep["remaining"]["ingredient_keys"]), (0, rep["deferred"]["ingredient_keys"]))
        rep = self.run_tool(db, apply=True)
        self.assertNotIn("ingredient_keys", rep["remaining"])

    def test_ingredient_keys_are_written_before_lookups(self) -> None:
        db = FakeDb()
        order: list[str] = []
        up = db.upsert
        db.upsert = lambda table, rows: (order.append(table), up(table, rows))[1]

        def lookup(code: str, **_k: object) -> tuple:
            order.append("lookup")
            return "unlisted", "의약외품"
        tool.run(db, apply=True, max_lookups=5, lookup=lookup, sleep=lambda s: None)
        self.assertLess(order.index("mfds_ingredient_key"), order.index("lookup"))

    def test_lookups_only_writes_no_links_or_keys_and_stops_on_time(self) -> None:
        db = FakeDb()
        tool.run(db, apply=True)                                           # 연결은 앞 잡이 끝냈다
        links, keys = list(db.t["mfds_signal_product"]), list(db.t["mfds_ingredient_key"])
        db.t["mfds_signal_product"].clear(); db.t["mfds_ingredient_key"].clear()
        rep = self.run_tool(db, apply=True, max_lookups=5, lookups_only=True)
        self.assertEqual((db.t["mfds_signal_product"], db.t["mfds_ingredient_key"]), ([], []))
        self.assertEqual(sum(rep["lookups"].values()), 1)
        self.assertTrue(links and keys)
        ticks = iter([0, 1000])                                            # 시작 시각, 첫 조회 앞에서 이미 상한을 넘김
        rep = tool.run(FakeDb(), apply=True, max_lookups=5, lookup=self.lookup, sleep=lambda s: None,
                       lookups_only=True, budget_s=60, clock=lambda: next(ticks))
        self.assertEqual((rep.get("lookups_stopped"), rep["lookups"], rep["remaining"], tool.exit_code(rep)),
                         ("시간 상한", {}, {"lookups": 1}, 0))


class MigrationTest(unittest.TestCase):
    SQL = (ROOT / "web/migrations/223_mfds_signal_product.sql").read_text(encoding="utf-8")
    DOWN = (ROOT / "web/migrations/rollback/223_mfds_signal_product_down.sql").read_text(encoding="utf-8")

    def test_closed_to_clients_and_reversible(self) -> None:
        tables = re.findall(r"create table if not exists public\.(\w+)", self.SQL)
        functions = re.findall(r"create or replace function public\.(\w+)", self.SQL)
        self.assertEqual((len(tables), len(functions)), (4, 3))
        for t in tables:
            self.assertIn(f"alter table public.{t} enable row level security", self.SQL)
            self.assertIn(f"drop table if exists public.{t};", self.DOWN)
        for f in functions:
            self.assertRegex(self.SQL, rf"revoke all on function public\.{f}\([^)]*\) from public, anon, authenticated")
            self.assertIn(f"drop function if exists public.{f}(", self.DOWN)
        self.assertNotRegex(self.SQL, r"grant [^;]*to[^;]*(anon|authenticated)")

    def test_no_partial_name_matching(self) -> None:
        body = self.SQL.split("create table", 1)[1]
        self.assertNotRegex(body, r"(?i)\bi?like\b|similarity\(|position\(")

    def test_scope_words_agree_with_code(self) -> None:
        allowed = set(re.findall(r"'(\w+)'", re.search(r"scopes <@ array\[(.*?)\]", self.SQL, re.S).group(1)))
        self.assertEqual(allowed, {v for k, v in vars(gsp).items() if k.startswith("SCOPE_")})


if __name__ == "__main__":
    unittest.main()
