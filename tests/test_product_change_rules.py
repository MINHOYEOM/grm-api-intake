"""규제 글 → 허가 제품 규칙. 글은 2026년 실제 글의 모양을 줄인 것이고 업체·제품은 지어낸 것이다."""
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import product_change_rules as r  # noqa: E402

CODES = {"M1": "클로바잠", "M2": "발사르탄", "M3": "암로디핀베실산염", "M4": "메트포르민염산염", "X1": "식약청인정타르색소(적색3호)"}


def item(seq, name, main, other=(), active=True):
    return r.Item(seq, name, "가상제약", active, tuple(main), tuple(other))


PERMITS = r.Permits([
    item("200000001", "가상클로바잠정10밀리그램", ["M1"]), item("200000002", "가상클로바잠정(취하)", ["M1"], active=False),
    item("200000003", "가상발사르탄정", ["M2"]), item("200000004", "가상복합정", ["M2", "M3"]),
    item("200000005", "가상적색정", ["M4"], ["X1"]), item("200000006", "가상적색연고", ["M4"], ["X1"]),
], CODES, [("M1", 3, "Clobazam"), ("M4", 3, "Metformin Hydrochloride")])


def doc(title, text="", **k):
    base = dict(id="n-1", source="MFDS", kind="public-notice", date="2026-12-01", title=title,
                url="https://www.mfds.go.kr/brd/m_76/view.do?seq=1", text=text, page=text)
    return r.Doc(**{**base, **k})


def fr(title, abstract="", kind="Rule", **k):
    return r.Doc("2026-1", "Federal Register", kind, "2026-08-05", title, "https://www.federalregister.gov/d/2026-1", abstract=abstract, **k)


