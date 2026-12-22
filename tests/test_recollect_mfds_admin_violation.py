#!/usr/bin/env python3
"""행정처분 위반내용 번호 지정 재채움 — 공고 읽기·공개 여부·R4 같은 경로·쓰기 거부. 네트워크·DB 없음."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import unittest
from datetime import datetime, timezone
from unittest import mock

import collect_intake as ci
import findings_store
import grm_findings as gf
import raw_update as ru
import recollect_mfds_admin_violation as rav

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_AT = datetime(2026, 12, 23, tzinfo=timezone.utc)
SEQ = "2026008955"
DOC = f"admin-{SEQ}"
FIRM = "제이케이제약(주)"
VIOLATION = "○ 품질 부적합(총호기성 미생물수)\n- 수거·검사한 결과 총호기성 미생물수 기준에 부적합한 사실이 있음"


def _stored_raw(**extra):
    raw = {"api": "data.go.kr 15058457", "ADM_DISPS_SEQ": SEQ, "ENTP_NAME": FIRM,
           "ITEM_NAME": "드롭애니액", "ADM_DISPS_NAME": "○ 해당 품목* 제조업무정지 3개월",
           "LAST_SETTLE_DATE": "20261210", "admin_body_full": "처분명: ○ 해당 품목* 제조업무정지 3개월"}
    raw.update(extra)
    return raw


def _row(raw):
    item = ci.IntakeItem(source="MFDS", document_id=DOC, date_iso="2026-12-10", headline="h",
                         official_url="https://x", type_or_class="admin-action", raw_payload=raw)
    rec = findings_store.raw_signal_from_intake_item(item, collected_at=_AT)
    text = gf.canonical_json(raw)
    rec.update(raw_json=text, raw_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
    return rec


def _page(violation=VIOLATION, firm=FIRM, field=True):
    cell = f"<th>위반내용</th><td>{violation.replace(chr(10), '<br>')}</td>" if field else ""
    return f"<html><table><tr><th>업소명</th><td>{firm}</td></tr><tr>{cell}</tr></table></html>"


class _Resp:
    def __init__(self, rows):
        self.status_code, self._rows = 200, rows

    def json(self):
        return self._rows


class Plan(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"ENABLE_MFDS_ADMIN_BODY_FULL": "true"})
        p.start()
        self.addCleanup(p.stop)

    def _plan(self, html=None, exc=None, raw=None):
        def get_html(url):
            self.assertIn(f"dispsApplySeq={SEQ}", url)
            if exc:
                raise exc
            return html
        return rav.plan_row(_row(raw or _stored_raw()), get_html)

    def test_live_notice_fills_and_r4_says_update(self):
        e = self._plan(_page())
        self.assertEqual(e["result"], "update")
        self.assertTrue(e["notice_live"])
        self.assertEqual(e["new_ec_md5"], hashlib.md5(VIOLATION.encode("utf-8")).hexdigest())
        self.assertEqual(e["today"]["EXPOSE_CONT_source"], "nedrug_notice")
        self.assertTrue(e["today"]["admin_body_full"].startswith(VIOLATION))    # 수집기 _body 와 같은 조립
        self.assertIn("EXPOSE_CONT", e["changed_fields"])

    def test_fetch_failure_writes_nothing(self):
        e = self._plan(exc=TimeoutError("t"))
        self.assertEqual((e["result"], e["notice_fetch"]), ("notice_fetch_failed", "failed:TimeoutError"))
        self.assertNotIn("today", e)

    def test_page_without_firm_is_not_live(self):
        e = self._plan(_page(firm="다른 업체"))
        self.assertEqual(e["result"], "notice_not_live")
        self.assertFalse(e["notice_live"])

    def test_page_without_violation_field_is_unreadable(self):
        e = self._plan(_page(field=False))
        self.assertEqual(e["result"], "notice_unreadable")
        self.assertFalse(e["violation_field_on_page"])

    def test_empty_violation_on_notice(self):
        self.assertEqual(self._plan(_page(violation=""))["result"], "absent_on_notice")

    def test_already_filled_never_fetches(self):
        e = rav.plan_row(_row(_stored_raw(EXPOSE_CONT="있음")), lambda url: self.fail("읽으면 안 된다"))
        self.assertEqual(e["result"], "already_filled")


class SamePathAsR4(unittest.TestCase):
    """채운 판을 R4 apply_updates 에 넘긴다 — apply_version(source_update)·지적사항 후속까지 같은 경로."""

    def setUp(self):
        p = mock.patch.dict(os.environ, {"ENABLE_MFDS_ADMIN_BODY_FULL": "true"})
        p.start()
        self.addCleanup(p.stop)
        self.row = _row(_stored_raw())
        self.applied, self.inserted = [], []

    def _r4(self, base, key, items, **kw):
        def get(url, params=None, headers=None, timeout=None):
            return _Resp([self.row] if url.endswith("/raw_signals") else [])

        def apply_fn(base, key, **a):
            self.applied.append(a)
            return {"status": "applied"}

        def append_fn(base, key, rows):
            self.inserted.extend(rows)
            return len(rows), 0, False, []
        return ru.apply_updates(base, key, items, get=get, apply_fn=apply_fn, append_fn=append_fn, **kw)

    def _run(self, apply):
        return rav.run([DOC], apply, base="https://x.supabase.co", key="k", rows={DOC: self.row},
                       get_html=lambda url: _page(), apply_updates=self._r4)

    def test_dry_run_never_writes(self):
        rep = self._run(False)
        self.assertEqual((rep["mode"], self.applied, self.inserted), ("dry_run", [], []))
        self.assertEqual(rep["r4"]["would_apply"], 1)
        self.assertEqual(rav.unresolved(rep), [])

    def test_apply_uses_apply_version_and_inserts_new_finding(self):
        rep = self._run(True)
        self.assertEqual(rep["r4"]["applied"], 1)
        kw = self.applied[0]
        self.assertEqual(kw["change_kind"], "source_update")
        self.assertEqual(kw["expected_raw_sha256"], self.row["raw_sha256"])   # 읽은 지문 — 옛 판 보관 조건
        self.assertEqual(json.loads(kw["record"]["raw_json"])["EXPOSE_CONT"], VIOLATION)
        # 기존 4건과 같은 새 위반내용 행 — findings 는 줄바꿈을 공백으로 편다(9255 의 md5 가 EXPOSE_CONT 와 다른 이유).
        self.assertIn(" ".join(VIOLATION.split()), [r.get("finding_text") for r in self.inserted])
        self.assertEqual(rep["r4"]["findings_inserted"], 1)

    def test_not_found_and_unwritable_rows_are_unresolved(self):
        rep = rav.run([DOC, "admin-1"], False, base="b", key="k", rows={DOC: self.row},
                      get_html=lambda url: _page(firm="다른 업체"), apply_updates=self._r4)
        self.assertEqual(rav.unresolved(rep), ["admin-1", DOC])
        self.assertNotIn("r4", rep)                                            # 쓸 것이 없으면 R4 를 부르지 않는다


class Cli(unittest.TestCase):
    def test_ids_are_required_and_normalized(self):
        self.assertEqual(rav.normalize_ids("2026008955, admin-2026008956,x-1,,"),
                         ["admin-2026008955", "admin-2026008956"])
        with self.assertRaises(SystemExit):
            rav.main([])
        self.assertEqual(rav.main(["--ids", "abc"]), 2)

    def test_default_is_dry_run(self):
        with mock.patch.dict(os.environ, {"SUPABASE_URL": "u", "SUPABASE_SERVICE_ROLE_KEY": "k"}), \
                mock.patch.object(rav, "run", return_value={"mode": "dry_run", "rows": [], "not_found": []}) as run:
            self.assertEqual(rav.main(["--ids", SEQ]), 0)
        self.assertFalse(run.call_args.kwargs["apply"])


class Workflow(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, ".github", "workflows", "grm-mfds-admin-violation-refill.yml"),
                  encoding="utf-8") as fh:
            self.wf = fh.read()

    def test_dispatch_only_dry_default_and_kr_egress(self):
        self.assertNotIn("schedule:", self.wf)
        self.assertRegex(self.wf, r"apply:\n(?:.*\n)*?\s+default: false")
        self.assertIn("MFDS_HTTP_PROXY", self.wf)
        self.assertIn("probe_mfds_egress.py", self.wf)
        self.assertIn("group: mfds-backfill", self.wf)

    def test_inputs_via_env_and_body_full_flag_matches_intake(self):
        self.assertNotRegex(self.wf, r"run:[^\n]*\$\{\{\s*inputs\.")
        self.assertIn("ENABLE_MFDS_ADMIN_BODY_FULL: ${{ vars.ENABLE_MFDS_ADMIN_BODY_FULL || 'false' }}", self.wf)
        self.assertTrue(re.search(r'args\+=\(--apply\)', self.wf))


if __name__ == "__main__":
    unittest.main()
