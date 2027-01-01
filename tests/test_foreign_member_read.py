"""249 의 회사 이름 규칙(foreign_holder_key)이 받기 도구(foreign_permit_sync.holder_key)와 갈라지지 않게 한다. 오프라인."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import foreign_permit_sync as fp  # noqa: E402

SQL = (ROOT / "web" / "migrations" / "249_foreign_member_read.sql").read_text(encoding="utf-8")
CASES = (ROOT / "tests" / "sql" / "foreign_member_read.sql").read_text(encoding="utf-8")


class NameKey(unittest.TestCase):
    def test_sql_cases_hold_for_the_python_key(self):
        block = CASES[CASES.index("select * from (values"):CASES.index("v(name, key)")]
        pairs = re.findall(r"\('((?:[^']|'')*)', '([^']*)'\)", block)
        self.assertGreaterEqual(len(pairs), 10)
        for name, key in pairs:
            self.assertEqual(fp.holder_key(name.replace("''", "'")), key, name)

    def test_legal_forms_are_the_same_set(self):
        body = SQL[SQL.index("function public.foreign_holder_key"):]
        body = body[:body.index("$$;")]
        self.assertEqual(dict(re.findall(r"'\\m(\w+)\\M', '(\w+)'", body)), fp._LEGAL)


if __name__ == "__main__":
    unittest.main()
