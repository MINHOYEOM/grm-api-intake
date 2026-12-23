-- 201 식약처 회수 옛 판 '대체됨' — 다른 문서(raw_signal)의 새 판으로 대체된 옛 판 findings 를 되돌릴 수 있게 숨긴다.
-- Additive only: 166 의 표(findings_supersessions)·허용값(superseded)·되돌리기(grm_findings_unsupersede)를 그대로 쓰고,
-- 새 함수 하나만 더한다. 기존 함수·표·제약·정책은 바꾸지 않는다.
--
-- ★왜(2026-12-23): 식약처가 회수 공고의 사유·회수명령일을 고쳐 다시 올리면 회수 id(사유 문구까지 해시)가 바뀌어
--   DB 에 같은 회수가 두 문서로 남는다(옛 판은 원천에서 사라짐). 166 의 grm_findings_supersede 는 대체 글이
--   **같은 raw_signal** 에 있어야 해서 이 경우를 건너뛴다(superseded_by_missing). 대상 명단은 사람이 원천으로
--   확인한 뒤 PR 로 정한다(_ops/reports/GRM_회수중복_숨김안_2026-12-23.md). 실행은 대표 승인 뒤.
--
-- grm_findings_supersede_recall(p_items jsonb, p_changed_by text default '', p_apply boolean default false)
--   · 기본은 **미리보기**(쓰기 0): 건마다 판정만 돌려준다. p_apply = true 일 때만 숨기고 기록한다.
--   · 항목: finding_id(숨길 옛 판 지적), raw_signal_id(옛 판 문서), keep_raw_signal_id(남길 새 판 문서),
--           superseded_by(새 판 문서의 finding_id 목록), reason(선택).
--   · 건마다 DB 안에서 다시 확인한다(하나라도 아니면 건너뜀, 사유를 돌려준다):
--       1) 옛 판 지적이 있고, 그 문서가 raw_signal_id 이고, 지금 scope_status = 'ok'
--       2) 두 문서가 다르고 둘 다 있으며 둘 다 source = 'MFDS', source_kind = 'recall-quality'
--       3) 같은 품목: 원천 칸 ENTRPS(업체)·PRDUCT(제품)·ITEM_SEQ(품목코드)·STD_CD(표준코드)가 모두 같다
--       4) 같은 회수: 두 판의 RECALL_COMMAND_DATE(회수명령일, YYYYMMDD)가 3일 이내
--       5) superseded_by 가 비어 있지 않고 자기 자신이 없으며, 모두 keep 문서의 findings 로 존재.
--          대체 글이 **같은 명단의 숨길 대상**이면(A→B·B→A 같은 서로 가리키는 명단) 처음부터 건너뛴다 —
--          그러지 않으면 미리보기는 둘 다 통과라 답하고 적용 때만 두 번째가 막힌다.
--       6) 대체 글 중 하나 이상이 **공개 상태**(scope ok · 반려 아님 · 국문 있음 또는 원문 국문) — 같은 회수가
--          사이트에서 사라지지 않는다(그래서 '문서의 마지막 공개 행' 보호는 두지 않는다)
--   · review_status·finding_text_ko·translation_method(사람·LLM 결정)는 읽기만 한다.
--   · 제조번호: 식약처 회수 원천(MdcinRtrvlSleStpgeInfoService05)에는 제조번호 칸이 없다(2026-12-23 확인 —
--     원천 칸 13개, 사유 문장에도 제조번호 값은 없음). 그래서 '같은 품목을 3일 안에 제조번호만 달리 두 번
--     회수'를 DB 가 가려낼 수 없다. 숨김 판정마다 두 판의 회수사유·회수명령일·회수명령일시(RTRVL_CMMND_DT)를
--     돌려주고 lot_check = 'no_lot_field' 를 붙인다 — 사람이 미리보기에서 두 사유를 읽고 같은 회수인지 확인한다.
--     원천에 제조번호 칸이 생기면(LOT_NO 등) 두 판 값이 다를 때 건너뛰는 검사를 이 함수에 더한다.
--
-- ★되돌리기(건별): select public.grm_findings_unsupersede(array['finding-…']);   -- 166, 이전 scope_status 로 복원·기록 삭제
--   이 함수로 숨긴 것만 되돌리기:
--     select public.grm_findings_unsupersede(array(select finding_id from public.findings_supersessions
--                                                    where reason like 'recall_old_version%'));
-- ★철회: drop function public.grm_findings_supersede_recall(jsonb, text, boolean);
--   (되돌리기를 먼저 — 함수를 지워도 숨긴 행과 기록은 남는다)
-- ★확인(적용 뒤, 쓰기 0):
--   select public.grm_findings_supersede_recall('[…명단…]'::jsonb, 'check');        -- 미리보기, 'apply': false
--   select has_function_privilege('anon','public.grm_findings_supersede_recall(jsonb,text,boolean)','EXECUTE');  -- false
--   select has_function_privilege('authenticated','public.grm_findings_supersede_recall(jsonb,text,boolean)','EXECUTE');  -- false
-- ============================================================================

