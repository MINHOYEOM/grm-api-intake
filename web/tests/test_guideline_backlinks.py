"""가이드라인 ↔ 용어·조항 양방향 게이트 (2026-12-17).

자료실 항목이 용어·조항 문서를 가리키면 그쪽(용어 카드·조항 문서 페이지)도 그 항목으로 되돌아 링크해야 한다.
빌드한 사이트 전수(국문·영문)에 건다:
  (a) 양방향 일치 — 자료실 → 용어/조항 링크마다 그쪽의 '관련 가이드라인'에 같은 항목이 있고, 반대로 그쪽의 링크는 자료실이
      실제로 건 것뿐이다(추측 금지).
  (b) 되돌림 링크가 가리키는 자료실 항목(페이지·앵커)이 실제로 있다.
  (c) 현행이 아닌 판(대체됨·초안·폐지)은 되돌림 줄에도 같은 상태 칩이 붙는다.
"""
import pathlib
import re
import shutil
import sys
import tempfile
import unittest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
WEB_DIR = TESTS_DIR.parent
for _p in (str(WEB_DIR), str(TESTS_DIR)):
    sys.path.insert(0, _p)

import guideline_backlinks as gb  # noqa: E402
import shared_site_build  # noqa: E402

_LI = re.compile(r'<li class="lib-item[^"]*" id="(lib-[^"]+)">(.*?)</li>', re.S)
_REL = re.compile(r'<p class="lib-item-rel">(.*?)</p>', re.S)
_GLOSS = re.compile(r'href="(?:\.\./)+glossary/([^/"#]+)/"')
_CLAUSE_DOC = re.compile(r'href="(?:\.\./)+(clauses/[^"#]+/)"')
_BACK = re.compile(r'<section class="[^"]*" id="gb-links">(.*?)</section>', re.S)
_BACK_LI = re.compile(r'<li[^>]*><a href="(?:\.\./)+(library/[^"#]+/#lib-[^"]+)">.*?</li>', re.S)


class GuidelineBacklinksUnitTest(unittest.TestCase):
    def test_invert_maps_terms_and_docs_in_order_with_status(self):
        cats = [{"slug": "ich", "groups": [{"items": [
            {"id": "a", "code": "Q1", "title": "T1", "status": "superseded", "status_label": "대체됨",
             "superseded_by": {"label": "Q1B", "url": "u"},
             "glossary_links": [{"href": "glossary/oos/"}], "clause_links": [{"href": "clauses/x/y/"}]},
            {"id": "b", "code": "", "title": "T2", "glossary_links": [{"href": "glossary/oos/"}]}]}]}]
        t, d = gb.invert(cats)
        self.assertEqual([r["href"] for r in t["oos"]], ["library/ich/#lib-a", "library/ich/#lib-b"])
        self.assertEqual(t["oos"][0]["status_label"], "대체됨")
        self.assertEqual(t["oos"][0]["current"]["label"], "Q1B")
        self.assertEqual(list(d), ["clauses/x/y/"])
        self.assertEqual(t["oos"][1]["status_label"], "")
        self.assertFalse(t["oos"][0]["ko_name"])
        t2, _ = gb.invert([{"slug": "mfds", "groups": [{"items": [
            {"id": "k", "title": "의약품 제조", "glossary_links": [{"href": "glossary/x/"}]}]}]}])
        self.assertTrue(t2["x"][0]["ko_name"])


class GuidelineBacklinksGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_gbl_"))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, ignore_errors=True)
        cls.out = cls._tmp / "site"
        shared_site_build.build_single_shared(cls.out, doc_pages=False)
        cls.tree = {lg: cls._read(lg) for lg in ("ko", "en")}

    @classmethod
    def _read(cls, lg):
        root = cls.out / "en" if lg == "en" else cls.out
        fwd_term, fwd_doc, anchors, chip = {}, {}, set(), {}
        for p in sorted((root / "library").glob("*/index.html")):
            slug = p.parent.name
            for m in _LI.finditer(p.read_text(encoding="utf-8")):
                href = f"library/{slug}/#{m.group(1)}"
                anchors.add(href)
                body = m.group(2)
                chip[href] = "lib-status" in body
                rel = _REL.search(body)
                if not rel:
                    continue
                for tid in _GLOSS.findall(rel.group(1)):
                    fwd_term.setdefault(tid, set()).add(href)
                for dp in _CLAUSE_DOC.findall(rel.group(1)):
                    fwd_doc.setdefault(dp, set()).add(href)
        back_term, back_doc, back_chip = {}, {}, {}
        for p in (root / "glossary").glob("*/index.html"):
            back_term[p.parent.name] = cls._back(p, back_chip)
        for p in (root / "clauses").glob("*/*/index.html"):
            dp = p.relative_to(root).as_posix()[: -len("index.html")]
            back_doc[dp] = cls._back(p, back_chip)
        return {"root": root, "fwd_term": fwd_term, "fwd_doc": fwd_doc, "anchors": anchors, "chip": chip,
                "back_term": back_term, "back_doc": back_doc, "back_chip": back_chip}

    @staticmethod
    def _back(path, back_chip):
        m = _BACK.search(path.read_text(encoding="utf-8"))
        hrefs = set()
        if m:
            for li in _BACK_LI.finditer(m.group(1)):
                hrefs.add(li.group(1))
                back_chip[(str(path), li.group(1))] = "lib-status" in li.group(0)
        return hrefs

    def test_gate_is_not_vacuous(self):
        for lg, t in self.tree.items():
            with self.subTest(lang=lg):
                self.assertGreater(len(t["anchors"]), 100)
                self.assertGreater(len(t["fwd_term"]), 20)
                self.assertGreater(len(t["fwd_doc"]), 3)
                self.assertGreater(sum(1 for v in t["back_term"].values() if v), 20)
                self.assertGreater(sum(1 for v in t["back_doc"].values() if v), 3)

    def test_library_links_are_linked_back(self):
        for lg, t in self.tree.items():
            miss = [(k, h) for k, hs in t["fwd_term"].items() for h in hs if h not in t["back_term"].get(k, set())]
            miss += [(k, h) for k, hs in t["fwd_doc"].items() for h in hs if h not in t["back_doc"].get(k, set())]
            self.assertEqual(miss[:10], [], f"[{lg}] 되돌림 누락 {len(miss)}건")

    def test_backlinks_are_backed_by_the_library(self):
        for lg, t in self.tree.items():
            bad = [(k, h) for k, hs in t["back_term"].items() for h in hs if h not in t["fwd_term"].get(k, set())]
            bad += [(k, h) for k, hs in t["back_doc"].items() for h in hs if h not in t["fwd_doc"].get(k, set())]
            self.assertEqual(bad[:10], [], f"[{lg}] 근거 없는 되돌림 {len(bad)}건")

    def test_backlinks_point_at_existing_library_items(self):
        for lg, t in self.tree.items():
            gone = [(k, h) for d in (t["back_term"], t["back_doc"]) for k, hs in d.items() for h in hs
                    if h not in t["anchors"]]
            self.assertEqual(gone[:10], [], f"[{lg}] 없는 자료실 항목을 가리키는 링크 {len(gone)}건")

    def test_non_current_editions_keep_their_status_chip(self):
        n = 0
        for lg, t in self.tree.items():
            for (_path, href), has in t["back_chip"].items():
                n += 1
                self.assertEqual(has, t["chip"][href], f"[{lg}] {href} 상태 칩 불일치")
        self.assertGreater(n, 50)


if __name__ == "__main__":
    unittest.main()
