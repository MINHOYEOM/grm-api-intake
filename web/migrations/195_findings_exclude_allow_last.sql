-- 195 grm_findings_exclude — 항목별 선택 플래그 allow_last_public_row 가산. Additive only(기본 동작 불변).
--
-- ★왜(2026-12-22): 183 은 "같은 raw_signal 에 이 묶음 밖의 공개 행이 하나 이상 남을 때만" 숨긴다(서한이 사이트에서
--   통째로 사라지지 않게). 그런데 Health Canada 실사 중 문장 전체가 "No deficiencies were recorded." 인 151행은
--   실사 문서당 그 행 하나뿐이라 전부 no_other_public_row 로 건너뛰어진다(미리보기도 같다). 이 행들은 지적이 아니라
--   '지적 없음' 표기이므로, **명단 항목이 allow_last_public_row=true 를 명시한 경우에만** 마지막 공개 행도 숨긴다.
--   플래그가 없거나 false 면 183 과 똑같이 동작한다.
--   ★scope_status 가 'ok' 가 아닌 행('superseded'·'not_finding' 등)은 이 함수가 건드리지 않고 skipped 로 돌려준다
--   (scope_status <> 'ok' 분기) — 166 이후 scope 재계산 migration 은 'superseded' 를 제외해야 한다는 규칙을 지킨다. 숨긴 값은 findings_exclusions 에 남고 unexclude 로 되돌린다.
--   명단: docs/findings_not_finding_2026-12-22.json. 호출자: findings_exclude.py(--list).
--
-- 되돌리기: 183 의 grm_findings_exclude 정의를 다시 create or replace 한다(플래그 무시).
--   숨긴 행 복구는 select public.grm_findings_unexclude(array(select finding_id from public.findings_exclusions
--   where reason = 'no_deficiency_placeholder'));
-- 검증(적용 뒤): select count(*) from public.findings where scope_status='not_finding' and finding_text='No deficiencies were recorded.';
-- ============================================================================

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
  v_allow_last boolean;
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
    v_allow_last := coalesce((it->>'allow_last_public_row')::boolean, false);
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
    if v_left = 0 and not v_allow_last then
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

comment on function public.grm_findings_exclude(jsonb, text) is
  '위반 지적이 아닌 공개 findings(각주 등)를 숨김(scope_status=not_finding) — 사유 필수·같은 서한에 공개 행이 남을 때만(항목에 allow_last_public_row=true 가 있으면 예외), 기록 남김. (183, 195)';

revoke all on function public.grm_findings_exclude(jsonb, text) from public;
revoke all on function public.grm_findings_exclude(jsonb, text) from anon;
revoke all on function public.grm_findings_exclude(jsonb, text) from authenticated;
grant execute on function public.grm_findings_exclude(jsonb, text) to service_role;
