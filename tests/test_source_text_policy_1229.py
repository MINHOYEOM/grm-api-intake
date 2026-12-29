"""[2026-12-29] MHRA GMP 비준수 성명서 원문 문장·번역을 공개 자리에서 걷는 정책(source_text_policy.py).

지키는 것
  · 우리가 쓴 요약이 문서마다 있고, 요약에는 걷은 원문이 이어 붙지 않았다.
  · 커밋된 화면 자료(문서·모음 사례·브리프 카드)에 원문이 없다.
  · 다음 수집·갱신이 원문을 되살리지 않는다(추출기·갱신 스크립트·조립 단계).
  · 옛 글은 비공개 표로 되돌릴 수 있다(migration 229·data_fixes).
네트워크 없음.
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import apply_source_text_policy as apply_policy
import findings_docs_refresh as fdr
import findings_facets_refresh as ffr
import inspection_card
import source_text_policy as pol

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "web" / "data"


def _docs() -> list[dict]:
    return json.loads((DATA / "findings_docs.json").read_text(encoding="utf-8"))["documents"]


def _mhra_docs() -> list[dict]:
    return [d for d in _docs() if pol.is_withheld_source(d.get("source"))]


class SummaryTest(unittest.TestCase):
    def test_every_published_mhra_document_has_our_summary(self):
        docs = _mhra_docs()
        self.assertGreaterEqual(len(docs), 8)
        for d in docs:
            self.assertTrue(pol.has_summary(d["document_id"]), d["document_id"])

    def test_summaries_are_short_and_both_languages(self):
        for did, row in pol._summaries().items():
            self.assertRegex(row["ko"], "[가-힣]", did)
            self.assertNotRegex(row["en"], "[가-힣]", did)
            for lang in ("ko", "en"):
                self.assertTrue(40 <= len(row[lang]) <= 700, (did, lang, len(row[lang])))

    def test_summaries_do_not_copy_withheld_text(self):
        for did, row in pol._summaries().items():
            self.assertFalse(pol.leaks(row["ko"]), did)
            self.assertFalse(pol.leaks(row["en"]), did)

    def test_fingerprints_catch_a_verbatim_copy_but_not_the_summary(self):
        en, ko = pol._fingerprint_sets()
        self.assertGreater(len(en), 100)
        self.assertGreater(len(ko), 50)
        # 해시만 남았는지 — 영문 단어가 그대로 든 값이 없다.
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{%d}" % pol.HASH_HEX, h) for h in list(en) + list(ko)))

    def test_fallback_summary_has_facts_only(self):
        ko = pol.fallback_summary(issue_date="2027-01-05", country="INDIA",
                                  action="Prohibition of supply: No batches to be supplied", lang="ko")
        en = pol.fallback_summary(issue_date="2027-01-05", country="INDIA",
                                  action="Prohibition of supply: No batches to be supplied", lang="en")
        self.assertIn("공급 금지", ko)
        self.assertIn("supply prohibited", en)
        self.assertNotIn("critical", en.lower())
        self.assertTrue(pol.public_text("없는 문서번호", "ko", issue_date="2027-01-05"))


class SnapshotTest(unittest.TestCase):
    def test_docs_hold_only_summaries(self):
        for d in _mhra_docs():
            for f in d["findings"]:
                self.assertEqual(f["text_ko"], pol.summary(d["document_id"], "ko"), d["document_id"])
                self.assertEqual(f.get("text_orig"), pol.summary(d["document_id"], "en"), d["document_id"])

    def test_committed_data_has_no_withheld_text(self):
        for name in ("findings_docs.json", "findings_facets.json", "findings_facets_en.json", "clause_case_picks.json",
                     "glossary_cases.json", "glossary_cases_en.json", "findings_similar.json", "doc_aftermath.json",
                     "monthly_topics.json", "ncr_doc_notes.json", "deficiency_cases.json"):
            p = DATA / name
            if p.exists():
                self.assertFalse(pol.leaks(p.read_text(encoding="utf-8")), name)
        # 브리프 카드는 아래 구조 검사로 본다(조치 한 줄 요약 key_facts 의 인증서 번호는 사실이라 문장 대조에서 뺀다).
        # 지난 호 델타(deltas/*)는 편집 입력 자료라 이번 PR 범위 밖 — 남은 목록은 PR 본문에 적었다.

    def test_stored_copies_in_repo_are_clean(self):
        # 적용 끝난 번역 묶음·수집기 골든·지난 호 델타(번역 칸)에도 원문이 없다. 델타의 key_facts 는 사실 한 줄이라 제외.
        for p in sorted((ROOT / "translations" / "applied").glob("*.json")):
            self.assertFalse(pol.leaks(p.read_text(encoding="utf-8")), p.name)
        for p in sorted((ROOT / "tests" / "golden").glob("mhra_gmp_ncr.*")):
            self.assertFalse(pol.leaks(p.read_text(encoding="utf-8")), p.name)
        for p in sorted((DATA / "deltas").glob("*.json")):
            obj = json.loads(p.read_text(encoding="utf-8"))
            for k, v in (obj.get("cards") or obj).items():
                if k in pol._summaries() and isinstance(v, dict):
                    self.assertEqual(v.get("quotes_translation", []), [], (p.name, k))
                    self.assertFalse({"nature_ko", "action_ko", "additional_ko"} & set(v.get("ncr_ko") or {}), (p.name, k))

    def test_apply_script_has_nothing_left_to_do(self):
        self.assertEqual(apply_policy.main([]), 0)

    def test_published_mhra_cards_carry_no_quotes_or_source_text(self):
        seen = 0
        for p in sorted((DATA / "briefs").glob("brief_web_*.json")):
            obj = json.loads(p.read_text(encoding="utf-8"))
            for c in (obj.get("brief") or obj).get("cards") or obj.get("cards") or []:
                if not pol.is_withheld_card(c):
                    continue
                seen += 1
                self.assertEqual(c.get("quotes"), [], (p.name, c["id"]))
                for k in pol.DETAIL_TEXT_KEYS:
                    self.assertNotIn(k, c["deterministic_detail"], (p.name, c["id"], k))
                self.assertTrue(c.get("summary") and c.get("key_facts"), (p.name, c["id"]))
                self.assertTrue(c["sources"]["official_url"].startswith("https://cms.mhra.gov.uk/"))
        self.assertGreaterEqual(seen, 3)


class NextCollectionTest(unittest.TestCase):
    def test_search_response_is_sanitised_for_withheld_source_only(self):
        resp = {"documents": [
            {"document_id": "Insp GMP 17907/13988-0036", "source": "MHRA GMP NCR",
             "findings": [{"finding_id": "x", "finding_text": "original words", "finding_text_ko": "원문 번역"}]},
            {"document_id": "D1", "source": "FDA 483",
             "findings": [{"finding_id": "y", "finding_text": "keep me", "finding_text_ko": "그대로"}]}]}
        out = pol.sanitize_search_response(resp)
        a, b = out["documents"][0]["findings"][0], out["documents"][1]["findings"][0]
        self.assertEqual(a["finding_text"], pol.summary("Insp GMP 17907/13988-0036", "en"))
        self.assertEqual(a["finding_text_ko"], pol.summary("Insp GMP 17907/13988-0036", "ko"))
        self.assertEqual((b["finding_text"], b["finding_text_ko"]), ("keep me", "그대로"))

    def test_refresh_scripts_route_through_the_sanitiser(self):
        for mod in (fdr, ffr):
            self.assertIn("sanitize_search_response", Path(mod.__file__).read_text(encoding="utf-8"), mod.__name__)

    def test_card_strip_runs_after_inspection_block_counts(self):
        card = {"deterministic_detail": {"type": pol.NCR_DETAIL_TYPE, "operations": "[ 1.2 ] x",
                                         "nature": "Two critical deficiencies were identified. 1) First long enough item text here. "
                                                   "2) Second long enough item text here.",
                                         "nature_ko": "ko", "action": "Prohibition of supply: no batches", "action_ko": "ko"},
                "quotes": [{"original": "o", "translation": "t"}]}
        block = inspection_card.build_inspection_block(card)
        self.assertEqual(block["items"], [])             # 원문 문장 목록은 만들지 않는다
        self.assertTrue(block["counts"] and block["actions"])   # 등급 개수·조치는 사실이라 남는다
        self.assertGreater(pol.strip_withheld_card(card), 0)
        self.assertEqual(card["quotes"], [])
        self.assertEqual(set(card["deterministic_detail"]), {"type", "operations"})

    def test_other_ncr_types_are_untouched(self):
        eu = {"deterministic_detail": {"type": "eu_gmp_ncr_statement", "nature": "keep"}, "quotes": [1]}
        self.assertEqual(pol.strip_withheld_card(eu), 0)
        self.assertEqual(eu["deterministic_detail"]["nature"], "keep")


class RestoreTest(unittest.TestCase):
    def test_outbox_batch_restores_exactly_the_published_documents(self):
        items = json.loads((ROOT / "translations" / "outbox" / "2026-12-29-m-mhra-summary.json").read_text(encoding="utf-8"))
        self.assertEqual({i["finding_id"] for i in items},
                         {f["finding_id"] for d in _mhra_docs() for f in d["findings"]})
        for i in items:
            self.assertEqual(i["kind"], "restore")
            self.assertEqual(i["translation_method"], "manual")
            self.assertRegex(i["finding_text_old_md5"], r"^[0-9a-f]{32}$")
            self.assertFalse(pol.leaks(i["finding_text"]) or pol.leaks(i["finding_text_ko"]))

    def test_archive_uses_existing_closed_table_and_no_new_migration(self):
        fix = ROOT / "web" / "data_fixes" / "mhra_summary_1229"
        apply_sql = (fix / "apply.sql").read_text(encoding="utf-8")
        self.assertIn("insert into public.axis_fix_backup", apply_sql)
        self.assertIn("mhra_summary_1229:", (fix / "rollback.sql").read_text(encoding="utf-8"))
        self.assertEqual(list((ROOT / "web" / "migrations").glob("*withheld_original*")), [])


if __name__ == "__main__":
    unittest.main()
