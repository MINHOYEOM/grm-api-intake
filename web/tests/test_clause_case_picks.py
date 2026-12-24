"""[조항별 사례 고르기 2026-12-25] 사람이 고른 조항 사례(clause_case_picks.json)·다른 기관 대응 조항(clause_counterparts.json).

지키는 것:
  · 고른 사례마다 근거 구절(quote)이 그 지적 본문에 글자 그대로 있다 — 화면은 그 구절이 든 문장을 보인다.
  · 검토한 조항은 고른 것만 보이고, 0건이면 블록을 비운다(같은 절 분류로 다시 채우지 않는다).
  · 대응 조항은 양쪽 원문에 근거 구절이 있고, 이 언어 트리에 있는 조항만 링크한다(영문 트리에 식약처 고시 없음).
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
ROOT = WEB.parent
for p in (str(WEB), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import clause_text_page as ct  # noqa: E402

DATA = WEB / "data"


def _clauses() -> dict[str, dict]:
    out = {}
    for f in (DATA / "clauses").glob("*.json"):
        obj = json.loads(f.read_text(encoding="utf-8"))
        if obj.get("schema") != ct.SCHEMA:
            continue
        for c in obj["clauses"]:
            out[c["id"]] = c
    return out


class PicksFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import render
        cls.render = render
        cls.picks_raw = json.loads(ct.PICKS_FILE.read_text(encoding="utf-8"))
        cls.clauses = _clauses()
        docs = json.loads((DATA / "findings_docs.json").read_text(encoding="utf-8"))["documents"]
        cls.findings = {f["finding_id"]: (d, f) for d in docs for f in d.get("findings") or []}

    def test_schema_and_keys(self):
        self.assertEqual(self.picks_raw["schema"], "grm-clause-case-picks/v1")
        self.assertGreater(len(self.picks_raw["clauses"]), 300)
        for cid in self.picks_raw["clauses"]:
            self.assertIn(cid, self.clauses, cid)

    def test_every_quote_is_verbatim_in_the_finding(self):
        n = 0
        for cid, v in self.picks_raw["clauses"].items():
            picks = v.get("picks") or []
            self.assertLessEqual(len(picks), ct.TOPIC_CASES_N, cid)
            firms = [self.findings[p["finding_id"]][0].get("firm_name") for p in picks if p["finding_id"] in self.findings]
            self.assertEqual(len(firms), len(set(firms)), f"{cid}: 같은 업체 두 번")
            for p in picks:
                self.assertIn(p["finding_id"], self.findings, cid)
                d, f = self.findings[p["finding_id"]]
                en = self.render.finding_body(f, "en")
                ko = self.render.finding_body(f, "ko")
                self.assertTrue(p["quote"] in en or p["quote"] in ko, f"{cid} {p['finding_id']}")
                if p.get("quote_ko"):
                    self.assertIn(p["quote_ko"], ko, f"{cid} {p['finding_id']} quote_ko")
                self.assertTrue(p.get("why"), cid)
                n += 1
        self.assertGreater(n, 0)


class PicksNotResponseTest(unittest.TestCase):
    """근거 구절은 기관이 지적한 문장이다 — 회신을 평가하는 문장(인정·회신 내용)은 근거가 아니다."""
    RESP = __import__("re").compile(
        r"(?i)\b(we acknowledge|in your response|your response (states|indicates|includes))\b|인정한다|회신에서")

    def test_no_response_evaluation_quotes(self):
        raw = json.loads(ct.PICKS_FILE.read_text(encoding="utf-8"))
        bad = [(cid, p["finding_id"]) for cid, v in raw["clauses"].items() for p in v.get("picks") or []
               if self.RESP.search(p["quote"]) or self.RESP.search(p.get("quote_ko") or "")]
        self.assertEqual(bad, [])


class KoNoteTest(unittest.TestCase):
    """[2026-12-25] 국문 참고 번역 고지 — 대조 보기에서 원문은 넓은 화면에선 오른쪽, 좁은 화면에선 번역 아래·고지 위에
    선다. 자리를 가리키는 말('아래')은 어느 배치에서도 맞지 않아 쓰지 않는다."""

    def test_no_position_words(self):
        for key, note in ct.KO_NOTE.items():
            self.assertNotIn("아래", note, key)
            self.assertIn("영어 원문", note, key)


class PicksViewTest(unittest.TestCase):
    """topic_cases_by_href 가 고른 표를 먼저 본다(작은 가짜 입력 — 순수 함수)."""

    def _view(self):
        return {"sources": [{"docs": [{"source_key": "eu_gmp", "key": "annex1", "clauses": [
            {"id": "eu_gmp/annex1/9-30", "number": "9.30", "href": "clauses/eu-gmp/annex1/9-30/"},
            {"id": "eu_gmp/annex1/9-31", "number": "9.31", "href": "clauses/eu-gmp/annex1/9-31/"},
            {"id": "eu_gmp/annex1/9-29", "number": "9.29", "href": "clauses/eu-gmp/annex1/9-29/"}]}]}]}

    def _docs(self):
        long = ("Item one about pest control was found. " * 30
                + "Growth was recovered in grade A and no investigation was performed. " + "Tail. " * 60)
        mk = lambda i, firm, text: {"agency": "FDA", "firm_name": firm, "slug": f"d{i}", "document_id": f"d{i}",
                                    "published_date": "2026-01-0%d" % i,
                                    "findings": [{"finding_id": f"f{i}", "text": text, "category_label_ko": "환경모니터링"}]}
        return [mk(1, "A", long), mk(2, "B", "Short body about EM."), mk(3, "C", "x " * 400),
                mk(4, "D", "Another EM finding."), mk(5, "E", "Third EM finding.")]

    def test_picked_clause_shows_only_its_picks(self):
        picks = {"eu_gmp/annex1/9-30": [{"finding_id": "f1", "quote": "Growth was recovered in grade A and no investigation was performed."},
                                         {"finding_id": "f2", "quote": "Short body about EM."}],
                 "eu_gmp/annex1/9-31": [],
                 "eu_gmp/annex1/9-29": [{"finding_id": "f3", "quote": "not in the body"}]}
        out = ct.topic_cases_by_href(self._docs(), self._view(), lambda f: f["text"], picks=picks)
        rows = out["clauses/eu-gmp/annex1/9-30/"]
        self.assertEqual([r["finding_id"] for r in rows], ["f1", "f2"])
        self.assertTrue(all(r["picked"] for r in rows))
        self.assertEqual(rows[0]["excerpt"]["hit"], "Growth was recovered in grade A and no investigation was performed.")
        self.assertIsNone(rows[1]["excerpt"])                       # 짧은 본문은 그대로
        self.assertNotIn("clauses/eu-gmp/annex1/9-31/", out)         # 검토했고 0건 → 비운다
        self.assertNotIn("clauses/eu-gmp/annex1/9-29/", out)         # 긴 본문에 구절이 없으면 싣지 않는다

    def test_ellipsis_only_where_cut_and_no_full_mark(self):
        text = "First sentence here. Growth was recovered in grade A and no investigation was performed. Tail sentence."
        ex = ct._tidy_picked_excerpt(text, ct.quote_excerpt(text, "Growth was recovered in grade A and no investigation was performed."))
        self.assertEqual((ex["pre"], ex["post"]), ("", ""))   # 문장 경계에서 시작·멈춤 — 자른 곳이 아니다
        self.assertFalse(ex["mark"])                          # 구절 = 보이는 글 전체 → 칠하지 않는다
        ex = ct._tidy_picked_excerpt(text, ct.quote_excerpt(text, "no investigation was performed"))
        self.assertTrue(ex["mark"])
        self.assertEqual(ex["pre"] + ex["before"] + ex["hit"] + ex["after"] + ex["post"],
                         "Growth was recovered in grade A and no investigation was performed.")

    def test_unpicked_clause_keeps_old_rule(self):
        a = ct.topic_cases_by_href(self._docs(), self._view(), lambda f: f["text"], picks={})
        b = ct.topic_cases_by_href(self._docs(), self._view(), lambda f: f["text"])
        self.assertEqual(a, b)


class CounterpartsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = ct.load_counterparts()
        cls.clauses = _clauses()

    def test_both_sides_carry_their_evidence(self):
        n = 0
        for cid, rows in self.data["clauses"].items():
            self.assertIn(cid, self.clauses, cid)
            for r in rows:
                tgt = self.clauses.get(r["target"])
                self.assertIsNotNone(tgt, f"{cid} → {r['target']}")
                self.assertIn(r["evidence"], tgt["text"], f"{cid} → {r['target']}")
                if r.get("evidence_eu"):
                    self.assertIn(r["evidence_eu"], self.clauses[cid]["text"], cid)
                if r["agency"] == "MFDS":
                    self.assertTrue(r.get("item"), cid)
                n += 1
        self.assertGreater(n, 300)

    def test_doc_links_match_library(self):
        lib = {}
        for f in ("pics", "who"):
            for it in json.loads((DATA / "library" / f"{f}.json").read_text(encoding="utf-8"))["items"]:
                lib[it["official_url"]] = it
        for rows in self.data["doc_links"].values():
            for r in rows:
                self.assertIn(r["url"], lib, r)

    def test_language_trees(self):
        views = {lg: ct.build(ct.for_lang(ct.load_sources(), lg)) for lg in ("ko", "en")}
        ko = ct.counterparts_by_href(views["ko"], self.data)
        en = ct.counterparts_by_href(views["en"], self.data)
        h = "clauses/eu-gmp/annex1/9-30/"
        self.assertIn("MFDS", [r["agency"] for r in ko[h]])
        self.assertNotIn("MFDS", [r["agency"] for r in en[h]])
        self.assertIn("FDA", [r["agency"] for r in en[h]])
        for rows in en.values():
            for r in rows:
                self.assertFalse(r.get("item_label"), r)            # 영문 트리에 한글 목 표지 없음


if __name__ == "__main__":
    unittest.main()
