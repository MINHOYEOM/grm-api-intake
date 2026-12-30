"""규제 글 → 허가 제품 규칙. 글은 2026년 실제 글의 모양을 줄인 것이고 업체·제품은 지어낸 것이다."""
import sys
import unittest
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


if __name__ == "__main__":
    unittest.main()
