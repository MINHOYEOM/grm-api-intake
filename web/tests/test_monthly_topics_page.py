#!/usr/bin/env python3
"""월간 주제 모음(2026-12-11) — /en/topics/<topic>/ · /en/topics/<topic>/<YYYY-MM>/ (영어 전용).

  · 무균 맥락 필터 — 2026-11 실데이터에서 뺀/남긴 문장 예시로 규칙을 고정
  · 임계 — 필터 뒤 MIN_FINDINGS 미만인 달은 페이지·색인·이웃 링크에서 빠진다
  · 뷰 — 인용 조항 묶음은 분할(묶음 합계 = 전체), 한눈에 숫자 = 선택 집합, 문서 링크는 페이지가 있는 문서만
  · 스냅샷 — 커밋된 정본이 검증을 통과하고 완성된 달만 담는다
  · 실제 렌더 — 숫자가 선택 집합과 같다 · 문서/조항 링크 대상이 빌드에 있다 · 영어 페이지에 한글 없음 ·
    sitemap·찾아보기·구독 칸 하나·한국어 트리에는 없음

CI 는 `tests/test_web_monthly_topics_page.py` shim 으로 순회한다. 직접:
  python web/tests/test_monthly_topics_page.py
"""
from __future__ import annotations

import copy
import pathlib
import posixpath
import re
import shutil
import sys
import tempfile
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = WEB_DIR.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(REPO_ROOT))
import render  # noqa: E402
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import site_tmp  # noqa: E402,F401  (임시 폴더를 프로세스 끝에 지운다)
import monthly_topics_page as mt  # noqa: E402

HANGUL = re.compile(r"[ㄱ-ㆎ가-힣]")
TOPIC = mt.TOPICS[0]

# 2026-11 실데이터에서 가져온 문장. 남겨야 하는 것(무균 맥락) / 빼야 하는 것(비무균·원료의약품·일반 교차오염).
KEEP = [
    "Procedures designed to prevent microbiological contamination of drug products purporting to be sterile are not established.",
    "Aseptic processing areas are deficient regarding the system for monitoring environmental conditions.",
    "No non-viable air sampling during production in the restricted access barrier system used to aseptically fill and seal sterile drug substance.",
    "Smoke studies were inadequately performed under dynamic conditions.",
    "Procedures and practices intended to prevent contamination and maintain appropriate conditions within classified manufacturing areas are inadequate.",
    "Media fills did not include worst-case interventions; sterile and non-sterile products share the line.",
]
DROP = [
    "Procedures designed to prevent microbiological contamination of drug substances are not adequately established.",
    "Procedures to prevent microbial contaminations are inadequate.",
    "Procedures designed to prevent microbiological contamination of products purporting to be non-sterile are not established.",
    "The control systems necessary to prevent contamination or mix-ups are deficient.",
    "Hazardous drugs were produced without providing adequate containment, segregation, and/or cleaning of work surfaces to prevent cross-contamination.",
    "Release of drug substance with documented particle contamination.",
    "Adequate exhaust systems or other systems to control contaminants are lacking in areas where air contamination might occur during production.",
    "The drug substance manufacturing process lacks adequate controls to prevent microbial contamination of in-process intermediates.",
    "",
]


def make_row(i: int, date: str, *, text="Aseptic filling was deficient.", clauses=("21 CFR 211.113",),
             doc=None, firm=None, ag="FDA", src="FDA 483") -> dict:
    return {"id": f"finding-{i:04d}", "doc": doc or f"doc-{i}", "ag": ag, "src": src,
            "firm": firm or f"Firm {i}", "ctry": "India", "date": date, "text": text,
            "url": f"https://www.fda.gov/media/{i}/download", "cl": list(clauses)}


def make_snap(months: dict, through="2026-11") -> dict:
    return {"schema_version": mt.SCHEMA, "through": through,
            "topics": {TOPIC["slug"]: {"categories": list(TOPIC["categories"]),
                                       "months": {k: {"non_english": 0, "rows": v} for k, v in months.items()}}}}


