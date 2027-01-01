"""회원 시그널의 같은 함수를 이어서 고치는 migration 이 재적용 순서표(web/migrations/checks/member_signal_order.sql)에서 빠지지 않게 한다. 오프라인."""
import re
import unittest
from pathlib import Path

MIG = Path(__file__).resolve().parent.parent / "web" / "migrations"
DOC = (MIG / "checks" / "member_signal_order.sql").read_text(encoding="utf-8")
FUNCS = "member_signal_list_for|mfds_item_form|member_consign_links|member_signal_gmp_notice"


class Order(unittest.TestCase):
    def test_every_migration_that_changes_these_functions_is_listed(self):
        found = {}
        for p in sorted(MIG.glob("[0-9][0-9][0-9]_*.sql")):
            n = int(p.name[:3])
            if n >= 236:
                text = p.read_text(encoding="utf-8")
                hit = set(re.findall(rf"create or replace function public\.({FUNCS})\(", text)) | set(re.findall(rf"pg_get_functiondef\('public\.({FUNCS})\(", text))
                if hit:
                    found[n] = hit
        order = [int(x) for x in re.search(r"^--   (236(?: → \d{3})+)$", DOC, re.M)[1].split(" → ")]
        self.assertEqual(order, sorted(found))
        listed = {(int(n), f) for n, f in re.findall(r"^  \((\d{3}), '(\w+)'", DOC, re.M)}
        self.assertEqual({n for n, _f in listed}, set(found))
        for n, f in listed:                                                    # 표의 줄은 그 migration 이 정말 고치는 함수다
            self.assertIn(f, found[n] | ({"mfds_item_form"} if n == 236 else set()))

    def test_the_check_only_reads(self):
        code = re.sub(r"--[^\n]*", "", DOC)
        self.assertEqual(code.count(";"), 1)
        self.assertNotRegex(code, r"(?i)\b(insert|update|delete|drop|alter|create|grant|execute|do)\b")


if __name__ == "__main__":
    unittest.main()
