"""EMA 신호 권고(242) — 1절만, 회사 제품만 가리킨 것은 빼고, 확인한 별칭으로만 잇고, 막히면 그날은 멈춘다. 오프라인. 권고 글은 EMA PDF 의 틀에 지어낸 내용을 넣은 것이다."""
import contextlib
import datetime as dt
import io
import json
import re
import unittest
from pathlib import Path
from unittest import mock

import ema_signals as e

ROOT = Path(__file__).resolve().parent.parent
UP = (ROOT / "web/migrations/242_member_signal_ema_signal.sql").read_text(encoding="utf-8")
DOWN = (ROOT / "web/migrations/rollback/242_member_signal_ema_signal_down.sql").read_text(encoding="utf-8")
WF = (ROOT / ".github/workflows/grm-ema-signals.yml").read_text(encoding="utf-8")
PDF = e.SITE + "/en/documents/prac-recommendation/prac-recommendations-signals-adopted-{}-prac-meeting_en.pdf"


def item(n, substance, who, epitt="29999", signal="Some reaction", heads="4.8 Undesirable effects", more=""):
    return (f"1.{n}. {substance} – {signal}\nAuthorisation procedure\nNon-centralised\nEPITT No\n{epitt}\nPRAC Rapporteur\nA Person (AT)\nDate of adoption\n15 January 2026\nRecommendation\n"
            f"Having considered the review submitted by the Marketing Authorisation Holder (MAH) for the innovator\nproduct (EXAMPLE GMBH), the PRAC has agreed that {who}\n"
            f"should submit a variation within 2 months, to amend the product information:\nSummary of product characteristics\n{heads}\nSome reaction\n{more}Package leaflet\n4 Possible side effects\n")


def doc(*items):
    return ("9 February 20261\nEMA/PRAC/1/2026\nAdopted at the 12-15 January 2026 PRAC meeting\n1. Recommendations for update of the product information3\n" + "".join(items)
            + "2. Recommendations for submission of supplementary\ninformation\nEPITT No\nLithium\nthe MAHs of lithium should submit comments\n3. Other recommendations\nEPITT No\nThe MAHs of thirdsectiondrug should submit\n")


def one(*a, **k):
    return e.decide(e.parse(doc(item(1, *a, **k)), "https://www.ema.europa.eu/x.pdf")[0])


class Read(unittest.TestCase):
    def test_section_one_only(self):
        rows = e.parse(doc(item(1, "Exampledrug", "the MAHs of products containing exampledrug"), item(2, "Otherdrug4", "all MAHs of otherdrug-containing\nmedicinal products", "20002")), "u")
        self.assertEqual([(r["id"], r["facts"]["substance"], r["facts"]["scope"]) for r in rows], [("29999@2026-01", "Exampledrug", "all"), ("20002@2026-01", "Otherdrug", "all")])
        self.assertEqual((rows[0]["published"], rows[0]["adopted"], rows[0]["facts"]["meeting"], rows[0]["facts"]["ref"]), ("2026-02-09", "2026-01-15", "12-15 January 2026", "EMA/PRAC/1/2026"))
        self.assertNotRegex(json.dumps(rows), "(?i)lithium|thirdsection")
        self.assertEqual(e.parse(doc(), "u"), [])                              # 1절이 빈 달(2026년 2월)

    def test_company_named_recommendations_are_left_out(self):
        for who in ("the MAH of\nBrandname, Example International N.V.,", "the MAH of Brandname (Example AG)", "the Marketing Authorisation\nHolder (MAH) for BRANDA and BRANDB (Example Medicament)"):
            self.assertEqual(one("Exampledrug", who)["held"], "named", who)
        with mock.patch.dict(e.RULES, {"29999@2026-01": {"names": ["exampledrug"], "ko": "보기"}}):
            self.assertEqual(one("Exampledrug", "the MAH of Brandname (Example AG)")["held"], "named")

    def test_only_plain_names_go_in_without_a_person(self):
        for who in ("the MAHs of all exampledrug and otherdrug containing products", "the Marketing Authorisation Holders (MAHs) of exampledrug- and otherdrug-containing medicinal products",
                    "the MAH/s of exampledrug, otherdrug"):
            r = one("Exampledrug; otherdrug", who)
            self.assertEqual((r["held"], r["auto"], r["names"], r["ko"]), ("", True, ["exampledrug", "otherdrug"], None), who)
        for sub, who in (("Exampledrug", "the MAHs of oral exampledrug products"), ("Exampledrug and related substances", "the MAHs of exampledrug containing products"),
                         ("Exampledrug; otherdrug", "the MAHs of exampledrug containing products")):
            self.assertIn("섞여", one(sub, who)["held"], who)
        self.assertIn("읽지 못했다", one("Exampledrug", "somebody")["held"])
        self.assertIn("읽지 못했다", one("Exampledrug", "the MAH of", heads="x")["held"])

    def test_sections(self):
        r = one("Exampledrug", "the MAHs of exampledrug", heads="4.4. Special warnings and precautions for use\n4.8 – Undesirable effects\n4.5 mg of the product\n4.8 Undesirable effects")
        self.assertEqual((r["changes"], r["changes_en"]), ("4.4 특별한 경고와 주의, 4.8 이상반응, 환자용 설명서",
                                                          "4.4 Special warnings and precautions for use, 4.8 Undesirable effects, Package leaflet"))

    def test_a_changed_layout_stops_the_file(self):
        good = doc(item(1, "Exampledrug", "the MAHs of exampledrug"))
        for old, new in (("1. Recommendations for update", "1. Updates"), ("3. Other recommendations", "x"), ("9 February 20261", ""), ("Adopted at the", "At the"), ("EPITT No\n29999", "Number\n29999"),
                         (" – Some", " Some"), ("Date of adoption", "Adopted on")):
            text = good.replace(old, new) if old != "3. Other recommendations" else good.replace(old, new).replace("2. Recommendations", "x")
            with self.subTest(old), self.assertRaises(e.ReadFail):
                e.parse(text, "u")

    def test_list_page(self):
        page = "".join(f'<a href="{PDF.format(x)}">' for x in ("12-15-january-2026", "31-august-3-september-2026")) + '<a href="/en/documents/prac-recommendation/prac-recommendations-signals-adopted-10-13-march-2025-meeting_en.pdf">'
        self.assertEqual([str(d) for d, _u in e.meetings(page)], ["2026-09-03", "2026-01-15", "2025-03-13"])
        for bad in ("<html>", f'<a href="{PDF.format("next-one")}">'):
            with self.assertRaises(e.ReadFail):
                e.meetings(bad)


