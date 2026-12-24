"""library_currency_check — 주간 최신성 점검의 판정 규칙(네트워크 없음)."""

from __future__ import annotations

import unittest
from unittest import mock
from datetime import date

import library_currency_check as cc

RUN = date(2026, 12, 21)

ICH_PAGE = """<html><body><nav>Home / Guidelines &amp; Products / Q1A – Stability Testing</nav>
<h1>Q1A – Stability Testing of New Drug Substances and Products</h1>{flag}
<p>Guideline number: {number} Status: Implementation (Step 5) Adopted (Step 4): 6 February 2003</p>
<p>The ICH Q1 guideline supersedes the previous Q1A-Q1F guidelines.</p>
<script>var x = "Superseded";</script></body></html>"""


def page(number="Q1A(R2)", superseded=False):
    return cc.parse_ich_page(ICH_PAGE.format(number=number,
                                             flag=" Superseded " if superseded else ""))


class ParseIchPageTest(unittest.TestCase):
    def test_reads_number_status_and_step4_date(self):
        p = page()
        self.assertEqual(p["number"], "Q1A(R2)")
        self.assertEqual(p["status"], "Implementation (Step 5)")
        self.assertEqual(p["step4_date"], "2003-02-06")
        self.assertFalse(p["superseded"])          # 본문·스크립트의 낱말은 무시

    def test_superseded_flag_only_from_header(self):
        self.assertTrue(page(superseded=True)["superseded"])

    def test_withdrawn_status(self):
        p = cc.parse_ich_page("Guidelines &amp; Products / M6 Guideline number: M6 "
                              "Status: Withdrawn This new topic was ceased.")
        self.assertEqual(p["status"], "Withdrawn")

    def test_unreadable_page_is_an_error_not_a_pass(self):
        self.assertIn("error", cc.parse_ich_page("<html>maintenance</html>"))


class CheckIchTest(unittest.TestCase):
    item = {"id": "x", "title_en": "Q1A(R2) Stability Testing", "published_date": "2003-02-06"}

    def run_check(self, status, pg, **extra):
        entry = {"status": status, "page_url": "https://ich.org/guidelines/q1a/", **extra}
        return cc.check_ich(self.item, entry, pg)

    def test_current_edition_matches(self):
        self.assertEqual(self.run_check("current", page()), [])

    def test_new_official_edition_is_flagged(self):
        self.assertTrue(self.run_check("current", page(number="Q1A(R3)")))

    def test_official_superseded_but_ours_current_is_flagged(self):
        self.assertTrue(self.run_check("current", page(superseded=True)))

    def test_ours_superseded_official_current_needs_basis(self):
        self.assertTrue(self.run_check("superseded", page()))
        self.assertEqual(self.run_check("superseded", page(), basis="Q1 본문"), [])

    def test_date_mismatch_is_flagged(self):
        item = dict(self.item, published_date="2003-02-07")
        self.assertTrue(cc.check_ich(item, {"status": "current", "page_url": "u"}, page()))

    def test_missing_page_or_fetch_error_is_flagged(self):
        self.assertTrue(cc.check_ich(self.item, {"status": "current"}, page()))
        self.assertTrue(self.run_check("current", {"error": "HTTP 404"}))
        self.assertTrue(self.run_check("current", None))

    def test_withdrawn_official_is_flagged(self):
        pg = {"number": "M6", "status": "Withdrawn", "superseded": False}
        item = {"id": "m6", "title_en": "Gene Therapy"}
        self.assertTrue(cc.check_ich(item, {"status": "current", "page_url": "u"}, pg))
        self.assertEqual(cc.check_ich(item, {"status": "withdrawn", "page_url": "u"}, pg), [])

    def test_qa_shares_topic_page_without_edition_compare(self):
        item = {"id": "q", "title_en": "Q1A(R2) Q&As", "doc_type": "questions-and-answers",
                "published_date": "2015-01-01"}
        self.assertEqual(cc.check_ich(item, {"status": "current", "page_url": "u"}, page()), [])