class Rules(unittest.TestCase):
    def seqs(self, d):
        return [t.seq for t in r.judge(d, PERMITS).targets]

    def test_colour_rule_reaches_only_ingested_products(self):
        d = fr("Micro-Tracers, Inc.; Response to Objections and Requests for a Public Hearing",
               "repeal regulations providing for the safe use of FD&C Red No. 3 in food and ingested drugs.", cfr=((21, 74),))
        self.assertEqual((r.judge(d, PERMITS).verdict, self.seqs(d)), ("auto", ["200000005"]))

    def test_a_name_in_passing_is_not_a_link(self):
        """본문·초록에 성분 이름이 스치기만 한 글은 잇지 않는다."""
        for d in (fr("Obesity and Drug Dosing; Request for Comments", "for example metformin hydrochloride", kind="Notice"),
                  fr("Determination That X (Metformin Hydrochloride) Tablets Were Not Withdrawn From Sale for Reasons of Safety", kind="Notice"),
                  doc("의약품 제조 및 품질관리에 관한 규정 일부개정고시", "클로바잠 200000001", kind="notice-final")):
            with self.subTest(d.title):
                self.assertEqual((r.judge(d, PERMITS).verdict, self.seqs(d)), ("skip", []))

    def test_named_actions_are_never_dropped_silently(self):
        for d in (doc("오·남용우려의약품 지정에 관한 규정 일부개정 행정예고"), doc("국가필수의약품 지정 공고"),
                  doc("「마약류의 오남용 방지를 위한 조치기준」 일부개정고시(제2026-35호)"),
                  fr("Determination That Oxandrin (Oxandrolone) Tablets Were Withdrawn From Sale for Reasons of Safety", kind="Notice"),
                  fr("Drugs for Human Use; Drug Efficacy Study Implementation: Fixed-Combination Drug Products", kind="Notice"),
                  r.Doc("e", "EMA", "news", "2026-09-18", "EMA concludes review of ipidacrine-containing medicines", "https://www.ema.europa.eu/x")):
            with self.subTest(d.title):
                self.assertEqual(r.judge(d, PERMITS).verdict, "hold")

    def test_pharmacopoeia_goes_to_the_issue_never_out(self):
        kp, herb = "대한민국약전", "대한민국약전외한약(생약)규격집"
        for t, kind, want, verdict in (
                (f"「{kp}」 전부개정고시 (제2026-44호, 2026.6.29.)", "notice-final", f"{kp} 제2026-44호", "hold"),
                ("「대한민국약전외 한약(생약)규격집」 일부개정고시(식품의약품안전처고시 제2026-68호, 2026.9.30.)", "regulation-final", f"{herb} 제2026-68호", "hold"),
                (f"「{kp}」 고시 전문(제2027-3호)", "notice-final", f"{kp} 제2027-3호", "hold"),
                (f"「{kp}」 일부개정고시", "notice-final", "", "hold"),
                (f"「{herb}」 일부개정고시(안) 행정예고 (식품의약품안전처 공고 제2026-395호, 2026. 8. 11.)", "legislative-notice", "", "skip")):
            with self.subTest(t):
                d = doc(t, "클로바잠 200000001", kind=kind)            # 본문에 이름이 있어도 잇지 않는다
                res = r.judge(d, PERMITS)
                self.assertEqual((r.kp_notice(d)[1], res.verdict, res.rule, res.targets), (want, verdict, "pharmacopoeia", []))
                self.assertEqual("kp_monograph_change" in res.why, verdict == "hold")
        # 고시에 딸린 알림은 약전 규칙이 아니라 앞의 규칙대로 확인할 글로 남는다
        d = doc(f"「{kp}」 전부개정고시에 따른 허가사항 변경조치 알림", kind="notice-final")
        self.assertEqual((r.kp_notice(d), r.judge(d, PERMITS).verdict, r.judge(d, PERMITS).rule), (("", ""), "hold", "topic"))

    def test_not_withdrawn_is_not_an_action(self):
        for t in ("Were Not Withdrawn From Sale", "Have Not Been Withdrawn From Sale"):
            self.assertEqual(r.judge(fr(f"Determination That G (Metformin Hydrochloride) Oral Tablets {t} for Reasons of Safety", kind="Notice"), PERMITS).verdict, "skip")

    def test_salts_only_when_the_notice_says_so(self):
        """'염, 수화물 또는 이성체 등을 포함한다'고 적은 고시만 염까지 잇고, 앞글자만 같은 성분과 에스테르는 잇지 않는다."""
        codes = {"A1": "트라마돌염산염", "A2": "아세트아미노펜", "A3": "세프로질수화물", "A4": "세프로질린염산염", "A5": "록사티딘아세테이트염산염",
                 "A6": "보센탄수화물", "A7": "니코틴산", "A8": "니코틴산아미드", "A9": "클로르프로마진염산염", "B1": "클로르프로마진말레산염"}
        pm = r.Permits([item(f"30000000{i}", f"가상{c}정", [c]) for i, c in enumerate(codes)], codes, [
            ("A1", 3, "Tramadol Hydrochloride"), ("A3", 3, "Cefprozil Hydrate"), ("A4", 3, "Cefprozilin Hydrochloride"),
            ("A5", 3, "Roxatidine Acetate Hydrochloride"), ("A6", 3, "Bosentan Hydrate"), ("A7", 3, "Nicotinic Acid"), ("A8", 3, "Nicotinamide"),
            ("A9", 3, "Chlorpromazine Hydrochloride"), ("B1", 3, "Chlorpromazine Maleate")])
        want = {"Tramadol": {"A1"}, "Cefprozil": {"A3"}, "Roxatidine": set(), "Bosentan": {"A6"}, "Nicotinic Acid": {"A7"},
                "Chlorpromazine": {"A9", "B1"}, "클로르프로마진염산염": {"A9"}, "Chlorpromazine Maleate": {"B1"}, "Tram": set()}
        for name, codes_ in want.items():
            self.assertEqual(pm.lookup_salts(name), codes_, name)
            self.assertLessEqual(pm.lookup(name), codes_, name)
        rows = [r.Entry(("Tramadol",), True)]
        self.assertEqual([t.via for t in r._match(rows, pm, True)[0]], [("트라마돌염산염",)])
        self.assertEqual(r._match(rows, pm)[0], [])
        self.assertTrue(r.SALTS_TOO.search("별도의 표시가 없는 한 해당 유효성분의 염, 수화물 또는 이성체 등을 포함한다."))
        self.assertFalse(r.SALTS_TOO.search("용매화물(수화물 포함)을 설명하는데 마그네슘염류 포함 제제"))

    def test_changed_rows_are_read_with_the_new_ones(self):
        """'연번 172, 203를 다음과 같이 하고, 연번 211, 212를 신설한다' 의 네 줄을 모두 읽는다. 한 줄이라도 모자라면 잇지 않는다."""
        said = ("규정 일부를 다음과 같이 개정한다.\n별표 1에 연번 1385, 1386를 삭제하고, 연번 1681부터 1682까지를 각각 다음과 같이\n신설한다.\n1681\nA\nB\n1682\nC\nD\n"
                "별표 2에 연번 172, 203를 다음과 같이 하고, 연번 211, 212를 각각 다음과 같이 신설한다.\n172\nClobazam\n1개월 이하(마취)\n정제\n36개월 미만\n주사제(2%)\n"
                "203\nE\n3세 미만\n정제,\n캡슐제\n211\nF\n18세 미만\n정제\n212\nG\n18세 미만\n정제\n[첨부] 별표 3에 관한 의견서")
        rows, why = r._dur_rule(doc("규정", said))
        self.assertEqual((why, [(e.names[0], e.form) for e in rows]), ("", [("A", ""), ("B", ""), ("C", ""), ("D", ""), (
            "Clobazam", "정제, 주사제(2%)"), ("E", "정제, 캡슐제"), ("F", "정제"), ("G", "정제")]))
        for cut in ("212\nG", "211\nF", "203\nE"):
            self.assertEqual(r._dur_rule(doc("규정", said.replace(cut, "x")))[0], [], cut)

    def test_forms_in_names(self):
        for name, form in {"가상츄정50밀리그램(실데나필)": "저작정", "가상(JK)정5밀리그램(타다라필)": "정제", "가상구강용해필름20mg(타다라필)": "구강필름"}.items():
            self.assertEqual(r.forms_of(name), {form})
            self.assertTrue(r.forms_of(name) <= r.SYSTEMIC, name)
        self.assertEqual(r.wanted_forms("정제, 구강용해필름, 산제, 저작정, 구강붕해필름, 장용성캡슐제")[1], "")

    def test_other_fields_with_the_same_words(self):
        for t in ("의료기기 재평가(제2025-93호) 결과 공고", "건강기능식품 기능성 원료 재평가 공고", "임시마약류 지정 공고"):
            with self.subTest(t):
                self.assertEqual(r.judge(doc(t), PERMITS).verdict, "skip")

    def test_product_guide_by_title(self):
        d = doc("복합제네릭 동등성 가이드라인 - 클로바잠 정제", kind="guidance-industry")
        self.assertEqual((r.judge(d, PERMITS).verdict, self.seqs(d)), ("auto", ["200000001"]))      # 취하 품목은 빠진다
        d = doc("복합제네릭 동등성 가이드라인 - 발사르탄 정제", kind="guidance-industry")
        self.assertEqual(self.seqs(d), ["200000003"])                                              # 복합제는 다른 제품이다

    def test_nothing_goes_out_without_official_source_or_full_text(self):
        t = "복합제네릭 동등성 가이드라인 - 클로바잠 정제"
        for k in ({"url": "https://example.org/1"}, {"url": "http://www.mfds.go.kr/1"}, {"complete": False}, {"date": ""}):
            with self.subTest(k):
                self.assertEqual(r.judge(doc(t, kind="guidance-industry", **k), PERMITS).verdict, "hold")

    def test_listed_notice_without_a_readable_deadline_is_held(self):
        got = r.judge(doc("의약품 재평가 실시 공고", "대상 품목\n1 가상제약 200000001 가상클로바잠정10밀리그램"), PERMITS)
        self.assertEqual(got.verdict, "hold")

    HEAD = "[첨부] 목록.xlsx\n(2026.2.26. 기준)\n연번\t성분명\t업체명\t제품명\t비고\n"

    def test_reference_product_rows_must_all_be_read(self):
        body = self.HEAD + "1\t클로바잠\t가상제약(주)\t가상클로바잠정10밀리그램\t대조약 취소\n(생산중단)\n2\t발사르탄\t가상제약㈜\t가상발사르탄정\n3\t없음\t다른제약\t없는정"
        t = "2026년 2월 대조약 선정 및 변경 공고"
        got = r.judge(doc(t, body), PERMITS)
        self.assertEqual((got.verdict, [(x.seq, x.via, x.role) for x in got.targets], got.unlinked), ("auto", [
            ("200000001", ("대조약 취소 (생산중단)",), "note"), ("200000003", (), "")], ["없는정 / 다른제약"]))
        for why, bad in {"줄이 빠짐": body.replace("2\t발", "\t발"), "첫 줄이 빠짐": body.replace("1\t클", "\t클"),
                         "모르는 표가 더 있음": body + "\n대조약 삭제 목록\n순번\t성분명\n1\t가"}.items():
            self.assertEqual(r.judge(doc(t, bad), PERMITS).verdict, "hold", why)

    def test_every_number_the_notice_states_must_be_found(self):
        """'전체 3개 품목, 3%: 2개 품목, 5%: 1개 품목' 에서 한 묶음만 읽고도 수가 맞는다고 하지 않는다."""
        part = ["3% 이상(2개)\n연번\t품목기준코드\t품목명\n1\t200000001\t가\n2\t200000003\t나\n", "5% 이상(1개)\n연번\t품목기준코드\t품목명\n1\t200000004\t다"]
        go = lambda text: r.judge(doc("2026년도 의약품 소량포장단위 공급기준 차등적용 품목 공고", "대상: 3개 품목\n3%: 2개 품목\n5%: 1개 품목\n" + text), PERMITS)  # noqa: E731
        self.assertEqual((go("".join(part)).verdict, len(go("".join(part)).targets)), ("auto", 3))
        for one in part:
            self.assertEqual(go(one).verdict, "hold")
        self.assertEqual(go(part[0] + part[1].replace("연번", "구분")).verdict, "hold")

    def test_changed_reevaluation_notice_waits(self):
        """대상을 바꾸는 공고는 앞 시그널과 함께 고쳐야 한다. 제외 목록이 앞뒤 목록의 차이와 맞는지도 본다."""
        table = "\n%s('%s)\n연번\t품목기준코드\t품목명\n%s"
        rows = lambda *n: "\n".join(f"{i + 1}\t20000000{x}\t가" for i, x in enumerate(n))  # noqa: E731
        old, new = table % ("재평가 대상", "25.11.20", rows(1, 3, 4)), table % ("재평가 대상", "26.3.30", rows(1, 3))
        go = lambda out: r.judge(doc("의약품동등성 재평가 실시 변경 공고", "대상 2개 품목" + old + new + table % ("재평가 제외품목", "26.3.30", rows(*out))), PERMITS)  # noqa: E731
        self.assertIn("앞 공고의 대상을", go((4,)).why)
        self.assertIn("제외 목록이 맞지", go((5,)).why)
        self.assertEqual({go((4,)).verdict, go((5,)).verdict}, {"hold"})

    def test_two_effective_dates_give_no_date(self):
        one = fr("x", kind="Rule", effective="2027-01-15", dates="This rule is effective January 15, 2027.")
        two = fr("x", kind="Rule", effective="2027-01-15", dates="Effective January 15, 2027 for food, and January 18, 2028 for ingested drugs.")
        self.assertEqual([s["due"] for s in r.fr_dates(one)], ["2027-01-15"])
        self.assertFalse(r.fr_dates(two) and r.fr_dates(two)[0].get("due"))


