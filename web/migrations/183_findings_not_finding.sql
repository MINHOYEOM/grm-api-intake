-- 183 findings '지적 아님' 표식 — 이미 accepted·공개된 행 가운데 위반 지적이 아닌 글(서한 서명 뒤 각주 등)을
-- 되돌릴 수 있게 숨긴다. Additive only — 166 과 같은 모양:
--   1) findings.scope_status 허용값에 'not_finding' 가산(제약 교체). 공개 게이트·통계·RPC 는 모두 scope_status = 'ok'
--      만 보므로 이 값은 그대로 숨김이 된다. 삭제가 아니다. review_status·번역 칸은 건드리지 않는다.
--   2) findings_exclusions — 누가·언제·왜 숨겼는지와 **숨기기 전 scope_status** 기록(되돌리기 근거).
--   3) grm_findings_exclude(p_items, p_changed_by) — 서비스 롤 전용. 건마다 DB 안에서 다시 확인한 뒤에만 숨긴다:
--        · 행이 지금 scope_status = 'ok' (이미 숨은 행·범위 밖·대체됨은 건드리지 않는다)
--        · 항목에 사유(reason)가 있다
--        · expected_raw_signal_id 를 주면 그 행의 raw_signal 과 같아야 한다(명단과 DB 어긋남 차단)
--        · 같은 raw_signal 에 이 묶음 밖의 공개 행이 하나 이상 남는다(서한이 사이트에서 통째로 사라지지 않게)
--   4) grm_findings_unexclude(p_finding_ids) — 기록된 이전 값으로 되돌리고 기록을 지운다.
--
-- ★왜(2026-12-10): FDA WL 11-24 재추출 점검(docs/findings_wl_reextract_dupes_2026-12-10.md "후속 3건")에서
--   옛 추출기가 서명 뒤 **각주**(EUA 철회 설명·Federal Register 인용·503A 대량원료 정책 각주)를 지적 행으로 만든
--   15행이 accepted·공개 중이었다. needs_review 만 다루는 decide(findings_review_queue)로는 못 바꾸고,
--   대체 글이 없어 166(superseded)도 맞지 않는다. 명단: docs/findings_not_finding_2026-12-10.json.
--
-- ★앞으로 scope_status 를 일괄 재계산하는 migration 은 'superseded' 와 함께 'not_finding' 행도 제외해야 한다.
--
-- ★검증법(적용 뒤):
--   select pg_get_constraintdef(oid) from pg_constraint where conname = 'findings_scope_status_chk';
--   select count(*) from public.findings where scope_status = 'not_finding';  -- 적용 직후 0
-- 되돌리기(전부):
--   select public.grm_findings_unexclude(array(select finding_id from public.findings_exclusions));
--   drop function public.grm_findings_exclude(jsonb, text); drop function public.grm_findings_unexclude(text[]);
--   drop table public.findings_exclusions;
--   alter table public.findings drop constraint findings_scope_status_chk;
--   alter table public.findings add constraint findings_scope_status_chk
--     check (scope_status in ('ok','non_pharma','fragment','superseded'));
-- ============================================================================

alter table public.findings drop constraint if exists findings_scope_status_chk;
alter table public.findings
  add constraint findings_scope_status_chk
  check (scope_status in ('ok', 'non_pharma', 'fragment', 'superseded', 'not_finding')) not valid;
alter table public.findings validate constraint findings_scope_status_chk;

create table if not exists public.findings_exclusions (
  finding_id         text primary key references public.findings (finding_id) on delete cascade,
  raw_signal_id      text not null,
  prev_scope_status  text not null,
  reason             text not null,
  changed_by         text not null default '',
  excluded_at        timestamptz not null default now()
);
create index if not exists findings_exclusions_raw_idx on public.findings_exclusions (raw_signal_id);
alter table public.findings_exclusions enable row level security;
revoke all on table public.findings_exclusions from public;
revoke all on table public.findings_exclusions from anon;
revoke all on table public.findings_exclusions from authenticated;
grant select, insert, delete on table public.findings_exclusions to service_role;