class CheckListedTest(unittest.TestCase):
    item = {"id": "fda-1", "published_date": "2026-02-03", "doc_type": "Final guidance",
            "official_url": "https://www.fda.gov/a"}

    def test_same_listing_passes(self):
        listing = {"fda-1": dict(self.item)}
        self.assertEqual(cc.check_listed(self.item, {"status": "current"}, listing,
                                         compare_doc_type=True), [])

    def test_changes_are_flagged(self):
        for change in ({"published_date": "2026-03-01"}, {"doc_type": "Draft guidance"}):
            with self.subTest(change=change):
                listing = {"fda-1": dict(self.item, **change)}
                self.assertTrue(cc.check_listed(self.item, {"status": "current"}, listing,
                                                compare_doc_type=True))
        moved = {"fda-1": dict(self.item, official_url="https://picscheme.org/docview/2")}
        self.assertTrue(cc.check_listed(self.item, {"status": "current"}, moved,
                                        compare_doc_type=False, compare_url=True))

    def test_spelling_differences_are_not_changes(self):
        listing = {"fda-1": dict(self.item, doc_type="Final revised guidance",
                                 official_url="http://www.fda.gov/a/")}
        self.assertEqual(cc.check_listed(self.item, {"status": "current"}, listing,
                                         compare_doc_type=True, compare_url=True), [])

    def test_missing_from_listing_is_flagged_only_for_live_items(self):
        self.assertTrue(cc.check_listed(self.item, {"status": "current"}, {}, compare_doc_type=True))
        self.assertEqual(cc.check_listed(self.item, {"status": "withdrawn"}, {},
                                         compare_doc_type=True), [])


