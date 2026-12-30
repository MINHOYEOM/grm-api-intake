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

    def test_two_effective_dates_give_no_date(self):
        one = fr("x", kind="Rule", effective="2027-01-15", dates="This rule is effective January 15, 2027.")
        two = fr("x", kind="Rule", effective="2027-01-15", dates="Effective January 15, 2027 for food, and January 18, 2028 for ingested drugs.")
        self.assertEqual([s["due"] for s in r.fr_dates(one)], ["2027-01-15"])
        self.assertFalse(r.fr_dates(two) and r.fr_dates(two)[0].get("due"))


if __name__ == "__main__":
    unittest.main()
