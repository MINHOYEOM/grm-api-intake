-- 177 의 483 표준 관찰문 조항 연결을 운영 호출 경로(PostgREST, authenticator statement_timeout 8초) 안에 들어오게 한다.
--
-- 왜: 177 은 호출마다 공식 인용 11,380행을 정규화해 사전을 새로 만들고(약 10초), 같은 후보 계산을 세 번 하고,
-- 창 안 표본이 적으면 전체 이력 후보(483 전부)를 다시 계산해 게이트를 쟀다 — 7일 창 1회에 60초가 넘었다.
-- 백필은 SQL 직접 실행이라 제한이 없어 통과했고, 12-08 첫 일일 실행(kg_link_new.py)에서 HTTP 500 으로 드러났다.
--
-- 바꾸는 것(결과 규칙은 177 과 같다 — 같은 사전·같은 확정 조건·같은 게이트 기준):
--   1) 사전과 "실사별 공식 조항 키"를 표 두 개에 미리 만든다(grm_refresh_fda_std_dict). pg_cron 이 매일 05:50 KST
--      (일일 연결 06:30 KST 전)에 다시 만든다. 진입 함수는 사전을 만들지 않는다(재생성 자체가 8초를 넘을 수 있다).
--      사전이 비어 있으면 진입 함수는 아무것도 쓰지 않고 'dict_empty' 로 끝낸다.
--   2) 진입 함수는 후보를 한 번만 계산해 임시 표에 담아 세 곳(집계·신규 수·적재)에서 같이 쓴다.
--   3) 이력 게이트(창 표본 < p_min_sample)는 483 전부를 다시 맞추지 않고, 이미 적재된 fda_std_citation 연결과
--      공식 인용 키를 대조한다(같은 정의: 같은 FEI+종료일의 공식 인용 조항과 일치하는 비율).
-- 원복: 177 의 함수 정의를 다시 적용하면 된다(이 파일의 표 두 개는 지워도 177 은 영향 없음).

create table if not exists public.fda_std_phrase_dict (
  pn                 text not null,
  citation_key       text not null,
  citation_paragraph text not null default '',
  act                text not null default '',
  primary key (pn, citation_key, citation_paragraph, act)
);
alter table public.fda_std_phrase_dict enable row level security;
revoke all on table public.fda_std_phrase_dict from public, anon, authenticated;

create table if not exists public.fda_std_inspection_key (
  fei          text not null,
  ed           text not null,
  citation_key text not null,
  primary key (fei, ed, citation_key)
);
alter table public.fda_std_inspection_key enable row level security;
revoke all on table public.fda_std_inspection_key from public, anon, authenticated;

create or replace function public.grm_refresh_fda_std_dict()
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_dict integer;
  v_keys integer;
begin
  create temp table _d on commit drop as
    select distinct public.grm_std_phrase_norm(c.long_description) as pn, k.citation_key,
           coalesce(k.citation_paragraph, '') as citation_paragraph, coalesce(c.act_cfr_number, '') as act
      from public.fda_inspection_citations c
      cross join lateral public.grm_fda_act_key(c.act_cfr_number) k
     where length(public.grm_std_phrase_norm(c.long_description)) >= 40 and k.citation_key is not null;
  create temp table _k on commit drop as
    select distinct z.fei_number as fei, z.inspection_end_date::text as ed, k.citation_key
      from public.fda_inspection_citations z
      cross join lateral public.grm_fda_act_key(z.act_cfr_number) k
     where z.inspection_end_date is not null and z.fei_number is not null and k.citation_key is not null;
  select count(*) into v_dict from _d;
  select count(*) into v_keys from _k;
  -- 원천이 비었으면(수집 실패 등) 기존 사전을 지우지 않는다.
  if v_dict > 0 then
    delete from public.fda_std_phrase_dict;
    insert into public.fda_std_phrase_dict select * from _d;
  end if;
  if v_keys > 0 then
    delete from public.fda_std_inspection_key;
    insert into public.fda_std_inspection_key select * from _k;
  end if;
  return jsonb_build_object('dict', v_dict, 'inspection_keys', v_keys);
end;
$$;
revoke all on function public.grm_refresh_fda_std_dict() from public, anon, authenticated;

-- 사전 읽기: 177 과 같은 시그니처, 이제 표에서 읽는다.
create or replace function public.grm_fda_std_phrase(p_min_len integer default 40)
returns table (pn text, citation_key text, citation_paragraph text, act text)
language sql
stable
set search_path = public
as $$
  select d.pn, d.citation_key, d.citation_paragraph, d.act
    from public.fda_std_phrase_dict d
   where length(d.pn) >= greatest(coalesce(p_min_len, 40), 1)
$$;
revoke all on function public.grm_fda_std_phrase(integer) from public, anon, authenticated;

