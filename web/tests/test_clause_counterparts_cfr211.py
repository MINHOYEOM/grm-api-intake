"""[2026-12-25] 21 CFR 211 쪽 '다른 기관의 같은 요구'(clause_counterparts_cfr211.json).

지키는 것:
  · 실사에서 많이 인용되는 211 조항마다 같은 요구를 둔 EU GMP·ICH·식약처 조항 — 양쪽 근거 구절이 사이트에 실린
    본문에 글자 그대로 있다.
  · 요구가 일부만 겹치면 overlap "partial" 이고 화면에 '일부'로 보인다.
  · 기본 표(clause_counterparts.json, EU GMP 쪽)와 따로 두고 불러올 때 합친다 — 기본 표의 행은 그대로다.
  · 영문 트리에는 식약처 줄이 서지 않는다(식약처 고시는 영문 트리에 없다).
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
FILE = DATA / "clause_counterparts_cfr211.json"
PREFIX = {"EMA": "eu_gmp/", "ICH": "ich/", "MFDS": "mfds_gmp/"}


def _clauses() -> dict[str, dict]:
    out = {}
    for f in (DATA / "clauses").glob("*.json"):
        obj = json.loads(f.read_text(encoding="utf-8"))
        if obj.get("schema") != ct.SCHEMA:
            continue
        for c in obj["clauses"]:
            out[c["id"]] = c
    return out


class Cfr211CounterpartsFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads(FILE.read_text(encoding="utf-8"))
        cls.clauses = _clauses()

    def test_rows_quote_both_texts(self):
        n = 0
        seen = set()
        for cid, rows in self.raw["clauses"].items():
            self.assertTrue(cid.startswith("cfr21/211/"), cid)
            src = self.clauses[cid]["text"]
            for r in rows:
                tgt = self.clauses.get(r["target"])
                self.assertIsNotNone(tgt, f"{cid} → {r['target']}")
                self.assertTrue(r["target"].startswith(PREFIX[r["agency"]]), r)
                self.assertIn(r["evidence_eu"], src, f"{cid} → {r['target']}")
                self.assertIn(r["evidence"], tgt["text"], f"{cid} → {r['target']}")
                self.assertIn(r["overlap"], ("full", "partial"), r)
                if r["agency"] == "MFDS":
                    self.assertRegex(r.get("item") or "", r"^[가-힣]$", r)
                key = (cid, r["target"], r.get("item") or "")
                self.assertNotIn(key, seen)
                seen.add(key)
                n += 1
        self.assertGreaterEqual(len(self.raw["clauses"]), 25)
        self.assertGreater(n, 60)

    def test_doc_links_match_library(self):
        lib = set()
        for f in ("pics", "who"):
            for it in json.loads((DATA / "library" / f"{f}.json").read_text(encoding="utf-8"))["items"]:
                lib.add(it["official_url"])
        rows = self.raw["doc_links"]["cfr21/211"]
        self.assertEqual({r["agency"] for r in rows}, {"PIC/S", "WHO"})
        for r in rows:
            self.assertIn(r["url"], lib, r)


class Cfr211CounterpartsViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = json.loads(ct.COUNTERPARTS_FILE.read_text(encoding="utf-8"))
        cls.data = ct.load_counterparts()
        cls.views = {lg: ct.build(ct.for_lang(ct.load_sources(), lg)) for lg in ("ko", "en")}

    def test_merge_keeps_base_rows(self):
        for cid, rows in self.base["clauses"].items():
            self.assertEqual(self.data["clauses"][cid][:len(rows)], rows, cid)
        self.assertIn("eu_gmp/annex1", self.data["doc_links"])
        self.assertIn("cfr21/211", self.data["doc_links"])
        self.assertEqual(ct.load_counterparts(extra=())["clauses"], self.base["clauses"])

    def test_pages_show_rows_in_their_tree(self):
        ko = ct.counterparts_by_href(self.views["ko"], self.data)
        en = ct.counterparts_by_href(self.views["en"], self.data)
        h = "clauses/cfr21/211/211-192/"
        self.assertIn("EMA", [r["agency"] for r in ko[h]])
        self.assertIn("EMA", [r["agency"] for r in en[h]])
        self.assertTrue(any(r.get("href") for r in en[h]))
        for rows in en.values():
            self.assertNotIn("MFDS", [r["agency"] for r in rows if r.get("href")])
        self.assertTrue(any(r.get("overlap") == "partial" for rows in ko.values() for r in rows))

    def test_partial_label_rendered(self):
        import render
        tpl = (WEB / "templates" / "clause_text.html").read_text(encoding="utf-8")
        self.assertIn("{% if r.overlap == 'partial' %} · {{ _('일부') }}{% endif %}", tpl)
        self.assertEqual(render.Translator("en").catalog.get("일부"), "partly")


if __name__ == "__main__":
    unittest.main()
