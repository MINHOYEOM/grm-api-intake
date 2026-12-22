#!/usr/bin/env python3
"""식약처 행정처분 — API 행에 위반내용(EXPOSE_CONT)이 비면 nedrug 공고 상세에서 채운다. 네트워크는 목.

재현(12-22 실측): 12-10 수집분부터 data.go.kr 15058457 행에 EXPOSE_CONT 칸이 없이 들어와(그 전 행은 전부 있음)
원문이 처분명부터 시작했다. 공고 상세(CCBAO01)에는 위반내용이 있다 — '○ ' 로 시작하는 건과 아닌 건 둘 다.
fixture 는 실제 공고 상세의 위반내역 표 발췌다.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_mfds_admin_action as a  # noqa: E402
import field_contract as fc  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "mfds_admin_notice"
CIRCLE = (FIX / "2026008955.html").read_text(encoding="utf-8")   # '○ 품질 부적합…' 여러 줄
PLAIN = (FIX / "2026008915.html").read_text(encoding="utf-8")    # '기준서 미준수'
EMPTY = '<table><tr class="pc-tr"><th scope="row">위반내용</th><td> </td></tr></table>'
NO_SECTION = "<html><body><div class='new-layout'>처분사항</div></body></html>"

API_ROW = {"ADM_DISPS_SEQ": "2026008955", "ENTP_NAME": "제이케이제약(주)", "ITEM_NAME": "드롭애니액",
           "ADM_DISPS_NAME": "○ 해당 품목* 제조업무정지 3개월", "BEF_APPLY_LAW": "○ ｢약사법｣ 제62조제1호",
           "LAST_SETTLE_DATE": "20261210"}


class ParseTest(unittest.TestCase):
    def test_circle_prefixed_multiline(self):
        v = a.parse_notice_violation(CIRCLE)
        self.assertTrue(v.startswith("○ 품질 부적합(총호기성 미생물수)"), v)
        self.assertIn("총호기성 미생물수 기준에 부적합한 사실이 있음", v)

    def test_plain(self):
        self.assertEqual(a.parse_notice_violation(PLAIN), "기준서 미준수")

    def test_empty_cell_vs_missing_section(self):
        self.assertEqual(a.parse_notice_violation(EMPTY), "")
        self.assertIsNone(a.parse_notice_violation(NO_SECTION))


class FillTest(unittest.TestCase):
    def test_fills_blank_api_row_from_notice(self):
        calls = []
        out = a.fill_violation_from_notice(API_ROW, get_html=lambda u: calls.append(u) or CIRCLE)
        self.assertTrue(out["EXPOSE_CONT"].startswith("○ 품질 부적합"))
        self.assertEqual(out[a.VIOLATION_SOURCE_KEY], "nedrug_notice")
        self.assertIn("dispsApplySeq=2026008955", calls[0])
        self.assertNotIn("EXPOSE_CONT", API_ROW, "원 행은 바꾸지 않는다")

    def test_api_value_kept_no_fetch(self):
        row = dict(API_ROW, EXPOSE_CONT="API 위반내용")
        out = a.fill_violation_from_notice(row, get_html=lambda u: self.fail("가져오면 안 된다"))
        self.assertIs(out, row)

    def test_absent_on_notice_is_reasoned_not_missing(self):
        out = a.fill_violation_from_notice(API_ROW, get_html=lambda u: EMPTY)
        self.assertEqual(out[a.VIOLATION_STATUS_KEY], a.VIOLATION_ABSENT)
        state, missing, reason = fc.judge("mfds_admin", {"source_kind": "admin-action", "raw_json": out})
        self.assertEqual((state, missing, reason), (fc.REASONED, ["EXPOSE_CONT"], "absent_on_notice"))

    def test_absent_reason_does_not_cover_missing_disposition_name(self):
        # 처분명까지 비면 위반내용 부재 사유가 행 전체를 '사유 있음'으로 덮으면 안 된다(N2/N6 가 처분명 결손을 알려야 함).
        out = a.fill_violation_from_notice(dict(API_ROW, ADM_DISPS_NAME=""), get_html=lambda u: EMPTY)
        self.assertEqual(out[a.VIOLATION_STATUS_KEY], a.VIOLATION_ABSENT)
        state, missing, _ = fc.judge("mfds_admin", {"source_kind": "admin-action", "raw_json": out})
        self.assertEqual(state, fc.INCOMPLETE)
        self.assertIn("ADM_DISPS_NAME", missing)

    def test_unreadable_or_failed_stays_incomplete(self):
        for get, status in ((lambda u: NO_SECTION, "notice_unreadable"),
                            (lambda u: (_ for _ in ()).throw(RuntimeError("timeout")), "notice_fetch_failed")):
            out = a.fill_violation_from_notice(API_ROW, get_html=get)
            self.assertEqual(out[a.VIOLATION_STATUS_KEY], status)
            state, missing, _ = fc.judge("mfds_admin", {"source_kind": "admin-action", "raw_json": out})
            self.assertEqual((state, missing), (fc.INCOMPLETE, ["EXPOSE_CONT"]), status)

    def test_body_starts_with_violation_after_fill(self):
        out = a.fill_violation_from_notice(API_ROW, get_html=lambda u: PLAIN)
        self.assertTrue(a._body(out).startswith("기준서 미준수\n처분명:"), a._body(out))


class CollectWiringTest(unittest.TestCase):
    def _collect(self, flag: bool):
        env = {k: v for k, v in os.environ.items() if k != "ENABLE_MFDS_ADMIN_VIOLATION_FALLBACK"}
        if flag:
            env["ENABLE_MFDS_ADMIN_VIOLATION_FALLBACK"] = "true"
        page = [([dict(API_ROW)], "https://apis.data.go.kr/x?serviceKey=***REDACTED***")]

        class _Pag:
            total_count = 1
            truncated = False

            def __iter__(self):
                return iter(page)

            def health(self, label):
                return {}
        from datetime import date
        with patch.dict(os.environ, env, clear=True), \
                patch.object(a, "datago_paginate", return_value=_Pag()), \
                patch.object(a, "http_get_html", return_value=CIRCLE) as get, \
                patch.object(a, "enrich_raw_payload"), patch.object(a._xl, "record"):
            items, _err = a.collect_mfds_admin_actions(date(2026, 12, 9), date(2026, 12, 11), "key")
        return items, get

    def test_flag_on_fills_before_classification(self):
        items, get = self._collect(True)
        get.assert_called_once()
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].body.startswith("○ 품질 부적합"), items[0].body[:40])
        self.assertEqual(items[0].raw_payload[a.VIOLATION_SOURCE_KEY], "nedrug_notice")

    def test_flag_off_unchanged(self):
        items, get = self._collect(False)
        get.assert_not_called()
        self.assertTrue(all(not it.body.startswith("○ 품질") for it in items))

    def test_intake_workflow_turns_it_on(self):
        wf = (ROOT / ".github" / "workflows" / "grm-intake.yml").read_text(encoding="utf-8")
        self.assertIn("ENABLE_MFDS_ADMIN_VIOLATION_FALLBACK: ${{ vars.ENABLE_MFDS_ADMIN_VIOLATION_FALLBACK || 'true' }}",
                      wf)


if __name__ == "__main__":
    unittest.main()