def shelf(*rows):
    """(품목명, [성분 이름], 성상) → Permits. 허가 자료의 표기를 그대로 쓴다."""
    names = sorted({n for _i, main, _c in rows for n in main})
    code = {n: f"M{i:06d}" for i, n in enumerate(names)}
    items = [r.Item(str(300000000 + i), n, "1", True, tuple(code[m] for m in main), (), chart) for i, (n, main, chart) in enumerate(rows)]
    return r.Permits(items, {c: n for n, c in code.items()})


def linked(res, pm):
    return [pm.items[t.seq].name.split("(")[0] for t in res.targets]


class Essential(unittest.TestCase):
    """국가필수의약품 지정 공고(제2026-502호)의 PDF 글자 모양: 줄마다 칸이 바뀌고, 쪽마다 머리가 되풀이되고, 빈 비고는 전각 공백이다."""
    HEAD = "국가필수의약품 지정 공고\n연번\n목록\n적응증\n비고\n"
    PM = shelf(("파텐션정20밀리그램(실데나필시트르산염)", ["실데나필시트르산염"], "흰색의 원형 필름코팅정"),
               ("비아그라정50밀리그램(실데나필시트르산염)", ["실데나필시트르산염"], "푸른색 필름코팅정"),
               ("팔팔정100밀리그램(실데나필시트르산염)", ["실데나필시트르산염"], "푸른색 필름코팅정"),
               ("가상실데나필정(실데나필시트르산염)", ["실데나필시트르산염"], "푸른색 필름코팅정"),
               ("가상구강필름20밀리그램(실데나필)", ["실데나필"], "파란색 구강용해필름"),
               ("디티아이주(다카르바진)", ["다카르바진"], "흰색 분말이 든 바이알"),
               ("에이디마이신동결건조주50밀리그램(독소루비신염산염)", ["독소루비신염산염"], "주홍색의 쓸 때 녹여서 쓰는 주사제"),
               ("가상독소루비신주", ["독소루비신염산염"], "적등색의 케익상의 동결건조분말이 충진된 무색 바이알"),
               ("가상독소루비신주10밀리그램", ["독소루비신염산염"], "적등색의 결정성 분말"),
               ("가상독소루비신액상주", ["독소루비신염산염"], "적색의 등명한 액이 든 바이알 주사제"),
               ("뮤로128점안액5%(염화나트륨)", ["염화나트륨"], "무색의 액"), ("가상생리식염점안액0.9%", ["염화나트륨"], "무색의 액"))

    def go(self, *rows, tail=""):
        text = self.HEAD + "\n".join("\n".join((str(i + 1), *cells)) for i, cells in enumerate(rows)) + tail
        return r.judge(doc("국가필수의약품 지정 공고", text), self.PM)

    def test_blank_note_cells_lost(self):
        """제2025-484호의 PDF: 빈 비고 칸이 글자로 남지 않는다. 연번이 하나씩 이어지는 것으로만 가른다."""
        body = "1\n가 정제\n빈혈\n2\n나·\n다 액제\n소독 \u3000\n신규\n- 1 -\n연번\n목록\n적응증\n비고\n3\n라 주사제\n마취,\n진정\n"
        rows, why = r.essential_rows(self.HEAD + body)
        self.assertEqual((why, rows), ("", [(["가 정제", "빈혈"], ""), (["나·", "다 액제", "소독"], "신규"), (["라 주사제", "마취,", "진정"], "")]))
        self.assertTrue(r.essential_rows(self.HEAD + body.replace("\n2\n", "\n4\n"))[1])           # 연번이 건너뛰면 읽지 않는다
        self.assertTrue(r.essential_rows(self.HEAD + body.replace("진정\n", "신규\n진정\n"))[1])     # 비고가 줄 끝이 아니면 읽지 않는다

    def test_only_new_and_changed_rows_with_all_three_matching(self):
        got = self.go(("다카르바진 주사제", "악성흑색종", "\u3000"), ("실데나필시트르산염 정제(20mg)", "폐동맥고혈압", "신규"),
                      ("독소루비신 주사제\n(동결건조)", "유방암", "변경\n- 1 -\n연번\n목록\n적응증\n비고"), ("5%염화나트륨 점안제", "각막부종", "변경"))
        self.assertEqual((got.verdict, got.checks), ("auto", {"rows": 4, "changed": 3}))
        self.assertEqual(linked(got, self.PM), ["파텐션정20밀리그램", "에이디마이신동결건조주50밀리그램", "가상독소루비신주", "뮤로128점안액5%"])
        self.assertEqual(got.targets[1].via, ("독소루비신염산염",))                       # 화면에는 허가 자료의 이름
        self.assertEqual(len(got.unlinked), 2)                                          # 함량 없는 실데나필, 동결건조인지 모르는 분말
        self.assertNotIn("다카르바진", got.summary)

    def test_export_only_products_are_left_out(self):
        """국내 공급·처방에 관한 두 갈래에서는 수출용을 뺀다. '수출명'만 적힌 품목은 국내 품목이다."""
        for name, out in {"다우노신주(다우노루비신염산염)(수출용)": True, "하이퀸정(수출\r\n용)": True, "네오콜린주(수출용)(수출명:세레보린주)": True, "원비디(동남아수출용)": True,
                          "디티아이주(다카르바진)(수출명:DTIC-VHB)": False, "유한세파클러건조시럽(수출용:유클러건조시럽)": False, "가상정(내수용, 수출용)": False}.items():
            self.assertEqual(r.export_only(name), out, name)
        pm = shelf(("다우노신주20밀리그램(다우노루비신염산염)", ["다우노루비신염산염"], ""), ("다우노신주(다우노루비신염산염)(수출용)", ["다우노루비신염산염"], ""))
        self.assertEqual(list(r._essential_link("다우노루비신 주사제", pm)[0]), ["300000000"])

    def test_liposomal_products_need_the_word(self):
        pm = shelf(("훈기존주사50밀리그램", ["암포테리신B"], "동결건조분말"), ("암비솜주사(주사용리포좀화한암포테리신B)", ["암포테리신B"], ""))
        self.assertEqual(len(r._essential_link("암포테리신B 주사제(리포좀화 주사제 포함)", pm)[0]), 2)
        got, why = r._essential_link("암포테리신B 주사제", pm)
        self.assertEqual((list(got), "리포좀 제제 1품목" in why), (["300000000"], True))
        self.assertEqual(r._essential_link("리포좀화 암포테리신B 주사제", pm)[0], {})          # 앞에 붙은 말은 읽지 않고 이슈로 보낸다

    def test_a_combination_needs_every_ingredient(self):
        """'가-나 주사제' = 복합제. 이름마다 글자 그대로 같은 성분이 있고, 그 성분이 모두 들고 다른 성분은 없는 품목만."""
        a, b = "폴리트로핀알파(재조합인간난포자극호르몬)", "루트로핀알파(인황체형성호르몬)(유전자재조합)"
        pm = shelf(("퍼고베리스주", [b, a], ""), ("고날에프주", [a], ""), ("루베리스주75아이유", [b], ""), ("가상복합주", [a, b, "다카르바진"], ""))
        self.assertEqual(list(r._essential_link(f"{a}-{b} 주사제", pm)[0]), ["300000000"])
        self.assertEqual(r._essential_link(f"{a}-없는성분 주사제", pm), ({}, "허가 자료에 같은 이름이 없다"))
        self.assertEqual(r._essential_link("디-페니실라민 주사제", pm)[0], {})                 # 이름 안의 '-'

    def test_confirmed_rows_are_added_to_what_the_rule_finds(self):
        """이름이 달라 규칙이 못 잇는 줄만 확인한 품목으로 더한다. 규칙이 이은 품목은 그대로 남는다."""
        text = self.HEAD + "1\n다카르바진 주사제\n악성흑색종\n신규\n2\n가나 캡슐제\n빈혈\n신규\n"
        d = doc("국가필수의약품 지정 공고", text)
        d.page = "식품의약품안전처 공고 제2025-484호"
        d.url = "https://www.mfds.go.kr/brd/m_76/view.do?seq=16149"
        pm = shelf(("디티아이주(다카르바진)", ["다카르바진"], ""), ("가나다캡슐", ["가나장용펠렛"], ""))
        link = {"doc": d.id, "notice": "2025-484", "kind": "국가필수의약품", "kind_en": "x", "rows": ["가나 캡슐제"],
                "quotes": [{"at": "연번 2", "text": "가나 캡슐제 빈혈 신규"}],
                "targets": [{"seq": "300000001", "name": "가나다캡슐", "ingredient": "가나장용펠렛", "notes": ["가나장용펠렛"]}]}
        self.assertEqual([t.seq for t in r.judge(d, pm).targets], ["300000000"])
        got = r.reviewed(d, pm, link)
        self.assertEqual(([(t.seq, t.role, t.no) for t in got.targets], got.unlinked, got.rule), ([("300000000", "main", 1), ("300000001", "note", 2)], [], "essential"))
        self.assertEqual(got.summary, r.judge(d, pm).summary)
        for bad in ({"notice": "2025-485"}, {"quotes": [{"at": "연번 2", "text": "없는 문장"}]}, {"targets": [{**link["targets"][0], "ingredient": "다른성분"}]}):
            got = r.reviewed(d, pm, {**link, **bad})
            self.assertEqual(([t.seq for t in got.targets], len(got.unlinked) > 0), (["300000000"], True), bad)
        self.assertEqual([t.seq for t in r.reviewed(d, pm, {k: v for k, v in link.items() if k != "rows"}).targets], ["300000001"])   # rows 가 없으면 확인한 품목이 전부다

    def test_confirmed_rows_leave_the_list_whatever_the_rule_writes(self):
        """규칙마다 못 이은 줄을 적는 꼴이 다르다. 확인한 줄만 지우고, 이름이 그 줄로 시작하는 다른 줄은 남긴다."""
        pm = shelf(("가상주", ["가"], ""))
        d = doc("국가필수의약품 지정 공고", "확인한 문장")
        d.page, d.url = "식품의약품안전처 공고 제2025-484호", "https://www.mfds.go.kr/brd/m_76/view.do?seq=1"
        link = {"doc": d.id, "notice": "2025-484", "kind": "x", "kind_en": "x", "rows": ["가나"], "quotes": [{"at": "x", "text": "확인한 문장"}],
                "targets": [{"seq": "300000000", "name": "가상주", "ingredient": "가", "notes": ["가"]}]}
        for line, left in (("가나 (신규): 까닭", 0), ("가나: 까닭", 0), ("가나", 0), ("가나다: 까닭", 1), ("가나 / 다른제약", 1)):
            with mock.patch.object(r, "judge", return_value=r.Result("auto", "name", unlinked=[line])):
                self.assertEqual(len(r.reviewed(d, pm, link).unlinked), left, line)

    def test_a_salt_is_not_widened(self):
        """'실데나필시트르산염'은 그 염만이다. 염기 이름으로 허가된 품목과 다른 염은 잇지 않는다."""
        self.assertEqual({self.PM.codes[c] for c in self.PM.lookup_plain("실데나필시트르산염")}, {"실데나필시트르산염"})
        self.assertEqual({self.PM.codes[c] for c in self.PM.lookup_plain("실데나필")}, {"실데나필", "실데나필시트르산염"})

    def test_a_broken_table_or_unknown_condition_is_held(self):
        ok = ("다카르바진 주사제", "악성흑색종", "신규")
        self.assertEqual(self.go(ok).verdict, "auto")
        self.assertEqual(self.go(ok, tail="\n9\n가상 정제\n적응증\n신규").verdict, "hold")             # 연번이 건너뛴다
        self.assertIn("신규·변경", self.go((*ok[:2], "\u3000")).why)
        self.assertIn("괄호 조건", self.go(("다카르바진 주사제(3가철 50mg/mL)", "빈혈", "신규")).unlinked[0])


