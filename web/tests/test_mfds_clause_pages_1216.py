#!/usr/bin/env python3
"""식약처 GMP 조항 페이지 (2026-12-16) — 「의약품 등의 안전에 관한 규칙」 [별표 1]·[별표 1의2] 의 호.

게이트:
  · 주간 갱신 경로(findings_docs_refresh 의 키 필터)가 식약처 키를 싣는다 — 빠지면 새 지적이 페이지에 안 들어간다.
  · 커밋된 정본으로 식약처 조항 페이지가 선다(빠지면 실패).
  · 원문에 없는 호·규칙 미상 키·0건 조항은 페이지가 되지 않고, 10건 미만은 구글 noindex 다.
CI 는 `tests/test_web_mfds_clause_pages_1216.py` shim 으로 순회한다. 직접:
  python web/tests/test_mfds_clause_pages_1216.py
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = WEB_DIR.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(REPO_ROOT))
import render  # noqa: E402
import findings_docs_refresh as refresh  # noqa: E402
import mfds_rule_clause_collect as collect  # noqa: E402

LAW = "의약품 등의 안전에 관한 규칙"
RULE = {("1", "7.1"): {"title": "시험관리", "text": "가. 시험성적서를 작성하여야 한다.", "table_title": "의약품 제조 및 품질관리기준",
                       "url": "https://www.law.go.kr/x", "version": "v"},
        ("1", "2.5"): {"title": "가상", "text": "", "table_title": "의약품 제조 및 품질관리기준",
                       "url": "https://www.law.go.kr/x", "version": "v"},
        ("1의2", "5"): {"title": "공정설비", "text": "", "table_title": "원료의약품 제조 및 품질관리기준",
                        "url": "https://www.law.go.kr/y", "version": "v"}}


def _doc(did, date, findings):
    return {"document_id": did, "slug": did, "agency": "MFDS", "source": "MFDS", "firm_name": f"(주)업체{did}",
            "published_date": date, "evidence_url": "https://nedrug.mfds.go.kr/" + did, "findings": findings}


def _f(fid, ko):
    return {"finding_id": fid, "text_ko": ko, "text_orig": ko, "cfr_refs": []}


class MfdsKeyFilterTest(unittest.TestCase):
    """주간 grm-findings-docs 가 이 정규식으로 엣지를 거른다 — 식약처 키가 빠지면 새 지적이 페이지에 안 들어간다."""

    def test_accepts_named_rule_keys(self):
        for k in (f"{LAW} 별표1 제7.1호", f"{LAW} 별표1의2 제5호", f"{LAW} 별표1 제1의2호", f"{LAW} 별표1 제14호"):
            self.assertTrue(refresh._CLAUSE_KEY_OK.match(k), k)
            self.assertIsNotNone(render.mfds_clause_key_of(k), k)

    def test_rejects_unknown_rule_and_bare_table(self):
        for k in ("[규칙 미상] 별표1 제7.1호", f"{LAW} 별표1", f"{LAW} 별표8", "[규칙 미상] 별표8",
                  "의약품 제조 및 품질관리에 관한 규정 별표18 제1호"):
            self.assertFalse(refresh._CLAUSE_KEY_OK.match(k), k)
            self.assertIsNone(render.mfds_clause_key_of(k), k)

    def test_weekly_workflow_still_writes_clauses(self):
        wf = (REPO_ROOT / ".github" / "workflows" / "grm-findings-docs.yml").read_text(encoding="utf-8")
        self.assertIn("findings_docs_refresh.py", wf)
        self.assertNotIn("--skip-clauses", wf)


class MfdsViewTest(unittest.TestCase):
    def setUp(self):
        k71, k5 = f"{LAW} 별표1 제7.1호", f"{LAW} 별표1의2 제5호"
        self.docs = {"documents": [
            _doc("m1", "2025-01-02", [_f("a", "시험실 [별표 1] 제7.1호 - 시험성적서를 작성할 것"),
                                      _f("b", "제조 [별표 1의2] 제5호 - 설비를 점검할 것")]),
            _doc("m2", "2025-03-02", [_f("c", "시험실 [별표 1] 7.1 - 검체 채취 절차를 마련할 것")]),
            _doc("m3", "2026-01-02", [_f("d", "시험실 기타 [별표 1] 제7.1호 000000000000")]),
            _doc("m4", "2026-02-02", [_f("e", "[별표 1] 제2.5호 - 규칙 미상 키")]),
        ]}
        self.edges = {"m1": [["a", k71, "[별표 1] 제7.1호"], ["b", k5, "[별표 1의2] 제5호"]],
                      "m2": [["c", k71, "[별표 1] 7.1"]],
                      "m3": [["d", k71, "[별표 1] 제7.1호"]],
                      "m4": [["e", "[규칙 미상] 별표1 제2.5호", "[별표 1] 제2.5호"]]}

    def views(self, lang="ko", rule=RULE):
        return render.build_clause_views(self.docs, [{"code": "21 CFR 211.42"}], clauses_by_doc=self.edges,
                                         mfds_rule=rule, min_documents=1, lang=lang)

    def test_mfds_view_identity_and_counts(self):
        v = {c["slug"]: c for c in self.views()}
        self.assertEqual(set(v), {"mfds-b1-7-1", "mfds-b1ui2-5"})      # 규칙 미상(2.5)은 서지 않는다
        c = v["mfds-b1-7-1"]
        self.assertEqual((c["family"], c["code"], c["title_en"], c["findings"], c["documents"]),
                         ("mfds", "별표 1 제7.1호", "시험관리", 3, 3))
        self.assertEqual(c["law"], LAW)
        self.assertEqual([b["source"] for b in c["by_source"]], ["MFDS"])
        self.assertTrue(c["official_text"])

    def test_masked_finding_counted_but_not_sampled(self):
        c = {x["slug"]: x for x in self.views()}["mfds-b1-7-1"]
        self.assertEqual(c["findings"], 3)
        self.assertNotIn("d", [s["finding_id"] for s in c["samples"]])

    def test_key_absent_from_official_text_builds_no_page(self):
        rule = {k: v for k, v in RULE.items() if k != ("1의2", "5")}
        self.assertNotIn("mfds-b1ui2-5", {c["slug"] for c in self.views(rule=rule)})

    def test_english_tree_has_no_mfds_page(self):
        self.assertEqual([c for c in self.views("en") if c["family"] == "mfds"], [])

    def test_slugs_do_not_collide(self):
        self.assertNotEqual(render.mfds_clause_slug("1의2", "5"), render.mfds_clause_slug("1", "2.5"))
        self.assertEqual(render.mfds_clause_slug("1", "1의2"), "mfds-b1-1ui2")

    def test_groups_first_and_in_rule_order(self):
        groups = render.build_clause_groups(self.views())
        self.assertEqual([g["key"] for g in groups][:2], ["mfds-b1", "mfds-b1ui2"])
        self.assertIn("[별표 1]", groups[0]["en"])

    def test_doc_clause_view_links_mfds_page(self):
        v = self.views()
        by = {c["section"]: c for c in v if c["family"] == "mfds"}
        out = render.doc_clause_view(self.docs["documents"][1], {}, "ko", self.edges["m2"], {}, {}, by)
        self.assertEqual([(o["slug"], o["others"]) for o in out], [("mfds-b1-7-1", 2)])


class MfdsCommittedDataTest(unittest.TestCase):
    """커밋된 정본(findings_docs·findings_clauses·mfds_rule_gmp)으로 실제 페이지 집합을 확인한다."""

    @classmethod
    def setUpClass(cls):
        docs = json.loads((WEB_DIR / "data" / "findings_docs.json").read_text(encoding="utf-8"))
        cls.rule = render.load_mfds_rule()
        cls.views = render.build_clause_views(docs, render.load_cfr_catalog(), render.load_glossary(),
                                              clauses_by_doc=render.load_findings_clauses())
        cls.mfds = [c for c in cls.views if c["family"] == "mfds"]

    def test_official_text_loaded(self):
        tables = {t for t, _ in self.rule}
        self.assertEqual(tables, {"1", "1의2"})
        self.assertEqual(self.rule[("1", "7.1")]["title"], "시험관리")
        self.assertGreaterEqual(len(self.rule), 90)
        self.assertFalse(any(v["title"].startswith("삭제") for v in self.rule.values()))

    def test_mfds_pages_present(self):
        slugs = {c["slug"] for c in self.mfds}
        self.assertGreaterEqual(len(self.mfds), 20, "식약처 조항 페이지가 빠졌다")
        for s in ("mfds-b1-7-1", "mfds-b1-2-1", "mfds-b1-8-1"):
            self.assertIn(s, slugs)
        self.assertGreaterEqual(sum(not render.clause_google_noindex(c) for c in self.mfds), 10)

    def test_every_page_backed_by_text_and_findings(self):
        for c in self.mfds:
            self.assertIn((c["table"], c["num"]), self.rule)
            self.assertGreaterEqual(c["documents"], render.CLAUSE_MIN_DOCUMENTS)
            self.assertGreater(c["findings"], 0)
            self.assertEqual(render.clause_google_noindex(c), c["findings"] < render.CLAUSE_GOOGLE_MIN_FINDINGS)

    def test_index_lists_only_built_pages(self):
        built = {c["slug"] for c in self.views}
        listed = {c["slug"] for g in render.build_clause_groups(self.views) for c in g["clauses"]}
        self.assertEqual(listed, built)
        self.assertEqual(len(listed), len(self.views))

    def test_slugs_unique(self):
        slugs = [c["slug"] for c in self.views]
        self.assertEqual(len(slugs), len(set(slugs)))


class MfdsDataContractTest(unittest.TestCase):
    """[12-16 티로 5 조항팀 계약] 조항 뷰의 식약처 원문 필드 6개는 이름·형식을 고정한다. 바꾸려면 해밀턴에게 먼저 알린다.
    조항팀은 식약처 조항을 원문 한 칸으로(호·목으로 자르지 않고) 보여 준다 → official_text 는 비지 않고 호·목 구분을 보존한다."""
    FIELDS = ("official_text", "law", "table", "num", "table_title", "official_version")

    @classmethod
    def setUpClass(cls):
        cls.rule = render.load_mfds_rule()
        docs = json.loads((WEB_DIR / "data" / "findings_docs.json").read_text(encoding="utf-8"))
        cls.mfds = [c for c in render.build_clause_views(docs, render.load_cfr_catalog(), render.load_glossary(),
                                                         clauses_by_doc=render.load_findings_clauses())
                    if c["family"] == "mfds"]

    def test_file_shape(self):
        obj = json.loads(render.MFDS_RULE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(obj["schema"], "grm-mfds-rule-gmp/v1")
        self.assertTrue(obj["source"]["version"])
        for t in obj["tables"]:
            self.assertTrue(t["table"] and t["title"] and t["url"].startswith("https://www.law.go.kr/"))
            self.assertTrue(t["hwp_flseq"] and t["pdf_flseq"])
            for it in t["items"]:
                self.assertEqual(set(it), {"num", "title", "text", "pdf_nows_sha"})

    def test_only_spacing_differs_from_official_pdf(self):
        """정본 글자(HWP)는 PDF 대조본과 공백을 뺀 글자열이 같다 — 수집 때 잰 PDF 지문으로 다시 확인(띄어쓰기 외 차이 0)."""
        obj = json.loads(render.MFDS_RULE_FILE.read_text(encoding="utf-8"))
        for t in obj["tables"]:
            for it in t["items"]:
                self.assertEqual(collect.nows_sha(it["text"]), it["pdf_nows_sha"], (t["table"], it["num"]))
                self.assertNotIn("ᆞ", it["text"])          # PDF 추출 글자(U+119E)가 아니라 원본 가운뎃점(U+318D)
        self.assertIn("정한 시설기준", self.rule[("1", "2.1")]["text"])   # PDF 에서 빠졌던 띄어쓰기

    def test_every_clause_text_nonempty(self):
        for k, v in self.rule.items():
            self.assertTrue(v["text"].strip(), k)

    def test_view_fields_fixed(self):
        self.assertTrue(self.mfds)
        for c in self.mfds:
            for f in self.FIELDS:
                self.assertIn(f, c, (c["slug"], f))
                self.assertIsInstance(c[f], str, (c["slug"], f))
                self.assertTrue(c[f].strip(), (c["slug"], f))
            self.assertEqual(c["law"], LAW)
            self.assertIn(c["table"], ("1", "1의2"))
            self.assertEqual(c["official_text"], self.rule[(c["table"], c["num"])]["text"])

    def test_item_markers_and_line_breaks_preserved(self):
        t = self.rule[("1", "7.1")]["text"]
        self.assertIn("\n나. ", t)                # 목(가·나…)은 줄을 바꿔 시작한다
        self.assertIn("\n1) ", t)                 # 세목 번호 표기 보존
        ch = self.rule[("1", "7")]["text"]       # 장 인용 = 딸린 절을 번호·제목과 함께
        self.assertIn("7.1 시험관리\n", ch)
        self.assertIn("7.3 제품품질평가\n", ch)
        self.assertLess(ch.index("7.1 시험관리"), ch.index("7.2 안정성 시험"))


class CollectorParseTest(unittest.TestCase):
    SAMPLE = "\n".join([
        "■ 의약품 등의 안전에 관한 규칙 [별표 1] <개정 2022. 12. 29.>",
        "",
        "의약품 제조 및 품질관리기준",
        "(제4조 관련)",
        "1. 용어의 정의",
        "  가. \"관리번호\"란 제조단위를 부여할 수 없는 자재 등을 관리하기 위하여 부여",
        "한 번호를 말한다.",
        "2. 시설 및 환경의 관리",
        "2.1 시설관리",
        "  가. 시설을 갖추어야 한다. 2. 다음",
        "2.2 자동화장치 등의 관리",
        "본문.",
        "3. 조직",
        "3.1 조직의 구성",
        "15.3 삭제 <2022. 12. 29.>",
    ])

    def test_cross_check_stops_on_non_space_difference(self):
        hwp = {"table": "1", "items": [{"num": "1", "title": "용어의 정의", "text": "정한 시설기준ㆍ관리"}]}
        ok = {"table": "1", "items": [{"num": "1", "title": "용어의 정의", "text": "정한시설기준ᆞ관리"}]}
        collect.cross_check(hwp, ok)                       # 띄어쓰기·가운뎃점 표기만 다르면 통과
        bad = {"table": "1", "items": [{"num": "1", "title": "용어의 정의", "text": "정한시설기준ᆞ관리함"}]}
        with self.assertRaises(RuntimeError):
            collect.cross_check(hwp, bad)

    def test_paragraph_mode_keeps_spacing_and_breaks(self):
        p = collect.parse_byl_text(self.SAMPLE.replace("부여\n한", "부여한"), paragraphs=True)
        self.assertEqual(p["items"][0]["text"].split("\n")[0], "가. \"관리번호\"란 제조단위를 부여할 수 없는 자재 등을 관리하기 위하여 부여한 번호를 말한다.")

    def test_parse(self):
        p = collect.parse_byl_text(self.SAMPLE)
        self.assertEqual((p["table"], p["amended"], p["title"]), ("1", "개정 2022. 12. 29.", "의약품 제조 및 품질관리기준"))
        self.assertEqual([i["num"] for i in p["items"]], ["1", "2", "2.1", "2.2", "3", "3.1"])
        self.assertIn("부여한 번호", p["items"][0]["text"])          # 줄 가운데 끊긴 낱말을 잇는다
        self.assertIn("2. 다음", p["items"][2]["text"])                # 본문 속 번호는 머리글이 아니다


if __name__ == "__main__":
    unittest.main()