def views(snap, doc_slugs=None, **kw):
    return mt.build_views(
        snap, doc_slugs=doc_slugs or {}, clause_href=kw.get("clause_href", lambda k: ""),
        related_href=lambda l: "", about_href="", abs_url=lambda p: "https://x.test/en/" + p)


class SterileContextRuleTest(unittest.TestCase):
    def test_keeps_sterile_context(self):
        for t in KEEP:
            with self.subTest(t=t[:60]):
                self.assertTrue(mt.has_sterile_context(t))

    def test_drops_non_sterile_leaks(self):
        for t in DROP:
            with self.subTest(t=t[:60]):
                self.assertFalse(mt.has_sterile_context(t))

    def test_non_sterile_is_removed_before_matching(self):
        self.assertFalse(mt.has_sterile_context("Products purporting to be nonsterile were not protected."))
        self.assertFalse(mt.has_sterile_context("non-sterile compounding area"))
        self.assertTrue(mt.has_sterile_context("non-sterile and sterile products share a room"))

    def test_word_boundaries(self):
        self.assertFalse(mt.has_sterile_context("The hepatitis assay was late."))  # 'hepa' is not 'hepatitis'

    def test_select_rows_counts_dropped(self):
        rows = [make_row(1, "2026-11-03"), make_row(2, "2026-11-04", text=DROP[1])]
        kept, dropped = mt.select_rows(rows, TOPIC)
        self.assertEqual(([r["id"] for r in kept], dropped), (["finding-0001"], 1))

    def test_committed_november_leaks_are_the_expected_kind(self):
        snap = mt.load_snapshot()
        rows = snap["topics"][TOPIC["slug"]]["months"]["2026-11"]["rows"]
        kept, dropped = mt.select_rows(rows, TOPIC)
        self.assertGreater(dropped, 0)
        self.assertEqual(len(kept) + dropped, len(rows))
        for r in rows:
            if r not in kept:
                self.assertNotRegex(r["text"].lower().replace("non-sterile", ""), r"\bsteril|aseptic|isolator|cleanroom")


class ThresholdTest(unittest.TestCase):
    def rows(self, n, month="2026-10"):
        return [make_row(i, f"{month}-05") for i in range(n)]

    def test_below_threshold_month_is_skipped_and_not_linked(self):
        snap = make_snap({"2026-09": self.rows(mt.MIN_FINDINGS, "2026-09"),
                          "2026-10": self.rows(mt.MIN_FINDINGS - 1),
                          "2026-11": self.rows(mt.MIN_FINDINGS + 5, "2026-11")})
        v = views(snap)[0]
        self.assertEqual([m["month"] for m in v["months"]], ["2026-09", "2026-11"])
        self.assertEqual([i["label"] for i in v["index"]["months"]], ["November 2026", "September 2026"])
        sep, nov = v["months"]
        self.assertIsNone(sep["prev"])
        self.assertIsNone(sep["next"])   # 10월이 빠졌으니 9→11 을 이웃으로 잇지 않는다
        self.assertIsNone(nov["prev"])

    def test_threshold_applies_after_the_context_filter(self):
        rows = self.rows(mt.MIN_FINDINGS + 3)
        for r in rows[:4]:
            r["text"] = DROP[0]
        self.assertEqual(views(make_snap({"2026-10": rows})), [])

    def test_neighbours_link_when_both_exist(self):
        snap = make_snap({"2026-10": self.rows(12), "2026-11": self.rows(12, "2026-11")})
        _, nov = views(snap)[0]["months"][0], views(snap)[0]["months"][1]
        self.assertEqual(nov["prev"]["path"], "topics/aseptic-processing/2026-10/")

    def test_no_snapshot_no_pages(self):
        self.assertEqual(views(None), [])
        self.assertEqual(mt.routes_present([]), set())