create or replace function public.grm_fda_std_gate(p_since timestamptz)
returns table (sample integer, agree integer)
language sql
stable
set search_path = public
as $$
  with c as (
    select * from public.grm_fda_std_candidates(p_since) x
     where x.n_keys = 1 and x.fei is not null and x.inspection_date is not null
  ),
  insp as (select distinct k.fei, k.ed from public.fda_std_inspection_key k)
  select count(*)::integer,
         (count(*) filter (where exists (select 1 from public.fda_std_inspection_key k
                                          where k.fei = c.fei and k.ed = c.inspection_date
                                            and k.citation_key = c.citation_key)))::integer
    from c join insp on insp.fei = c.fei and insp.ed = c.inspection_date
$$;
revoke all on function public.grm_fda_std_gate(timestamptz) from public, anon, authenticated;

-- 이력 게이트: 이미 적재된 표준 관찰문 연결을 공식 인용 키와 대조한다.
create or replace function public.grm_fda_std_gate_history()
returns table (sample integer, agree integer)
language sql
stable
set search_path = public
as $$
  with c as (
    select fc.finding_id, fc.citation_key, f.fei, f.inspection_date
      from public.finding_clause fc
      join public.findings f on f.finding_id = fc.finding_id
     where fc.basis = 'fda_std_citation' and f.fei is not null and f.inspection_date is not null
  ),
  insp as (select distinct k.fei, k.ed from public.fda_std_inspection_key k)
  select count(*)::integer,
         (count(*) filter (where exists (select 1 from public.fda_std_inspection_key k
                                          where k.fei = c.fei and k.ed = c.inspection_date
                                            and k.citation_key = c.citation_key)))::integer
    from c join insp on insp.fei = c.fei and insp.ed = c.inspection_date
$$;
revoke all on function public.grm_fda_std_gate_history() from public, anon, authenticated;

create or replace function public.grm_link_fda_std_clause_since(
  p_since timestamptz,
  p_apply boolean default true,
  p_min_rate numeric default 0.98,
  p_min_sample integer default 20
)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_unique   integer;
  v_multi    integer;
  v_new      integer;
  v_coexist  integer;
  v_gs       integer;
  v_ga       integer;
  v_mode     text := 'window';
  v_ok       boolean;
  v_ins      integer := 0;
begin
  if not exists (select 1 from public.fda_std_phrase_dict) then
    return jsonb_build_object('since', p_since, 'applied', false, 'inserted', 0, 'error', 'dict_empty');
  end if;

  create temp table _std_c on commit drop as
    select * from public.grm_fda_std_candidates(p_since);

  select count(*) filter (where n_keys = 1), count(*) filter (where n_keys > 1)
    into v_unique, v_multi from _std_c;

  with insp as (select distinct k.fei, k.ed from public.fda_std_inspection_key k)
  select count(*)::integer,
         (count(*) filter (where exists (select 1 from public.fda_std_inspection_key k
                                          where k.fei = c.fei and k.ed = c.inspection_date
                                            and k.citation_key = c.citation_key)))::integer
    into v_gs, v_ga
    from _std_c c join insp on insp.fei = c.fei and insp.ed = c.inspection_date
   where c.n_keys = 1;
  if coalesce(v_gs, 0) < p_min_sample then
    v_mode := 'history';
    select g.sample, g.agree into v_gs, v_ga from public.grm_fda_std_gate_history() g;
  end if;
  v_gs := coalesce(v_gs, 0);
  v_ga := coalesce(v_ga, 0);
  v_ok := (v_unique = 0) or (v_gs > 0 and v_ga::numeric / v_gs >= p_min_rate);

  select count(*) filter (where not exists (select 1 from public.finding_clause fc
                                             where fc.finding_id = c.finding_id and fc.citation_key = c.citation_key
                                               and fc.citation_paragraph = c.citation_paragraph)),
         count(*) filter (where exists (select 1 from public.finding_clause fc
                                         where fc.finding_id = c.finding_id and fc.citation_key <> c.citation_key))
    into v_new, v_coexist
    from _std_c c
   where c.n_keys = 1;

  if p_apply and v_ok then
    insert into public.finding_clause (finding_id, citation_key, citation_paragraph, confidence, basis, raw_ref)
    select c.finding_id, c.citation_key, c.citation_paragraph, 0.90, 'fda_std_citation', c.raw_ref
      from _std_c c
     where c.n_keys = 1
    on conflict do nothing;
    get diagnostics v_ins = row_count;
  end if;

  drop table if exists _std_c;
  return jsonb_build_object(
    'since', p_since,
    'applied', (p_apply and v_ok),
    'unique_findings', v_unique,
    'multi_candidate_findings', v_multi,
    'would_insert', v_new,
    'coexisting_other_clause', v_coexist,
    'inserted', v_ins,
    'gate', jsonb_build_object('mode', v_mode, 'sample', v_gs, 'agree', v_ga,
                               'rate', case when v_gs > 0 then round(v_ga::numeric / v_gs, 4) end,
                               'min_rate', p_min_rate, 'passed', v_ok)
  );
