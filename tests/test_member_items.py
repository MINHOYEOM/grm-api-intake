"""221 회원 자료(회사·제품·원료·메모·답) — 화면과 작업이 지켜야 할 선. 실제 접근 시험은 tests/sql/member_items.sql."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLES = r"member_(?:item|note|answer)"


def _files(*globs):
    for g in globs:
        yield from ROOT.glob(g)


class MemberItemsBoundaryTest(unittest.TestCase):
    def test_screens_never_address_the_tables_directly(self):
        """표를 REST 로 직접 부르면 거르는 값이 주소에 실려 접속 기록에 남는다 — 함수(rpc)로만 부른다."""
        direct = re.compile(r"""from\(\s*["'`]%s["'`]|rest/v1/%s\b""" % (TABLES, TABLES))
        bad = [str(p.relative_to(ROOT)) for p in _files("web/assets/*.js", "web/templates/**/*.html")
               if direct.search(p.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])
        for sample in ('sb.from("member_item").select()', "/rest/v1/member_note?signal_id=eq.x"):
            self.assertRegex(sample, direct)

    def test_admin_functions_do_not_read_member_data(self):
        """관리 화면에서도 회원의 회사·메모를 펼쳐 보지 않는다."""
        files = list(_files("supabase/functions/**/*.ts"))
        self.assertTrue(files)
        bad = [str(p.relative_to(ROOT)) for p in files if re.search(TABLES, p.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