class Rules(unittest.TestCase):
    def test_the_choices_made_on_12_30(self):
        self.assertEqual(len(e.RULES), 10)                                      # 국내 품목이 있는 9건과 옥사실린
        self.assertNotIn("20275", json.dumps(list(e.RULES)))                    # 리튬: 엑셀에만 '변경'으로 적혔다
        self.assertEqual(e.RULES["20193@2026-01"]["like"], "리포좀")
        self.assertFalse([n for n in e.RULES["20191@2026-06"]["names"] if "magnesium" in n or n == "valproate"])
        self.assertIn("divalproex", e.RULES["20191@2026-06"]["names"])
        for k, r in e.RULES.items():
            self.assertRegex(k, r"^\d{5}@2026-\d\d$")
            self.assertTrue(r["ko"] and r["signal_ko"] and all(n == n.lower() for n in r["names"]), k)


def referral(**k):
    return {"category": "Human", "reference_number": "EMA/REF/1", "referral_name": "Old", "international_non_proprietary_name_inn_common_name": "x", "prac_recommendation_date": "",
            "chmp_cvmp_opinion_date": "01/02/2020", "cmdh_position_date": "", "european_commission_decision_date": "", "referral_url": "https://www.ema.europa.eu/r"} | k


class Referrals(unittest.TestCase):
    def test_new_conclusions_only(self):
        rows = [referral() for _ in range(400)] + [referral(reference_number="EMA/REF/0000369747", referral_name="Parenteral iron", prac_recommendation_date="14/01/2027", chmp_cvmp_opinion_date=""),
                                                   referral(category="Veterinary", chmp_cvmp_opinion_date="14/01/2027")]
        got = e.conclusions({"data": rows})
        self.assertEqual([x["id"] for x in got], ["referral:EMA/REF/0000369747:prac"])
        self.assertIn("Ferric Hydroxide Sucrose Complex", got[0]["why"])
        for bad in ({"data": rows[:10]}, [], {"data": [{"a": 1}] * 500}):
            with self.assertRaises(e.ReadFail):
                e.conclusions(bad)