class ViewTest(unittest.TestCase):
    def setUp(self):
        rows = []
        for i in range(6):
            rows.append(make_row(i, "2026-11-03", clauses=("21 CFR 211.113", "21 CFR 211.42")))
        for i in range(6, 10):
            rows.append(make_row(i, "2026-11-04", clauses=("21 CFR 211.42",)))
        for i in range(10, 16):
            rows.append(make_row(i, "2026-11-05", clauses=()))
        rows.append(make_row(16, "2026-11-06", clauses=("21 CFR 211.113",), doc="doc-0"))   # 같은 문서 2번째 지적
        self.rows = rows
        self.v = views(make_snap({"2026-11": rows}), doc_slugs={"doc-0": "doc-0", "doc-6": "doc-6"})[0]["months"][0]

    def test_groups_partition_the_findings(self):
        self.assertEqual(sum(g["n_findings"] for g in self.v["groups"]), len(self.rows))
        # 순위 = 인용 지적 수 순(211.42 가 10건, 211.113 이 7건) — 지적은 자기가 인용한 조항 중 순위가 높은 묶음 하나로 간다.
        self.assertEqual([g["key"] for g in self.v["groups"]], ["21 CFR 211.42", "21 CFR 211.113", ""])
        self.assertEqual([g["n_findings"] for g in self.v["groups"]], [10, 1, 6])
        self.assertTrue(self.v["groups"][-1]["other"])

    def test_headline_numbers_match_selection(self):
        st = self.v["stats"]
        self.assertEqual(st[0]["num"], len(self.rows))
        self.assertEqual(st[1]["num"], len({r["doc"] for r in self.rows}))
        self.assertEqual([x["num"] for x in st[2:]],
                         [sum(1 for r in self.rows if "21 CFR 211.42" in r["cl"]),
                          sum(1 for r in self.rows if "21 CFR 211.113" in r["cl"])])

    def test_every_document_is_listed(self):
        listed = {d["doc"] for g in self.v["groups"] for d in g["docs"]}
        self.assertEqual(listed, {r["doc"] for r in self.rows})

    def test_doc_link_only_for_docs_with_a_page(self):
        by = {d["doc"]: d for g in self.v["groups"] for d in g["docs"]}
        self.assertEqual(by["doc-0"]["doc_path"], "findings/doc/doc-0/")
        self.assertEqual(by["doc-1"]["doc_path"], "")
        self.assertTrue(by["doc-1"]["source_url"].startswith("https://"))

    def test_korean_clause_keys_are_not_displayed(self):
        rows = [make_row(i, "2026-11-03", clauses=("의약품 별표1 제6.2호",)) for i in range(12)]
        v = views(make_snap({"2026-11": rows}))[0]["months"][0]
        self.assertEqual([g["key"] for g in v["groups"]], [""])

    def test_text_is_shortened_only_for_display(self):
        long = "Aseptic " + "word " * 200
        rows = [make_row(i, "2026-11-03", text=long) for i in range(12)]
        v = views(make_snap({"2026-11": rows}))[0]["months"][0]
        self.assertLessEqual(len(v["groups"][0]["docs"][0]["text"]), mt.DISPLAY_MAX + 2)
        self.assertEqual(rows[0]["text"], long)

    def test_eu_uk_and_hc_flags_follow_the_data(self):
        self.assertFalse(self.v["eu_uk_present"])
        self.assertFalse(self.v["has_hc"])
        rows = [make_row(i, "2026-11-03", ag="EMA" if i < 2 else "HC", src="EU GMP NCR (EudraGMDP)") for i in range(12)]
        v = views(make_snap({"2026-11": rows}))[0]["months"][0]
        self.assertTrue(v["eu_uk_present"])
        self.assertTrue(v["has_hc"])

    def test_json_ld_is_collection_page_with_item_list(self):
        import json
        ld = json.loads(self.v["json_ld"])
        types = [n["@type"] for n in ld["@graph"]]
        self.assertEqual(types, ["CollectionPage", "BreadcrumbList"])
        items = ld["@graph"][0]["mainEntity"]["itemListElement"]
        self.assertEqual(len(items), self.v["n_docs"])
        self.assertTrue(any("/findings/doc/doc-0/" in i["url"] for i in items))