class RunTest(unittest.TestCase):
    def setUp(self):
        self.catalogs = {src: [] for src in cc.GUIDELINE_SOURCES}
        self.catalogs["fda_guidance"] = [
            {"id": "fda-1", "title_en": "CSA", "doc_type": "Final guidance",
             "published_date": "2026-02-03", "official_url": "https://www.fda.gov/a"}]
        self.catalogs["mfds"] = [
            {"id": "m-1", "title_ko": "무균 안내서", "title_en": "",
             "official_url": "https://www.mfds.go.kr/1"},
            {"id": "m-2", "title_ko": "무균 안내서", "title_en": "",
             "official_url": "https://www.mfds.go.kr/2"}]
        self.meta = {"fda_guidance:fda-1": {"status": "current", "checked": "2026-11-01"},
                     "mfds:m-1": {"status": "current", "checked": "2026-11-01"}}
        self.health = {"checked_at": "2026-12-15T02:43:00+00:00", "urls": {
            "https://www.fda.gov/a": {"status": "ok"},
            "https://www.mfds.go.kr/1": {"status": "ok"},
            "https://www.mfds.go.kr/2": {"status": "ok"}}}

    def fetchers(self, fda_rows=None, fail=()):
        def boom():
            raise RuntimeError("down")
        rows = fda_rows if fda_rows is not None else [{
            "title": '<a href="/regulatory-information/search-fda-guidance-documents/csa">CSA</a>',
            "field_issue_datetime": "02/03/2026", "field_final_guidance_1": "Final"}]
        return {"fda_rows": boom if "fda" in fail else (lambda: rows),
                "eu_gmp": lambda: {}, "pics": lambda: {}, "ich_pages": lambda urls: {}}

    def test_confirmed_items_get_run_date_and_new_items_get_status(self):
        import library_collect_fda_guidance as fda
        self.catalogs["fda_guidance"][0]["id"] = fda._item_id("csa")
        self.catalogs["fda_guidance"][0]["official_url"] = (
            "https://www.fda.gov/regulatory-information/search-fda-guidance-documents/csa")
        self.health["urls"][self.catalogs["fda_guidance"][0]["official_url"]] = {"status": "ok"}
        self.meta = {f"fda_guidance:{fda._item_id('csa')}": {"status": "current"},
                     "mfds:m-1": {"status": "current", "checked": "2026-11-01"}}
        report = cc.run(run_date=RUN, catalogs=self.catalogs, meta=self.meta,
                        health=self.health, fetchers=self.fetchers())
        self.assertEqual(self.meta[f"fda_guidance:{fda._item_id('csa')}"]["checked"], "2026-12-21")
        self.assertEqual(self.meta["mfds:m-2"]["status"], "current")   # 새 항목 등록
        dup = [f for f in report["findings"] if "같은 제목" in f["problems"]]
        self.assertEqual(len(dup), 1)                                  # 무균 안내서 2건
        # 문서 구분이 다르면 같은 제목이어도 별개(공무원지침서·민원인안내서).
        self.catalogs["mfds"][1]["doc_type"] = "guidance-internal"
        report = cc.run(run_date=RUN, catalogs=self.catalogs, meta=self.meta,
                        health=self.health, fetchers=self.fetchers())
        self.assertFalse([f for f in report["findings"] if "같은 제목" in f["problems"]])

    def test_failed_source_keeps_old_checked_date_and_reports(self):
        report = cc.run(run_date=RUN, catalogs=self.catalogs, meta=self.meta,
                        health=self.health, fetchers=self.fetchers(fail=("fda",)))
        self.assertEqual(self.meta["fda_guidance:fda-1"]["checked"], "2026-11-01")
        self.assertTrue(report["source_errors"]["fda_guidance"])
        self.assertTrue(any(f["id"] == "fda-1" for f in report["findings"]))

    def test_stale_link_health_confirms_nothing(self):
        self.health["checked_at"] = "2026-11-01T00:00:00+00:00"
        cc.run(run_date=RUN, catalogs=self.catalogs, meta=self.meta,
               health=self.health, fetchers=self.fetchers())
        self.assertEqual(self.meta["mfds:m-1"]["checked"], "2026-11-01")

    def test_transient_link_error_does_not_block_listing_confirmed_item(self):
        import library_collect_fda_guidance as fda
        fid = fda._item_id("csa")
        url = "https://www.fda.gov/regulatory-information/search-fda-guidance-documents/csa"
        self.catalogs["fda_guidance"] = [{"id": fid, "title_en": "CSA", "doc_type": "Final guidance",
                                          "published_date": "2026-02-03", "official_url": url}]
        self.meta = {f"fda_guidance:{fid}": {"status": "current", "checked": "2026-11-01"},
                     "mfds:m-1": {"status": "current", "checked": "2026-11-01"}}
        self.health["urls"][url] = {"status": "needs_review"}
        self.health["urls"]["https://www.mfds.go.kr/1"] = {"status": "needs_review"}
        cc.run(run_date=RUN, catalogs=self.catalogs, meta=self.meta,
               health=self.health, fetchers=self.fetchers())
        self.assertEqual(self.meta[f"fda_guidance:{fid}"]["checked"], "2026-12-21")  # 목록 확인됨
        self.assertEqual(self.meta["mfds:m-1"]["checked"], "2026-11-01")            # 목록 대조 없음
        self.health["urls"][url] = {"status": "broken"}
        self.meta[f"fda_guidance:{fid}"]["checked"] = "2026-11-01"
        cc.run(run_date=RUN, catalogs=self.catalogs, meta=self.meta,
               health=self.health, fetchers=self.fetchers())
        self.assertEqual(self.meta[f"fda_guidance:{fid}"]["checked"], "2026-11-01")  # 죽은 링크

    def _run_with_new_link(self, probe, *, fresh=True):
        """m-1 은 지난 링크 점검 뒤에 새로 들어온 항목 — 점검 기록이 없다."""
        del self.health["urls"]["https://www.mfds.go.kr/1"]
        if not fresh:
            self.health["checked_at"] = "2026-11-01T00:00:00+00:00"
        report = cc.run(run_date=RUN, catalogs=self.catalogs, meta=self.meta, health=self.health,
                        fetchers={**self.fetchers(), "probe_links": probe})
        return [f["problems"] for f in report["findings"] if f["id"] == "m-1"]

    def test_new_item_without_record_is_probed_and_confirmed(self):
        asked = []

        def probe(urls):
            asked.append(urls)
            return {u: {"status": "ok"} for u in urls}
        self.assertEqual(self._run_with_new_link(probe), [])
        self.assertEqual(asked, [["https://www.mfds.go.kr/1"]])        # 기록 없는 링크만 묻는다
        self.assertEqual(self.meta["mfds:m-1"]["checked"], "2026-12-21")
        self.assertNotIn("https://www.mfds.go.kr/1", self.health["urls"])   # 점검 기록 자체는 그대로

    def test_new_item_with_bad_link_still_alerts(self):
        self.assertEqual(self._run_with_new_link(lambda urls: {u: {"status": "broken"} for u in urls}),
                         ["official_url 링크 상태 broken"])
        self.assertEqual(self.meta["mfds:m-1"]["checked"], "2026-11-01")

    def test_unprobed_new_link_still_alerts(self):
        def boom(urls):
            raise RuntimeError("down")
        for probe in (lambda urls: {}, boom):
            self.setUp()
            self.assertEqual(self._run_with_new_link(probe), ["official_url 링크 점검 기록 없음"])

    def test_stale_health_does_not_probe(self):
        def probe(urls):
            raise AssertionError("오래된 기록이면 묻지 않는다")
        self.assertEqual(self._run_with_new_link(probe, fresh=False), ["링크 점검 기록이 오래됨"])

    def test_probe_links_uses_linkcheck_verdict_and_stops_at_budget(self):
        import library_linkcheck as linkcheck
        clock = iter([0.0, 0.0, 400.0])
        with mock.patch.object(linkcheck, "probe_url",
                               return_value=linkcheck.Probe("ok", 200, "GET", 1, "", "u")) as m:
            out = cc.probe_links(["a", "b"], budget=300.0, monotonic=lambda: next(clock))
        self.assertEqual(out, {"a": {"status": "ok", "http_status": 200}})
        self.assertEqual(m.call_count, 1)

    def test_default_fetchers_wire_the_probe(self):
        self.assertIs(cc.default_fetchers(RUN)["probe_links"], cc.probe_links)

    def test_broken_link_blocks_confirmation(self):
        self.health["urls"]["https://www.mfds.go.kr/1"] = {"status": "broken"}
        cc.run(run_date=RUN, catalogs=self.catalogs, meta=self.meta,
               health=self.health, fetchers=self.fetchers())
        self.assertEqual(self.meta["mfds:m-1"]["checked"], "2026-11-01")


