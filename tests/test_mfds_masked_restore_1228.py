"""[2026-12-28] 가린 글이 섞여 숨긴 식약처 실사에서 보이는 지적만 넣기 — 숨긴 글이 되살아나지 않는가. 네트워크 없음."""
from __future__ import annotations

import copy
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backfill_mfds_masked_restore as tool  # noqa: E402
import grm_findings as gf  # noqa: E402

REAL = tool.load_spec()


def made_up(entry, tag):
    """문서를 섞어 다루는지 보려고 실제 항목을 본떠 만든 시험용 문서. 남은 공개 줄(siblings)이 있는 모양이다."""
    e = copy.deepcopy(entry)
    e.update(document_id=f"gmpinspect-{tag}", raw_signal_id=f"rawsig-{tag}", hidden=[f"finding-{tag}-hidden"],
             siblings=[f"finding-{tag}-shown"], pieces=e["pieces"][:1])
    p = e["pieces"][0]
    p["from"] = e["hidden"][0]
    p["finding_id"] = tool.build_rows(e, {r["finding_id"]: r for r in old_rows(e)})[0]["finding_id"]
    return e


DAY = date(2026, 12, 28)


def old_rows(entry):
    return [{"finding_id": i, "raw_signal_id": entry["raw_signal_id"], "source": "MFDS", "agency": "MFDS",
             "document_type": "gmp-inspection", "document_id": entry["document_id"], "published_date": entry["published_date"],
             "inspection_date": "2024-01-30", "firm_name": "가나제약", "site_name": "", "site_country": "대한민국",
             "product_family": "", "modality": "", "finding_text": "숨긴 글", "finding_text_ko": "숨긴 글", "finding_language": "KO",
             "translation_method": "llm_assisted", "evidence_level": "A", "confidence": 0.9, "evidence_url": "https://nedrug.mfds.go.kr/x",
             "extraction_method": "deterministic", "review_status": "accepted", "scope_status": scope, "category_code": "qc_lab_controls"}
            for scope, ids in (("not_finding", entry["hidden"]), ("ok", entry["siblings"])) for i in ids]


SPEC = REAL + [made_up(REAL[0], "A"), made_up(REAL[0], "B")]


class FakeStore:
    def __init__(self):
        self.rows = {r["finding_id"]: r for e in SPEC for r in old_rows(e)}
        self.log, self.writes = {}, []

    def findings(self, rid):
        return [dict(r) for r in self.rows.values() if r["raw_signal_id"] == rid]

    def excluded_by(self, rid, reason):
        return {i for i, why in self.log.items() if why == reason}

    def insert(self, rows):
        self.writes.append("insert")
        for r in rows:
            self.rows.setdefault(r["finding_id"], {**r, "scope_status": "ok"})

    def exclude(self, items):
        self.writes.append("exclude")
        for it in items:
            self.rows[it["finding_id"]]["scope_status"] = "not_finding"
            self.log[it["finding_id"]] = it["reason"]

    def unexclude(self, ids):
        self.writes.append("unexclude")
        for i in ids:
            self.rows[i]["scope_status"] = "ok"
            self.log.pop(i)


class RestoreTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.hidden = [i for e in SPEC for i in e["hidden"]]
        self.new = {p["finding_id"] for e in SPEC for p in e["pieces"]}
        self.base = {i for i, r in self.store.rows.items() if r["scope_status"] == "ok"}

    def go(self, mode, today=DAY):
        return tool.run(SPEC, self.store, mode=mode, today=today)

    def visible(self):
        return {i for i, r in self.store.rows.items() if r["scope_status"] == "ok"}

    def test_spec(self):
        self.assertEqual((len(REAL), sum(len(e["pieces"]) for e in REAL), sum(len(e["hidden"]) for e in REAL)), (1, 11, 5))
        for e in REAL:
            for p in e["pieces"]:
                self.assertIn(p["from"], e["hidden"])
                self.assertIn(p["category_code"], gf.CATEGORY_BY_CODE)
                self.assertNotRegex(p["text"] + p["text_ko"], r"0{6,}|■|▇")

    def test_preview_apply_rollback_apply(self):
        rep = self.go("preview")
        self.assertEqual((rep["new_rows"], rep["blocked"], self.store.writes), (13, 0, []))
        self.assertEqual(self.go("apply")["written"], 3)
        self.assertEqual(self.visible(), self.base | self.new)
        self.assertEqual(self.go("apply")["done"], 3)
        self.assertEqual(self.go("rollback")["written"], 3)
        self.assertEqual(self.visible(), self.base)
        self.assertEqual(self.go("rollback")["done"], 3)
        self.assertEqual(self.go("apply")["written"], 3)
        self.assertEqual(self.visible(), self.base | self.new)
        self.assertTrue(all(self.store.rows[i]["scope_status"] == "not_finding" for i in self.hidden))

    def test_new_rows_never_carry_the_hidden_text(self):
        self.go("apply")
        for i in self.new:
            self.assertNotIn("숨긴 글", self.store.rows[i]["finding_text"] + self.store.rows[i]["finding_text_ko"])

    def test_blocks_when_a_hidden_row_is_public_again(self):
        self.store.rows[SPEC[0]["hidden"][0]]["scope_status"] = "ok"
        rep = self.go("apply")
        self.assertEqual((rep["blocked"], rep["written"]), (1, 2))
        self.assertIn("숨겨져 있지 않음", rep["items"][0]["why"][0])

    def test_new_row_hidden_by_someone_stays_hidden(self):
        self.go("apply")
        i = SPEC[0]["pieces"][0]["finding_id"]
        self.store.rows[i]["scope_status"] = "not_finding"
        self.store.log[i] = "사람이 숨김"
        self.assertEqual(self.go("apply")["blocked"], 1)
        self.assertNotIn(i, self.visible())

    def test_mail_window_and_unknown_row_block(self):
        self.assertEqual(self.go("apply", today=date(2024, 7, 1))["blocked"], 3)
        self.store.rows["finding-x"] = {**self.store.rows[SPEC[1]["siblings"][0]], "finding_id": "finding-x"}
        self.assertIn("예상하지 않은", self.go("preview")["items"][1]["why"][0])
        self.assertEqual(self.store.writes, [])


if __name__ == "__main__":
    unittest.main()