class ClauseLinksTest(unittest.TestCase):
    """조항 원문 → 주제 색인 링크 선언(TOPICS[*].clause_links) 해석 — 순수 함수."""
    SNAP = make_snap({"2026-10": [make_row(i, "2026-10-%02d" % (i % 27 + 1)) for i in range(12)]})
    PAGES = ["clauses/cfr21/211/211-113/", "clauses/cfr21/211/211-42/", "clauses/cfr21/211/211-100/",
             "clauses/eu-gmp/annex1/s4/", "clauses/eu-gmp/annex1/s5/", "clauses/eu-gmp/ch5/s1/"]
    REFS = {"21 CFR 211.113": "clauses/cfr21/211/211-113/", "21 CFR 211.42": "clauses/cfr21/211/211-42/",
            "EU GMP Annex 1": "clauses/eu-gmp/annex1/", "EU GMP Part I, Chapter 5": "clauses/eu-gmp/ch5/"}

    def links(self, snap=None, refs=None, pages=None):
        return mt.clause_links(views(snap or self.SNAP), ref_href=lambda l: (self.REFS if refs is None else refs).get(l, ""),
                               page_hrefs=self.PAGES if pages is None else pages)

    def test_exact_and_prefix_declarations(self):
        got = self.links()
        self.assertEqual(set(got), {"clauses/cfr21/211/211-113/", "clauses/cfr21/211/211-42/",
                                    "clauses/eu-gmp/annex1/s4/", "clauses/eu-gmp/annex1/s5/",
                                    "clauses/eu-gmp/ch5/s1/"})
        self.assertNotIn("clauses/cfr21/211/211-100/", got)
        for h, ls in got.items():
            self.assertEqual(ls, [{"label": TOPIC["link_label"], "path": "topics/aseptic-processing/"}], h)

    def test_label_without_a_page_in_the_tree_is_dropped(self):
        got = self.links(pages=["clauses/cfr21/211/211-113/"])
        self.assertEqual(set(got), {"clauses/cfr21/211/211-113/"})
        self.assertEqual(self.links(pages=[]), {})
        self.assertEqual(self.links(refs={}), {})

    def test_no_topic_page_no_link(self):
        self.assertEqual(self.links(snap=make_snap({"2026-10": [make_row(1, "2026-10-01")]})), {})
        self.assertEqual(mt.clause_links([], ref_href=lambda l: "x/", page_hrefs=["x/"]), {})

    def test_months_outside_the_window_give_no_link(self):
        old = make_snap({"2025-01": [make_row(i, "2025-01-%02d" % (i % 27 + 1)) for i in range(12)]})
        self.assertEqual(self.links(snap=old), {})


class RollingWindowTest(unittest.TestCase):
    def good(self, month):
        return [make_row(i + int(month[5:]) * 100 + int(month[:4]), f"{month}-05") for i in range(mt.MIN_FINDINGS)]

    def test_window_floor(self):
        self.assertEqual(mt.WINDOW_MONTHS, 12)
        self.assertEqual(mt.window_floor("2026-11"), "2025-12")
        self.assertEqual(mt.window_floor("2026-12"), "2026-01")
        self.assertTrue(mt.in_window("2025-12", "2026-11"))
        self.assertFalse(mt.in_window("2025-11", "2026-11"))

    def test_renderer_ignores_stale_rows_outside_window(self):
        snap = make_snap({m: self.good(m) for m in ("2025-10", "2025-11", "2025-12", "2026-11")})
        built = [m["month"] for v in views(snap) for m in v["months"]]
        self.assertEqual(built, ["2025-12", "2026-11"])
        self.assertEqual([i["label"] for i in views(snap)[0]["index"]["months"]],
                         ["November 2026", "December 2025"])

    def test_oldest_month_drops_when_new_month_arrives(self):
        months = {f"2025-{m:02d}": self.good(f"2025-{m:02d}") for m in range(12, 13)}
        months.update({f"2026-{m:02d}": self.good(f"2026-{m:02d}") for m in range(1, 12)})
        v = views(make_snap(months, through="2026-11"))[0]
        self.assertEqual(len(v["months"]), mt.WINDOW_MONTHS)
        months["2026-12"] = self.good("2026-12")
        v2 = views(make_snap(months, through="2026-12"))[0]
        got = [m["month"] for m in v2["months"]]
        self.assertEqual(len(got), mt.WINDOW_MONTHS)
        self.assertNotIn("2025-12", got)
        self.assertIn("2026-12", got)

    def test_index_states_the_window(self):
        v = views(make_snap({"2026-11": self.good("2026-11")}))[0]
        self.assertEqual(v["index"]["window_months"], mt.WINDOW_MONTHS)
        self.assertIn(f"last {mt.WINDOW_MONTHS} complete months", v["index"]["description"])