create or replace function public.grm_findings_exclude(p_items jsonb, p_changed_by text default '')
returns jsonb
language plpgsql
security invoker
set search_path = public, pg_temp
as $$
declare
  it          jsonb;
  v_fid       text;
  v_reason    text;
  v_expect    text;
  v_ids       text[];
  v_cur       public.findings%rowtype;
  v_left      integer;
  n_done      integer := 0;
  skipped     jsonb := '[]'::jsonb;
begin
  if jsonb_typeof(p_items) is distinct from 'array' then
    raise exception 'grm_findings_exclude: p_items 는 배열이어야 한다';
  end if;
  v_ids := array(select value->>'finding_id' from jsonb_array_elements(p_items));
  for it in select value from jsonb_array_elements(p_items) loop
    v_fid := it->>'finding_id';
    v_reason := coalesce(it->>'reason', '');
    v_expect := it->>'expected_raw_signal_id';
    select * into v_cur from public.findings where finding_id = v_fid for update;
    if not found then
      skipped := skipped || jsonb_build_object('finding_id', v_fid, 'why', 'not_found');
      continue;
    end if;
    if v_reason = '' then
      skipped := skipped || jsonb_build_object('finding_id', v_fid, 'why', 'no_reason');
      continue;
    end if;
    if v_expect is not null and v_cur.raw_signal_id is distinct from v_expect then
      skipped := skipped || jsonb_build_object('finding_id', v_fid, 'why', 'raw_signal_mismatch');
      continue;
    end if;
    if v_cur.scope_status <> 'ok' then
      skipped := skipped || jsonb_build_object('finding_id', v_fid, 'why', 'not_ok:' || v_cur.scope_status);
      continue;
    end if;
    select count(*) into v_left
      from public.findings f
     where f.raw_signal_id = v_cur.raw_signal_id
       and f.finding_id <> all(v_ids)
       and f.scope_status = 'ok' and f.review_status <> 'rejected';
    if v_left = 0 then
      skipped := skipped || jsonb_build_object('finding_id', v_fid, 'why', 'no_other_public_row');
      continue;
    end if;
    insert into public.findings_exclusions (finding_id, raw_signal_id, prev_scope_status, reason, changed_by)
    values (v_fid, v_cur.raw_signal_id, v_cur.scope_status, v_reason, coalesce(p_changed_by, ''))
    on conflict (finding_id) do nothing;
    update public.findings set scope_status = 'not_finding' where finding_id = v_fid;
    n_done := n_done + 1;
  end loop;
  return jsonb_build_object('excluded', n_done, 'skipped', skipped);
end;
$$;

create or replace function public.grm_findings_unexclude(p_finding_ids text[])
returns jsonb
language plpgsql
security invoker
set search_path = public, pg_temp
as $$
declare
  n integer;
begin
  with restored as (
    update public.findings f
       set scope_status = e.prev_scope_status
      from public.findings_exclusions e
     where e.finding_id = f.finding_id
       and f.finding_id = any(p_finding_ids)
       and f.scope_status = 'not_finding'
    returning f.finding_id
  ), dropped as (
    delete from public.findings_exclusions e
     where e.finding_id = any(p_finding_ids)
    returning e.finding_id
  )
  select count(*) into n from restored;
  return jsonb_build_object('restored', n);
end;
$$;

comment on function public.grm_findings_exclude(jsonb, text) is
  '위반 지적이 아닌 공개 findings(각주 등)를 숨김(scope_status=not_finding) — 사유 필수·같은 서한에 공개 행이 남을 때만, 기록 남김. (183, 2026-12-10)';
comment on function public.grm_findings_unexclude(text[]) is
  'grm_findings_exclude 되돌리기 — 기록된 이전 scope_status 로. (183, 2026-12-10)';

revoke all on function public.grm_findings_exclude(jsonb, text) from public;
revoke all on function public.grm_findings_exclude(jsonb, text) from anon;
revoke all on function public.grm_findings_exclude(jsonb, text) from authenticated;
grant execute on function public.grm_findings_exclude(jsonb, text) to service_role;
revoke all on function public.grm_findings_unexclude(text[]) from public;
revoke all on function public.grm_findings_unexclude(text[]) from anon;
revoke all on function public.grm_findings_unexclude(text[]) from authenticated;
grant execute on function public.grm_findings_unexclude(text[]) to service_role;