end;
$$;
revoke all on function public.grm_link_fda_std_clause_since(timestamptz, boolean, numeric, integer) from public, anon, authenticated;

select public.grm_refresh_fda_std_dict();

-- 매일 05:50 KST(20:50 UTC) — 일일 연결(06:30 KST) 전에 사전을 새 공식 인용으로 다시 만든다.
select cron.unschedule('grm-fda-std-dict-daily') where exists (select 1 from cron.job where jobname = 'grm-fda-std-dict-daily');
select cron.schedule('grm-fda-std-dict-daily', '50 20 * * *',
                     $c$set statement_timeout = '120s'; select public.grm_refresh_fda_std_dict()$c$);

-- ---------------------------------------------------------------------------------------------------------------
-- 178 업체 사건 표: 매일 갱신을 REST(8초 제한) 대신 pg_cron(120초)으로 옮긴다. 갱신 1회가 4~6초라 8초에 가깝고,
-- 원천이 늘면 일일 연결 단계처럼 HTTP 500 으로 깨진다(12-08 실측). 같은 트랜잭션에서 두 번 불러도 되게
-- 임시 표를 먼저 지운다. 함수 본문의 나머지는 178 과 같다.
create or replace function public.grm_refresh_firm_event(p_dry_run boolean default true,
                                                        p_min_rate numeric default 0.98,
                                                        p_min_eval integer default 100)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_gate   jsonb;
  v_total  integer;
  v_old    integer;
  v_upsert integer := 0;
  v_del    integer := 0;
  v_kinds  jsonb;
  v_basis  jsonb;
begin
  v_gate := public.grm_firm_event_name_gate(p_min_rate, p_min_eval);

  drop table if exists _fe_new;
  create temp table _fe_new on commit drop as
    select * from public.grm_firm_event_resolve(v_gate);
  select count(*) into v_total from _fe_new;
  select count(*) into v_old from public.firm_event;

  select coalesce(jsonb_object_agg(k.event_kind, k.c), '{}'::jsonb) into v_kinds
    from (select n.event_kind, count(*) c from _fe_new n group by 1) k;
  select coalesce(jsonb_object_agg(b.match_basis, b.c), '{}'::jsonb) into v_basis
    from (select n.event_kind || '/' || n.match_basis as match_basis, count(*) c from _fe_new n group by 1) b;

  if not p_dry_run then
    insert into public.firm_event as t
    select * from _fe_new
    on conflict (event_id) do update set
      event_kind = excluded.event_kind, event_date = excluded.event_date, occurred_on = excluded.occurred_on,
      date_basis = excluded.date_basis, entity_key = excluded.entity_key, fei = excluded.fei,
      firm_key = excluded.firm_key, firm_name = excluded.firm_name, country_key = excluded.country_key,
      match_basis = excluded.match_basis, source_ref = excluded.source_ref, doc_id = excluded.doc_id,
      verdict = excluded.verdict, center_group = excluded.center_group,
      related_event_id = excluded.related_event_id, detail = excluded.detail, refreshed_at = excluded.refreshed_at
    where (t.event_date, t.occurred_on, t.entity_key, t.fei, t.firm_key, t.firm_name, t.country_key,
           t.match_basis, t.verdict, t.center_group, t.related_event_id, t.detail::text)
          is distinct from
          (excluded.event_date, excluded.occurred_on, excluded.entity_key, excluded.fei, excluded.firm_key,
           excluded.firm_name, excluded.country_key, excluded.match_basis, excluded.verdict, excluded.center_group,
           excluded.related_event_id, excluded.detail::text);
    get diagnostics v_upsert = row_count;

    if v_old = 0 or v_total >= v_old * 0.5 then
      delete from public.firm_event t where not exists (select 1 from _fe_new n where n.event_id = t.event_id);
      get diagnostics v_del = row_count;
    end if;
  end if;

  drop table if exists _fe_new;
  return jsonb_build_object('dry_run', p_dry_run, 'rows', v_total, 'rows_before', v_old,
                            'upserted', v_upsert, 'deleted', v_del,
                            'by_kind', v_kinds, 'by_kind_match_basis', v_basis, 'gate', v_gate);
end;
$$;
revoke all on function public.grm_refresh_firm_event(boolean, numeric, integer) from public, anon, authenticated;

-- 매일 07:30 KST(22:30 UTC) — 수집(03:17 KST)·일일 연결(06:30 KST) 뒤.
select cron.unschedule('grm-firm-event-daily') where exists (select 1 from cron.job where jobname = 'grm-firm-event-daily');
select cron.schedule('grm-firm-event-daily', '30 22 * * *',
                     $c$set statement_timeout = '120s'; select public.grm_refresh_firm_event(false)$c$);