class SnapshotTest(unittest.TestCase):
    def test_committed_snapshot_is_valid_and_complete_months_only(self):
        snap = mt.load_snapshot()
        self.assertIsNotNone(snap)
        for t in snap["topics"].values():
            self.assertLessEqual(max(t["months"]), snap["through"])

    def test_rejects_unfinished_month(self):
        snap = make_snap({"2026-12": [make_row(1, "2026-12-02")]}, through="2026-11")
        with self.assertRaises(mt.SnapshotError):
            mt.validate(snap)

    def test_rejects_category_drift(self):
        snap = make_snap({})
        snap["topics"][TOPIC["slug"]]["categories"] = ["other"]
        with self.assertRaises(mt.SnapshotError):
            mt.validate(snap)

    def test_topic_table_is_extensible(self):
        for t in mt.TOPICS:
            self.assertRegex(t["slug"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
            self.assertTrue(t["categories"])


class MonthlyTopicsRenderTest(unittest.TestCase):
    """실제 빌드(한 번). 구독 칸 검사를 위해 영어 구독 주소를 켠다(프로덕션 상태)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(WEB_DIR / "tests"))
        import test_render as T
        cls._tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_mtopics_"))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, ignore_errors=True)
        cls.out = cls._tmp / "single"
        a0, e0 = render.NEWSLETTER_FORM_ACTION, render.NEWSLETTER_FORM_ACTION_EN
        try:
            render.NEWSLETTER_FORM_ACTION = "https://sibforms.example/ko"
            render.NEWSLETTER_FORM_ACTION_EN = "https://sibforms.example/en"
            T._build_single(cls.out)
        finally:
            render.NEWSLETTER_FORM_ACTION, render.NEWSLETTER_FORM_ACTION_EN = a0, e0
        cls.snap = mt.load_snapshot()
        cls.docs = render.load_findings_docs()
        cls.en_doc_slugs = {d["slug"] for d in cls.docs["documents"] if render.doc_is_english(d)}
        cls.topic_dir = cls.out / "en" / "topics" / TOPIC["slug"]

    def read(self, *parts):
        return self.out.joinpath(*parts).read_text(encoding="utf-8")

    def expected_months(self):
        out = {}
        for month, m in self.snap["topics"][TOPIC["slug"]]["months"].items():
            if not mt.in_window(month, self.snap["through"]):
                continue
            kept, dropped = mt.select_rows(m["rows"], TOPIC)
            if len(kept) >= mt.MIN_FINDINGS:
                out[month] = kept
        return out

    def test_pages_exist_exactly_for_months_over_threshold(self):
        built = {p.parent.name for p in self.topic_dir.glob("*/index.html")}
        self.assertEqual(built, set(self.expected_months()))
        self.assertTrue((self.topic_dir / "index.html").is_file())
        self.assertGreater(len(built), 0)

    def test_page_counts_equal_the_selected_record_set(self):
        for month, kept in self.expected_months().items():
            with self.subTest(month=month):
                html = self.read("en", "topics", TOPIC["slug"], month, "index.html")
                main = html.split("<main>", 1)[1].split("</main>", 1)[0]
                stats = re.findall(r"<div><b>(\d+)</b><span>(.*?)</span></div>", main)
                self.assertEqual(int(stats[0][0]), len(kept))
                self.assertEqual(int(stats[1][0]), len({r["doc"] for r in kept}))
                listed = [int(x) for x in re.findall(r'class="mt-n">(\d+)</td>', main)]
                self.assertEqual(sum(listed), len(kept))
                docs_listed = len(re.findall(r'class="mt-d">', main))
                self.assertGreaterEqual(docs_listed, len({r["doc"] for r in kept}))

    def test_index_page_states_window_in_plain_english(self):
        html = self.read("en", "topics", TOPIC["slug"], "index.html")
        self.assertIn(f"last {mt.WINDOW_MONTHS} complete months", html)

    def test_doc_links_point_to_pages_in_the_build(self):
        checked = 0
        for p in self.topic_dir.glob("*/index.html"):
            for slug in re.findall(r'href="\.\./\.\./\.\./findings/doc/([^/"]+)/"', p.read_text(encoding="utf-8")):
                checked += 1
                self.assertIn(slug, self.en_doc_slugs)
        self.assertGreater(checked, 0)

    def test_every_internal_link_target_exists_in_the_build(self):
        import posixpath
        for p in [self.topic_dir / "index.html", *self.topic_dir.glob("*/index.html")]:
            rel = p.relative_to(self.out).as_posix()
            for href in re.findall(r'href="([^"]+)"', p.read_text(encoding="utf-8")):
                if href.startswith(("http", "#", "mailto:", "//", "/")):   # 절대 경로(/favicon.ico 등)는 사이트 루트 자산
                    continue
                tgt = posixpath.normpath(posixpath.join(posixpath.dirname(rel), href.split("#")[0]))
                # briefs/: 구독 배너 공통 링크(base.html)가 영어 트리에 없는 브리프를 가리키는 기존 동작 — 이 페이지의 링크가 아니다.
                if tgt.startswith(("en/findings/doc/", "assets", "en/briefs/")):
                    continue   # 문서 페이지는 테스트 빌드에서 꺼져 있다 — 위 테스트가 슬러그로 대조
                cand = self.out / tgt
                self.assertTrue(cand.is_file() or (cand / "index.html").is_file(), f"{rel} → {href}")

    def test_no_hangul_on_english_pages(self):
        for p in [self.topic_dir / "index.html", *self.topic_dir.glob("*/index.html")]:
            main = p.read_text(encoding="utf-8").split("<main>", 1)[1].split("</main>", 1)[0]
            self.assertIsNone(HANGUL.search(main), p.parent.name)

    def test_no_human_review_claim_and_publication_wording(self):
        for p in self.topic_dir.glob("*/index.html"):
            main = p.read_text(encoding="utf-8").split("<main>", 1)[1].split("</main>", 1)[0].lower()
            for phrase in ("reviewed by grm", "human review", "reviewed by a human", "manually reviewed",
                           "grm reviews", "checked by grm", "verified by grm"):
                self.assertNotIn(phrase, main)
            self.assertIn("classified automatically", main.replace("automatic classification", "classified automatically")
                          .replace("are classified automatically", "classified automatically"))
            self.assertIn("publication dates, not inspection dates", main)
            self.assertIn("do not measure how common", main)
            self.assertIn(">published<", main)

    def test_one_subscribe_box_after_the_findings(self):
        for p in [self.topic_dir / "index.html", *self.topic_dir.glob("*/index.html")]:
            html = p.read_text(encoding="utf-8")
            main = html.split("<main>", 1)[1].split("</main>", 1)[0]
            self.assertEqual(main.count('<aside class="grm-inl'), 1, p.parent.name)
            self.assertIn('data-sub-slot="after-findings"', main)
            self.assertLess(main.index("mt-sec-h"), main.index("grm-inl"))
        ref = self.read("en", "findings", "index.html")
        ref_aside = re.search(r'<aside class="grm-inl.*?</aside>', ref, re.S).group(0)
        mine = re.search(r'<aside class="grm-inl.*?</aside>',
                         self.read("en", "topics", TOPIC["slug"], max(self.expected_months()), "index.html"), re.S).group(0)
        names = lambda a: sorted(re.findall(r'<input[^>]*name="([^"]+)"', a))
        self.assertEqual(names(mine), names(ref_aside))

    def test_clause_pages_link_to_the_topic_exactly_when_declared(self):
        """선언(TOPICS[*].clause_links)에 걸리는 영어 조항 페이지 = 주제 색인 링크 정확히 1개, 나머지·한국어 = 0."""
        ct = render.clause_text_page
        view = ct.build(ct.for_lang(ct.load_sources(), "en"))
        pages = [c["href"] for _d, c in ct.pages(view)]
        want = set()
        for label in TOPIC["clause_links"]:
            h = ct.ref_href(view, label)
            if h in pages:
                want.add(h)
            elif h.endswith("/"):
                want |= {p for p in pages if p.startswith(h)}
        self.assertIn("clauses/cfr21/211/211-113/", want)
        self.assertIn("clauses/cfr21/211/211-42/", want)
        self.assertLess(len(want), len(pages))
        topic_index = "topics/%s/" % TOPIC["slug"]
        self.assertTrue((self.out / "en" / topic_index / "index.html").is_file())
        link = re.compile(r'<a class="ct-topic-roundup" href="([^"]+)">([^<]*)</a>')
        for p in pages:
            html = self.read("en", p, "index.html")
            found = link.findall(html)
            with self.subTest(clause=p):
                if p in want:
                    self.assertEqual(len(found), 1)
                    href, text = found[0]
                    target = posixpath.normpath(posixpath.join(p, href))
                    self.assertEqual(target, topic_index.rstrip("/"))
                    self.assertTrue((self.out / "en" / target / "index.html").is_file())
                    self.assertIn(TOPIC["link_label"], text)
                    # 하단 관련 링크 줄(.ct-links) 안, 구독 칸(후속 지적 뒤)·공유 버튼은 그대로
                    # [12-22 읽기 순서] 용어 칸도 .ct-links 를 쓰므로 첫 블록이 아니라 '공식 원문' 링크가 든 하단 줄을 고른다.
                    #  주제 링크는 그 하단 줄에만, 정확히 한 번 — 용어 칸 등 다른 .ct-links 에는 없어야 한다.
                    blocks = re.findall(r'<div class="ct-links">.*?</div>', html, re.S)
                    bottom = [b for b in blocks if "ti-external-link" in b]
                    self.assertEqual(len(bottom), 1)
                    self.assertEqual(bottom[0].count("ct-topic-roundup"), 1)
                    self.assertEqual(sum(b.count("ct-topic-roundup") for b in blocks), 1)
                    self.assertEqual(html.count('data-sub-slot="after-findings"'), 1)
                    # 구독 칸은 하단 줄보다 앞(본문·지적·용어를 다 읽은 끝)
                    self.assertLess(html.index('data-sub-slot="after-findings"'), html.index(bottom[0]))
                else:
                    self.assertEqual(found, [])
                    self.assertNotIn("ct-topic-roundup", html)
        for p in pages:  # 한국어 트리: 어디에도 없다
            ko = self.out / p / "index.html"
            if ko.is_file():
                self.assertNotIn("ct-topic-roundup", ko.read_text(encoding="utf-8"), p)
                self.assertNotIn("/topics/", ko.read_text(encoding="utf-8").split("</main>")[0], p)

    def test_sitemap_and_tree_placement(self):
        for name in ("sitemap.xml", "sitemap-full.xml"):
            sm = self.read(name)
            self.assertIn(f"/en/topics/{TOPIC['slug']}/</loc>", sm)
            for month in self.expected_months():
                self.assertIn(f"/en/topics/{TOPIC['slug']}/{month}/</loc>", sm)
        self.assertFalse((self.out / "topics").exists(), "한국어 트리에는 없다(영어 전용)")
        self.assertNotIn("/topics/", self.read("sitemap.xml").replace("/en/topics/", ""))

    def test_json_ld_and_noindex_state(self):
        html = self.read("en", "topics", TOPIC["slug"], max(self.expected_months()), "index.html")
        self.assertIn('"@type": "CollectionPage"', html)
        self.assertIn('"@type": "ItemList"', html)
        self.assertNotIn("noindex", html)
        self.assertNotIn('hreflang="ko"', html)   # 한국어 짝이 없다

    def test_browse_links_only_in_english(self):
        self.assertIn(f"topics/{TOPIC['slug']}/index.html", self.read("en", "browse", "index.html"))
        self.assertNotIn("topics/", self.read("browse", "index.html"))


if __name__ == "__main__":
    unittest.main()
