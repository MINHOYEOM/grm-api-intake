"""[2026-12-25] EU·MHRA 부적합 문서 — 결함별로 담기, 기관이 적은 개수, 적용·되돌리기 도구. 네트워크 없음."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import backfill_ncr_split as tool  # noqa: E402
import findings_docs_refresh as fdr  # noqa: E402
import findings_extractors as fe  # noqa: E402
import findings_supabase_append as fsa  # noqa: E402
import grm_common  # noqa: E402
import grm_findings as gf  # noqa: E402
import ncr_deficiencies as nd  # noqa: E402

NATURE = ("The inspection identified 1 critical and 2 major deficiencies. Critical deficiency: "
          "1) Batch records were falsified by the operators on site. Major deficiencies: "
          "1) Cleaning validation of shared equipment was not performed. "
          "2) Environmental monitoring data were not reviewed by QA.")
ACTION = "Suspension of the certificate."


def signal(nature=NATURE, items=True, source=nd.EU_SOURCE):
    raw = {"ncr_nature": nature, "ncr_action": ACTION, "ncr_additional": "Extra."}
    if items:
        raw.update(nd.raw_fields(nature))
    return {"raw_signal_id": "rawsig-1", "source": source, "source_kind": "gmp-non-compliance",
            "agency": "EMA", "document_id": "900001", "published_date": "2025-01-02", "firm_name": "Firm",
            "raw_json": json.dumps(raw), "row_json": "{}", "schema_version": gf.RAW_SIGNAL_SCHEMA_VERSION,
            "title": "NCR", "raw_sha256": "0" * 64, "extraction_status": "ok", "official_url": "https://example.org/x"}


class RuleTest(unittest.TestCase):
    def test_source_names_match(self):
        self.assertEqual(nd.EU_SOURCE, grm_common.SOURCE_EU_GMP_NCR)
        self.assertEqual(fdr.WHOLE_DOCUMENT_SOURCES,
                         {grm_common.SOURCE_EU_GMP_NCR, grm_common.SOURCE_MHRA_GMP_NCR})

    def test_split_when_numbered_lines_match_stated_count(self):
        items = nd.raw_fields(NATURE)["ncr_items"]
        self.assertEqual([i["no"] for i in items], [1, 2, 3])
        self.assertEqual(nd.count_label(nd.stated_counts(NATURE)), "중대 1 · 주요 2")

    def test_no_split_when_count_differs(self):
        self.assertEqual(nd.raw_fields(NATURE.replace("2 major", "3 major")), {})
        self.assertEqual(nd.raw_fields("Several deficiencies were found."), {})

    def test_extractor_one_finding_per_item(self):
        for source in (grm_common.SOURCE_EU_GMP_NCR, grm_common.SOURCE_MHRA_GMP_NCR):
            got = fe.findings_from_raw_signal(signal(source=source))
            # MHRA 는 원문 문장을 공개 글로 싣지 않는다 — 나누지 않고 문서당 한 건(2026-12-29)
            self.assertEqual(len(got), 1 if source == grm_common.SOURCE_MHRA_GMP_NCR else 3, source)
            self.assertTrue(all(ACTION not in f["finding_text"] for f in got))
            self.assertEqual([e for f in got for e in gf.validate_finding(f)], [])

    def test_stored_documents_without_items_stay_one_row(self):
        got = fe.findings_from_raw_signal(signal(items=False))
        self.assertEqual(len(got), 1)
        self.assertIn(ACTION, got[0]["finding_text"])

    def test_items_that_do_not_match_text_are_ignored(self):
        s = signal()
        raw = json.loads(s["raw_json"])
        raw["ncr_items"][1]["text"] = "something else entirely here"
        s["raw_json"] = json.dumps(raw)
        self.assertEqual(len(fe.findings_from_raw_signal(s)), 1)

    def test_refetched_stored_document_does_not_gain_rows(self):
        s = signal()
        found = fe.findings_from_raw_signal(s)
        for status, want in (("duplicate", 0), ("inserted", 3)):
            sent = []

            def batch(_url, _key, rows, *a, **k):
                sent.extend(rows)
                return len(rows), 0, False, []
            result = fsa.SupabaseRawSignalAppendResult(status, raw_signal_id="rawsig-1")
            with mock.patch.object(fsa, "_append_findings_batch", side_effect=batch), \
                    mock.patch.object(fsa, "_append_raw_signal", return_value=result):
                fsa._append_raw_signal_with_findings("https://x.supabase.co", "k", s, found)
            self.assertEqual(len(sent), want, status)


class SpecTest(unittest.TestCase):
    SPEC = nd.load_spec()

    def test_scope(self):
        split = [e for e in self.SPEC.values() if e["action"] == "split"]
        self.assertEqual((len(split), sum(len(e["pieces"]) for e in split)), (34, 220))   # MHRA 3건(9줄)은 원문 문장이라 뺐다(2026-12-29)
        kept = {e["document_id"] for e in self.SPEC.values() if e["action"] == "keep"}
        self.assertLessEqual({"57137", "177178"}, kept)      # 나열이 안 맞는 문서 · 이름만 바꾼 재게시

    def test_every_piece_is_usable(self):
        for e in self.SPEC.values():
            for p in e.get("pieces") or []:
                self.assertIn(p["category_code"], gf.CATEGORY_BY_CODE)
                self.assertTrue(p["text"].strip() and p["text_ko"].strip())
                self.assertRegex(p["text_ko"], "[가-힣]")
                self.assertEqual(p["end"] - p["start"], len(p["text"]))


class FakeStore:
    def __init__(self, raw_signal, old):
        self.raw, self.rows, self.writes = raw_signal, {old["finding_id"]: old}, 0
        self.refuse = False

    def raw_signal(self, rid):
        return self.raw

    def findings(self, rid):
        return [dict(r) for r in self.rows.values()]

    def insert(self, rows):
        self.writes += 1
        for r in rows:
            self.rows.setdefault(r["finding_id"], {**r, "scope_status": "ok"})

    def supersede(self, items):
        self.writes += 1
        if self.refuse:
            raise RuntimeError("숨기기 건너뜀")
        for it in items:
            assert any(self.rows[b]["scope_status"] == "ok" for b in it["superseded_by"])
            self.rows[it["finding_id"]]["scope_status"] = "superseded"

    def unsupersede(self, ids):
        self.writes += 1
        for i in ids:
            self.rows[i]["scope_status"] = "ok"


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.sig = signal(items=False)
        old = fe.findings_from_raw_signal(self.sig)[0]
        items = nd.raw_fields(NATURE)["ncr_items"]
        ko = ["배치 기록을 작업자가 거짓으로 적었다.", "공용 설비 세척 밸리데이션이 없었다.", "환경 모니터링을 검토하지 않았다."]
        old.update(finding_text_ko="중대 1건·주요 2건. " + " ".join(ko) + " 조치: 정지.", translation_method="llm_assisted",
                   scope_status="ok", review_status="accepted")
        text = old["finding_text"]
        self.entry = {
            "document_id": "900001", "raw_signal_id": "rawsig-1", "finding_id": old["finding_id"], "action": "split",
            "nature_md5": nd.md5(nd.compact(NATURE)), "finding_text_md5": nd.md5(text),
            "finding_text_ko_md5": nd.md5(old["finding_text_ko"]),
            "pieces": [{**i, "category_code": "other", "text_ko": k} for i, k in zip(items, ko)],
            "rest": nd.remainder(text, [(i["start"], i["end"]) for i in items]),
            "rest_ko": ["중대 1건·주요 2건.", "조치: 정지."]}
        self.entry["pieces"][0]["category_code"] = sorted(gf.CATEGORY_BY_CODE)[0]
        for p in self.entry["pieces"][1:]:
            p["category_code"] = sorted(gf.CATEGORY_BY_CODE)[1]
        self.store = FakeStore(self.sig, old)
        self.old_id = old["finding_id"]

    def go(self, mode, entry=None, noted=True, today=date(2026, 12, 25)):
        return tool.run([entry or self.entry], self.store, mode=mode, today=today, noted=lambda _d: noted)

    def visible(self):
        return [r["finding_id"] for r in self.store.rows.values() if r["scope_status"] == "ok"]

    def test_preview_writes_nothing(self):
        rep = self.go("preview")
        self.assertEqual((rep["new_rows"], rep["blocked"], self.store.writes), (3, 0, 0))

    def test_apply_rollback_apply_never_deletes(self):
        self.assertEqual(self.go("apply")["written_rows"], 3)
        self.assertEqual(len(self.visible()), 3)
        self.assertNotIn(self.old_id, self.visible())
        self.assertEqual(self.go("apply")["done"], 1)
        self.go("rollback")
        self.assertEqual(self.visible(), [self.old_id])
        self.assertEqual(self.go("rollback")["done"], 1)
        self.go("apply")
        self.assertEqual(len(self.visible()), 3)
        self.assertEqual(len(self.store.rows), 4)            # 네 줄 모두 남아 있다

    def test_failed_hide_is_reported_and_rollback_recovers(self):
        self.store.refuse = True
        self.assertEqual(self.go("apply")["failed"], 1)
        self.store.refuse = False
        self.go("rollback")
        self.assertEqual(self.visible(), [self.old_id])

    def test_blocks(self):
        lost = copy.deepcopy(self.entry)
        lost["rest"] = lost["rest"][:-1]
        cases = [("사라지는", lost, {}), ("알림 창", self.entry, {"today": date(2025, 1, 10)}),
                 ("화면 자료", self.entry, {"noted": False})]
        for word, entry, kw in cases:
            rep = self.go("apply", entry, **kw)
            self.assertEqual(rep["blocked"], 1, word)
            self.assertIn(word, " ".join(rep["items"][0]["why"]))
        self.store.rows[self.old_id]["finding_text_ko"] += " 고침"
        self.assertIn("번역이", " ".join(self.go("apply")["items"][0]["why"]))
        self.assertEqual(self.store.writes, 0)


class NotesAndScreenTest(unittest.TestCase):
    def rows(self):
        return [{"document_id": "900001", "raw_signal_id": "rawsig-1", "source": nd.EU_SOURCE, "ncr_nature": NATURE,
                 "ncr_action": ACTION, "ncr_additional": "Extra.", "ncr_items": nd.raw_fields(NATURE)["ncr_items"]}]

    def docs(self, n):
        return {"documents": [{"document_id": "900001", "source": nd.EU_SOURCE, "findings": [{}] * n},
                              {"document_id": "900001", "source": "FDA 483", "findings": [{}] * n}]}

    def write(self, folder):
        path = Path(folder) / "n.json"
        self.assertEqual(fdr.write_ncr_notes(path, self.rows(), "2026-12-25"), 1)
        return path

    def test_notes_reach_the_document_and_only_that_source(self):
        import render
        with tempfile.TemporaryDirectory() as d:
            path = self.write(d)
            data = self.docs(3)
            self.assertEqual(render.attach_ncr_notes(data, path), {"900001": {"ko": "중대 1 · 주요 2", "en": "1 critical, 2 major"}})
            eu, fda = data["documents"]
            self.assertIn(ACTION, " ".join(eu["ncr_rest"]["en"]))
            self.assertNotIn("stated_label", fda)
            one = self.docs(1)
            render.attach_ncr_notes(one, path)
            self.assertNotIn("ncr_rest", one["documents"][0])      # 한 줄 문서는 그 줄에 이미 다 있다

    def test_committed_file_loads(self):
        obj = json.loads((ROOT / "web/data/ncr_doc_notes.json").read_text(encoding="utf-8"))
        self.assertEqual(obj["schema_version"], nd.NOTES_SCHEMA_VERSION)

    def test_empty_file_changes_nothing(self):
        import render
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "n.json"
            p.write_text(json.dumps({"schema_version": nd.NOTES_SCHEMA_VERSION, "documents": {}}), encoding="utf-8")
            data = self.docs(3)
            before = copy.deepcopy(data)
            self.assertEqual(render.attach_ncr_notes(data, p), {})
            self.assertEqual(data, before)

    def test_whole_document_sources_keep_single_finding_pages(self):
        from collections import Counter
        docs = [{"source": src, "agency": ag, "slug": f"{ag}{n}", "findings": [{}] * n}
                for src, ag in ((nd.EU_SOURCE, "EMA"), ("FDA 483", "FDA")) for n in (1, 9)]
        kept = fdr.apply_thickness_gate(docs, min_findings=3, reject=Counter())
        self.assertEqual({d["slug"] for d in kept}, {"EMA1", "EMA9", "FDA9"})

    @unittest.skipUnless(shutil.which("node"), "Node.js 필요")
    def test_search_head_label(self):
        js = (ROOT / "web/assets/findings.js").read_text(encoding="utf-8")
        body = js[js.index("  var _STATED = null;"):js.index("  function buildDocHead(rows) {")]
        code = ('var cfg={getAttribute:function(){return \'{"1":"중대 1"}\';}};' + body +
                'console.log(JSON.stringify([statedLabel({source:"MHRA GMP NCR",document_id:"1"}),'
                'statedLabel({source:"FDA 483",document_id:"1"}),statedLabel({source:"MHRA GMP NCR",document_id:"2"})]))')
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertEqual(json.loads(out), ["중대 1", "", ""])


class WorkflowTest(unittest.TestCase):
    def test_preview_default_and_main_only(self):
        wf = (ROOT / ".github/workflows/grm-ncr-split.yml").read_text(encoding="utf-8")
        self.assertIn("default: preview", wf)
        self.assertIn('!= "refs/heads/main"', wf)
        self.assertNotIn("schedule:", wf)


if __name__ == "__main__":
    unittest.main()
