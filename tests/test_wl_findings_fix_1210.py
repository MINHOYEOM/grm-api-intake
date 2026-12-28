#!/usr/bin/env python3
"""WL findings 후속 도구(2026-12-10) — wl_reextract(추출기 수리분 재추출) · findings_exclude(지적 아님 183).

오프라인 — DB·네트워크 없음. 쓰기 경로는 가짜 함수로 대신한다.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import findings_exclude as fx
import findings_extractors as fe
import grm_findings as gf
import raw_body_followup as rbf
import wl_reextract as wr

ROOT = Path(__file__).resolve().parents[1]


def _signal(rid: str, body: str) -> dict:
    """warning_letter_excerpt 골든 fixture 를 틀로 실제 검증을 통과하는 raw_signal 을 만든다."""
    fx_in = json.loads((ROOT / "tests" / "golden" / "warning_letter_excerpt.input.json")
                       .read_text(encoding="utf-8"))
    raw = dict(fx_in["raw"], wl_body_full=body, wl_body_excerpt="")
    row = dict(fx_in["row"])
    sig = gf.raw_signal_from_row(row, raw)
    sig["raw_signal_id"] = rid
    sig["document_id"] = "doc-" + rid
    return sig


EXELA = ("The violations include, for example: 1. Your firm failed to investigate (21 CFR 211.192). "
         "In response to this letter, provide: a plan with these and other remediations 2. Your firm failed to "
         "ensure complete laboratory data (21 CFR 211.194(a)). Sincerely, X")
IOTECH = ("Your website claims: \"rinse inactivates virus. Conclusion: The spread is a concern.\" "
          "The violations include: 1. Your products are unapproved new drugs under section 505(a). "
          "2. Your products are misbranded under section 502(ee). Sincerely, X")
BIMO = ("You failed to follow the investigational plan [21 CFR 312.60]. Examples of this failure include, but are "
        "not limited to, the following: 1. Subject (b)(6) was enrolled on (b)(6) . However, this subject was "
        "already enrolled in Protocol (b)(4) . 2. Subject (b)(6) was enrolled on (b)(6) . However, this subject "
        "was already enrolled in Protocol (b)(4) . 3. Subject (b)(6) . In your response you acknowledged it. Sincerely, X")
MEDIA = ("Your facility was registered with FDA as a manufacturer of over-the-counter (OTC) drug products. "
         "On May 28, 2024, the FDA sent an electronic request for records pursuant to section 704(a)(4) of the FD&C Act. "
         "This request went unanswered. It is a prohibited act under section 301(e) of the FD&C Act (21 U.S.C. 331(e)) "
         "to refuse to permit access to or copying of any record as required by section 704(a). "
         "Conclusion When an owner delays an inspection, the drugs may be deemed adulterated under section 501(j). "
         "Until FDA is able to confirm compliance with CGMP, we may withhold approval. Sincerely, X")
PLAIN = ("The violations include: 1. Your firm failed to clean (21 CFR 211.67). "
         "2. Your firm failed to test (21 CFR 211.165). Sincerely, X")


class LegacyToggleTest(unittest.TestCase):
    def test_legacy_context_restores_current_extractor(self) -> None:
        before = (fe._wl_numbered_anchors, fe._WL_FOOTER_MARKERS_RE, fe._wl_example_list_flags)
        with wr.legacy_1210():
            self.assertIsNot(fe._wl_numbered_anchors, before[0])
        self.assertEqual((fe._wl_numbered_anchors, fe._WL_FOOTER_MARKERS_RE, fe._wl_example_list_flags), before)

    def test_each_fix_is_attributed(self) -> None:
        for body, cause in ((EXELA, "numbered"), (IOTECH, "footer"), (BIMO, "example")):
            current, legacy, causes = wr.diff_causes(_signal("r", body))
            self.assertNotEqual(current, legacy, cause)
            self.assertIn(cause, causes)

    def test_unaffected_letter_is_not_a_target(self) -> None:
        self.assertEqual(wr.diff_causes(_signal("r", PLAIN))[2], [])


class SelectAndRunTest(unittest.TestCase):
    def test_only_changed_documents_reach_followup(self) -> None:
        rows = [_signal("a", EXELA), _signal("b", PLAIN), _signal("c", IOTECH)]
        seen = {}

        def fake_followup(base, key, pairs, **kw):
            seen["pairs"] = pairs
            seen["kw"] = kw
            return ({"pending_insert": 3, "findings": {"stale": 1}, "supersede_due": 0,
                     "per_row": [{"raw_signal_id": "a", "insert": 2, "stale_ids": ["x"]}]}, {})

        report = wr.run(rows, base_url="u", service_key="k", dry_run=True, supersede=False,
                        changed_by="t", followup_fn=fake_followup)
        self.assertEqual([n["raw_signal_id"] for _o, n in seen["pairs"]], ["a", "c"])
        self.assertTrue(all(o["raw_json"] == "{}" for o, _n in seen["pairs"]), "옛 판은 비워 넘긴다(본문 변경 없음)")
        self.assertTrue(seen["kw"]["dry_run"])
        self.assertEqual(report["scan"]["changed"], 2)
        self.assertEqual(report["pending_insert"], 3)
        self.assertEqual(report["per_doc"][0]["causes"], ["numbered"])

    def test_force_takes_named_letters_without_extractor_diff(self) -> None:
        # [12-14] 옛 적재가 맺음말 조각만 남긴 서한(Media Networks·Hirudin)은 #2184 전후 추출이 같아
        # 차이 필터에 안 걸린다. force 는 지정 문서를 그대로 다시 쪼갠다.
        rows = [_signal("m", MEDIA)]
        targets, scan = wr.select_targets(rows)
        self.assertEqual(targets, [])
        targets, scan = wr.select_targets(rows, force=True)
        self.assertEqual([t["raw_signal_id"] for t in targets], ["m"])
        self.assertEqual(scan["by_cause"], {"forced": 1})
        texts = wr._texts(rows[0])
        self.assertEqual(len(texts), 1)
        self.assertIn("section 704(a)(4)", texts[0])
        self.assertIn("301(e)", texts[0])
        self.assertNotIn("Until FDA is able to confirm", texts[0], "Conclusion 뒤 맺음말은 새 행에 안 든다")

    def test_force_requires_doc_ids(self) -> None:
        import contextlib, io, os
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(wr.main(["--force"]), 2)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_followup_dry_run_counts_new_items_without_writing(self) -> None:
        live = [{"finding_id": "old", "raw_signal_id": "a", "finding_text": "merged blob", "scope_status": "ok",
                 "review_status": "accepted", "finding_text_ko": "x", "finding_language": "EN"}]

        def no_write(*_a, **_k):
            raise AssertionError("dry-run must not write")

        import raw_body_followup as rbf
        summary, _ = rbf.followup("u", "k", [(dict(_signal("a", EXELA), raw_json={}), _signal("a", EXELA))],
                                  dry_run=True, get_rows=lambda *a: live, append_fn=no_write, supersede=True)
        self.assertEqual(summary["pending_insert"], 2)
        self.assertEqual(summary["findings"]["stale"], 1)
        self.assertEqual(summary["supersede_due"], 0)   # 새 글이 아직 DB 에 없다 → 숨기지 않는다


class InsertIdsTest(unittest.TestCase):
    """승인받은 finding_id 만 넣는다. 명단이 어긋나면 하나도 쓰지 않는다."""

    def _run(self, insert_ids, dry_run=False):
        text = "Violations 1. Your firm failed to test (21 CFR 211.165(a)). 2. Your firm failed to record (21 CFR 211.188). Unapproved New Drug Violations “A” is an unapproved new drug under section 505(a)."
        row = _signal("r1", text)
        self.ids = [f["finding_id"] for f in fe.findings_from_raw_signal(row)]
        self.assertEqual(len(self.ids), 3)
        written: list[str] = []

        def append(_base, _key, rows):
            written.extend(r["finding_id"] for r in rows)
            return len(rows), 0, False, []

        def followup(base, key, pairs, **kw):
            return rbf.followup(base, key, pairs, get_rows=lambda *_a, **_k: [], append_fn=append, **kw)
        report = wr.run([row], base_url="u", service_key="k", dry_run=dry_run, supersede=False, changed_by="t",
                        followup_fn=followup, force=True, insert_ids=insert_ids(self.ids))
        return report, written

    def test_only_the_approved_finding_is_written(self) -> None:
        report, written = self._run(lambda ids: ids[1:2])
        self.assertEqual(written, self.ids[1:2])
        self.assertEqual((report["inserted"], report["pending_insert"], report["insert_refused"]), (1, 0, []))

    def test_one_unknown_id_stops_every_write(self) -> None:
        bad = "finding-" + "0" * 24
        report, written = self._run(lambda ids: [ids[0], bad])
        self.assertEqual((written, report["insert_refused"], report["dry_run"]), ([], [bad], True))
        self.assertIn(bad, wr._markdown(report))

    def test_preview_writes_nothing_and_no_list_keeps_the_old_behavior(self) -> None:
        report, written = self._run(lambda ids: ids[:1], dry_run=True)
        self.assertEqual((written, report["pending_insert"]), ([], 1))
        self.assertEqual(self._run(lambda ids: [])[1], self.ids)

    def test_workflow_passes_the_list_through_env(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "grm-wl-findings-fix.yml").read_text(encoding="utf-8")
        self.assertIn("INSERT_IDS: ${{ inputs.insert_ids }}", wf)
        self.assertIn('[[ -n "$INSERT_IDS" ]] && args+=(--insert-ids "$INSERT_IDS")', wf)


class ExcludeToolTest(unittest.TestCase):
    ITEMS = [{"finding_id": "finding-a", "expected_raw_signal_id": "r1", "reason": "footnote_after_signature"},
             {"finding_id": "finding-b", "expected_raw_signal_id": "r2", "reason": "footnote_after_signature"},
             {"finding_id": "finding-c", "expected_raw_signal_id": "r3", "reason": "footnote_after_signature"}]

    def _rows(self):
        return [{"finding_id": "finding-a", "raw_signal_id": "r1", "scope_status": "ok", "review_status": "accepted"},
                {"finding_id": "finding-b", "raw_signal_id": "r2", "scope_status": "ok", "review_status": "accepted"},
                {"finding_id": "finding-c", "raw_signal_id": "r3", "scope_status": "superseded", "review_status": "accepted"}]

    def _siblings(self):
        return self._rows() + [
            {"finding_id": "v1", "raw_signal_id": "r1", "scope_status": "ok", "review_status": "accepted"},
            {"finding_id": "rj", "raw_signal_id": "r2", "scope_status": "ok", "review_status": "rejected"}]

    def test_preview_mirrors_db_conditions(self) -> None:
        out = {r["finding_id"]: r["outcome"] for r in fx.preview(self.ITEMS, self._rows(), self._siblings())}
        self.assertEqual(out, {"finding-a": "exclude", "finding-b": "skip:no_other_public_row",
                               "finding-c": "skip:not_ok:superseded"})

    def test_preview_run_never_calls_rpc(self) -> None:
        calls = []
        responses = iter([self._rows(), self._siblings()])
        report = fx.run(self.ITEMS, apply=False, get_fn=lambda p: next(responses), rpc_fn=lambda its: calls.append(its))
        self.assertEqual(calls, [])
        self.assertEqual((report["would_exclude"], report["would_skip"]), (1, 2))

    def test_apply_sends_only_eligible_rows(self) -> None:
        sent = []
        responses = iter([self._rows(), self._siblings()])
        report = fx.run(self.ITEMS, apply=True, get_fn=lambda p: next(responses),
                        rpc_fn=lambda its: sent.append(its) or {"excluded": len(its), "skipped": []})
        self.assertEqual([it["finding_id"] for it in sent[0]], ["finding-a"])
        self.assertEqual(report["result"]["excluded"], 1)


class ExcludeAllowLastTest(unittest.TestCase):
    """195: 항목이 allow_last_public_row=true 를 명시할 때만 문서의 마지막 공개 행도 숨긴다(DB 함수와 같은 조건)."""

    def test_last_public_row_is_hidden_only_when_item_opts_in(self) -> None:
        rows = [{"finding_id": "finding-h", "raw_signal_id": "r9", "scope_status": "ok", "review_status": "accepted"},
                {"finding_id": "finding-i", "raw_signal_id": "r8", "scope_status": "ok", "review_status": "accepted"}]
        items = [{"finding_id": "finding-h", "expected_raw_signal_id": "r9", "reason": "x", "allow_last_public_row": True},
                 {"finding_id": "finding-i", "expected_raw_signal_id": "r8", "reason": "x"}]
        out = {r["finding_id"]: r["outcome"] for r in fx.preview(items, rows, rows)}
        self.assertEqual(out, {"finding-h": "exclude", "finding-i": "skip:no_other_public_row"})

    def test_rpc_payload_carries_the_flag(self) -> None:
        sent = []
        rows = [{"finding_id": "finding-h", "raw_signal_id": "r9", "scope_status": "ok", "review_status": "accepted"}]
        responses = iter([rows, rows])
        items = [{"finding_id": "finding-h", "expected_raw_signal_id": "r9", "reason": "x", "allow_last_public_row": True}]
        fx.run(items, apply=True, get_fn=lambda p: next(responses),
               rpc_fn=lambda its: sent.append(its) or {"excluded": len(its), "skipped": []})
        self.assertIs(sent[0][0]["allow_last_public_row"], True)


class HcNoDeficiencyListTest(unittest.TestCase):
    PATH = ROOT / "docs" / "findings_not_finding_2026-12-22.json"

    def test_list_is_valid_and_every_item_opts_in(self) -> None:
        items = fx.load_list(str(self.PATH))
        self.assertGreater(len(items), 0)
        self.assertEqual(len({it["finding_id"] for it in items}), len(items))
        self.assertEqual(len({it["document_id"] for it in items}), len(items))
        for it in items:
            self.assertTrue(it["expected_raw_signal_id"].startswith("rawsig-"))
            self.assertEqual(it["reason"], "no_deficiency_placeholder")
            self.assertIs(it["allow_last_public_row"], True)
        self.assertNotIn(b"\r\n", self.PATH.read_bytes())

    def test_195_is_opt_in_and_keeps_default_behavior(self) -> None:
        sql = (ROOT / "web" / "migrations" / "195_findings_exclude_allow_last.sql").read_text(encoding="utf-8")
        self.assertIn("if v_left = 0 and not v_allow_last then", sql)
        self.assertIn("coalesce((it->>'allow_last_public_row')::boolean, false)", sql)
        self.assertIn("'no_other_public_row'", sql)
        self.assertNotIn("delete from public.findings ", sql.lower())
        self.assertIn("grant execute on function public.grm_findings_exclude(jsonb, text) to service_role", sql)
        self.assertNotRegex(sql, r"grant execute on function public\.grm_findings_exclude[^;]* to (anon|authenticated|public)")


class ListFileTest(unittest.TestCase):
    def test_1210_footnote_list_is_valid(self) -> None:
        path = ROOT / "docs" / "findings_not_finding_2026-12-10.json"
        items = fx.load_list(str(path))
        self.assertEqual(len(items), 15)
        for it in items:
            self.assertTrue(it["expected_raw_signal_id"].startswith("rawsig-"))
            self.assertEqual(it["reason"], "footnote_after_signature")
        self.assertNotIn(b"\r\n", path.read_bytes())

    def test_1223_b998_footnote_waits_for_another_public_row(self) -> None:
        path = ROOT / "docs" / "findings_not_finding_2026-12-23-b998.json"
        (item,) = fx.load_list(str(path))
        self.assertEqual(item["reason"], "footnote_after_signature")
        self.assertNotIn("allow_last_public_row", item)   # 새 행이 없으면 숨기지 않는다
        old = {"finding_id": item["finding_id"], "raw_signal_id": item["expected_raw_signal_id"],
               "scope_status": "ok", "review_status": "accepted"}
        new = dict(old, finding_id="finding-154f908b2214d1d4ff517efd")
        self.assertEqual(fx.preview([item], [old], [old])[0]["outcome"], "skip:no_other_public_row")
        self.assertEqual(fx.preview([item], [old], [old, new])[0]["outcome"], "exclude")

    def test_bad_list_rejected(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            p.write_text(json.dumps({"schema_version": fx.SCHEMA_VERSION, "items": [{"finding_id": "finding-a"}]}),
                         encoding="utf-8")
            with self.assertRaises(ValueError):
                fx.load_list(str(p))


class MigrationContractTest(unittest.TestCase):
    SQL = (ROOT / "web" / "migrations" / "183_findings_not_finding.sql").read_text(encoding="utf-8")

    def test_additive_and_keeps_existing_values(self) -> None:
        self.assertRegex(self.SQL, r"check \(scope_status in \('ok', 'non_pharma', 'fragment', 'superseded', 'not_finding'\)\)")
        self.assertNotIn("delete from public.findings ", self.SQL.lower())
        self.assertNotRegex(self.SQL.lower(), r"update public\.findings set (review_status|finding_text)")

    def test_rpcs_are_service_role_only(self) -> None:
        for fn in ("grm_findings_exclude(jsonb, text)", "grm_findings_unexclude(text[])"):
            for role in ("public", "anon", "authenticated"):
                self.assertIn(f"revoke all on function public.{fn} from {role};", self.SQL)
            self.assertIn(f"grant execute on function public.{fn} to service_role;", self.SQL)

    def test_workflow_force_is_off_and_needs_doc_ids(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "grm-wl-findings-fix.yml").read_text(encoding="utf-8")
        self.assertRegex(wf, r"force:\n(?:\s+\w+:.*\n)*?\s+default: false")
        self.assertIn("force 는 doc_ids 를 지정할 때만", wf)

    def test_workflow_defaults_to_preview(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "grm-wl-findings-fix.yml").read_text(encoding="utf-8")
        apply_block = wf.split("apply:", 1)[1].split("permissions:", 1)[0]
        self.assertRegex(apply_block, r"default:\s*false")
        self.assertIn("secrets.SUPABASE_SERVICE_ROLE_KEY", wf)
        self.assertNotRegex(wf, r"run: \|[^\n]*\$\{\{\s*inputs")


if __name__ == "__main__":
    unittest.main()