class Measure(unittest.TestCase):
    """마약류 조치기준 일부개정고시(제2026-35호)의 개정문 모양."""
    TEXT = ("마약류의 오남용 방지를 위한 조치기준 일부를 다음과 같이 개정한다.\n별표 Ⅰ 제2호를 다음과 같이 하고, 같은 표 하단에 2) 및 4)를 다음과 같이 개정한다.\n연번\n구분\n조치사유\n비고\n2\n진통제2)\n"
            "※ 주사제 및 경피흡수제(패치제)는 제외함\n가. 3개월 초과하여 처방\n2) 진통제(4개 성분) : 모르핀, 디히드로코데인, 옥시코돈, 펜타닐(주사제 외 제형)\n"
            "별표 Ⅱ 제3호를 다음과 같이 하고, 같은 표 하단에 1)를 다음과 같이 신설한다.\n연번\n구분\n(해당\n효능군)\n조치사유\n비고\n3\n펜타닐\n(진통제)\n※ 경피흡수제(패치제)에 한함\n가. 18세 미만\n부 칙\n이 고시는 고시한 날부터 시행한다.")
    PM = shelf(("황몰핀정(모르핀황산염수화물)", ["모르핀황산염수화물"], "황색의 원형 정제"), ("가상모르핀주사", ["모르핀염산염수화물"], "앰플"),
               ("디코데서방정", ["디히드로코데인타르타르산염"], "장방형 서방성 정제"),
               ("가상코푸시럽", ["디히드로코데인타르타르산염", "클로르페니라민말레산염"], "적색의 시럽제"), ("가상코푸정", ["디히드로코데인타르타르산염", "클로르페니라민말레산염"], "정제"),
               ("타진서방정10/5밀리그램", ["옥시코돈염산염", "날록손염산염"], "서방정"),
               ("액틱구강정200마이크로그램", ["펜타닐시트르산염"], "흰색의 원통형 구강정"), ("듀로제식디트랜스패취", ["펜타닐"], "직사각형 패취"), ("가상펜타닐주사", ["펜타닐시트르산염"], "앰플"),
               ("가상레미펜타닐패취", ["레미펜타닐염산염"], "패취"), ("황몰핀정(모르핀황산염수화물)(수출용)", ["모르핀황산염수화물"], "정제"))
    TITLE = "「마약류의 오남용 방지를 위한 조치기준」 일부개정고시(제2026-35호, 2026.4.29.)"

    def go(self, text=TEXT, kind="notice-final"):
        return r.judge(doc(self.TITLE, text, kind=kind), self.PM)

    def test_salts_and_forms(self):
        got = self.go()
        self.assertEqual((got.verdict, linked(got, self.PM)), ("auto", ["황몰핀정", "디코데서방정", "타진서방정10/5밀리그램", "액틱구강정200마이크로그램", "듀로제식디트랜스패취"]))
        self.assertEqual(got.targets[2].via, ("옥시코돈염산염",))                         # 날록손은 까닭이 아니다
        self.assertEqual(got.unlinked, ["디히드로코데인이 든 복합제 2품목: 이 기준이 미치는지 원문만으로 알 수 없다"])
        self.assertEqual([("별표 1·별표 2" in x["text"], x["basis"]) for x in got.refs], [(False, True), (True, True)])

    def test_a_name_not_in_the_decree_is_matched_only_as_written(self):
        with mock.patch.object(r, "_annex_of", return_value=""):
            got = self.go()
        self.assertEqual((linked(got, self.PM), got.refs), (["듀로제식디트랜스패취"], []))

    def test_what_cannot_be_read_is_held(self):
        for name, text in {"성분 수가 다르다": self.TEXT.replace("4개 성분", "5개 성분"), "모르는 제형 조건": self.TEXT.replace("주사제 및 경피흡수제(패치제)는", "가상제는"),
                           "각주가 없다": self.TEXT.replace("2) 진통제(", "3) 진통제("), "개정문이 없다": "본문"}.items():
            self.assertEqual(self.go(text).verdict, "hold", name)
        self.assertEqual(self.go(kind="legislative-notice").verdict, "hold")

    def test_the_decree_list(self):
        for name, annex in {"모르핀": "별표 1", "디히드로코데인": "별표 1", "펜타닐": "별표 2", "올리세리딘": "별표 2", "펜타조신": "별표 5", "날부핀": "별표 6", "아세트아미노펜": ""}.items():
            self.assertEqual(r._annex_of(name), annex, name)


