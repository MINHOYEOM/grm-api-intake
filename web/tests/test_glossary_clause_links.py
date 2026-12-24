"""용어 카드 → 조항 페이지 링크 게이트 (2026-12-17, 4축 연결 — 용어→조항).

규칙 두 개를 **빌드한 사이트 전체**에 건다(한 번 지은 사이트를 읽는다 — 예시 몇 개가 아니라 전수):
  (a) 양방향 일치 — 조항 페이지(/clauses/…·/findings/clause/…)가 용어 카드로 링크하면 그 용어 카드의
      '이 용어가 연결된 조항' 블록도 그 조항 페이지로 되돌아 링크한다. 반대로 카드의 조항 링크는 그 조항 페이지가
      실제로 그 용어를 링크한 것뿐이다(근거 없는 연결 금지).
  (b) 카드의 조항 링크는 실제로 생성된 조항 페이지를 가리킨다(깨진 링크·색인 페이지 불가).
국문·영문 트리 모두. 순수 함수 단위 시험은 아래 클래스.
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

import glossary_clause_links as gcl  # noqa: E402
import shared_site_build  # noqa: E402

_TERM_HREF = re.compile(r'href="((?:\.\./)*)glossary/([a-z0-9][a-z0-9-]*)/"')
_ANY_HREF = re.compile(r'href="((?:\.\./)+)([^"#?]+)"')
_BLOCK = re.compile(r'<section class="gt-sec" id="gt-clauses">(.*?)</section>', re.S)


class GlossaryClauseLinksUnitTest(unittest.TestCase):
    def test_site_href_keeps_only_clause_pages_of_that_language(self):
        self.assertEqual(gcl.site_href("clauses/a/b/index.html", ""), "clauses/a/b/")
        self.assertEqual(gcl.site_href("findings/clause/x/index.html", ""), "findings/clause/x/")
        self.assertEqual(gcl.site_href("en/clauses/a/b/index.html", "en/"), "clauses/a/b/")
        self.assertEqual(gcl.site_href("en/clauses/a/b/index.html", ""), "")
        self.assertEqual(gcl.site_href("clauses/a/b/index.html", "en/"), "")
        self.assertEqual(gcl.site_href("glossary/x/index.html", ""), "")
        self.assertEqual(gcl.site_href("clauses/a/b/other.html", ""), "")

    def test_scan_reads_written_files_and_skips_unknown_pages(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "clauses/a/1").mkdir(parents=True)
            (root / "clauses/a/1/index.html").write_text(
                '<a href="../../../glossary/oos/">x</a><a href="../../../glossary/index.html">y</a>', encoding="utf-8")
            (root / "clauses/a").mkdir(exist_ok=True)
            (root / "clauses/a/index.html").write_text('<a href="../../glossary/oos/">x</a>', encoding="utf-8")
            got = gcl.scan_clause_pages(root, ["clauses/a/1/index.html", "clauses/a/index.html"], "",
                                        {"clauses/a/1/"})
            self.assertEqual(got, {"clauses/a/1/": {"oos"}})

    def test_scan_uses_ids_taken_at_write_time_without_opening_files(self):
        with tempfile.TemporaryDirectory() as d:   # 파일이 하나도 없다 — 열면 FileNotFoundError
            files = ["clauses/a/1/index.html", "clauses/a/2/index.html"]
            seen = {files[0]: gcl.page_term_ids(files[0], '<a href="../../../glossary/oos/">x</a>'),
                    files[1]: gcl.page_term_ids(files[1], "<p>링크 없음</p>")}
            self.assertEqual(seen, {files[0]: {"oos"}, files[1]: set()})
            self.assertEqual(gcl.scan_clause_pages(pathlib.Path(d), files, "", {"clauses/a/1/", "clauses/a/2/"}, seen),
                             {"clauses/a/1/": {"oos"}})

    def test_scan_reads_a_page_that_was_not_recorded_and_stops_if_it_is_missing(self):
        """쓸 때 기록하지 않은 페이지(이미 있던 파일·다른 경로로 쓴 파일)는 조용히 비지 않는다 — 읽거나 멈춘다."""
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "clauses/a/2").mkdir(parents=True)
            (root / "clauses/a/2/index.html").write_text('<a href="../../../glossary/capa/">x</a>', encoding="utf-8")
            files = ["clauses/a/1/index.html", "clauses/a/2/index.html"]
            known, seen = {"clauses/a/1/", "clauses/a/2/", "clauses/a/3/"}, {files[0]: {"oos"}}
            self.assertEqual(gcl.scan_clause_pages(root, files, "", known, seen),
                             {"clauses/a/1/": {"oos"}, "clauses/a/2/": {"capa"}})
            with self.assertRaises(FileNotFoundError):
                gcl.scan_clause_pages(root, files + ["clauses/a/3/index.html"], "", known, seen)

    def test_page_term_ids_covers_both_languages_and_only_clause_pages(self):
        html = '<a href="../../../glossary/oos/">x</a>'
        for f in ("clauses/a/1/index.html", "en/clauses/a/1/index.html", "en/findings/clause/x/index.html"):
            self.assertEqual(gcl.page_term_ids(f, html), {"oos"}, f)
        self.assertIsNone(gcl.page_term_ids("glossary/oos/index.html", html))

    def test_invert_and_groups_are_deterministic(self):
        inv = gcl.invert({"clauses/b/1/": {"x"}, "clauses/a/2/": {"x", "y"}})
        self.assertEqual(inv, {"x": ["clauses/a/2/", "clauses/b/1/"], "y": ["clauses/a/2/"]})
        labels = {"clauses/a/2/": {"group": "A", "code": "A 2", "title": "t"},
                  "clauses/b/1/": {"group": "B", "code": "B 1"}}
        g = gcl.groups_for_term(inv["x"], labels)
        self.assertEqual([(x["label"], x["n"]) for x in g], [("A", 1), ("B", 1)])
        self.assertEqual(g[1]["items"][0], {"href": "clauses/b/1/", "label": "B 1", "title": ""})
        self.assertEqual(gcl.groups_for_term(["clauses/zzz/"], labels), [])


class GlossaryClauseLinksGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_gcl_"))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, ignore_errors=True)
        cls.out = cls._tmp / "site"
        shared_site_build.build_single_shared(cls.out, doc_pages=False)
        cls.tree = {lg: cls._read_tree(lg) for lg in ("ko", "en")}

    @classmethod
    def _read_tree(cls, lg):
        root = cls.out / "en" if lg == "en" else cls.out
        terms = {p.parent.name: p for p in (root / "glossary").glob("*/index.html")}
        clause_pages: dict = {}
        for sub in gcl.CLAUSE_TREES:
            for p in (root / sub).rglob("index.html"):
                href = p.relative_to(root).as_posix()[: -len("index.html")]
                ids = {m.group(2) for m in _TERM_HREF.finditer(p.read_text(encoding="utf-8"))}
                if ids:
                    clause_pages[href] = ids
        card: dict = {}
        for tid, p in terms.items():
            m = _BLOCK.search(p.read_text(encoding="utf-8"))
            card[tid] = [h.group(2) for h in _ANY_HREF.finditer(m.group(1))] if m else []
        return {"root": root, "terms": terms, "clause_pages": clause_pages, "card": card}

    def test_gate_is_not_vacuous(self):
        for lg, t in self.tree.items():
            with self.subTest(lang=lg):
                self.assertGreater(len(t["terms"]), 100)
                self.assertGreater(len(t["clause_pages"]), 100)
                self.assertGreater(sum(1 for v in t["card"].values() if v), 50)

    def test_every_clause_page_term_link_is_linked_back_from_the_card(self):
        for lg, t in self.tree.items():
            missing = []
            for href, ids in t["clause_pages"].items():
                for tid in sorted(ids):
                    if tid not in t["terms"]:
                        missing.append((href, tid, "용어 카드 없음"))
                    elif href not in t["card"][tid]:
                        missing.append((href, tid, "카드가 되돌아 링크하지 않음"))
            self.assertEqual(missing[:10], [], f"[{lg}] 되돌림 누락 {len(missing)}건")

    def test_every_card_link_is_backed_by_that_clause_page(self):
        for lg, t in self.tree.items():
            unbacked = [(tid, h) for tid, hs in t["card"].items() for h in hs
                        if tid not in t["clause_pages"].get(h, set())]
            self.assertEqual(unbacked[:10], [], f"[{lg}] 근거 없는 카드 링크 {len(unbacked)}건")

    def test_card_links_point_at_generated_clause_pages(self):
        for lg, t in self.tree.items():
            broken = [(tid, h) for tid, hs in t["card"].items() for h in hs
                      if not (t["root"] / h / "index.html").is_file() or not h.startswith(gcl.CLAUSE_TREES)]
            self.assertEqual(broken[:10], [], f"[{lg}] 없는 페이지를 가리키는 카드 링크 {len(broken)}건")


if __name__ == "__main__":
    unittest.main()
