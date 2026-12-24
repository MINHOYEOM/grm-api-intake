# -*- coding: utf-8 -*-
"""브리프 화면 결함 두 가지의 재발 방지 (2026-12-23).

1) 요약보기에서 '이번 주 꼭 볼 5건'·목차 등 #카드 링크를 누르면 주소만 바뀌고 카드는 숨은 채였다.
   해시가 바뀔 때(hashchange·뒤로 가기)와 같은 카드를 다시 누를 때 모두, 일반 카드면 전체보기로
   바꾸고(저장 안 함) 그 카드로 가야 한다. 동작은 브라우저에서 확인했다 — 여기서는 배선이 빠지는 것을 막는다.
2) `.wrap` 과 같은 요소에 붙는 클래스가 `padding:` 축약형을 쓰면 .wrap 의 좌우 여백(36px·휴대폰 22px)을
   0 으로 덮어 본문이 화면 왼쪽 끝에 붙는다. 그런 규칙이 다시 생기지 않게 전수로 본다.
"""
import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")

# 좌우 0 이 의도인 곳: 가입 모달은 법률 문서 본문을 모달 안쪽 여백에 맞춰 0 으로 둔다.
_INTENDED = {".grm-legal-body .legal-doc"}
# 다른 팀이 따로 고치는 중(404 — 찾아보기팀). 그 수정이 main 에 들어오면 이 줄을 지운다.
_PENDING = {".nf"}


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _brief_script():
    return _read(os.path.join(WEB, "templates", "brief.html"))


class BriefHashOpensCardTest(unittest.TestCase):
    def setUp(self):
        self.t = _brief_script()
        start = self.t.index("function openHashTarget(){")
        self.fn = self.t[start:self.t.index("openHashTarget();", start)]

    def test_card_target_switches_to_full_view_without_saving(self):
        self.assertIn("t.matches('article.card')", self.fn)
        self.assertIn("setView('full', true)", self.fn)
        self.assertIn("details.rowc", self.fn)        # 표 한 줄 카드는 줄을 편다
        self.assertIn("scrollIntoView", self.fn)

    def test_every_way_in_is_wired(self):
        for needle in ("addEventListener('hashchange', openHashTarget)",
                       "addEventListener('popstate', openHashTarget)",
                       "a.hash===location.hash",       # 같은 카드 다시 누르기
                       "openHashTarget();"):           # 처음 열 때
            self.assertIn(needle, self.t)
        self.assertNotIn("openRowTarget", self.t)


def _wrap_partner_classes():
    out = set()
    for f in glob.glob(os.path.join(WEB, "templates", "*.html")):
        for m in re.finditer(r'class="([^"]*)"', _read(f)):
            names = m.group(1).split()
            if "wrap" in names:
                out.update(n for n in names if n != "wrap" and "{" not in n)
    return out


def _shorthand_rules(partners):
    hits = []
    srcs = [os.path.join(WEB, "assets", "grm.css")] + glob.glob(os.path.join(WEB, "templates", "*.html"))
    for f in srcs:
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", _read(f)):
            sel, body = m.group(1), m.group(2)
            if not re.search(r"(?:^|;)\s*padding\s*:", body):
                continue
            for s in sel.split(","):
                s = " ".join(s.split())
                last = s.split(" ")[-1] if s else ""
                if ".wrap" in last or s in _INTENDED:
                    continue
                for c in partners:
                    if re.search(r"\." + re.escape(c) + r"(?![\w-])", last) and "." + c not in _PENDING:
                        hits.append(f"{os.path.relpath(f, ROOT)}: {s}")
    return sorted(set(hits))


class WrapSidePaddingTest(unittest.TestCase):
    def test_partners_found(self):
        self.assertIn("detail-head", _wrap_partner_classes())

    def test_no_padding_shorthand_on_wrap_partners(self):
        self.assertEqual(_shorthand_rules(_wrap_partner_classes()), [],
                         ".wrap 과 같은 요소의 클래스가 padding 축약형으로 좌우 여백을 덮는다 — padding-top/bottom 으로 쓴다")


if __name__ == "__main__":
    unittest.main()