create or replace function public.grm_findings_supersede_recall(p_items jsonb, p_changed_by text default '',
                                                                p_apply boolean default false)
returns jsonb
language plpgsql
security invoker
set search_path = public, pg_temp
as $$
declare
  it          jsonb;
  v_fid       text;
  v_rid       text;
  v_keep      text;
  v_by        text[];
  v_cur       public.findings%rowtype;
  v_old_src   text;
  v_old_kind  text;
  v_old_raw   jsonb;
  v_new_src   text;
  v_new_kind  text;
  v_new_raw   jsonb;
  v_found     integer;
  v_visible   integer;
  v_days      integer;
  v_why       text;
  n_ok        integer := 0;
  results     jsonb := '[]'::jsonb;
  v_targets   text[];
begin
  if jsonb_typeof(p_items) is distinct from 'array' then
    raise exception 'grm_findings_supersede_recall: p_items 는 배열이어야 한다';
  end if;
  -- 이 명단이 숨기려는 지적 전부 — 대체 글이 여기 있으면 서로 가리키는 명단이다.
  v_targets := array(select e->>'finding_id' from jsonb_array_elements(p_items) e where e->>'finding_id' is not null);
  for it in select value from jsonb_array_elements(p_items) loop
    v_fid  := it->>'finding_id';
    v_rid  := it->>'raw_signal_id';
    v_keep := it->>'keep_raw_signal_id';
    v_by   := array(select jsonb_array_elements_text(coalesce(it->'superseded_by', '[]'::jsonb)));
    v_why  := null;

    if p_apply then
      select * into v_cur from public.findings where finding_id = v_fid for update;
    else
      select * into v_cur from public.findings where finding_id = v_fid;
    end if;
    if not found then
      v_why := 'not_found';
    elsif v_cur.raw_signal_id is distinct from v_rid then
      v_why := 'raw_signal_mismatch';
    elsif v_cur.scope_status <> 'ok' then
      v_why := 'not_ok:' || v_cur.scope_status;
    elsif v_keep is null or v_keep = v_rid then
      v_why := 'bad_keep_raw_signal';
    end if;

    if v_why is null then
      select r.source, r.source_kind into v_old_src, v_old_kind from public.raw_signals r where r.raw_signal_id = v_rid;
      if not found then v_why := 'old_raw_missing'; end if;
    end if;
    if v_why is null then
      select r.source, r.source_kind into v_new_src, v_new_kind from public.raw_signals r where r.raw_signal_id = v_keep;
      if not found then v_why := 'keep_raw_missing'; end if;
    end if;
    if v_why is null and (v_old_src is distinct from 'MFDS' or v_old_kind is distinct from 'recall-quality'
                          or v_new_src is distinct from 'MFDS' or v_new_kind is distinct from 'recall-quality') then
      v_why := 'not_mfds_recall';
    end if;
    if v_why is null then
      begin
        select r.raw_json::jsonb into v_old_raw from public.raw_signals r where r.raw_signal_id = v_rid;
        select r.raw_json::jsonb into v_new_raw from public.raw_signals r where r.raw_signal_id = v_keep;
      exception when others then
        v_why := 'raw_json_invalid';
      end;
    end if;
    if v_why is null and (
         coalesce(btrim(v_old_raw->>'ENTRPS'), '') = ''
      or coalesce(btrim(v_old_raw->>'PRDUCT'), '') = ''
      or btrim(v_old_raw->>'ENTRPS') is distinct from btrim(v_new_raw->>'ENTRPS')
      or btrim(v_old_raw->>'PRDUCT') is distinct from btrim(v_new_raw->>'PRDUCT')
      or coalesce(btrim(v_old_raw->>'ITEM_SEQ'), '') is distinct from coalesce(btrim(v_new_raw->>'ITEM_SEQ'), '')
      or coalesce(btrim(v_old_raw->>'STD_CD'), '') is distinct from coalesce(btrim(v_new_raw->>'STD_CD'), '')) then
      v_why := 'not_same_item';
    end if;
    if v_why is null then
      if coalesce(v_old_raw->>'RECALL_COMMAND_DATE', '') !~ '^\d{8}$'
         or coalesce(v_new_raw->>'RECALL_COMMAND_DATE', '') !~ '^\d{8}$' then
        v_why := 'recall_date_missing';
      else
        begin
          v_days := abs(to_date(v_old_raw->>'RECALL_COMMAND_DATE', 'YYYYMMDD')
                        - to_date(v_new_raw->>'RECALL_COMMAND_DATE', 'YYYYMMDD'));
        exception when others then
          v_days := null;
        end;
        if v_days is null then
          v_why := 'recall_date_missing';
        elsif v_days > 3 then
          v_why := 'not_same_recall';
        end if;
      end if;
    end if;
    if v_why is null and (coalesce(array_length(v_by, 1), 0) = 0 or v_fid = any(v_by) or v_by && v_targets) then
      v_why := 'bad_superseded_by';
    end if;
    if v_why is null then
      select count(*),
             count(*) filter (where f.scope_status = 'ok' and f.review_status <> 'rejected'
                                and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
        into v_found, v_visible
        from public.findings f
       where f.finding_id = any(v_by) and f.raw_signal_id = v_keep;
      if v_found <> cardinality(v_by) then
        v_why := 'superseded_by_missing';
      elsif v_visible = 0 then
        v_why := 'replacement_not_public';
      end if;
    end if;

    if v_why is not null then
      results := results || jsonb_build_object('finding_id', v_fid, 'outcome', 'skip', 'why', v_why);
      continue;
    end if;

    if p_apply then
      insert into public.findings_supersessions
        (finding_id, raw_signal_id, prev_scope_status, superseded_by, reason, changed_by)
      values (v_fid, v_rid, v_cur.scope_status, to_jsonb(v_by),
              'recall_old_version:' || v_keep || coalesce(nullif(' ' || btrim(coalesce(it->>'reason', '')), ' '), ''),
              coalesce(p_changed_by, ''))
      on conflict (finding_id) do nothing;
      update public.findings set scope_status = 'superseded' where finding_id = v_fid;
    end if;
    n_ok := n_ok + 1;
    results := results || jsonb_build_object('finding_id', v_fid, 'outcome', 'supersede',
                                             'keep_raw_signal_id', v_keep, 'recall_date_gap_days', v_days,
                                             'lot_check', 'no_lot_field',
                                             'old', jsonb_build_object('recall_date', v_old_raw->>'RECALL_COMMAND_DATE',
                                                                       'command_dt', v_old_raw->>'RTRVL_CMMND_DT',
                                                                       'reason', v_old_raw->>'RTRVL_RESN'),
                                             'keep', jsonb_build_object('recall_date', v_new_raw->>'RECALL_COMMAND_DATE',
                                                                        'command_dt', v_new_raw->>'RTRVL_CMMND_DT',
                                                                        'reason', v_new_raw->>'RTRVL_RESN'));
  end loop;
  return jsonb_build_object('apply', coalesce(p_apply, false),
                            case when p_apply then 'superseded' else 'would_supersede' end, n_ok,
                            'items', results);
end;
$$;

comment on function public.grm_findings_supersede_recall(jsonb, text, boolean) is
  '식약처 회수 옛 판 findings 를 다른 문서의 새 판으로 대체 표시(scope_status=superseded) — 같은 품목·같은 회수(3일 이내)·'
  '새 판 공개일 때만. 기본 미리보기, p_apply=true 일 때만 씀. 되돌리기는 grm_findings_unsupersede. (201, 2026-12-23)';

revoke all on function public.grm_findings_supersede_recall(jsonb, text, boolean) from public;
revoke all on function public.grm_findings_supersede_recall(jsonb, text, boolean) from anon;
revoke all on function public.grm_findings_supersede_recall(jsonb, text, boolean) from authenticated;
grant execute on function public.grm_findings_supersede_recall(jsonb, text, boolean) to service_role;
