"""[캐나다 C.02 원문 2026-12-16] 캐나다 조항 지적사례 페이지(`/findings/clause/ca-c-02-*/`)의 '조항 내용' 가드.

막는 것:
- 캐나다 조항 페이지가 원문 없이 나가는 것(조항 페이지가 서는 섹션마다 원문·국문 번역·출처·기준일이 있어야 한다).
- 원문 손실(데이터는 공식 XML 그대로, 화면은 태그를 벗기면 원문 글자 그대로).
- 번역 검사기(web/clause_translation.check) 실격·항 번호 어긋남·낡은 번역(원문 해시가 바뀐 번역)이 실리는 것.
- 영문 트리에 국문 번역이 실리는 것.
뮤테이션: `HcClauseTextMutationTest` 가 번역·원문을 빼 보고 위 가드가 실제로 빨개지는지 잰다.
"""
import copy
import hashlib
import html as _html
import json
import pathlib
import re
import sys
import unittest
from unittest import mock

WEB = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

import clause_translation  # noqa: E402
import render  # noqa: E402

_TAG = re.compile(r"<[^>]+>")
_LAB = re.compile(r"^(\([0-9A-Za-z.]{1,6}\))\s")


def _plain(markup) -> str:
    return _html.unescape(_TAG.sub("", str(markup)))


class HcClauseTextDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads(render.HC_CLAUSE_TEXT_PATH.read_text(encoding="utf-8"))
        cls.hc = render.load_hc_clause_text()
        docs = render.load_findings_docs()
        terms = json.loads(render.GLOSSARY_FILE.read_text(encoding="utf-8"))
        cls.views = [v for v in render.build_clause_views(
            docs, render.load_cfr_catalog(), terms, clauses_by_doc=render.load_findings_clauses())
            if v.get("family") == "hc"]

    def test_source_is_pinned_official_xml_with_current_to(self):
        src = self.raw["source"]
        self.assertRegex(src["current_to"], r"^\d{4}-\d{2}-\d{2}$")
        rf = src["retrieved_from"]
        self.assertEqual(rf["repository"], "https://github.com/justicecanada/laws-lois-xml")
        self.assertEqual(rf["path"], "eng/regulations/C.R.C.,_c._870.xml")
        self.assertRegex(rf["commit"], r"^[0-9a-f]{40}$")
        self.assertRegex(rf["blob_sha"], r"^[0-9a-f]{40}$")

    def test_every_hc_clause_page_has_text_translation_source_and_date(self):
        self.assertGreaterEqual(len(self.views), 20, "캐나다 조항 페이지를 못 찾았다 — 추출이 깨졌나?")
        bad = []
        for v in self.views:
            c = self.hc.get(v["section"])
            if not c:
                bad.append(f"{v['section']}: 원문 없음")
                continue
            for k in ("text", "text_ko", "title_ko", "url", "current_to"):
                if not (c.get(k) or "").strip():
                    bad.append(f"{v['section']}: {k} 없음")
        self.assertEqual(bad, [])

    def test_text_hash_and_structure(self):
        for c in self.raw["clauses"]:
            with self.subTest(c["number"]):
                self.assertEqual(c["sha"], hashlib.sha256(c["text"].encode("utf-8")).hexdigest()[:16],
                                 "원문을 손으로 고쳤다 — 공식 XML 에서 다시 뽑는다")
                self.assertEqual(c["text_ko_sha"], c["sha"], "번역한 원문과 지금 원문이 다르다")
                self.assertEqual(len(c["depths"]), len(clause_translation.paragraphs(c["text"])))
                self.assertTrue(c["url"].startswith("https://laws-lois.justice.gc.ca/eng/regulations/C.R.C.,_c._870/"))

    def test_translation_passes_checker_and_labels_match(self):
        bad = {}
        for c in self.raw["clauses"]:
            probs = clause_translation.check(c["text"], c["text_ko"], c["title"], c["title_ko"])
            for i, (e, k) in enumerate(zip(clause_translation.paragraphs(c["text"]),
                                           clause_translation.paragraphs(c["text_ko"])), 1):
                me, mk = _LAB.match(e), _LAB.match(k)
                if (me and me.group(1)) != (mk and mk.group(1)):
                    probs.append(f"label:p{i}")
            if probs:
                bad[c["number"]] = probs
        self.assertEqual(bad, {})

    def _reading(self, v, lang, hc=None):
        return render.build_clause_reading(
            v, lang=lang, text_view={}, rel_root="../../../", tooltip_definitions={}, tooltip_surfaces={},
            hc_text=self.hc if hc is None else hc)

    def test_korean_tree_pairs_source_left_translation_right(self):
        for v in self.views:
            with self.subTest(v["section"]):
                r = self._reading(v, "ko")
                self.assertIsNotNone(r)
                self.assertEqual(r["mode"], "pair")
                self.assertEqual(r["src_lang"], "en")
                self.assertEqual(r["source"]["label"], "Justice Laws")
                self.assertTrue(r["source"]["version"].startswith("Current to "))
                self.assertTrue(all(c["ko"] is not None for it in r["items"] for c in [it["head"]] + it["subs"]))

    def test_reading_is_lossless(self):
        for v in self.views:
            c = self.hc[v["section"]]
            r = self._reading(v, "ko")
            cells = [c2 for it in r["items"] for c2 in [it["head"]] + it["subs"]]
            src = "\n\n".join((x["label"] + " " if x["label"] else "") + _plain(x["src"]) for x in cells)
            ko = "\n\n".join((x["label"] + " " if x["label"] else "") + _plain(x["ko"]) for x in cells)
            with self.subTest(v["section"]):
                self.assertEqual(src, c["text"])
                self.assertEqual(ko, c["text_ko"])

    def test_english_tree_has_source_only(self):
        for v in self.views:
            r = self._reading(v, "en")
            with self.subTest(v["section"]):
                self.assertEqual(r["mode"], "single")
                self.assertEqual(r["title_ko"], "")
                self.assertTrue(all(c["ko"] is None for it in r["items"] for c in [it["head"]] + it["subs"]))

    def test_stale_translation_is_dropped(self):
        tmp = copy.deepcopy(self.raw)
        tmp["clauses"][0]["text_ko_sha"] = "0" * 16
        p = pathlib.Path(self.id().replace(".", "_") + ".json")
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / p.name
            f.write_text(json.dumps(tmp, ensure_ascii=False), encoding="utf-8")
            got = render.load_hc_clause_text(f)
        self.assertEqual(got[tmp["clauses"][0]["number"]]["text_ko"], "")


