"""운영 메일 수신 주소는 비밀값을 먼저 읽고, 없을 때만 같은 이름의 저장소 변수를 쓴다."""
import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
NAMES = ("GRM_NEWSLETTER_TEST_EMAILS", "GRM_APPROVAL_MAIL_TO", "GRM_GROWTH_REPORT_TO")


class MailRecipientEnvTest(unittest.TestCase):
    def test_secret_first_then_variable(self):
        seen = set()
        for path in sorted(WORKFLOWS.glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            for name in NAMES:
                for expr in re.findall(r"\$\{\{([^}]*\bvars\.%s\b[^}]*)\}\}" % name, text):
                    seen.add(name)
                    self.assertEqual(expr.strip(), f"secrets.{name} || vars.{name}", path.name)
        self.assertEqual(seen, set(NAMES))


if __name__ == "__main__":
    unittest.main()
