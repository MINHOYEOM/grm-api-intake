"""[12-24] raw 이름이 바뀔 때 옛 이름이 남은 findings 행을 세어 드러낸다 — 자동 교체는 옛 값이 직전 raw 값일 때만."""
from __future__ import annotations

import json
import unittest

import backfill_483_inspectors_from_body as ib

BODY = ("EMPLOYEE(S) SIGNATURE\nSEE REVERSE\nArsen Karapetyan, Investigator\n8/23/2019\n"
        "Digitally signed by Arsen Karapetyan\nOF THIS PAGE\n")


class StaleRowsTest(unittest.TestCase):
    def test_subset_and_other_are_classified_and_empty_or_equal_rows_are_skipped(self):
        names = ["Bryan A Galvez", "Dora K. Vennerly", "Stephanie A Slater"]
        rows = [
            {"finding_id": "f1", "inspector_names": ["Bryan A Galvez"]},                    # 일부만(120705 형)
            {"finding_id": "f2", "inspector_names": names},                                  # 같음
            {"finding_id": "f3", "inspector_names": []},                                     # 빈 행은 patch_empty 몫
            {"finding_id": "f4", "inspector_names": ["Investigator Bryan A Galvez"]},        # 직함 낀 옛 값
            {"finding_id": "f5", "inspector_names": None},
        ]
        got = {r["finding_id"]: r["kind"] for r in ib.stale_rows(rows, names)}
        self.assertEqual(got, {"f1": "subset", "f4": "other"})


class ApplyDoesNotSpreadTest(unittest.TestCase):
    def _row(self, stored):
        raw = {"fda483_body_full": BODY, "fda483_inspectors": stored}
        return {"document_id": "d1", "raw_signal_id": "r1", "raw_sha256": "x", "row_json": "", "raw_json": json.dumps(raw)}

    def test_auto_replace_only_matches_the_previous_raw_value_and_leftovers_are_reported(self):
        # raw 의 옛 이름이 오독(틀린 이름)이라 감사가 덮어쓴다 — findings 에는 옛 raw 값 행과 전혀 다른 옛 값 행이 섞여 있다
        patch_calls = []

        def patcher(rid, names, **kw):
            patch_calls.append((rid, list(names), kw))
            return 1, ""

        def probe(rid, names):      # 패치 뒤에도 남은 행(수집 당시 추출값·직함 낀 이름)
            return ib.stale_rows([{"finding_id": "fx", "inspector_names": ["Investigator Arsen Karapetyan"]},
                                  {"finding_id": "fy", "inspector_names": ["Arsen Karapetyan", "Zed Newname"]}], names), ""

        rep = ib.run([self._row(["Arsen Karapetyann"])], apply=True, audit_filled=True,
                     applier=lambda **kw: {"status": "applied"}, findings_patcher=patcher, stale_probe=probe)
        # 자동 교체는 '직전 raw 값과 같은 행'(only_value=옛 raw 값) 하나뿐 — 새 이름·직함 낀 이름이 다른 행으로 퍼지지 않는다
        self.assertEqual(len(patch_calls), 1)
        self.assertEqual(patch_calls[0][2], {"only_value": ["Arsen Karapetyann"]})
        # 남은 행은 조용히 넘기지 않고 센다
        self.assertEqual(len(rep.findings_stale), 1)
        self.assertEqual(sorted(r["finding_id"] for r in rep.findings_stale[0]["rows"]), ["fx", "fy"])
        self.assertEqual({r["kind"] for r in rep.findings_stale[0]["rows"]}, {"other"})
        self.assertIn("옛 이름이 남은 findings 행 2행", ib.markdown(rep))

    def test_no_stale_rows_means_no_section(self):
        rep = ib.run([self._row(["Arsen Karapetyann"])], apply=True, audit_filled=True,
                     applier=lambda **kw: {"status": "applied"}, findings_patcher=lambda rid, names, **kw: (1, ""),
                     stale_probe=lambda rid, names: ([], ""))
        self.assertEqual(rep.findings_stale, [])
        self.assertNotIn("옛 이름이 남은", ib.markdown(rep))

    def test_probe_error_is_reported_as_error_not_swallowed(self):
        rep = ib.run([self._row(["Arsen Karapetyann"])], apply=True, audit_filled=True,
                     applier=lambda **kw: {"status": "applied"}, findings_patcher=lambda rid, names, **kw: (1, ""),
                     stale_probe=lambda rid, names: ([], "http_500"))
        self.assertTrue(any("findings_stale(d1):http_500" in e for e in rep.errors))

    def test_dry_run_never_probes(self):
        calls = []
        ib.run([self._row(["Arsen Karapetyann"])], apply=False, audit_filled=True,
               stale_probe=lambda rid, names: calls.append(rid) or ([], ""))
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