class HcClauseTextMutationTest(unittest.TestCase):
    """기능을 하나씩 망가뜨려 위 가드가 실제로 빨개지는지 잰다."""

    def _red(self, name, hc=None):
        """그 시험 하나를 돌린다. hc 를 주면 데이터 로더를 그 값으로 바꿔 끼운다(setUpClass 가 다시 읽어도 같은 값)."""
        res = unittest.TestResult()
        if hc is None:
            unittest.TestSuite([HcClauseTextDataTest(name)]).run(res)
        else:
            with mock.patch.object(render, "load_hc_clause_text", lambda *a, **k: hc):
                unittest.TestSuite([HcClauseTextDataTest(name)]).run(res)
        HcClauseTextDataTest.setUpClass()
        return bool(res.failures or res.errors)

    def test_missing_section_turns_red(self):
        hc = render.load_hc_clause_text()
        hc.pop("C.02.015")
        self.assertTrue(self._red("test_every_hc_clause_page_has_text_translation_source_and_date", hc=hc))

    def test_missing_translation_turns_red(self):
        hc = {k: {**v, "text_ko": ""} for k, v in render.load_hc_clause_text().items()}
        self.assertTrue(self._red("test_korean_tree_pairs_source_left_translation_right", hc=hc))

    def test_truncation_turns_lossless_red(self):
        real = render.clause_reading_markup

        def cut(text, *a, **k):
            return real(text[:40], *a, **k)
        with mock.patch.object(render, "clause_reading_markup", cut):
            self.assertTrue(self._red("test_reading_is_lossless"))


if __name__ == "__main__":
    unittest.main()
