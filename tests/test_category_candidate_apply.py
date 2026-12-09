#!/usr/bin/env python3
"""181 유형 후보 정밀화·반영 함수 구조 시험 + 재분류 서비스의 반영분 보호. 오프라인(DB 접속 없음)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

import findings_reclassify_service as svc
import grm_findings as gf

_ROOT = Path(__file__).resolve().parent.parent
_MIG = _ROOT / "web" / "migrations"
_FILE = "181_category_candidate_nongmp_apply.sql"
_SQL = (_MIG / _FILE).read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))


def _fn_body(code: str, name: str) -> str:
    m = re.search(rf"create or replace function public\.{name}\(.*?\n\$\$;", code, re.S)
    assert m, name
    return m.group(0)


class MigrationShape(unittest.TestCase):
    def test_number_is_unique(self):
        self.assertEqual(sorted(p.name for p in _MIG.glob("181_*.sql")), [_FILE])

    def test_every_function_is_locked_down(self):
        code = _code(_SQL).lower()
        fns = re.findall(r"create or replace function public\.(\w+)\(", code)
        self.assertEqual(set(fns), {"grm_non_drug_gmp_text", "grm_category_hits",
                                    "grm_apply_category_candidates", "grm_revert_category_candidates"})
        for fn in fns:
            self.assertRegex(code, rf"revoke all on function public\.{fn}\(", fn)

    def test_no_destructive_ddl_and_no_scheduling(self):
        code = _code(_SQL).lower()
        self.assertNotRegex(code, r"\bdrop\s+(table|function)\b")
        self.assertNotRegex(code, r"\bdelete\s+from\b")
        self.assertNotRegex(code, r"\btruncate\b")
        self.assertNotIn("cron.schedule", code)         # 자동 실행 금지(수동 호출 전용)
        self.assertNotIn("cron.", code)
        # findings 는 반영 함수 두 곳에서만, category_code/label 만 바꾼다.
        for body in re.findall(r"update public\.findings f\s+set(.*?)from", code, re.S):
            cols = set(re.findall(r"(\w+)\s*=", body))
            self.assertLessEqual(cols, {"category_code", "category_label_ko"})

    def test_hits_keeps_signature_and_excludes_non_gmp(self):
        body = _fn_body(_code(_SQL), "grm_category_hits")
        self.assertIn("returns table (finding_id text, cat text, ckey text, para text, basis text, n_cat integer)", body)
        self.assertIn("not public.grm_non_drug_gmp_text(f.finding_text)", body)
        self.assertIn("f.category_code = 'other_quality_system'", body)
        self.assertIn("fc.confidence >= 0.8", body)

    def test_non_gmp_rules_cover_expected_regimes(self):
        body = _fn_body(_code(_SQL), "grm_non_drug_gmp_text")
        for token in ("1271", "1270", "6[0-8][0-9]", "820", "donors?", "hct/ps?", "xenotransplant", "tissue dispersion"):
            self.assertIn(token, body)
        self.assertIn("820\\.(?!100)", body)             # 820.100(CAPA)은 제외 대상에서 뺀다

    def test_apply_is_dry_run_by_default_and_guarded(self):
        body = _fn_body(_code(_SQL), "grm_apply_category_candidates")
        self.assertIn("p_apply boolean default false", body)
        self.assertIn("if p_apply then", body)
        for guard in ("c.applied_at is null", "c.reverted_at is null",
                      "f.category_code = c.current_category_code",
                      "f.category_code = 'other_quality_system'",
                      "f.extraction_method <> 'manual'", "f.review_status <> 'rejected'",
                      "h.n_cat = 1 and h.cat = c.candidate_category_code",
                      "least(greatest(coalesce(p_limit, 50), 1), 500)"):
            self.assertIn(guard, body)
        # 이전 값 기록은 findings 를 바꾸기 전에.
        self.assertLess(body.index("prior_category_label_ko = f.category_label_ko"),
                        body.index("update public.findings f"))

    def test_revert_only_touches_rows_still_at_candidate(self):
        body = _fn_body(_code(_SQL), "grm_revert_category_candidates")
        self.assertIn("p_apply boolean default false", body)
        self.assertIn("f.category_code = c.candidate_category_code", body)
        self.assertIn("c.applied_at is not null and c.reverted_at is null", body)

    def test_label_table_matches_taxonomy(self):
        pairs = re.findall(r"\('(\w+)', '([^']+)'\)", _fn_body(_code(_SQL), "grm_apply_category_candidates"))
        self.assertEqual(len(pairs), 15)
        for code, label in pairs:
            self.assertEqual(gf.CATEGORY_BY_CODE[code].label_ko, label, code)
        # 177 대응표가 가리키는 유형 전부가 라벨표에 있다.
        sql177 = (_MIG / "177_fda_std_clause_link.sql").read_text(encoding="utf-8")
        mapped = {c for _, _, c in re.findall(r"\('(21 CFR [\d.]+)',\s*'([^']*)',\s*'(\w+)'", sql177)}
        self.assertEqual(mapped, {c for c, _ in pairs})

    def test_columns_are_additive(self):
        code = _code(_SQL).lower()
        for col in ("applied_at", "prior_category_label_ko", "reverted_at"):
            self.assertIn(f"add column if not exists {col}", code)


class NoCallers(unittest.TestCase):
    def test_apply_is_not_wired_to_any_automation(self):
        hits = []
        for p in list(_ROOT.glob("*.py")) + list((_ROOT / ".github" / "workflows").glob("*.yml")):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            # 호출(RPC 경로·따옴표 문자열)만 센다. 주석·독스트링의 언급은 호출이 아니다.
            if re.search(r"rpc/grm_apply_category_candidates|[\"']grm_apply_category_candidates[\"']", txt):
                hits.append(p.name)
        self.assertEqual(hits, [])


class ReclassifyKeepsAppliedCandidates(unittest.TestCase):
    _TEXT = "Equipment is not qualified before use."

    def _row(self, fid, cat):
        return {"finding_id": fid, "source": "FDA 483", "finding_text": self._TEXT, "category_code": cat,
                "category_label_ko": "x", "taxonomy_version": gf.TAXONOMY_VERSION}

    def test_applied_row_is_skipped_only_while_category_matches(self):
        rows = [self._row("f-1", "qc_lab_controls"), self._row("f-2", "qc_lab_controls")]
        keep = {"f-1": "qc_lab_controls", "f-2": "stability_storage"}
        plan = svc.plan_reclassification(rows, keep)
        self.assertEqual([p["finding_id"] for p in plan], ["f-2"])    # 값이 달라지면 다시 센다

    def test_no_keep_means_old_behavior(self):
        rows = [self._row("f-1", "qc_lab_controls")]
        self.assertEqual(len(svc.plan_reclassification(rows)), len(svc.plan_reclassification(rows, {})))

    def test_fetch_filters_applied_unreverted_and_tolerates_missing_table(self):
        with mock.patch.object(svc.fsb, "_fetch_all_pages",
                               return_value=[{"finding_id": "a", "candidate_category_code": "qc_lab_controls"},
                                             {"finding_id": "b"}]) as m:
            out = svc.fetch_applied_category_keep("https://x.supabase.co", "k")
        self.assertEqual(out, {"a": "qc_lab_controls"})
        self.assertEqual(m.call_args.kwargs["extra_params"], {"applied_at": "not.is.null", "reverted_at": "is.null"})
        with mock.patch.object(svc.fsb, "_fetch_all_pages", side_effect=RuntimeError("GET x failed (http_404)")):
            self.assertEqual(svc.fetch_applied_category_keep("https://x.supabase.co", "k"), {})
        with mock.patch.object(svc.fsb, "_fetch_all_pages", side_effect=RuntimeError("GET x failed (http_500)")):
            with self.assertRaises(RuntimeError):
                svc.fetch_applied_category_keep("https://x.supabase.co", "k")


if __name__ == "__main__":
    unittest.main()
