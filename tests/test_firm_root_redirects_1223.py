"""[2026-12-23] /firm/·/inspector/ 404 수리 — 면이 없는 루트 주소를 /findings/ 아래 진짜 주소로 잇는다.

- 정확한 주소만(와일드카드 없음). 쿼리(?key=)는 Cloudflare Pages 가 그대로 넘긴다(라이브 /findings/browse/ 로 확인).
- 대상은 실제로 서는 화면이어야 한다(findings/firm/·findings/inspector/).
- 404 본문은 .wrap 의 좌우 패딩을 덮지 않는다.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))

import render  # noqa: E402


class FirmRootRedirectTest(unittest.TestCase):
    def test_exact_rules(self):
        rules = dict(render.RETIRED_PAGE_REDIRECTS)
        for pre in ("", "/en"):
            for kind in ("firm", "inspector"):
                for src in (f"{pre}/{kind}/", f"{pre}/{kind}/index.html"):
                    self.assertEqual(rules.get(src), f"{pre}/findings/{kind}/", src)
        self.assertFalse([s for s, _ in render.RETIRED_PAGE_REDIRECTS if "*" in s or ":" in s])

    def test_redirects_txt_lines(self):
        txt = render.build_redirects_txt(list(render.RETIRED_PAGE_REDIRECTS))
        self.assertIn("/en/firm/index.html /en/findings/firm/ 301", txt)
        self.assertIn("/firm/index.html /findings/firm/ 301", txt)
        self.assertIn("/en/inspector/index.html /en/findings/inspector/ 301", txt)

    def test_404_keeps_side_padding(self):
        tpl = (ROOT / "web" / "templates" / "404.html").read_text(encoding="utf-8")
        self.assertIn('class="wrap nf"', tpl)
        self.assertNotIn(".nf{padding:", tpl)
        self.assertIn(".nf{padding-top:64px;padding-bottom:40px}", tpl)


if __name__ == "__main__":
    unittest.main()
