#!/usr/bin/env python3
"""[12-24 migration 205] 시설 유형이 일반어인 의료기기 483·기기 임상 스폰서 483 이 ok 로 들어오던 것을 거른다.
실측 문서 3건(Mercator 196356·DePuy 80738·Synergy Spine 196443)과, 같은 모양이어도 의약품이면 그대로 ok 인지."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import findings_supabase_backfill as backfill
import grm_findings as gf


def _signal(est: str, obs_text: str, firm: str) -> tuple[dict, dict]:
    row = {"date": "2026-12-01", "document_id": "fda483-000777", "firm": firm, "headline": "x", "language": "EN",
           "modality": "Chemical", "official_url": "https://www.fda.gov/media/1/download", "source": "FDA 483",
           "type_or_class": "483"}
    raw = {"channel": "fda-483", "firm": firm, "establishment_type": est,
           "fda_483_observations": [{"number": "1", "deficiency": obs_text, "detail": ""}]}
    rs = gf.raw_signal_from_row(row, raw)
    finding = {"source": "FDA 483", "finding_text": obs_text, "firm_name": firm}
    return rs, finding


class DeviceGenericScopeTest(unittest.TestCase):
    def scope(self, est, text, firm="Example Co"):
        rs, f = _signal(est, text, firm)
        return backfill.approx_scope(rs, f)

    def test_device_documents_are_hidden(self):
        self.assertEqual(self.scope("Manufacturer", "Justification for not investigating a complaint was not documented. The devices are intended to fix fractures.", "Mercator Medsystems, Inc."), "non_pharma")
        self.assertEqual(self.scope("Medical Device and Pharmaceutical Manufacturer", "Design validation did not ensure that devices conform to defined user/patient needs and intended uses.", "Depuy Orthopaedics, Inc"), "non_pharma")
        self.assertEqual(self.scope("Sponsor", "For an investigational study of a sterile device, investigators were not provided with information. IRBs were not informed.", "Synergy Spine Solutions, Inc."), "non_pharma")

    def test_drug_documents_stay_ok(self):
        self.assertEqual(self.scope("Manufacturer", "The device used to fill each drug product vial was not qualified.", "Example Co"), "ok")
        self.assertEqual(self.scope("Medical Device and Pharmaceutical Manufacturer", "Aseptic filling of the injectable device was not validated.", "Example Co"), "ok")
        self.assertEqual(self.scope("Sponsor", "The investigational new drug study was not monitored; the device was not labeled.", "Example Co"), "ok")
        # 업체명이 의약품·바이오 낱말이면 이 분기는 쓰지 않는다
        self.assertEqual(self.scope("Manufacturer", "The device was not calibrated.", "Legacy Pharmaceutical Packaging LLC"), "ok")
        # 시설 유형이 의약품이면 종전 그대로
        self.assertEqual(self.scope("Finished Pharmaceutical Manufacturer", "The device was not calibrated.", "Example Co"), "ok")

    def test_no_device_word_is_unchanged(self):
        self.assertEqual(self.scope("Manufacturer", "Procedures for corrective action have not been established.", "Example Co"), "ok")

    def test_migration_has_the_same_branch(self):
        sql = (Path(__file__).resolve().parent.parent / "web" / "migrations" / "205_findings_483_scope_device_generic.sql").read_text(encoding="utf-8")
        self.assertIn("create or replace function public.grm_classify_483_scope(p_est_type text, p_len integer, p_doc_text text, p_firm_name text)", sql)
        self.assertEqual(sql.count("then 'non_pharma'"), 3)   # 새 분기 1 + 146 의 두 분기
        self.assertRegex(sql, r"\\ydevices\?\\y")
        down = (Path(__file__).resolve().parent.parent / "web" / "migrations" / "rollback" / "205_findings_483_scope_device_generic_down.sql").read_text(encoding="utf-8")
        self.assertNotIn(r"\ydevices?\y')", down)
        self.assertNotIn("manufactu?r?e?r", down)


if __name__ == "__main__":
    unittest.main()