class Run(unittest.TestCase):
    ENV = {"SUPABASE_URL": "https://db.test", "SUPABASE_SERVICE_ROLE_KEY": "k"}

    def go(self, pages, state=None, saved=None):
        """pages: 요청 차례대로 돌아올 (상태, 글이나 자료)."""
        calls, tmp = [], io.StringIO()
        seq = iter(pages)

        def get(url, **k):
            calls.append((url, k.get("retry_429")))
            code, body = next(seq)
            return mock.Mock(status_code=code, text=body, content=body, json=lambda: body)
        rpc = mock.Mock(side_effect=lambda u, k, fn, b: (state or {"rows": [], "read": []}) if fn == "ema_signal_state" else (saved or {"held": {}}))
        today = mock.Mock(wraps=dt.date)
        today.today.return_value = dt.date(2026, 2, 20)
        with mock.patch.dict("os.environ", self.ENV), mock.patch.object(e, "get_with_retry", get), mock.patch.object(e, "rpc", rpc), mock.patch.object(e.time, "sleep") as nap, \
                mock.patch.object(e, "extract_pdf_text", lambda b: (b, "pdf-ok", 1)), mock.patch.object(e.dt, "date", today), contextlib.redirect_stdout(tmp), contextlib.redirect_stderr(io.StringIO()):
            rc = e.main(["--apply"])
        put = [c.args[3] for c in rpc.call_args_list if c.args[2] == "ema_signal_replace"]
        return rc, calls, nap, put, json.loads(tmp.getvalue())

    LIST = (200, f'<a href="{PDF.format("12-15-january-2026")}"><a href="{PDF.format("9-12-february-2026")}">')
    REF = (200, {"data": [referral() for _ in range(400)]})
    GOOD = (200, doc(item(1, "Exampledrug", "the MAHs of exampledrug")))

    def test_whole_run_is_slow_and_reads_only_new_files(self):
        rc, calls, nap, put, out = self.go([self.LIST, self.GOOD, (200, doc()), self.REF])
        self.assertEqual((rc, len(calls), put[0]["p_complete"], len(put[0]["p_read"])), (0, 4, True, 2))
        self.assertEqual(nap.call_count, 3)
        self.assertGreater(min(c.args[0] for c in nap.call_args_list), 25)
        self.assertEqual({r for _u, r in calls}, {False})                       # 429 를 다시 묻지 않는다
        self.assertEqual(out["issues"], ["ko:29999@2026-01"])                   # 영문 그대로 실었으니 국문을 채울 줄
        rc, calls, _n, put, _o = self.go([self.LIST, (200, doc()), self.REF], state={"rows": [], "read": [PDF.format("12-15-january-2026")]})
        self.assertEqual((rc, len(calls)), (0, 3))

    def test_429_stops_the_day_and_leaves_the_check_time(self):
        rc, calls, _n, put, out = self.go([self.LIST, self.GOOD, (429, "")])
        self.assertEqual((rc, len(calls), put[0]["p_complete"], put[0]["p_read"]), (1, 3, False, [PDF.format("12-15-january-2026")]))
        self.assertEqual(out["stopped"], ["EMA HTTP 429"])
        rc, calls, _n, put, _o = self.go([(429, "")])
        self.assertEqual((rc, len(calls), put), (1, 1, []))

    def test_an_unread_file_is_told_and_read_again(self):
        rc, _c, _n, put, out = self.go([self.LIST, (200, "changed"), self.GOOD, self.REF])
        self.assertEqual((rc, put[0]["p_complete"], put[0]["p_read"]), (1, False, [PDF.format("9-12-february-2026")]))
        self.assertTrue(out["issues"][0].startswith("pdf:"))

    def test_what_the_database_holds_goes_to_the_issue(self):
        out = self.go([self.LIST, self.GOOD, (200, doc()), self.REF], saved={"held": {"29999@2026-01": "허가 자료에서 성분을 찾지 못했다: exampledrug"}})[4]
        self.assertEqual(out["issues"], ["signal:29999@2026-01"])

    def test_issue_text(self):
        x = [{"id": "a", "url": "https://www.ema.europa.eu/x", "why": "@someone [x](y) #12"}, {"id": "b", "url": "u", "why": "w"}]
        got = e.markdown(x, "앞에 적은 것 <!-- b -->")
        self.assertEqual(got.count("- [ ]"), 1)
        self.assertNotRegex(got, r"@someone|(?<!\\)\[x\]|#12")


class Migration(unittest.TestCase):
    def test_everything_made_is_undone_and_closed(self):
        made = set(re.findall(r"create or replace function public\.(\w+)", UP))
        self.assertEqual(made, set(re.findall(r"drop function if exists public\.(\w+)", DOWN)))
        shut = re.search(r"revoke all on function ([^;]*?) from public, anon, authenticated, service_role;", UP).group(1)
        self.assertEqual(set(re.findall(r"public\.(\w+)\(", shut)), made)
        self.assertNotRegex(UP, r"grant [^;]*\bto\b[^;]*\b(anon|authenticated)\b")
        self.assertIn("alter table public.ema_signal enable row level security", UP)
        self.assertIn("drop table if exists public.ema_signal;", DOWN)

    def test_screen_words(self):
        code = re.sub(r"--[^\n]*", "", UP)
        for w in ("해당", "우리", "바꿔야", "반영", "'added_at'", "'due'", "'stages'"):
            self.assertNotIn(w, code)
        self.assertIn("출처: European Medicines Agency", code)                   # EMA 재사용 조건


class Workflow(unittest.TestCase):
    def test_off_by_default_weekly_and_read_only_by_hand(self):
        self.assertIn("vars.ENABLE_EMA_SIGNALS == 'true'", WF)
        self.assertRegex(WF, r"cron: '\d+ 2 \* \* 3'")
        self.assertRegex(WF, r"apply:\n(?:.*\n){2}\s+default: false")
        self.assertIn("grm-schedule-failure-issue.yml", WF)
        self.assertRegex(WF, r'if \[ "\$APPLY" = "true" \] && \[ -s new\.md \]')


if __name__ == "__main__":
    unittest.main()
