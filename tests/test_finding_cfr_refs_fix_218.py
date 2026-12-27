#!/usr/bin/env python3
"""218 지적 조항칸 정정 — 정적 계약 + 계획 스크립트(cfr_refs_fix_plan.py) + 본문 직접 인용 권고문 제외.
동작 시험(SQL)은 tests/sql/finding_cfr_refs_fix.sql(격리 PostgreSQL)이 한다. 오프라인."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import cfr_refs_fix_plan as cp
import kg_clause_text as k

ROOT = Path(__file__).resolve().parent.parent
MIG = ROOT / "web" / "migrations"
UP = (MIG / "218_finding_cfr_refs_fix.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "218_finding_cfr_refs_fix_down.sql").read_text(encoding="utf-8")
M113 = (MIG / "113_finding_clause_from_text.sql").read_text(encoding="utf-8")

ADVICE = ("We strongly recommend that you engage a consultant qualified as set forth in 21 CFR 211.34 "
          "to assist your firm in meeting CGMP requirements.")


def _code(sql: str) -> str:
    return re.sub(r"\s+", " ", "\n".join(line.split("--")[0] for line in sql.splitlines()))


def _fn(sql: str, name: str) -> str:
    m = re.search(r"create or replace function public\." + name + r"\(.*?\n\$\$;", sql, re.S)
    assert m, name
    return m.group(0)


class Migration218(unittest.TestCase):
    def test_applying_the_file_writes_no_rows(self):
        code = _code(UP)
        self.assertNotRegex(code, r"(select|perform) public\.grm_cfr_refs_fix_apply\(")
        self.assertEqual(code.count("update public.findings"), 1)
        self.assertIn("set cfr_refs = x.new_refs", code)

    def test_only_rows_still_equal_to_plan_old_are_changed(self):
        code = _code(UP)
        self.assertIn("and f.cfr_refs = p.old_refs", code)
        self.assertIn("and f.cfr_refs = x.old_refs", code)
        self.assertNotRegex(code, r"set (finding_id|finding_text|detail_text)")

    def test_every_change_is_backed_up(self):
        self.assertEqual(_code(UP).count("insert into public.axis_fix_backup"), 3)

    def test_text_citations_keeps_113_shape_and_other_branches(self):
        new, old = _code(_fn(UP, "grm_text_citations")), _code(_fn(M113, "grm_text_citations"))
        self.assertEqual(new.replace("public.grm_without_advice(p_text)", "coalesce(p_text, '')", 1), old)

    def test_rollback_restores_113_body(self):
        self.assertEqual(_code(_fn(DOWN, "grm_text_citations")), _code(_fn(M113, "grm_text_citations")))
        self.assertIn("drop function if exists public.grm_cfr_refs_fix_apply(jsonb)", DOWN)

    def test_sql_advice_rule_mirrors_python(self):
        self.assertIn(r"'\. |\n'", UP)
        for word in (r"recommend\w*", r"engag\w*", r"retain\w*", "hire", r"set\s+forth\s+in"):
            self.assertIn(word, UP)
            self.assertIn(word, k._ADVICE.pattern)


class TextCitationsAdvice(unittest.TestCase):
    def test_advice_sentence_is_not_read(self):
        self.assertEqual(k.parse_text_citations("FDA Warning Letter", ADVICE), [])

    def test_violation_in_same_text_is_still_read(self):
        t = "Your firm failed to establish a quality unit (21 CFR 211.22(a)). " + ADVICE
        self.assertEqual([c[:2] for c in k.parse_text_citations("FDA Warning Letter", t)], [("21 CFR 211.22", "(a)")])

    def test_211_34_as_violation_is_read(self):
        t = "Your firm failed to provide consultants with adequate qualifications (21 CFR 211.34)."
        self.assertEqual([c[0] for c in k.parse_text_citations("FDA Warning Letter", t)], ["21 CFR 211.34"])


class Plan(unittest.TestCase):
    def _row(self, text, stored, fid="f1", source="FDA Warning Letter", detail=None):
        return {"finding_id": fid, "source": source, "finding_text": text, "detail_text": detail, "cfr_refs": stored}

    def test_unchanged_text_is_not_in_plan(self):
        self.assertIsNone(cp.plan_row(self._row("Failure (21 CFR 211.22).", ["21 CFR 211.22"])))

    def test_legacy_stored_value_becomes_new(self):
        t = "Your firm failed to test (21 CFR 211.84(d)(1) and 211.84(d)(2)). " + ADVICE
        old = cp._legacy_extract(t)
        self.assertEqual(old, ["21 CFR 211.84(d)(1)", "21 CFR 211.34"])
        p = cp.plan_row(self._row(t, old))
        self.assertEqual(p["new"], ["21 CFR 211.84(d)(1)", "21 CFR 211.84(d)(2)"])
        self.assertTrue(p["stored_was_legacy"])
        self.assertEqual(p["kinds"], ["advice_211_34_removed", "cfr_added"])

    def test_hand_edited_value_keeps_its_own_items(self):
        t = "Compounded under section 503B of the FD&C Act."
        p = cp.plan_row(self._row(t, ["section 503", "21 CFR 211.22"]))
        self.assertEqual(p["new"], ["21 CFR 211.22", "section 503B"])
        self.assertFalse(p["stored_was_legacy"])

    def test_483_reads_title_and_detail(self):
        p = cp.plan_row(self._row("Section 503A conditions not met", ["section 503"], source="FDA 483",
                                  detail="Specifically, see 21 CFR 211.100 (a)."))
        self.assertEqual(p["new"], ["21 CFR 211.100(a)", "section 503A"])

    def test_wl_stale_value_is_filled_from_text(self):
        """본문을 다시 받은 편지 — 옛·새 규칙이 같아도 본문에서 읽히는 조항이 저장값에 없으면 더한다."""
        t = "Your firm failed (21 CFR 207.49(a)(4)). See also 21 CFR 207.41(a)."
        self.assertEqual(cp._legacy_extract(t), cp.fe._extract_us_legal_refs(t))
        p = cp.plan_row(self._row(t, ["21 CFR 207.49(a)(4)"]))
        self.assertEqual(p["new"], ["21 CFR 207.49(a)(4)", "21 CFR 207.41(a)"])
        self.assertEqual(p["kinds"], ["stale_value_filled"])
        # 483 은 저장 당시 본문(정리한 상세)과 detail_text 가 달라 채우지 않는다 — 규칙이 바꾼 것만.
        self.assertIsNone(cp.plan_row(self._row(t, ["21 CFR 207.49(a)(4)"], source="FDA 483")))

    def test_483_section_of_21_cfr_becomes_cfr_not_empty(self):
        # 운영 DB 에 이 꼴은 한 건(483) — "section 310" 을 지우고 비우지 않고 21 CFR 310.305 로.
        p = cp.plan_row(self._row("Adverse event reports were not submitted", ["section 310"], source="FDA 483",
                                  detail="as required through guidance or regulation under section 310.305 of21 CFR. "
                                         "*DATES OF INSPECTION 2/12/2020"))
        self.assertEqual(p["new"], ["21 CFR 310.305"])
        self.assertEqual(p["kinds"], ["cfr_added", "section_number_fixed"])

    def test_wl_stale_advice_211_34_is_removed(self):
        p = cp.plan_row(self._row("Failure (21 CFR 211.22). " + ADVICE.replace("21 CFR 211.34", "the regulations"),
                                  ["21 CFR 211.22", "21 CFR 211.34"]))
        self.assertEqual(p["new"], ["21 CFR 211.22"])
        self.assertEqual(p["kinds"], ["advice_211_34_removed"])

    def test_gate_check_counts_blocks_and_restores_gate(self):
        import findings_extractors as fe
        import grm_findings as gf
        fx = json.loads((ROOT / "tests" / "golden" / "warning_letter_violations.input.json").read_text(encoding="utf-8"))
        s = json.loads((ROOT / "tests" / "fixtures" / "wl_violations_1123" / "samples.json")
                       .read_text(encoding="utf-8"))["samples"][0]
        raw = {"firm": s["firm"], "posted_date": s["published_date"], "letter_date": "",
               "issuing_office": s["issuing_office"], "subject": s["subject"],
               "url": "https://www.fda.gov/warning-letters/fixture", "wl_body_full": s["wl_body_full"]}
        rs = gf.raw_signal_from_row(fx["row"], raw)   # 편지 전문 경로(구조화 위반 목록이 없는 편지)
        real = fe._legacy_has_legal_ref
        g = cp.gate_check([rs])
        self.assertIs(fe._legacy_has_legal_ref, real)
        self.assertEqual((g["letters"], g["mismatches"], g["letters_failed"]), (1, 0, 0))
        self.assertGreater(g["blocks"], 0)

    def test_parse_citation_is_106_plus_three_map_entries(self):
        s106 = (ROOT / "web" / "migrations" / "106_finding_clause_edges.sql").read_text(encoding="utf-8")
        s218 = (ROOT / "web" / "migrations" / "218_finding_cfr_refs_fix.sql").read_text(encoding="utf-8")
        down = (ROOT / "web" / "migrations" / "rollback" / "218_finding_cfr_refs_fix_down.sql").read_text(encoding="utf-8")

        def fn(s):
            a = s.index("create or replace function public.grm_parse_citation")
            e = s.index("revoke all on function public.grm_parse_citation(text) from public, anon, authenticated;", a)
            return s[a:e]
        old = "      ('704','374'),('801','381')\n"
        new = "      ('704','374'),('801','381'),\n      ('503a','353a'),('505g','355g'),('506e','356e')\n"
        self.assertEqual(fn(s218), fn(s106).replace(old, new))
        self.assertEqual(fn(down), fn(s106))

    def test_sql_batches_and_quotes(self):
        items = [{"finding_id": f"f{i}", "old": ["x"], "new": ["it's"]} for i in range(cp.SQL_BATCH + 1)]
        sql = cp.to_sql({"items": items})
        self.assertEqual(sql.count("select public.grm_cfr_refs_fix_apply("), 2)
        self.assertIn("it''s", sql)
        first = sql.splitlines()[1]
        lit = first[len("select public.grm_cfr_refs_fix_apply('"):-len("'::jsonb);")].replace("''", "'")
        self.assertEqual(len(json.loads(lit)), cp.SQL_BATCH)



class PlanFiles(unittest.TestCase):
    """미리보기 산출(계획·조항이 모두 빠지는 글·211.34 문장)과 sha 를 확인한 적용."""

    ROWS = [
        {"finding_id": "a", "source": "FDA Warning Letter", "finding_text": "Failure (21 CFR 211.22). " + ADVICE,
         "cfr_refs": ["21 CFR 211.22", "21 CFR 211.34"]},
        {"finding_id": "b", "source": "FDA Warning Letter", "finding_text": "You failed. " + ADVICE, "cfr_refs": ["21 CFR 211.34"]},
        {"finding_id": "c", "source": "FDA Warning Letter",
         "finding_text": "Your firm failed to have a qualified unit (21 CFR 211.34).", "cfr_refs": ["21 CFR 211.34"]},
    ]

    def test_emptied_findings_are_listed(self):
        plan = cp.build_plan(self.ROWS)
        self.assertEqual([x["finding_id"] for x in plan["emptied"]], ["b"])
        self.assertEqual([x["finding_id"] for x in plan["items"]], ["a", "b"])

    def test_advice_sentences_lists_every_211_34_sentence(self):
        adv = cp.advice_sentences(self.ROWS)
        self.assertEqual((adv["findings"], adv["sentences"]), (3, 3))
        self.assertEqual(adv["findings_with_non_advice_sentence"], ["c"])

    def _run(self, *extra):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / "rows.json").write_text(json.dumps(self.ROWS), encoding="utf-8")
        rc = cp.main(["--input", str(d / "rows.json"), "--output", str(d / "plan.json"),
                      "--advice-output", str(d / "adv.json"), "--summary-md", str(d / "s.md"), *extra])
        return rc, d

    def test_preview_writes_plan_sha_in_summary(self):
        rc, d = self._run()
        self.assertEqual(rc, 0)
        self.assertIn(cp.file_sha256(d / "plan.json"), (d / "s.md").read_text(encoding="utf-8"))

    def test_apply_refuses_a_different_plan(self):
        rc, d = self._run()
        self.assertEqual(cp.main(["--apply", str(d / "plan.json"), "--expect-sha", "0" * 64]), 2)

    def test_apply_batches_sums_and_stops_on_error(self):
        plan = {"schema": cp.PLAN_SCHEMA,
                "items": [{"finding_id": f"f{i}", "old": ["x"], "new": []} for i in range(cp.SQL_BATCH * 2 + 1)]}
        seen = []

        def ok(chunk):
            seen.append(len(chunk))
            return {"plan": len(chunk), "updated": len(chunk) - 1, "skipped": 1, "edges_deleted": 2,
                    "edges_inserted": 0, "skipped_ids": [chunk[0]["finding_id"]]}
        res = cp.apply_plan(plan, ok)
        self.assertEqual(seen, [cp.SQL_BATCH, cp.SQL_BATCH, 1])
        self.assertEqual((res["updated"], res["skipped"], res["batches_done"], res["error"]),
                         (cp.SQL_BATCH * 2 - 2, 3, 3, ""))
        self.assertEqual(len(res["skipped_ids"]), 3)

        def fail_second(chunk):
            if seen and len(seen) >= 3:
                raise RuntimeError("rpc grm_cfr_refs_fix_apply failed (http_500)")
            return ok(chunk)
        res = cp.apply_plan(plan, fail_second)
        self.assertEqual((res["batches_done"], res["error"]), (0, "rpc grm_cfr_refs_fix_apply failed (http_500)"))
        with self.assertRaises(ValueError):
            cp.apply_plan({"items": []}, ok)


if __name__ == "__main__":
    unittest.main()