if __name__ == "__main__":
    unittest.main()


Q1_PAGE = """<html><body><nav>Home / Guidelines &amp; Products / Q1 – Stability</nav><h1>Q1</h1>
<p>Guideline number: Q1 Status: Implementation (Step 5) Adopted (Step 4): 17 November 2026</p>
<p>The ICH Q1 harmonised guideline is a consolidated revision that supersedes the previous
ICH Q1A-Q1F and ICH Q5C guidelines, bringing together stability principles.</p></body></html>"""


def old_page(number, adopted, superseded):
    return ("<html><body><nav>Home / Guidelines &amp; Products / " + number + "</nav>"
            + (" Superseded " if superseded else "")
            + f"<p>Guideline number: {number} Status: Implementation (Step 5) "
            + f"Adopted (Step 4): {adopted}</p></body></html>")


class SupersedingTextTest(unittest.TestCase):
    def test_codes_and_ranges(self):
        self.assertEqual(cc.parse_ich_page(Q1_PAGE)["supersedes"],
                         ["Q1A", "Q1B", "Q1C", "Q1D", "Q1E", "Q1F", "Q5C"])
        self.assertEqual(cc.superseded_codes("Q3D(R2) replaces the previous Q3D(R1) Guideline"),
                         ["Q3D(R1)"])
        self.assertEqual(cc.superseded_codes("ICH Q1 supersedes the previous ICH Q1A-F guidelines"),
                         ["Q1A", "Q1B", "Q1C", "Q1D", "Q1E", "Q1F"])

    def test_same_topic_newer_revision(self):
        by_text = {"Q3D(R1)": "Q3D(R2)"}
        old = {"id": "a", "title_en": "Q3D(R1) Elemental Impurities"}
        new = {"id": "b", "title_en": "Q3D(R2) Elemental Impurities"}
        self.assertTrue(cc.text_supersession(old, {"status": "current"}, by_text))
        self.assertEqual(cc.text_supersession(new, {"status": "current"}, by_text), [])
        self.assertEqual(cc.text_supersession(old, {"status": "superseded"}, by_text), [])

    def test_draft_page_text_does_not_supersede(self):
        draft = dict(cc.parse_ich_page(Q1_PAGE), status="Consultation (Step 2)")
        self.assertEqual(cc.superseded_by_text({"u": draft}), {})


