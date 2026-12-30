#!/usr/bin/env python3
"""[원문 갱신 규칙 R4 2026-11-12] raw_update — 본문이 바뀌고 나빠지지 않을 때만 함수로 갱신한다. 네트워크 없음."""

from __future__ import annotations

import hashlib
import json
import unittest
from datetime import datetime, timezone
from unittest import mock

import collect_fda_483 as f483
import collect_intake as ci
import findings_store
import grm_common
import grm_findings as gf
import raw_update as ru

_AT = datetime(2026, 11, 12, tzinfo=timezone.utc)


def _item(doc, raw, source="FDA Warning Letter", kind="warning-letter"):
    return ci.IntakeItem(source=source, document_id=doc, date_iso="2026-11-01",
                         headline=f"h {doc}", official_url="https://x", type_or_class=kind,
                         raw_payload=raw)


def _stored_row(item, raw):
    rec = findings_store.raw_signal_from_intake_item(item, collected_at=_AT)
    text = gf.canonical_json(raw)
    rec.update(raw_json=text, raw_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
    return rec


class _Resp:
    def __init__(self, rows, status=200):
        self.status_code, self._rows = status, rows

    def json(self):
        return self._rows


def _get(stored_rows, findings_rows=(), fail=False):
    calls = []

    def get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        if fail:
            return _Resp([], 500)
        ids = params[next(k for k in params if k != "select")][4:-1].split(",")
        rows = stored_rows if url.endswith("/raw_signals") else list(findings_rows)
        return _Resp([r for r in rows if r["raw_signal_id"] in ids])
    return get, calls


class SourceCoverageTest(unittest.TestCase):

    def test_every_source_has_content_fields(self):
        """원천은 빠짐없이 — grm_common 의 모든 SOURCE_* 와 HC 실사가 본문 칸 정의를 가진다."""
        sources = {v for k, v in vars(grm_common).items()
                   if k.startswith("SOURCE_") and isinstance(v, str)}
        sources.add(ru.SOURCE_HC_INSPECTION)
        self.assertEqual(sorted(sources - set(ru.CONTENT_FIELDS)), [])

    def test_unknown_source_is_never_updated(self):
        self.assertEqual(ru.decide("Nope", {"a": 1}, {"a": 2})["kind"], "unknown_source")


class DecideTest(unittest.TestCase):
    S = "FDA Warning Letter"

    def test_volatile_non_body_change_is_same(self):
        d = ru.decide(self.S, {"wl_body_full": "body", "fetched_at": "1"},
                      {"wl_body_full": "body  ", "fetched_at": "2"})
        self.assertEqual(d["kind"], "same")

    def test_today_without_body_is_not_comparable(self):
        self.assertEqual(ru.decide(self.S, {"wl_body_full": "body"}, {"url": "u"})["kind"],
                         "no_body_today")

    def test_grown_body_updates_and_keeps_enrichment(self):
        stored = {"wl_body_full": "Your firm failed", "wl_violations": ["a"], "enriched": "keep"}
        today = {"wl_body_full": "Your firm failed to validate.", "wl_violations": ["a"], "enriched": ""}
        d = ru.decide(self.S, stored, today)
        self.assertEqual(d["kind"], "update")
        self.assertEqual(d["merged"]["enriched"], "keep")       # 오늘 빈 칸은 좋은 값을 지우지 않는다
        self.assertEqual(d["diff_summary"]["changed_fields"], ["wl_body_full"])
        self.assertNotIn("Your firm", json.dumps(d["diff_summary"]))   # 값은 싣지 않는다

    def test_shrunk_body_is_rejected(self):
        d = ru.decide(self.S, {"wl_body_full": "x" * 1000}, {"wl_body_full": "x" * 500})
        self.assertEqual(d["kind"], "rejected_worse")
        self.assertIn("body_shrunk", d["reasons"])

    def test_list_shrink_is_rejected(self):
        d = ru.decide("FDA 483", {"fda_483_observations": [{"deficiency": "a"}, {"deficiency": "b"}]},
                      {"fda_483_observations": [{"deficiency": "a" * 50}]})
        self.assertIn("list_shrunk:fda_483_observations", d["reasons"])

    def test_new_failure_marker_is_rejected(self):
        d = ru.decide("FDA 483", {"fda483_excerpt": "obs text"},
                      {"fda483_excerpt": "obs text longer", "fda483_text_status": "scan-ocr-unavailable:x"})
        self.assertIn("marker:fda483_text_status", d["reasons"])

    def test_newly_truncated_observation_is_rejected(self):
        d = ru.decide("FDA 483", {"fda_483_observations": [{"deficiency": "a", "detail": "full stop."}]},
                      {"fda_483_observations": [{"deficiency": "a", "detail": "full stop and more …"}]})
        self.assertIn("truncated:fda_483_observations", d["reasons"])

    def test_case_and_punctuation_changes_count(self):
        d = ru.decide(self.S, {"wl_body_full": "cGMP."}, {"wl_body_full": "CGMP."})
        self.assertEqual(d["kind"], "update")


# fda483-196546 꼴 — 관찰 3 의 표제가 쪽 끝에 있고 서명란·다음 쪽 머리말 뒤에 글이 온다(이름은 예시로 바꿨다).
_TEXT_196546 = (
    "DURING AN INSPECTION OF YOUR FIRM WE OBSERVED:\nOBSERVATION 1\n"
    "There is a failure to thoroughly review any unexplained discrepancy.\nSpecifically, no root cause was identified.\n"
    "OBSERVATION 2\nYour firm failed to establish and follow appropriate written procedures that are designed to prevent\n"
    "microbiological contamination of drug products purporting to be sterile.\nA. No validation study was conducted.\n"
    "OBSERVATION 3\nSEE\n&\nAL\n4\nEMPLOYEE(S) NAME AND TITLE (Print or Type)\nDATE ISSUED\nILS\n"
    "Alex Example, Investigator\n05/08/2026\n\nFOOD AND DRUG ADMINISTRATION\nDISTRICT ADDRESS AND PHONE NUMBER\n"
    "DATE(S)\nOF INSPECTION\n04/27/2026-05/08/2026\nFEI NUMBER\n3000000000\n"
    "NAME AND TITLE OF INDIVIDUAL TO WHOM REPORT ISSUED\nFIRM NAME\nSTREET ADDRESS\nCITY, STATE, ZIP CODE, COUNTRY\n"
    "TYPE ESTABLISHMENT INSPECTED\nSterile Drug Product Manufacturer\nx\n"
    "Aseptic processing areas are deficient regarding the system for monitoring environmental conditions.\n"
    "The environmental monitoring program is not adequately designed to assess routine conditions.\n"
    "OBSERVATION 4\nFailure to adequately document cleaning and sanitization activities for aseptic processing equipment.\n"
    "Cleaning records were incomplete.\n")


class AdminItemCodeTest(unittest.TestCase):
    """식약처가 품목코드를 비워 보내도 저장된 처분의 코드가 지워지지 않는다."""

    STORED = {"ADM_DISPS_SEQ": "1", "ITEM_SEQ": "200000001,200000002", "ITEM_NAME": "가, 나", "EXPOSE_CONT": "위반",
              "admin_body_full": "위반\n처분명: 경고\n품목기준코드: 200000001,200000002"}
    TODAY = {"ADM_DISPS_SEQ": "1", "ITEM_SEQ": "", "ITEM_NAME": None, "EXPOSE_CONT": "위반",
             "admin_body_full": "위반\n처분명: 경고"}

    def test_blank_code_day_changes_nothing(self):
        for blank in ("", None, " "):
            self.assertEqual(ru.decide("MFDS", self.STORED, {**self.TODAY, "ITEM_SEQ": blank})["kind"], "same")

    def test_real_correction_on_a_blank_code_day_keeps_the_code_line(self):
        today = {**self.TODAY, "EXPOSE_CONT": "위반 정정함", "admin_body_full": "위반 정정함\n처분명: 경고"}
        got = ru.decide("MFDS", self.STORED, today)
        self.assertEqual(got["kind"], "update")
        self.assertEqual(got["merged"]["admin_body_full"],
                         "위반 정정함\n처분명: 경고\n품목기준코드: 200000001,200000002")
        self.assertEqual((got["merged"]["ITEM_SEQ"], got["merged"]["ITEM_NAME"]), ("200000001,200000002", "가, 나"))

    def test_new_code_from_the_source_wins(self):
        today = {**self.TODAY, "ITEM_SEQ": "200000009", "admin_body_full": "위반\n처분명: 경고\n품목기준코드: 200000009"}
        self.assertEqual(ru.decide("MFDS", self.STORED, today)["merged"]["admin_body_full"], today["admin_body_full"])

    def test_already_lost_line_is_not_written_back_by_the_daily_run(self):
        stored = {**self.STORED, "admin_body_full": self.TODAY["admin_body_full"]}
        self.assertEqual(ru.decide("MFDS", stored, self.TODAY)["kind"], "same")

    def test_label_is_the_one_the_collector_writes(self):
        import collect_mfds_admin_action as adm
        self.assertEqual(adm._body({"ITEM_SEQ": "200000001"}), f"{ru.ADMIN_CODE_LABEL}200000001")


class Reparsed483Test(unittest.TestCase):
    """[2026-12-25] 추출기가 바뀌어 관찰만 달라진 저장된 483 은 매일 수집이 고치지 않는다."""

    def setUp(self):
        hints = {"establishment_type": "Sterile Drug Product Manufacturer", "fei_number": "", "firm_name": "Example"}
        self.new_obs = f483._extract_483_observations_from_text(_TEXT_196546, hints)
        self.old_obs = [o for o in self.new_obs if o["number"] != "3"]      # 옛 추출기가 저장한 관찰 1·2·4
        self.assertEqual([o["number"] for o in self.new_obs], ["1", "2", "3", "4"])

    def _483(self, stored, today):
        item = _item("fda483-196546", today, source="FDA 483", kind="483")
        return item, _stored_row(item, stored)

    def _run(self, items, stored_rows):
        applied, inserted = [], []

        def apply_fn(base, key, **kw):
            applied.append(kw)
            return {"status": "applied"}

        def append_fn(base, key, findings):
            inserted.extend(findings)
            return len(findings), 0, False, []
        live = [f for row in stored_rows for f in ru.fe.findings_from_raw_signal(row)]    # 이미 저장된 지적
        get, _ = _get(stored_rows, live)
        summary, _plan = ru.apply_updates("https://x.supabase.co", "k", items, collected_at=_AT, get=get,
                                          apply_fn=apply_fn, append_fn=append_fn, changed_by="t")
        return summary, applied, inserted

    def test_same_body_keeps_observations_and_says_so(self):
        item, row = self._483({"fda_483_observations": self.old_obs, "fda483_body_full": _TEXT_196546},
                              {"fda_483_observations": self.new_obs, "fda483_body_full": _TEXT_196546})
        with mock.patch.object(ru, "log") as log:
            summary, applied, inserted = self._run([item], [row])
        self.assertEqual((applied, inserted), ([], []))
        self.assertEqual(summary["observations_held"],
                         [{"document_id": "fda483-196546", "observations": [3, 4], "reason": "same_body"}])
        self.assertEqual(summary["by_source"]["FDA 483"], {"same": 1, "observations_held": 1})
        line = next(c.args[1] for c in log.call_args_list if "관찰 보류" in c.args[1])
        self.assertIn("fda483-196546: 관찰 3건 → 오늘 4건", line)

    def test_changed_body_follows_the_old_rule(self):
        item, row = self._483(
            {"fda_483_observations": self.old_obs, "fda483_body_full": _TEXT_196546.replace("incomplete", "missing")},
            {"fda_483_observations": self.new_obs, "fda483_body_full": _TEXT_196546})
        summary, applied, inserted = self._run([item], [row])
        self.assertEqual(summary["observations_held"], [])
        self.assertEqual(json.loads(applied[0]["record"]["raw_json"])["fda_483_observations"], self.new_obs)
        self.assertEqual(len(inserted), 1)
        self.assertIn("Aseptic processing areas", inserted[0]["finding_text"])

    def test_without_stored_body_observations_are_held_but_body_is_filled(self):
        item, row = self._483({"fda_483_observations": self.old_obs},
                              {"fda_483_observations": self.new_obs, "fda483_body_full": _TEXT_196546})
        summary, applied, inserted = self._run([item], [row])
        self.assertEqual(summary["observations_held"][0]["reason"], "no_stored_body")
        raw = json.loads(applied[0]["record"]["raw_json"])
        self.assertEqual(raw["fda_483_observations"], self.old_obs)
        self.assertEqual(raw["fda483_body_full"], _TEXT_196546)
        self.assertEqual(inserted, [])

    def test_queue_lookup_failure_day_holds_known_and_stores_new(self):
        # 대기열 조회 실패 → 아는 문서 목록이 None → 창 안의 483 을 모두 다시 읽는 날
        with mock.patch.object(ci.grm_queue.QueueStore, "queue_keys_for_source", side_effect=RuntimeError("down")):
            known = ci._fda483_known_document_ids(_AT.date(), _AT.date(), _AT.date(), enabled=True,
                                                  db=("https://x.supabase.co", "k"))
        self.assertIsNone(known)
        rows = [{"media_id": m, "company": "Example", "fei": "", "record_date": "2026-11-10", "publish_date": "2026-11-11",
                 "establishment_type": "Sterile Drug Product Manufacturer", "state": "", "country": "United States",
                 "record_type": "483", "excerpt": ""} for m in ("196546", "999999")]
        items = [f483._to_item(r, "", self.new_obs, _TEXT_196546, "pdf-ok") for r in rows]
        self.assertEqual([i.document_id for i in items], ["fda483-196546", "fda483-999999"])
        candidates, stored_new = [], []
        with mock.patch.object(ci, "_append_supabase_copy",
                               side_effect=lambda _db, item, *a, **k: stored_new.append(item) or "saved"):
            ci.insert_items(items, _AT, {"FDA 483::fda483-196546"}, False, findings_supabase=("https://x.supabase.co", "k"),
                            findings_supabase_include_findings=True, heal_candidates=candidates)
        # 이미 있는 문서는 비교로만 가고, 새 문서는 고친 규칙으로 읽은 관찰 그대로 들어간다
        self.assertEqual([i.document_id for i in candidates], ["fda483-196546"])
        self.assertEqual([i.document_id for i in stored_new], ["fda483-999999"])
        self.assertEqual([o["number"] for o in stored_new[0].raw_payload["fda_483_observations"]], ["1", "2", "3", "4"])
        stored = dict(candidates[0].raw_payload, fda_483_observations=self.old_obs)
        summary, applied, inserted = self._run(candidates, [_stored_row(candidates[0], stored)])
        self.assertEqual((applied, inserted), ([], []))
        self.assertEqual(summary["observations_held"][0]["observations"], [3, 4])


class PairFindingsTest(unittest.TestCase):

    def _f(self, fid, text):
        return {"finding_id": fid, "finding_text": text}

    def test_prefix_extension_becomes_restore_item(self):
        live = {"f1": {"finding_id": "f1", "raw_signal_id": "r", "finding_text": "Failure to …",
                       "published_date": "2026-11-01"}}
        out = ru.pair_findings([self._f("f1", "x")], [self._f("n1", "Failure to validate.")], live)
        self.assertEqual(len(out["restore"]), 1)
        it = out["restore"][0]
        self.assertEqual(it["finding_id"], "f1")                      # id 유지
        self.assertEqual(it["finding_text_old_md5"], hashlib.md5("Failure to …".encode()).hexdigest())
        self.assertEqual(set(it), {"finding_id", "raw_signal_id", "published_date", "finding_text_old_md5",
                                   "finding_text", "old_chars", "new_chars", "legacy_match"})

    def test_same_heading_detail_change_is_restore(self):
        live = {"f1": {"finding_id": "f1", "finding_text": "Head\nold detail"}}
        out = ru.pair_findings([self._f("f1", "")], [self._f("n", "Head\nnew detail")], live)
        self.assertEqual(len(out["restore"]), 1)

    def test_unrelated_text_is_ambiguous_not_written(self):
        live = {"f1": {"finding_id": "f1", "finding_text": "Alpha"}}
        out = ru.pair_findings([self._f("f1", "")], [self._f("n", "Beta")], live)
        self.assertEqual((out["restore"], out["ambiguous"]), ([], 1))
        self.assertEqual(out["ambiguous_ids"], ["f1"])

    def test_two_rows_claiming_one_new_text_are_named(self):
        live = {k: {"finding_id": k, "finding_text": "Head\nold " + k} for k in ("f1", "f2")}
        new = [self._f("n1", "Head\nnew"), self._f("n2", "Head\nnew")]
        out = ru.pair_findings([self._f("f1", ""), self._f("f2", "")], new, live)
        self.assertEqual((out["restore"], out["ambiguous"], out["ambiguous_ids"]), ([], 2, ["f1", "f2"]))

    def test_counts_new_only_old_only_not_live(self):
        live = {"f1": {"finding_id": "f1", "finding_text": "A"},
                "f2": {"finding_id": "f2", "finding_text": "B"}}
        out = ru.pair_findings([self._f("f1", ""), self._f("f2", ""), self._f("f3", "")],
                               [self._f("n1", "A")], live)
        self.assertEqual((out["same"], out["old_only"], out["not_live"]), (1, 1, 1))
        out = ru.pair_findings([self._f("f1", "")], [self._f("n1", "A"), self._f("n2", "C")], live)
        self.assertEqual(out["new_only"], 1)


class ApplyUpdatesTest(unittest.TestCase):

    def setUp(self):
        self.applied = []

    def _apply(self, status="applied"):
        def fn(base, key, **kw):
            self.applied.append(kw)
            return {"status": status}
        return fn

    def _wl(self, doc="wl-1", stored_body="Your firm failed", today_body="Your firm failed to validate."):
        stored_raw = {"wl_body_full": stored_body, "subject": "CGMP"}
        item = _item(doc, {"wl_body_full": today_body, "subject": "CGMP"})
        return item, _stored_row(item, stored_raw)

    def test_update_goes_through_function_with_read_fingerprint(self):
        item, row = self._wl()
        get, _ = _get([row])
        summary, plan = ru.apply_updates("https://x.supabase.co", "k", [item], collected_at=_AT,
                                         get=get, apply_fn=self._apply(), extract=lambda r: [],
                                         changed_by="t")
        self.assertEqual(summary["applied"], 1)
        kw = self.applied[0]
        self.assertEqual(kw["expected_raw_sha256"], row["raw_sha256"])
        self.assertEqual(kw["change_kind"], "source_update")
        self.assertEqual(json.loads(kw["record"]["raw_json"])["wl_body_full"], "Your firm failed to validate.")
        # [2026-11-24] 본문이 바뀌면 분류 칸만 새 본문 판정(raw_body_followup), 나머지 row_json 칸은 그대로.
        new_row, old_row = json.loads(kw["record"]["row_json"]), json.loads(row["row_json"])
        keys = set(ru.rbf.CLASSIFICATION_KEYS)
        self.assertEqual({k: v for k, v in new_row.items() if k not in keys},
                         {k: v for k, v in old_row.items() if k not in keys})
        expected = json.loads(ru.rbf.reclassified_row_json(
            "FDA Warning Letter", json.loads(kw["record"]["raw_json"]), row["row_json"]))
        self.assertEqual(new_row, expected)
        self.assertEqual(summary["reclassified"], 1)
        self.assertEqual(set(kw["record"]), {"raw_json", "raw_sha256", "row_json"})
        self.assertEqual(plan["schema_version"], "grm-wl-truncation-restore-plan/v1")

    def test_dry_run_and_lookup_failure_never_write(self):
        item, row = self._wl()
        get, _ = _get([row])
        summary, _ = ru.apply_updates("https://x.supabase.co", "k", [item], collected_at=_AT,
                                      get=get, apply_fn=self._apply(), extract=lambda r: [],
                                      dry_run=True)
        self.assertEqual((summary["would_apply"], self.applied), (1, []))
        get, _ = _get([row], fail=True)
        summary, _ = ru.apply_updates("https://x.supabase.co", "k", [item], collected_at=_AT,
                                      get=get, apply_fn=self._apply(), extract=lambda r: [])
        self.assertEqual((summary["lookup_failed"], self.applied), (1, []))

    def test_rejected_and_same_are_not_written(self):
        a, ra = self._wl("wl-a", stored_body="x" * 1000, today_body="x" * 100)
        b, rb = self._wl("wl-b", stored_body="same", today_body="same")
        get, _ = _get([ra, rb])
        summary, _ = ru.apply_updates("https://x.supabase.co", "k", [a, b], collected_at=_AT,
                                      get=get, apply_fn=self._apply(), extract=lambda r: [])
        self.assertEqual(self.applied, [])
        counts = summary["by_source"]["FDA Warning Letter"]
        self.assertEqual((counts["rejected_worse"], counts["same"]), (1, 1))

    def test_cap_and_conflict(self):
        items, rows = zip(*[self._wl(f"wl-{i}") for i in range(3)])
        get, _ = _get(list(rows))
        summary, _ = ru.apply_updates("https://x.supabase.co", "k", list(items), collected_at=_AT,
                                      get=get, apply_fn=self._apply("conflict"),
                                      extract=lambda r: [], max_apply=2)
        self.assertEqual((summary["capped"], summary["conflict"], summary["applied"]), (1, 2, 0))

    def test_findings_restore_plan_from_old_and_new_extraction(self):
        item, row = self._wl()
        live = [{"finding_id": "f-old", "raw_signal_id": row["raw_signal_id"],
                 "finding_text": "Your firm failed", "published_date": "2026-11-01"}]
        get, _ = _get([row], live)

        def extract(rec):
            body = json.loads(rec["raw_json"])["wl_body_full"]
            fid = "f-old" if body == "Your firm failed" else "f-new"
            return [{"finding_id": fid, "finding_text": body}]
        summary, plan = ru.apply_updates("https://x.supabase.co", "k", [item], collected_at=_AT,
                                         get=get, apply_fn=self._apply(), extract=extract)
        self.assertEqual([it["finding_id"] for it in plan["items"]], ["f-old"])
        self.assertEqual(plan["items"][0]["finding_text"], "Your firm failed to validate.")
        self.assertEqual(summary["findings"]["restore"], 1)

    def test_mfds_inspection_resyncs_attendees(self):
        item = _item("mfds-1", {"attachment_text": "평가 결과: 적합 — 추가 내용"},
                     source="MFDS", kind="gmp-inspection")
        row = _stored_row(item, {"attachment_text": "평가 결과: 적합"})
        get, _ = _get([row])
        synced = []
        ru.apply_updates("https://x.supabase.co", "k", [item], collected_at=_AT, get=get,
                         apply_fn=self._apply(), extract=lambda r: [],
                         sync_fn=lambda b, k, rec: synced.append(rec))
        self.assertEqual(len(synced), 1)
        self.assertEqual(synced[0]["raw_sha256"], self.applied[0]["record"]["raw_sha256"])


if __name__ == "__main__":
    unittest.main()
