"""CI 디스커버리 shim — 실제 테스트는 `web/tests/test_newsletter_subscribers_en.py`.

tests/ 만 순회하는 `python -m unittest discover -s tests` 용. TestCase 하위클래스를 전수 자동 re-export 한다
(test_web_signup_path_alarm.py 와 동형 — 수동 목록 표류 방지).
"""
import inspect
import pathlib
import sys
import unittest

_WEB_TESTS = pathlib.Path(__file__).resolve().parent.parent / "web" / "tests"
sys.path.insert(0, str(_WEB_TESTS))

import test_newsletter_subscribers_en as _web_mod  # noqa: E402

_EXPORTED = []
for _name, _obj in inspect.getmembers(_web_mod, inspect.isclass):
    if issubclass(_obj, unittest.TestCase) and _obj is not unittest.TestCase:
        globals()[_name] = _obj
        _EXPORTED.append(_name)


class WebNewsletterSubscribersEnShimCoverageTest(unittest.TestCase):
    def test_every_web_testcase_is_reexported(self):
        src = (_WEB_TESTS / "test_newsletter_subscribers_en.py").read_text(encoding="utf-8")
        defined = {ln.split("class ", 1)[1].split("(", 1)[0]
                   for ln in src.splitlines()
                   if ln.startswith("class ") and "unittest.TestCase" in ln}
        self.assertTrue(defined)
        self.assertEqual(defined - set(_EXPORTED), set(), "CI 에서 실행되지 않는 웹 TestCase 가 있다")
