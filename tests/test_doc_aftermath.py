"""[이 실사 뒤 2026-12-25 · 대표 승인] 483 문서 페이지 '이 실사 뒤' — 연결 조건·갱신 게이트·화면. 오프라인.

막는 것: 경과가 거꾸로 된 기록(서한 날짜가 실사보다 앞섬), 다른 법인의 서한(FEI 가 다르거나 이름만 같은 업체),
같은 서한 두 번, 비공개 서한, 211 표가 없을 때 깨지는 것, 읽기 실패·급감 때 파일이 바뀌는 것, 자료가 없을 때 '없음'.
"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "web"):
    sys.path.insert(0, str(p))
import doc_aftermath as page  # noqa: E402
import doc_aftermath_refresh as rf  # noqa: E402
import grm_i18n  # noqa: E402

WL = "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/"
URL = WL + "acme-1-08012026"
URL2 = WL + "acme-2-09012026"
FEI = "3001234567"
HEAD = (f"The U.S. Food and Drug Administration inspected your drug manufacturing facility, Acme, FEI {FEI}, "
        "at 1 Road, from February 26 to March 6, 2026. ")
ALERT = "On July 1, 2026, FDA placed your firm on Import Alert 66-40 on July 1, 2026. "
ROW = {"doc_id": "fda483-1", "fei": FEI, "occurred_on": "2026-03-06", "event_date": "2026-12-01", "verdict": "OAI"}
DOCS = {"fda483-1": {"document_id": "fda483-1", "firm_key": "acme pharma", "source": "FDA 483"}}


def _raw(body=HEAD, day="08/01/2026", url=URL):
    return {"wl_body_full": body, "letter_date": day, "url": url}


def _pair(raw, basis="fei_date", **kw):
    return {"doc_id": "fda483-1", "fei": FEI, "occurred_on": "2026-03-06", "verdict": "OAI", "basis": basis,
            "inspected_on": "2026-03-06", "letter_date": "", "wl_fei": FEI if basis == "fei_date" else "", "raw": raw, **kw}


def _build(letters=(), pairs=(), public=None, wl_key=None, row=None):
    raws = [w for w in letters] + [p["raw"] for p in pairs]
    public = {u.rstrip("/").split("/")[-1].lower() for u in (r["url"] for r in raws)} if public is None else public
    return rf.build(DOCS, [{**ROW, **(row or {})}], [{"fei": FEI, "raw": r} for r in letters], {}, list(pairs),
                    public, wl_key or {})


class LinkRuleTest(unittest.TestCase):
    def test_same_fei_and_same_inspection_is_linked_with_alert(self):
        got, todo = _build([_raw(HEAD + ALERT)])
        e = got["fda483-1"]
        self.assertEqual([(w["date"], w["link"]) for w in e["letters"]], [("2026-08-01", "fei")])
        self.assertEqual(e["letters"][0]["import_alerts"], [{"no": "66-40", "date": "2026-07-01"}])
        self.assertEqual((todo, page.problems({"schema_version": 1, "docs": got})), ([], []))

    def test_letter_before_inspection_is_not_linked(self):
        # 서한 날짜가 실사 종료일보다 앞서면 경과가 거꾸로다 — FEI 경로도 211 경로도 싣지 않는다.
        got, _ = _build([_raw(day="02/01/2026")])
        self.assertNotIn("fda483-1", {k for k, v in got.items() if v["letters"]})
        got, todo = _build(pairs=[_pair(_raw(day="02/01/2026"))])
        self.assertEqual(got["fda483-1"]["letters"], [])
        self.assertTrue(any("앞섬" in t for t in todo))

    def test_other_legal_entity_is_not_linked(self):
        # FEI 가 다른 서한: FEI 경로는 본문 FEI 를 직접 읽어 버리고, 211 fei_date 쌍도 FEI 가 다르면 버린다.
        other = _raw(HEAD.replace(FEI, "3009999999"))
        got, _ = _build([other])
        self.assertEqual(got["fda483-1"]["letters"], [])
        got, todo = _build(pairs=[_pair(other, wl_fei="3009999999")])
        self.assertEqual(got["fda483-1"]["letters"], [])
        self.assertTrue(any("FEI 가 다름" in t for t in todo))
        # 이름으로만 이은 쌍: 우리 공개 문서의 업체 키가 다르면(다른 법인) 싣지 않고, 같으면 싣는다.
        name = _raw("Acme Pharma GmbH. You failed to ... ", url=URL2, day="09/01/2026")
        got, _ = _build(pairs=[_pair(name, basis="date_name")], wl_key={"acme-2-09012026": "acme pharma gmbh"})
        self.assertEqual(got["fda483-1"]["letters"], [])
        got, _ = _build(pairs=[_pair(name, basis="date_name")], wl_key={"acme-2-09012026": "acme-pharma"})
        self.assertEqual([(w["url"], w["link"], w["fei"]) for w in got["fda483-1"]["letters"]], [(URL2, "name", "")])

    def test_other_inspection_in_211_table_is_not_linked(self):
        got, todo = _build(pairs=[_pair(_raw(), inspected_on="2023-03-17")])
        self.assertEqual(got["fda483-1"]["letters"], [])
        self.assertTrue(todo)

    def test_same_letter_from_both_sources_appears_once(self):
        got, _ = _build([_raw()], pairs=[_pair(_raw())])
        self.assertEqual(len(got["fda483-1"]["letters"]), 1)

    def test_non_public_letter_is_dropped(self):
        got, _ = _build([_raw()], pairs=[_pair(_raw(url=URL2, day="09/01/2026"))], public=set())
        self.assertEqual(got["fda483-1"]["letters"], [])

    def test_non_public_483_gets_nothing(self):
        got, _ = _build(pairs=[_pair(_raw(), doc_id="fda483-9")], row={"doc_id": "fda483-9"})
        self.assertEqual(got, {})

    def test_no_verdict_and_no_letter_makes_no_entry(self):
        got, _ = _build(row={"verdict": ""})
        self.assertEqual(got, {})


class ProblemsTest(unittest.TestCase):
    def _data(self, **letter):
        w = {"fei": FEI, "inspection_end": "2026-03-06", "date": "2026-08-01", "url": URL, "import_alerts": [],
             "link": "fei", **letter}
        return {"schema_version": 1, "docs": {"fda483-1": {"fei": FEI, "inspection_end": "2026-03-06", "verdict": "OAI",
                                                           "letters": [w]}}}

    def test_checks(self):
        self.assertEqual(page.problems(self._data()), [])
        for bad, word in (({"date": "2026-01-01"}, "앞섬"), ({"fei": "3009999999"}, "다른 법인"),
                          ({"link": ""}, "근거"), ({"import_alerts": [{"no": "66-40", "date": "2026-09-01"}]}, "사이"),
                          ({"inspection_end": "2025-01-01"}, "실사 종료일")):
            errs = page.problems(self._data(**bad))
            self.assertTrue(any(word in e for e in errs), (bad, errs))
        twice = self._data()
        twice["docs"]["fda483-1"]["letters"] *= 2
        self.assertTrue(any("두 번" in e for e in page.problems(twice)))

    def test_live_file_is_clean_and_points_at_public_483(self):
        data = page.load_checked()
        docs = json.loads((ROOT / "web" / "data" / "findings_docs.json").read_text(encoding="utf-8"))["documents"]
        public = {d["document_id"] for d in docs if d.get("source") == "FDA 483"}
        self.assertTrue(set(data["docs"]) <= public)


class RefreshRunTest(unittest.TestCase):
    class _Http:
        def __init__(self, missing_table=True, fail=False):
            self.missing, self.fail = missing_table, fail

        def get(self, url, params, headers, timeout):
            table = url.rsplit("/", 1)[-1]
            if self.fail:
                return _Resp(500, [])
            if table == rf.LINK_TABLE:
                return _Resp(404, []) if self.missing else _Resp(200, [])
            if table == "firm_event" and params.get("event_kind") == "eq.fda_483":
                return _Resp(200, [ROW])
            if table == "firm_event" and params.get("event_kind") == "eq.fda_warning_letter":
                return _Resp(200, [{"fei": FEI, "source_ref": "r1", "doc_id": "wl1"}])
            if table == "raw_signals":
                return _Resp(200, [{"raw_signal_id": "r1", "raw_json": json.dumps(_raw())}])
            if table == "findings":
                return _Resp(200, [{"document_id": "wl1"}])
            return _Resp(200, [])

    def _run(self, http, old=None):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        tmp = Path(td.name)
        out, docs, conf = tmp / "a.json", tmp / "d.json", tmp / "c.json"
        docs.write_text(json.dumps({"documents": [{**DOCS["fda483-1"], "evidence_url": "x"}]}), encoding="utf-8")
        conf.write_text(json.dumps({"schema_version": 1, "confirmed": {}, "cards": {}}), encoding="utf-8")
        if old is not None:
            out.write_text(json.dumps(old), encoding="utf-8")
        before = out.read_text(encoding="utf-8") if out.exists() else None
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = rf.main(["--supabase-url", "https://x.supabase.co", "--service-role-key", "k", "--docs", str(docs),
                            "--confirmed", str(conf), "--out", str(out)], http=http)
        return code, before, (out.read_text(encoding="utf-8") if out.exists() else None)

    def test_missing_211_table_still_builds_from_fei_letters(self):
        code, _, after = self._run(self._Http(missing_table=True))
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(after)["docs"]["fda483-1"]["letters"]), 1)
        self.assertEqual(self._run(self._Http(missing_table=False), json.loads(after))[0], rf.EXIT_NO_CHANGE)

    def test_read_failure_keeps_the_old_file(self):
        old = {"schema_version": 1, "docs": {}}
        code, before, after = self._run(self._Http(fail=True), old)
        self.assertEqual((code, after), (rf.EXIT_READ_FAIL, before))

    def test_big_drop_keeps_the_old_file(self):
        e = {"fei": FEI, "inspection_end": "2026-03-06", "verdict": "VAI", "letters": []}
        old = {"schema_version": 1, "docs": {f"fda483-{i}": e for i in range(2, 12)}}
        code, before, after = self._run(self._Http(), old)
        self.assertEqual((code, after), (rf.EXIT_GATE, before))

    def test_workflow_runs_it_after_docs_and_before_freeze(self):
        wf = (ROOT / ".github" / "workflows" / "grm-findings-docs.yml").read_text(encoding="utf-8")
        self.assertLess(wf.index("findings_docs_refresh.py"), wf.index("doc_aftermath_refresh.py"))
        self.assertLess(wf.index("doc_aftermath_refresh.py"), wf.index("name: Freeze renderer-produced goldens"))
        self.assertIn('"$DOC_AFTERMATH_PATH" web/tests/golden', wf)
        self.assertIn("steps.aftermath.outputs.warn == 'true'", wf)
        # [12-25 대장] 한 번에 20% 넘게 늘면 자동 합침하지 않는다 — CI 디스패치·머지 둘 다 그 출력을 본다.
        self.assertIn('echo "review=true"', wf)
        self.assertEqual(wf.count("steps.aftermath.outputs.review != 'true'"), 2)
        self.assertIn("steps.aftermath.outputs.review == 'true')", wf)


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class ScreenTest(unittest.TestCase):
    ENTRY = {"fei": FEI, "inspection_end": "2026-03-06", "verdict": "OAI",
             "letters": [{"fei": FEI, "inspection_end": "2026-03-06", "date": "2026-08-01", "url": URL, "link": "fei",
                          "import_alerts": [{"no": "66-40", "date": "2026-07-01"}, {"no": "99-32", "date": "2026-07-02"}]}]}

    def _rows(self, tr, entry=None):
        return page.rows(entry or self.ENTRY, tr, letter_href=lambda u: "findings/doc/wl1/",
                         alert_href=lambda no: f"findings/import-alerts/?alert={no}" if no == "66-40" else "")

    def test_rows_in_date_order_both_languages_without_483_publication(self):
        for lang in ("ko", "en"):
            tr = grm_i18n.Translator(lang)
            r = self._rows(tr)
            self.assertEqual([x["date"] for x in r], sorted(x["date"] for x in r))
            self.assertEqual(len(r), 4)                   # 실사 · 경보 2 · 서한 (483 자신의 공개 줄 없음)
            self.assertEqual(r[1]["href"], "findings/import-alerts/?alert=66-40")
            self.assertEqual(r[2]["href"], "")            # 목록에 없는 경보 번호는 잇지 않는다
            self.assertEqual(r[-1]["href"], "findings/doc/wl1/")
        self.assertEqual(self._rows(grm_i18n.Translator("en"))[0]["label"], "FDA inspection · OAI Official action")
        only = self._rows(grm_i18n.Translator("ko"), {**self.ENTRY, "verdict": "VAI", "letters": []})
        self.assertEqual([(x["sub"], x["label"]) for x in only], [("실사 종료", "FDA 실사 · 판정 VAI 경미")])

    def test_template_block_and_no_absence_claim(self):
        import render
        env = render._make_env()
        doc = {"document_id": "fda483-1", "slug": "fda483-1", "agency": "FDA", "source": "FDA 483",
               "firm_name": "Acme", "firm_key": "acme", "published_date": "2026-12-01", "inspection_date": "2026-03-06",
               "evidence_url": "https://www.fda.gov/x", "categories": [],
               "findings": [{"finding_id": "f1", "text_ko": "지적", "category_label_ko": ""}]}
        kw = dict(page_title="t", rel_root="../../../", nav_active="findings", latest_slug="x", description="d",
                  canonical="c", json_ld="", doc=doc, agency_labels={"FDA": "미국 FDA"}, source_label="FDA 483",
                  inspector_line="", related_categories=[], finding_bodies=[], firm_page_slug=None,
                  same_firm=[{"slug": "wl1", "published_date": "2026-08-01", "agency": "FDA", "count": 3,
                              "kind": "FDA 경고서한", "dated": "published"}])
        tr = grm_i18n.Translator("ko")
        h = env.get_template("findings_doc.html").render(aftermath_rows=self._rows(tr), **kw)
        block = h[h.index('class="fd-after"'):h.index("</section>", h.index('class="fd-after"'))]
        self.assertIn("이 실사 뒤", block)
        self.assertIn('href="../../../findings/import-alerts/?alert=66-40"', block)
        self.assertIn('href="../../../findings/doc/wl1/"', block)
        self.assertIn(">FDA 경고서한</a> · 2026-08-01 공개 · 지적 3건", h)
        # [내용부터 2026-12-28 · 대표 승인] 칸은 지적 뒤, 머리의 바로가기가 그 칸을 가리킨다.
        self.assertLess(h.rindex('class="fd-item"'), h.index('class="fd-after"'))
        self.assertLess(h.index('<a href="#after">이 실사 뒤</a>'), h.index('class="fd-item"'))
        self.assertIn('<section class="fd-after" id="after"', h)
        empty = env.get_template("findings_doc.html").render(aftermath_rows=[], **kw)
        self.assertNotIn("fd-after", empty.replace(".fd-after", ""))
        self.assertNotIn("이 실사 뒤", empty)


if __name__ == "__main__":
    unittest.main()
