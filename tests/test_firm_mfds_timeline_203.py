"""203 firm_mfds_timeline — 업체 화면 국내(식약처) 기록 RPC 의 경계 시험.

anon 은 함수 실행만 하고 표는 닫힌 채, 방문자가 읽을 수 없는 행·지난 적합판정·추정 판정일은 싣지 않는다.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL = (ROOT / "web/migrations/203_firm_mfds_timeline.sql").read_text(encoding="utf-8")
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

    def test_ref_for_dedupe(self):
        self.assertIn("'ref', e.ref,", CODE)

    def test_key_bounded(self):
        self.assertIn("between 1 and 200", CODE)

    def test_no_business_number_in_response(self):
        # 사업자번호(BIZRNO·bizrno)는 대조에만 쓰고 공개 응답에는 싣지 않는다.
        self.assertNotRegex(CODE, r"(?i)bizrno")

    def test_one_alias_row_samhyun(self):
        rows = re.findall(r"insert into public\.firm_alias \(alias_key, canonical_key\) values\s*(.*?)\s*on conflict \(alias_key\) do nothing;", CODE, re.S)
        self.assertEqual(rows, ["('(주)삼현제약', '주식회사삼현제약')"])
        self.assertNotRegex(CODE, r"(?i)\b(update|delete)\b")

    def test_rollback_file(self):
        down = (Path(__file__).resolve().parent.parent / "web" / "migrations" / "rollback"
                / "203_firm_mfds_timeline_down.sql").read_text(encoding="utf-8")
        body = "\n".join(l for l in down.splitlines() if not l.lstrip().startswith("--"))
        self.assertIn("drop function if exists public.firm_mfds_timeline(text);", body)
        self.assertIn("where alias_key = '(주)삼현제약' and canonical_key = '주식회사삼현제약';", body)
        self.assertNotRegex(body, r"(?i)\b(drop table|truncate|alter)\b")


if __name__ == "__main__":
    unittest.main()
