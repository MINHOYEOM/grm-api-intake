"""[국문 목차 미리보기 2026-12-25] 조항 원문 문서 목차(`/clauses/<원천>/<문서>/`)의 무제목 문단 미리보기.

국문 목차는 번역(text_ko)이 있어도 원문 영어로 미리보기를 만들고 있었다(EU GMP 장·부속서 25개 + MHRA 데이터 무결성 =
26개 문서 1,184문단). 고정하는 것:
  · 국문 목차: 번역이 있는 무제목 문단은 국문 첫머리 — 영어로 남은 문단 0.
  · 번역이 없는 문단(ICH Q7·Q9·Q10)은 종전대로 원문 미리보기(lang 표시 포함).
  · 영문 목차는 바뀌지 않는다 — 원문 미리보기 그대로, 국문 미리보기는 한 글자도 실리지 않는다.
템플릿을 실제로 그려서(clauses_doc.html, 사이트 전체 빌드 없이) 본다.
"""
from __future__ import annotations

import html
import re
import sys
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
for p in (str(WEB), str(WEB.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import clause_text_page as ct  # noqa: E402
import render  # noqa: E402

LI = re.compile(r'<li id="(c-[^"]+)"[^>]*>(.*?)</li>', re.S)


def _text(li: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", li))


def _render_docs(lang: str):
    """언어 트리의 문서마다 (문서 뷰, {anchor: li 안쪽 html}) — 렌더와 같은 함수(clause_front_rows)·같은 템플릿."""
    view = ct.build(ct.for_lang(ct.load_sources(), lang))
    env = render._make_env(lang, render.Translator(lang))
    tpl = env.get_template("clauses_doc.html")
    for s in view["sources"]:
        for d in s["docs"]:
            h = tpl.render(doc=render.clause_front_rows(d), lang=lang, rel_root="../../../",
                           guideline_links=[], page_title="t", nav_active="findings")
            yield d, dict(LI.findall(h))


class DocIndexPreviewKoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ko = list(_render_docs("ko"))
        cls.en = list(_render_docs("en"))

    def test_ko_index_has_no_english_preview_where_translation_exists(self):
        fixed = left = 0
        docs = set()
        for d, lis in self.ko:
            if d["source"]["lang"] == "ko":
                continue
            for c in d["clauses"]:
                if not c["href"] or c["title"] or not c["text_ko"]:
                    continue
                li = lis[c["anchor"]]
                text = _text(li)
                if c["preview"] and c["preview"] in text:
                    left += 1
                self.assertIn(c["preview_ko"], text, c["id"])
                self.assertNotIn(f'lang="{d["source"]["lang"]}"', li, c["id"])
                fixed += 1
                docs.add((d["source_key"], d["key"]))
        self.assertEqual(left, 0)
        # 12-25 실측: 26개 문서 1,184문단 — 번역이 늘면 같이 늘어난다(줄면 번역이 빠진 것)
        self.assertGreaterEqual(fixed, 1184)
        self.assertGreaterEqual(len(docs), 26)

    def test_untranslated_ich_keeps_original_preview(self):
        seen = 0
        for d, lis in self.ko:
            if d["source_key"] != "ich" or d["key"] not in ("q7", "q9", "q10"):
                continue
            for c in d["clauses"]:
                if not c["href"] or c["title"]:
                    continue
                self.assertFalse(c["text_ko"], c["id"])   # 번역이 생기면 이 시험을 고쳐 국문 쪽으로 옮긴다
                li = lis[c["anchor"]]
                self.assertIn(f'lang="{d["source"]["lang"]}"', li, c["id"])
                self.assertIn(c["preview"], _text(li), c["id"])
                seen += 1
        self.assertGreater(seen, 300)

    def test_en_index_unchanged(self):
        n = 0
        for d, lis in self.en:
            for c in d["clauses"]:
                if not c["href"] or c["title"]:
                    continue
                li = lis[c["anchor"]]
                self.assertIn(f'lang="{d["source"]["lang"]}"', li, c["id"])
                self.assertIn(c["preview"], _text(li), c["id"])
                self.assertIsNone(re.search("[가-힣]", li), c["id"])
                n += 1
        self.assertGreater(n, 1500)


if __name__ == "__main__":
    unittest.main()
