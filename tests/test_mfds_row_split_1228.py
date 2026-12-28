"""[2026-12-28] 식약처 뭉친 글 나누기 — 표가 쓸 수 있는가, 적용·되돌리기가 안전한가. 네트워크 없음."""
from __future__ import annotations

import copy
import re
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import backfill_mfds_row_split as tool  # noqa: E402
import grm_findings as gf  # noqa: E402

SPEC = tool.load_spec()
DAY = date(2026, 12, 28)


class SpecTest(unittest.TestCase):
    def test_scope(self):
        by_unit = {}
        for e in SPEC:
            n = by_unit.setdefault(e["unit"][:2], [0, 0])
            n[0] += 1
            n[1] += len(e["pieces"])
        self.assertEqual(by_unit, {"실사": [55, 230], "처분": [28, 75]})
        for key in ("document_id", "finding_id", "raw_signal_id"):
            self.assertEqual(len({e[key] for e in SPEC}), len(SPEC), key)

    def test_every_piece_is_usable(self):
        seen = set()
        for e in SPEC:
            for n, p in enumerate(e["pieces"], 1):
                row = gf.finding_from_raw_signal(
                    {"raw_signal_id": e["raw_signal_id"], "source": "MFDS", "source_kind": "gmp-inspection"},
                    finding_text=p["text"], ordinal=p["no"], category_code=p["category_code"])
                self.assertEqual((p["no"], p["finding_id"]), (n, row["finding_id"]))
                self.assertNotIn(p["finding_id"], seen)
                seen.add(p["finding_id"])
                self.assertIn(p["category_code"], gf.CATEGORY_BY_CODE)
                self.assertRegex(p["text_ko"], "[가-힣]{2}")
                self.assertTrue(p["mfds_refs"])
                self.assertNotRegex(p["text"] + p["text_ko"], r"0{6,}|원문에서|마스킹")

    def test_no_table_furniture_in_new_rows(self):
        for e in SPEC:
            for p in e["pieces"]:
                self.assertIsNone(re.search(r"지적\(보완\)사항 (분류|요약)|보완완료|GMP 감시 분야", p["text"]), p["finding_id"])


def old_row(kind="gmp-inspection", day="2025-05-26"):
    return {"finding_id": "finding-" + "0" * 24, "raw_signal_id": "rawsig-1", "source": "MFDS", "agency": "MFDS",
            "document_type": kind, "document_id": "doc-1", "published_date": day, "inspection_date": "2024-11-14",
            "firm_name": "가나제약", "site_name": "", "site_country": "대한민국", "product_family": "", "modality": "",
            "finding_text": "평가 결과 제조 기타 제8.1호 기록서를 작성할 것 시험실 기타 제7호 시험을 할 것", "finding_language": "KO",
            "finding_text_ko": "기록서를 작성할 것. 시험을 할 것.", "translation_method": "llm_assisted", "evidence_level": "B",
            "confidence": 0.72, "evidence_url": "https://nedrug.mfds.go.kr/cmn/edms/down/1", "extraction_method": "deterministic",
            "review_status": "accepted", "scope_status": "ok", "category_code": "documentation_records"}


def entry_for(old):
    pieces = []
    for no, (text, ko, cat) in enumerate((("제조 기타 제8.1호 기록서를 작성할 것", "[제조 · 기타] 제8.1호 — 기록서를 작성할 것.", "documentation_records"),
                                          ("시험실 기타 제7호 시험을 할 것", "[시험실 · 기타] 제7호 — 시험을 할 것.", "qc_lab_controls")), 1):
        fid = gf.finding_from_raw_signal(old, finding_text=text, ordinal=no, category_code=cat)["finding_id"]
        pieces.append({"no": no, "finding_id": fid, "category_code": cat, "mfds_refs": ["제8.1호"], "text": text, "text_ko": ko})
    return {"document_id": "doc-1", "raw_signal_id": "rawsig-1", "finding_id": old["finding_id"],
            "finding_text_md5": tool.md5(old["finding_text"]), "finding_text_ko_md5": tool.md5(old["finding_text_ko"]),
            "pieces": pieces, "rest": ["평가 결과"]}


