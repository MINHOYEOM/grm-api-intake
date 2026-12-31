"""232 findings_search_ranked v3 — 낱말이 모두 든 글도 찾는다.

186 에 한 단계만 더한 것인지(다른 규칙·반환 모양 그대로), 새 인자가 기본값을 갖는지(지금 화면이 그대로 부른다),
옛 서명을 지우는지(둘이 함께 있으면 PostgREST 가 고르지 못한다), 되돌리기가 186 그대로인지 본다.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

MIG = Path(__file__).resolve().parents[1] / "web" / "migrations"
OLD_SIG = "text, text, text, text, text, text, text, text, integer, integer, text, text, boolean, text[]"


def _code(name: str) -> str:
    text = (MIG / name).read_text(encoding="utf-8")
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("--"))


def _body(sql: str) -> str:
    return sql[sql.index("as $function$"):sql.index("$function$;")]


class SplitSearch232(unittest.TestCase):
    def setUp(self):
        self.old = _code("186_findings_search_ranked_v2.sql")
        self.new = _code("232_findings_search_ranked_v3.sql")
        self.down = _code("rollback/232_findings_search_ranked_v3_down.sql")

    def test_old_signature_dropped_in_same_transaction(self):
        self.assertIn(f"drop function if exists public.findings_search_ranked(\n  {OLD_SIG});", self.new)
        self.assertLess(self.new.index("begin;"), self.new.index("drop function"))
        self.assertLess(self.new.index("$function$;"), self.new.index("commit;"))
        self.assertIn(f"grant execute on function public.findings_search_ranked(\n  {OLD_SIG}, text[], text[])", self.new)

    def test_new_argument_is_last_and_optional(self):
        args = self.new[self.new.index("create function"):self.new.index("returns jsonb")]
        self.assertTrue(args.rstrip().endswith("p_groups text[] default '{}'::text[],\n  p_firm_keys text[] default '{}'::text[]\n)"))

    def test_only_one_step_added(self):
        # 새로 붙은 줄을 빼면 186 과 같아야 한다 — 업체 4점·본문 3점·분류 1점, 거르개, 반환 모양은 그대로.
        new, old = _body(self.new).splitlines(), _body(self.old).splitlines()
        gone = [l.strip() for l in old if l not in new]
        self.assertEqual(gone, [
            "coalesce((select jsonb_agg(n order by n) from needles), '[]'::jsonb)               as list",
            "when p.f_text_only then -1",
            "(case when s.raw_score > 0",
            "then 0 else greatest(s.raw_score, 0) end)::int as score",
            "where s.raw_score >= 0",
        ])
        tail = lambda s: s[s.index("docs as ("):]
        self.assertEqual(tail(_body(self.new)), tail(_body(self.old)))

    def test_same_sentence_first_and_bounded(self):
        b = re.sub(r"\s+", " ", _body(self.new))
        self.assertIn("p.sort = 'relevance' order by kk.published_date desc, kk.finding_id limit 300", b)
        self.assertIn("(case when k.finding_id in (select n.finding_id from near n) then 2 else k.score end)", b)

    def test_order_of_steps(self):
        b = _body(self.new)
        steps = [b.index(x) for x in ("then 4", "then 3", "b.lb ~ all (nd.groups) then -3", "like any (nd.likes) then 1")]
        self.assertEqual(steps, sorted(steps))

    def test_split_by_db_only_when_nothing_else_matches(self):
        b = re.sub(r"\s+", " ", _body(self.new))
        self.assertIn("where m.raw_score <> -2 or not exists (select 1 from matched x where x.raw_score <> -2)", b)
        self.assertIn("coalesce(cardinality(p_alts), 0) = 0 and coalesce(cardinality(p_groups), 0) = 0 and count(*) between 2 and 6", b)

    def test_firm_keys_narrow_and_allow_one_word(self):
        # '휴온스 세척' — 업체 이름은 글에 없다. 화면이 키로 읽어 보내면 그 업체의 글에서만 낱말을 찾는다.
        b = re.sub(r"\s+", " ", _body(self.new))
        self.assertIn("where coalesce(cardinality(p_firm_keys), 0) = 0 or f.firm_key = any (p_firm_keys) ), matched as", b)
        self.assertIn("between (case when cardinality(p_firm_keys) > 0 then 1 else 2 end) and 6", b)

    def test_rollback_restores_186(self):
        self.assertEqual(_body(self.down), _body(self.old))
        self.assertIn(f"drop function if exists public.findings_search_ranked(\n  {OLD_SIG}, text[], text[]);", self.down)
        self.assertIn(f"grant execute on function public.findings_search_ranked(\n  {OLD_SIG})", self.down)


if __name__ == "__main__":
    unittest.main()
