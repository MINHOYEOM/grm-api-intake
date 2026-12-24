# -*- coding: utf-8 -*-
"""호별 준비 메모(company/editorial/prep/{날짜}.md)와 데스크 지시문의 약속.

준비 메모는 공개 저장소에 올라가고, 데스크만 '확인 전 메모'로 읽는다.
  1) 데스크 지시문(실발행·next 두 벌)이 같은 문구로 — 날짜 이름 하나만, 없으면 그대로 진행,
     확인한 사실만 search_findings 로, 조치 배정은 바꾸지 않음 — 를 말한다.
     예외는 `승격 후보` 절 하나다 — Tier 1 이어도 후보로 남기되 실을지는 데스크가 정한다.
  2) 준비 메모 파일 이름은 발행일(YYYY-MM-DD.md)이고, 내부 식별자·PC 경로·운영 저장소 이름이 없다.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ED = os.path.join(ROOT, "company", "editorial")
PREP = os.path.join(ED, "prep")

DESK_NEEDLES = (
    "`company/editorial/prep/{run_date_kst}.md`",
    "이 날짜 이름의 파일 하나만",
    "없으면 건너뛰고 그대로 진행한다",
    "확인한 사실만 `search_findings`",
    "조치 배정(1항)·샤드(2항)를 바꾸지 않으며",
    "`## 승격 후보` 절에 원문 주소가 적힌 행은 Tier 1 이라는 까닭만으로 `skip` 하지 않는다",
    "실을지는 Tier 2 와 같은 기준으로 데스크가 정하고",
    "그 절에는 대표가 승인한 것만 적는다",
)
# 공개되면 안 되는 내부 흔적: DB 테이블·카드 id 필드·PC 경로·운영 폴더.
_INTERNAL = re.compile(
    r"web_card_id|document_id|raw_signals|import_alert_event|supabase|(?<![A-Za-z])[A-Za-z]:[\\/]|_ops/|_wt-|scratchpad",
    re.I,
)


def _read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


class DeskReadsPrepTest(unittest.TestCase):
    def test_both_desk_copies_say_the_same(self):
        for folder in ((ED,), (ED, "next")):
            text = _read(*folder, "desk.md")
            for needle in DESK_NEEDLES:
                with self.subTest(folder=folder[-1], needle=needle):
                    self.assertIn(needle, text)


class PrepFilesTest(unittest.TestCase):
    def files(self):
        return sorted(n for n in os.listdir(PREP)) if os.path.isdir(PREP) else []

    def test_names_are_issue_dates(self):
        bad = [n for n in self.files() if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", n)]
        self.assertEqual(bad, [], "준비 메모 이름은 발행일 YYYY-MM-DD.md 만")

    def test_no_internal_traces(self):
        hits = {}
        for name in self.files():
            found = _INTERNAL.findall(_read(PREP, name))
            if found:
                hits[name] = sorted(set(found))
        self.assertEqual(hits, {}, "준비 메모에 내부 식별자·경로가 있다")

    def test_says_desk_selects(self):
        for name in self.files():
            with self.subTest(name):
                self.assertIn("참고", _read(PREP, name))


if __name__ == "__main__":
    unittest.main()