class Q1ConsolidationCaseTest(unittest.TestCase):
    """2026-11-17 ICH Q1 통합판 — Q1A(R2)·Q1B~Q1E·Q5C 를 대체했다(ich.org 확인).
    실제 카탈로그·메타로, 이 대체를 주간 점검이 잡는지와 지금 데이터가 맞는지를 고정한다.
    Q5C 는 ICH 페이지에 Superseded 표시가 없어서 Q1 본문 문장으로만 잡힌다."""

    Q1 = "ich-156da584415e"
    OLD = ("ich-doc-q1a-r2", "ich-doc-q1b", "ich-doc-q1c", "ich-doc-q1d", "ich-doc-q1e",
           "ich-doc-q5c")

    def setUp(self):
        catalog = {it["id"]: it for it in cc.load_catalogs()["ich"]}
        self.meta_real = cc.load_json(cc.META_FILE)["items"]
        self.items = [catalog[i] for i in (self.Q1,) + self.OLD]
        self.pages = {}
        for it in self.items:
            url = self.meta_real[cc.meta_key("ich", it["id"])]["page_url"]
            if it["id"] == self.Q1:
                self.pages[url] = Q1_PAGE
            else:
                d = date.fromisoformat(it["published_date"])
                adopted = f"{d.day} {d.strftime('%B')} {d.year}"
                self.pages[url] = old_page(cc.version_token(it), adopted,
                                           superseded=it["id"] != "ich-doc-q5c")
        urls = {u for u in self.pages}
        self.health = {"checked_at": "2026-12-20T02:43:00+00:00",
                       "urls": {it[f]: {"status": "ok"} for it in self.items
                                for f in ("official_url", "pdf_url") if it.get(f)}}
        self.assertTrue(urls)

    def run_with(self, meta):
        catalogs = {src: [] for src in cc.GUIDELINE_SOURCES}
        catalogs["ich"] = [dict(it) for it in self.items]
        fetchers = {"fda_rows": lambda: [], "eu_gmp": lambda: {}, "pics": lambda: {},
                    "ich_pages": lambda urls: {u: cc.parse_ich_page(self.pages[u]) for u in urls}}
        return cc.run(run_date=RUN, catalogs=catalogs, meta=meta, health=self.health,
                      fetchers=fetchers)

    def test_live_data_marks_the_family_superseded_by_q1(self):
        q1 = self.meta_real[cc.meta_key("ich", self.Q1)]
        self.assertEqual(q1["status"], "current")
        self.assertEqual(next(it for it in self.items if it["id"] == self.Q1)["published_date"],
                         "2026-11-17")
        for old in self.OLD:
            with self.subTest(old=old):
                entry = self.meta_real[cc.meta_key("ich", old)]
                self.assertEqual(entry["status"], "superseded")
                self.assertEqual(entry["superseded_by"], cc.meta_key("ich", self.Q1))

    def test_weekly_check_passes_on_live_data(self):
        meta = {k: dict(v) for k, v in self.meta_real.items()}
        report = self.run_with(meta)
        self.assertEqual(report["findings"], [])

    def test_weekly_check_catches_each_member_left_current(self):
        for old in self.OLD:
            with self.subTest(old=old):
                meta = {k: dict(v) for k, v in self.meta_real.items()}
                entry = meta[cc.meta_key("ich", old)]
                entry["status"] = "current"
                entry.pop("superseded_by", None)
                entry.pop("basis", None)
                report = self.run_with(meta)
                self.assertEqual([f["id"] for f in report["findings"]], [old])