class FakeStore:
    """grm_findings_supersede 의 조건(옛 행 ok · 대체 글 존재)을 흉내 낸다."""

    def __init__(self, *rows):
        self.rows = {r["finding_id"]: r for r in rows}
        self.writes, self.refuse, self.hide_on_insert = [], False, set()

    def findings(self, rid):
        return [dict(r) for r in self.rows.values() if r["raw_signal_id"] == rid]

    def insert(self, rows):
        if rows:
            self.writes.append("insert")
        for r in rows:
            scope = "fragment" if r["finding_id"] in self.hide_on_insert else "ok"
            self.rows.setdefault(r["finding_id"], {**r, "scope_status": scope})

    def supersede(self, items):
        if not items:
            return
        self.writes.append("supersede")
        for it in items:
            if self.refuse and it["reason"] == tool.REASON:
                raise RuntimeError("숨기기 건너뜀")
            assert self.rows[it["finding_id"]]["scope_status"] == "ok"
            assert any(self.rows[b]["scope_status"] == "ok" for b in it["superseded_by"])
            self.rows[it["finding_id"]]["scope_status"] = "superseded"

    def unsupersede(self, ids):
        self.writes.append("unsupersede")
        for i in ids:
            self.rows[i]["scope_status"] = "ok"

    def visible(self):
        return sorted(i for i, r in self.rows.items() if r["scope_status"] == "ok")


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.old = old_row()
        self.entry = entry_for(self.old)
        self.new = sorted(p["finding_id"] for p in self.entry["pieces"])
        self.store = FakeStore(self.old)

    def go(self, mode, entry=None, today=DAY):
        return tool.run([entry or self.entry], self.store, mode=mode, today=today)

    def why(self, report):
        return " ".join(report["items"][0].get("why") or [])

    def test_preview_writes_nothing(self):
        rep = self.go("preview")
        self.assertEqual((rep["new_rows"], rep["hidden_rows"], rep["blocked"], self.store.writes), (2, 1, 0, []))

    def test_apply_then_rollback_then_apply(self):
        self.assertEqual(self.go("apply")["written"], 1)
        self.assertEqual(self.store.visible(), self.new)
        self.assertEqual(self.go("apply")["done"], 1)
        self.assertEqual(self.go("rollback")["written"], 1)
        self.assertEqual(self.store.visible(), [self.old["finding_id"]])
        self.assertEqual(self.go("rollback")["done"], 1)
        self.go("apply")
        self.assertEqual(self.store.visible(), self.new)
        self.assertEqual(len(self.store.rows), 3)                # 지운 행 없음

    def test_new_rows_carry_document_fields_and_table_level(self):
        self.go("apply")
        row = self.store.rows[self.entry["pieces"][0]["finding_id"]]
        self.assertEqual((row["evidence_level"], row["confidence"]), ("A", 0.90))
        for key in ("firm_name", "inspection_date", "published_date", "evidence_url", "site_country", "translation_method"):
            self.assertEqual(row[key], self.old[key], key)
        admin = old_row("admin-action")
        admin.update(evidence_level="A", confidence=0.88)
        self.assertEqual({(r["evidence_level"], r["confidence"]) for r in tool.build_rows(entry_for(admin), admin)}, {("A", 0.88)})

    def test_old_row_stays_when_a_new_row_is_not_public(self):
        self.store.hide_on_insert = {self.new[0]}
        rep = self.go("apply")
        self.assertEqual(rep["failed"], 1)
        self.assertIn("공개되지 않아", self.why(rep))
        self.assertEqual(self.store.visible(), [self.old["finding_id"]])   # 새 줄이 옛 줄과 나란히 보이지 않는다

    def test_failed_hide_leaves_only_the_old_row(self):
        self.store.refuse = True
        self.assertEqual(self.go("apply")["failed"], 1)
        self.assertEqual(self.store.visible(), [self.old["finding_id"]])
        self.store.refuse = False
        self.assertEqual(self.go("apply")["written"], 1)
        self.assertEqual(self.store.visible(), self.new)

    def test_blocks_write_nothing(self):
        lost, wrong_id = copy.deepcopy(self.entry), copy.deepcopy(self.entry)
        lost["rest"] = []
        wrong_id["pieces"][0]["finding_id"] = "finding-" + "1" * 24
        for word, entry, today in (("사라지는", lost, DAY), ("번호가", wrong_id, DAY), ("알림 창", self.entry, date(2025, 6, 16))):
            rep = self.go("apply", entry, today)
            self.assertEqual(rep["blocked"], 1, word)
            self.assertIn(word, self.why(rep))
        self.assertEqual(self.go("preview", today=date(2025, 6, 17))["blocked"], 0)      # 22일째부터
        for field, word in (("finding_text", "지적 글이"), ("finding_text_ko", "국문이")):
            keep = self.old[field]
            self.old[field] = keep + " 고침"
            self.assertIn(word, self.why(self.go("apply")))
            self.old[field] = keep
        self.assertEqual(self.store.writes, [])

    def test_unknown_sibling_blocks_and_listed_one_does_not(self):
        extra = {**old_row(), "finding_id": "finding-" + "2" * 24}
        self.store.rows[extra["finding_id"]] = extra
        self.assertIn("예상하지 않은", self.why(self.go("apply")))
        self.assertEqual(self.go("apply", {**self.entry, "siblings": [extra["finding_id"]]})["written"], 1)


class WorkflowTest(unittest.TestCase):
    def test_preview_default_and_main_only(self):
        wf = (ROOT / ".github/workflows/grm-mfds-row-split.yml").read_text(encoding="utf-8")
        self.assertIn("default: preview", wf)
        self.assertIn('!= "refs/heads/main"', wf)
        self.assertNotIn("schedule:", wf)


if __name__ == "__main__":
    unittest.main()
