"""205 firm_mfds_timeline — 업체 화면 국내(식약처) 기록 RPC 의 경계 시험.

anon 은 함수 실행만 하고 표는 닫힌 채, 방문자가 읽을 수 없는 행·지난 적합판정·추정 판정일은 싣지 않는다.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL = (ROOT / "web/migrations/205_firm_mfds_timeline.sql").read_text(encoding="utf-8")
FN = "public.firm_mfds_timeline(text)"
CLOSED_TABLES = ("findings", "raw_signals", "mfds_gmp_cert", "firm_event")


def _code(sql):
    """주석을 뺀 본문(주석 속 낱말이 시험을 통과시키지 않게)."""
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


CODE = _code(SQL)


class FirmMfdsTimelineGrantsTest(unittest.TestCase):
    def test_revoke_all_three_roles_before_grant(self):
        revoke = re.search(r"revoke all on function public\.firm_mfds_timeline\(text\)\s+from\s+([^;]+);", CODE)
        grant = re.search(r"grant execute on function public\.firm_mfds_timeline\(text\)\s+to\s+([^;]+);", CODE)
        self.assertIsNotNone(revoke)
        self.assertIsNotNone(grant)
        self.assertEqual({r.strip() for r in revoke.group(1).split(",")}, {"public", "anon", "authenticated"})
        self.assertEqual({r.strip() for r in grant.group(1).split(",")}, {"anon", "authenticated"})
        self.assertLess(revoke.start(), grant.start())

    def test_only_grant_is_execute_on_this_function(self):
        grants = re.findall(r"\bgrant\b[^;]*;", CODE, flags=re.I)
        self.assertEqual(len(grants), 1, grants)
        self.assertIn("execute on function public.firm_mfds_timeline(text)", grants[0])

    def test_tables_stay_closed(self):
        for table in CLOSED_TABLES:
            self.assertNotRegex(CODE, rf"(?i)\b(grant|alter)\b[^;]*\b{table}\b")
        self.assertNotRegex(CODE, r"(?i)\bcreate\s+policy\b|\bdisable\s+row\s+level\b")

    def test_security_definer_with_fixed_search_path(self):
        self.assertIn("security definer", CODE)
        self.assertIn("set search_path = public", CODE)
        self.assertIn("stable", CODE)


class FirmMfdsTimelineRowsTest(unittest.TestCase):
    def test_public_read_conditions(self):
        # findings_public_read 와 같은 세 조건 — security definer 라 정책을 거치지 않는다.
        self.assertIn("f.scope_status = 'ok'", CODE)
        self.assertIn("f.review_status <> 'rejected'", CODE)
        self.assertIn("(f.finding_text_ko <> '' or f.finding_language = 'KO')", CODE)

    def test_does_not_read_firm_event(self):
        # firm_event 의 식약처 행은 공개 조건 없이 담겨 있다(숨김 행 포함).
        self.assertNotRegex(CODE, r"\bpublic\.firm_event\b(?!_)")

    def test_certs_only_valid_today_and_no_estimated_date(self):
        self.assertIn("c.valid_until >= current_date", CODE)
        self.assertNotIn("judged_est", CODE)
        self.assertNotRegex(CODE, r"interval\s+'3 years'|- interval")

    def test_structured_fields_passed_whole(self):
        for field in ("PRDUCT", "RTRVL_RESN", "ADM_DISPS_NAME"):
            self.assertRegex(CODE, rf"nullif\(btrim\(e\.j ->> '{field}'\), ''\)")
        # 저장 단계·함수에서 자르지 않는다 — 줄이는 것은 화면 몫.
        self.assertNotRegex(CODE, r"(?i)\b(left|substr|substring)\s*\(")

    def test_item_seq_digits_only(self):
        self.assertIn("'item_seq', case when btrim(coalesce(e.j ->> 'ITEM_SEQ', '')) ~ '^\\d{1,12}$'", CODE)

    def test_key_bounded(self):
        self.assertIn("between 1 and 200", CODE)


if __name__ == "__main__":
    unittest.main()