class Inhalers(unittest.TestCase):
    PM = shelf(("심비코트라피헬러160/4.5마이크로그램", ["부데소니드(미분화)", "포르모테롤푸마르산염수화물(미분화)"], "분무 후에는 흰색 가루만 남고 기화되며 현탁액이 들어있는 흡입용 정량분무 에어로솔제"),
               ("심비코트터부헬러160/4.5마이크로그램", ["부데소니드(미분화)", "포르모테롤푸마르산염수화물"], "구형 과립이 충진된 플라스틱으로 만들어진 특별히 고안된 흡입기"),
               ("듀오레스피스피로맥스160/4.5마이크로그램", ["부데소니드", "포르모테롤푸마르산염수화물"], "정량분무되는 용기에 든 흰색 또는 미백색의 건조 분말흡입기"),
               ("브레즈트리에어로스피어흡입제", ["부데소니드(미분화)", "포르모테롤푸마르산염수화물(미분화)", "글리코피로니움브롬화물(미분화)"], "흡입용 정량분무 에어로솔제"),
               ("플루테롤흡입용캡슐100/50", ["플루티카손프로피오네이트(미분화)", "살메테롤지나포산염(미분화)"], "흰색 가루가 충전된 흡입용 캡슐"),
               ("콤포나콤팩트에어100/50", ["플루티카손프로피오네이드(미분화)", "살메테롤지나포산염(미분화)"], "흰색가루가 충전된 포낭이 장착된 흡입제"),
               ("후릭소타이드디스커스100마이크로그램", ["플루티카손프로피오네이트(미분화)"], "흰색의 분말이 담겨져 있는 흡입제"),
               ("후릭소타이드에보할러", ["플루티카손프로피오네이트(미분화)"], "현탁액이 금속통에 든 흡입 에어로솔제"),
               ("후릭소나제코약", ["플루티카손프로피오네이트(미분화)"], "비강 분무액"),
               ("오저덱스이식제700㎍", ["덱사메타손(미분화)"], "막대형 이식제"), ("가상덱사메타손정", ["덱사메타손"], "정제"),
               ("인베가하피에라주사", ["팔리페리돈팔미테이트"], "프리필드시린지에 든 서방형 주사제"), ("가상팔리페리돈주", ["팔리페리돈팔미테이트"], "바이알"))

    def go(self, name):
        return r.judge(doc("복합제네릭 동등성 가이드라인 - " + name, kind="guidance-industry"), self.PM)

    def test_powder_and_spray_are_different_products(self):
        for name, want, unlinked in (
                ("부데소니드, 포르모테롤푸마르산염수화물 흡입에어로솔제", ["심비코트라피헬러160/4.5마이크로그램"], ["심비코트터부헬러"]),
                ("플루티카손프로피오네이트, 살메테롤지나포산염 흡입분말제", ["플루테롤흡입용캡슐100/50"], ["콤포나콤팩트에어"]),
                ("플루티카손프로피오네이트 흡입분말제", ["후릭소타이드디스커스100마이크로그램"], []),
                ("덱사메타손 서방이식제(유리체강내주사)", ["오저덱스이식제700㎍"], []),
                ("팔리페리돈팔미테이트 서방주사제", ["인베가하피에라주사"], ["가상팔리페리돈주"])):
            with self.subTest(name):
                got = self.go(name)
                self.assertEqual((got.verdict, linked(got, self.PM)), ("auto", want))
                self.assertEqual([u.startswith(w) for u, w in zip(got.unlinked, unlinked)], [True] * len(got.unlinked))
                self.assertEqual(len(got.unlinked), len(unlinked))

    def test_unknown_device_is_held(self):
        self.assertEqual(self.go("플루티카손프로피오네이트 흡입제").verdict, "hold")


