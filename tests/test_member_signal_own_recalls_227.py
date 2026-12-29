"""227 정적 검사 — 직접 해당하는 회수·처분과 sources[].kinds. 실행 검사는 tests/sql/member_signal_own_recalls.sql."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIG = ROOT / "web" / "migrations"
UP = (MIG / "227_member_signal_own_recalls.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "227_member_signal_own_recalls_down.sql").read_text(encoding="utf-8")
M224 = (MIG / "224_member_signal_list.sql").read_text(encoding="utf-8")


def body(sql: str) -> str:
    a = sql.index("create or replace function public.member_signal_list_for(")
    return sql[a:sql.index("$$;", a) + 3]


class Migration227(unittest.TestCase):
    def test_rollback_is_224_body_verbatim(self) -> None:
        self.assertEqual(body(DOWN), body(M224))

    def test_same_signature_and_closed_inner_function(self) -> None:
        self.assertIn("member_signal_list_for(p_user uuid, p_entp_key text default null)", UP)
        for sql in (UP, DOWN):
            self.assertIn("revoke all on function public.member_signal_list_for(uuid, text) "
                          "from public, anon, authenticated, service_role;", sql)
        # 여는 것은 회사 찾기(회원·서버)와 표지 함수(서버 열쇠만) 둘
        self.assertEqual(re.findall(r"grant\s+execute[^;]*;", UP),
                         ["grant execute on function public.member_firm_search(text, integer) to authenticated, service_role;",
                          "grant execute on function public.mfds_member_signal_own_ready() to service_role;"])
        self.assertIn("revoke all on function public.member_firm_search(text, integer) from public, anon, authenticated;", UP)
        self.assertNotRegex(DOWN, r"grant\s+execute")
        self.assertIn("drop function if exists public.mfds_member_signal_own_ready();", DOWN)
        self.assertIn("drop function if exists public.member_firm_search(text, integer);", DOWN)
        self.assertIn("security definer", body(UP))
        self.assertIn("set search_path = public", body(UP))

    def test_every_item_kind_carries_firm_keys(self) -> None:
        # 알림(225)이 회사별 등록 시각으로 가른다 — 재평가·원료 규제·회수·처분·실사 네 갈래 모두
        b = body(UP)
        self.assertEqual(b.count("'firm_keys',"), 3)                      # picked·own·insp
        self.assertIn("where p.entp_key = pk.k", b)                      # 원료 규제는 회사마다 exists
        self.assertNotIn("other_firms, o.firm_keys", b)

    def test_kinds_and_only_own_link_sources(self) -> None:
        b = body(UP)
        self.assertIn("'kinds', '[\"term\"]'::jsonb", b)
        self.assertIn("'kinds', '[\"own\"]'::jsonb", b)
        self.assertIn("'kinds', '[\"inspection\"]'::jsonb", b)   # 실사는 회수·처분과 다른 갈래
        self.assertIn("where st.job = 'signal_link'", b)
        # 원문 본문(raw_json·row_json)은 옮기지 않는다
        self.assertNotIn("raw_json", b)
        self.assertNotIn("row_json", b)
        self.assertIn("r.source = 'MFDS' and r.source_kind in ('recall-quality', 'admin-action')", b)

    def test_no_other_company_or_same_ingredient_yet(self) -> None:
        b = body(UP)
        self.assertNotIn("mfds_signals_same_ingredient", b)
        self.assertIn("'ref', false", b)

    def test_hidden_findings_stay_hidden_and_reason_is_the_public_text(self) -> None:
        b = body(UP)
        public = ("f.scope_status = 'ok' and f.review_status <> 'rejected'\n"
                  "                      and (f.finding_text_ko <> '' or f.finding_language = 'KO')")
        self.assertIn(public, b)          # findings_public_read 와 같은 식
        self.assertIn("string_agg(f.finding_text_ko, E'\\n' order by f.finding_id)", b)
        self.assertIn("'summary_en', null", b)

    def test_reach_not_scope(self) -> None:
        # 화면 계약의 scope 는 공고 대상 글이다 — 회수·처분 줄의 범위 코드는 reach 로만 준다
        b = body(UP)
        self.assertIn("'reach', nullif(coalesce(to_jsonb(o.scopes), '[]'::jsonb)", b)
        self.assertNotIn("'scope', case", b)

    def test_unlisted_item_is_own_firm_only(self) -> None:
        # 허가 자료에 없는 자기 회사 제품: 업체 키가 회원 회사 키와 같고 비지 않을 때만, 허가 표에 있는 품목은 own_link 몫
        b = body(UP)
        self.assertIn("public.mfds_entp_key(sp.firm_name) <> ''", b)
        # 회사 단위 열쇠는 허가 제품이 아니라 등록한 회사 키(허가 제품 0개 회사도)
        self.assertIn("public.mfds_entp_key(sp.firm_name) in (select k from fkeys)", b)
        self.assertIn("public.mfds_entp_key(sc.firm_name) in (select k from fkeys)", b)
        self.assertNotIn("select distinct p.entp_key from prods p", b)
        # '키|-' 는 그 키의 허가번호가 하나뿐일 때만 제품을 잇는다
        self.assertRegex(b, r"f\.no = '-' and \(select count\(distinct coalesce\(j\.entp_no, '-'\)\) "
                            r"from public\.mfds_permit_item j\s+where j\.entp_key = f\.k\) = 1")
        # 이 회사 허가 품목이 아니면(코드가 없거나 허가 표에 없거나 다른 회사 것) 허가 목록에서 찾지 못한 제품
        self.assertRegex(b, r"not exists \(select 1 from public\.mfds_permit_item i\s+where i\.item_seq = sp\.item_seq "
                            r"and i\.entp_key = public\.mfds_entp_key\(sp\.firm_name\)\)")
        # 허가 회사 쪽: 다른 회사 이름으로 적힌 원문은 업체명을 그대로
        self.assertIn("public.mfds_entp_key(sp.firm_name) is distinct from p.entp_key) as other_firms", b)
        self.assertIn("'other_firms', o.other_firms", b)
        self.assertIn("'[\"unlisted_item\"]'::jsonb", b)
        self.assertIn("'unlisted_items', o.unlisted_names", b)
        # 한 원문은 한 줄: 세 갈래를 union 으로 묶는다
        self.assertIn("union select raw_signal_id from own_unlisted) x", b)

    def test_added_at_is_ingested_at(self) -> None:
        self.assertIn("'added_at', o.ingested_at", body(UP))

    def test_https_only_url(self) -> None:
        self.assertIn("case when o.official_url ~ '^https://' then o.official_url end", body(UP))

    def test_sql_check_runs_227(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "grm-member-signal-sql-check.yml").read_text(encoding="utf-8")
        self.assertIn("tests/sql/member_signal_own_recalls.sql", wf)
        self.assertIn("web/migrations/227_member_signal_own_recalls.sql", wf)


class AutoLink(unittest.TestCase):
    WF = (ROOT / ".github" / "workflows" / "grm-mfds-signal-products.yml").read_text(encoding="utf-8")

    def test_runs_after_intake_only_when_switched_on_and_successful(self) -> None:
        self.assertIn('workflows: ["GRM API Intake (Daily)"]', self.WF)
        self.assertIn("vars.GRM_MFDS_SIGNAL_LINK_AUTO == 'true'", self.WF)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", self.WF)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", self.WF)

    def test_auto_run_reads_intake_record_and_calls_nobody_outside(self) -> None:
        self.assertIn("-n grm-intake-counts -D intake", self.WF)
        self.assertIn("--intake-counts intake/intake_counts.json", self.WF)
        self.assertIn("args+=(--auto)", self.WF)
        # 연결 잡은 조회하지 않는다(조회는 grm-db-heavy 밖 lookup 잡, 사람이 띄웠을 때만)
        link = self.WF.split("\n  lookup:\n", 1)[0]
        self.assertIn("args=(--report mfds_signal_product_report.json --max-lookups 0)", link)
        lookup = self.WF.split("\n  lookup:\n", 1)[1]
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.intake_run_id == ''", lookup)
        self.assertIn("--lookups-only --lookup-minutes 40", lookup)
        self.assertNotIn("group: grm-db-heavy", lookup)

    def test_intake_record_names_the_sources_we_check(self) -> None:
        import link_mfds_signal_products as tool
        from grm_common import INTAKE_SOURCE_SPECS
        prefixes = {s.prefix for s in INTAKE_SOURCE_SPECS}
        self.assertTrue(set(tool.INTAKE_SOURCES) <= prefixes)
        counts = (ROOT / "company" / "ops" / "intake_counts.py").read_text(encoding="utf-8")
        self.assertIn('SCHEMA = "grm-intake-counts/v1"', counts)
        intake = (ROOT / ".github" / "workflows" / "grm-intake.yml").read_text(encoding="utf-8")
        self.assertIn("name: grm-intake-counts", intake)
        self.assertRegex(intake, r"(?m)^name: GRM API Intake \(Daily\)$")


if __name__ == "__main__":
    unittest.main()
