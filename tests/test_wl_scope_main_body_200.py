"""migration 200 — 공개 범위 트리거가 파이썬 `wl_body_text.main_body` 와 같은 구간을 읽는가.

CI 에는 Postgres 가 없다. 여기서는 (1) 033 트리거에서 WL 본문 고르기만 바뀌었는지, (2) 경우 표(CASES)의 파이썬 값을
고정한다. 같은 표를 운영 PG 17 에서 읽기 전용 트랜잭션으로 돌린다: `python tests/test_wl_scope_main_body_200.py --sql`
이 그 SQL(마이그레이션의 블록을 그대로 넣은 DO 블록)을 찍는다. 표를 바꾸면 다시 돌린다.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import findings_supabase_backfill as fsb  # noqa: E402
from wl_body_text import WlBody, main_body  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "web" / "migrations"
SQL = (MIGRATIONS / "200_findings_wl_scope_main_body.sql").read_text(encoding="utf-8")
BLOCK_RE = re.compile(r"      -- \[200 판정 구간 시작\].*?-- \[200 판정 구간 끝\]\n", re.S)

LEAD, MAIN = "L😀한𝒳e\u0301 ", "M🧪. Skip: R"
FULL = LEAD + MAIN
N, S = len(FULL), len(LEAD)
CUT, RESUME = FULL.index("Skip"), FULL.index("R")

# (raw, 기대하는 판정 구간)
CASES: list[tuple[dict, str]] = [
    ({"wl_body_full": FULL}, FULL),                                         # 옛 행 — 칸 없음
    ({"wl_body_full": FULL, "wl_body_main_start": S}, MAIN),                # 비 BMP·결합 문자가 앞에 있다
    ({"wl_body_full": "a\r\n😀\nMain", "wl_body_main_start": 5}, "Main"),    # CRLF 는 두 글자
    ({"wl_body_full": "a\u2028\u00a0b\tMain", "wl_body_main_start": 5}, "Main"),
    ({"wl_body_full": FULL, "wl_body_main_start": S, "wl_body_main_skip": [CUT, RESUME]}, "M🧪. R"),
    ({"wl_body_full": FULL, "wl_body_main_skip": [CUT, RESUME]}, LEAD + "M🧪. R"),
    # 이상한 값은 버리고 전문을 읽는다(예외 없음)
    *[({"wl_body_full": FULL, "wl_body_main_start": v}, FULL)
      for v in (0, -1, N, N + 1, 10 ** 12, 1.5, "4", True, None, [4])],
    *[({"wl_body_full": FULL, "wl_body_main_start": S, "wl_body_main_skip": v}, MAIN)
      for v in ([S, RESUME], [RESUME, CUT], [CUT, CUT], [CUT, N], [CUT], [CUT, RESUME, N], ["1", "2"], "x", None, {})],
    ({"wl_body_full": "", "wl_body_excerpt": "발췌", "wl_body_main_start": 3}, "발췌"),
    ({"wl_body_full": None, "wl_body_excerpt": "발췌"}, "발췌"),
    ({"wl_body_excerpt": "발췌"}, "발췌"),
    ({}, ""),
]


def pg_check_sql() -> str:
    """운영 PG 에서 돌릴 읽기 전용 검사. 다른 행이 있으면 그 번호를, 없으면 0 을 예외 문구로 알린다."""
    rows = json.dumps([{"raw": raw, "want": want} for raw, want in CASES], ensure_ascii=True)
    assert "$j$" not in rows
    return ("begin transaction read only;\ndo $do$\ndeclare c record; v_raw jsonb; v_doc_text text; v_full text;\n"
            "  v_start integer; v_cut integer; v_resume integer; bad text := ''; n integer := 0;\nbegin\n"
            f"  for c in select e, i from jsonb_array_elements($j${rows}$j$::jsonb) with ordinality t(e, i) loop\n"
            "      v_raw := c.e -> 'raw'; v_start := 0; v_cut := null; v_resume := null;\n"
            + BLOCK_RE.search(SQL).group(0)
            + "      n := n + 1;\n      if v_doc_text is distinct from (c.e ->> 'want') then bad := bad || ' ' || c.i; end if;\n"
              "  end loop;\n  raise exception 'checked=% bad=[%]', n, bad;\nend $do$;\nrollback;")


class ScopeMainBodyTests(unittest.TestCase):
    def test_python_side_of_the_case_table(self) -> None:
        for i, (raw, want) in enumerate(CASES, 1):
            with self.subTest(case=i):
                self.assertEqual(main_body(raw) or raw.get("wl_body_excerpt") or "", want)
                body = WlBody(str(raw.get("wl_body_full") or ""), raw.get("wl_body_main_start"),
                              raw.get("wl_body_main_skip"))
                self.assertEqual(body.main or raw.get("wl_body_excerpt") or "", want)

    def test_backfill_asks_the_classifier_with_the_same_text(self) -> None:
        raw = {"wl_body_full": "Your drug product site. Main device text.", "wl_body_main_start": 24}
        fn, args = fsb._scope_inputs({"raw_json": json.dumps(raw)},
                                     {"source": "FDA Warning Letter", "finding_text": "t", "firm_name": "F"})
        self.assertEqual((fn, args["p_doc_text"]), ("grm_classify_wl_scope", "Main device text."))

    def test_only_the_body_selection_changed_from_033(self) -> None:
        def body(sql: str) -> str:
            start = sql.index("create or replace function public.grm_findings_scope_status_trigger()")
            code = re.sub(r"--.*$", "", sql[start:sql.index("$$;", start)], flags=re.M)
            return " ".join(code.split())

        old = body((MIGRATIONS / "033_findings_wl_scope.sql").read_text(encoding="utf-8"))
        new = body(BLOCK_RE.sub("@BLOCK@\n", SQL))
        old_pick = ("v_doc_text := coalesce( nullif(v_raw ->> 'wl_body_full', ''), "
                    "v_raw ->> 'wl_body_excerpt', '' );")
        self.assertEqual(old.count(old_pick), 1)
        new = new.replace("v_full text; v_start integer := 0; v_cut integer; v_resume integer; ", "")
        self.assertEqual(new, old.replace(old_pick, "@BLOCK@"))

    def test_the_file_only_replaces_the_function(self) -> None:
        code = re.sub(r"--.*$", "", SQL, flags=re.M).lower()
        self.assertEqual(code.count("create "), 1)
        for word in ("update ", "delete ", "insert into", "drop ", "grant ", "security definer"):
            self.assertNotIn(word, code)

    def test_fingerprints_in_the_runbook_match_the_files(self) -> None:
        def md5(text: str) -> str:
            return hashlib.md5(text.encode("utf-8")).hexdigest()

        docs = MIGRATIONS.parents[1] / "docs"
        rollback = (docs / "findings_wl_scope_200_rollback.sql").read_text(encoding="utf-8")
        verify = (docs / "findings_wl_scope_200_verify.sql").read_text(encoding="utf-8")
        before = md5(rollback.split("$function$")[1])
        after = md5(SQL[SQL.index("as $$") + 5:SQL.rindex("$$;")])
        for text in (SQL, rollback, verify):
            self.assertIn(before, text)
        self.assertIn(after, verify)
        code = " ".join(rollback.split("$function$")[1].split())
        old = (MIGRATIONS / "033_findings_wl_scope.sql").read_text(encoding="utf-8")
        old = old[old.index("grm_findings_scope_status_trigger()"):]
        old = re.sub(r"--.*$", "", old[old.index("as $$") + 5:old.index("$$;")], flags=re.M)
        self.assertEqual(code, " ".join(old.split()))           # 033 과 주석만 다르다

    def test_the_check_leaves_no_rows(self) -> None:
        verify = (MIGRATIONS.parents[1] / "docs" / "findings_wl_scope_200_verify.sql").read_text(encoding="utf-8")
        block = verify[verify.index("\nbegin;"):verify.index("\nrollback;")]
        self.assertGreater(block.index("raise exception 'CHECK200"), block.rindex("insert into"))
        self.assertNotRegex(verify, r"(?mi)^\s*commit")


if __name__ == "__main__":
    if "--sql" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        print(pg_check_sql())
    else:
        unittest.main()