class Biologic(unittest.TestCase):
    """생물학적제제 기준 및 시험방법. 개정문은 제2026-81호·제2026-28호의 모양이다."""
    TITLE = "「생물학적제제 기준 및 시험방법」 일부개정고시(제2026-81호, 2026.12.8.)"
    ALT = "제3호 3.1 중 “한다. 이때 부적합한 것도 검체로 사용할 수 있다.”를 "
    LINES = ["별표 1 Ⅰ 제14호 중 “가”를 “나”로 한다.",
             "별표 5 Ⅴ 흡착 디프테리아, 파상풍 및 정제 백일해 혼합백신 제3호에 3.9.3을 다음과 같이 신설한다.", "3.9.3 세포배양법",
             "별표 5 Ⅴ 클로스트리디움 보툴리눔 독소 A형 제3호 3.6.3 중 “효소면역학적 방법을 이용하여”를 “효소면역측정법(ELISA)에 따라”로 한다.",
             f"별표 5 Ⅴ 전혈 {ALT}“한다.”로 한다.",
             f"별표 5 Ⅴ 신선 동결 혈장, 동결 혈장 및 혈소판 풍부 혈장 {ALT}각각 “한다.”로 한다."]
    HEADS = ["흡착 디프테리아, 파상풍 및 정제 백일해 혼합백신", "클로스트리디움 보툴리눔 독소 A형", "전혈", "신선 동결 혈장", "동결 혈장", "혈소판 풍부 혈장"]
    ITEMS = {"1": "가상전혈(전혈)", "2": "가상동결혈장(동결혈장)", "3": "가상신선동결혈장(신선동결혈장)", "4": "가상신선동결혈장(수출용)(신선동결혈장)",
             "5": "가상디티에이피주(흡착디프테리아, 파상풍 톡소이드 및 정제 백일해 혼합 백신)", "6": "가상톡신주(클로스트리디움보툴리눔독소A형)",
             "7": "가상성인용주(성인용 흡착 디프테리아, 파상풍 및 정제 백일해 혼합백신)", "8": "가상전혈추출물주"}

    def go(self, lines=None, heads=None, title=TITLE, kind="notice-final", **k):
        text = "\n".join(["생물학적제제 기준 및 시험방법 일부를 다음과 같이 개정한다.", *(lines or self.LINES), "부 칙", "제1조(시행일)", "신ㆍ구조문대비표", *(heads or self.HEADS)])
        items = [item(s, n, []) for s, n in self.ITEMS.items()] + [item("9", "취하전혈(전혈)", [], active=False)]
        return r.judge(doc(title, text, kind=kind, date="2026-12-08", **k), r.Permits(items, {}))

    def test_only_the_exact_monograph_name_is_linked(self):
        res = self.go()
        self.assertEqual((res.verdict, {t.seq: t.via for t in res.targets}),
                         ("auto", {"1": ("전혈 제3호 3.1",), "2": ("동결 혈장 제3호 3.1",), "3": ("신선 동결 혈장 제3호 3.1",)}))
        left = "\n".join(res.unlinked)
        for want in ("허가 제품명(5)에 '톡소이드'가 더 있어", "보툴리눔 독소 A형: 문장이나 숫자가 아니라 말만", "혈소판 풍부 혈장: 이름이 같은 허가 품목이 없다", "별표 5 밖의 개정 1줄"):
            self.assertIn(want, left)
        self.assertEqual(res.summary, " / ".join(self.LINES[-2:]))                 # 이은 줄의 개정문 그대로

    def test_new_monograph(self):
        res = self.go(["별표 5 성분 채혈 혈장 다음에 전혈을 다음과 같이 신설한다.", "전혈"], ["전혈"])
        self.assertEqual({t.seq: t.via for t in res.targets}, {"1": ("전혈 신설",)})

    def test_wording_and_content(self):
        for says, want in (("중 “가”를 “나”로 한다.", False), ("중 “한다.”를 “한다. 다만, 달리 할 수 있다.”로 한다.", True), ("중 “2년”을 “3년”으로 한다.", True),
                           ("중 “3.10 항에”를 “3.10.1항에”로 한다.", False), ("3.4를 삭제한다.", True), ("중 “0.5 mL”를 “0.3 mL”로 한다.", True)):
            self.assertEqual(r._content(says), want, says)

    def test_unread_text_is_held(self):
        for name, k in {"제목에 없는 각조": dict(heads=self.HEADS[:-1]), "지시를 못 읽는다": dict(lines=[*self.LINES, "별표 5 Ⅴ 전혈 전체를 고친다."]),
                        "한 줄에 섞였다": dict(lines=[*self.LINES, "별표 6 Ⅵ 가를 나로 하고, 같은 별표 Ⅴ 전혈을 고친다."]), "붙임을 못 받았다": dict(complete=False)}.items():
            res = self.go(**k)
            self.assertEqual((res.verdict, bool(res.why), res.targets), ("hold", True, []), name)
        self.assertEqual(self.go(title="「생물학적제제 기준 및 시험방법」 일부개정고시(안) 행정예고", kind="legislative-notice").verdict, "skip")


if __name__ == "__main__":
    unittest.main()
