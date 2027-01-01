-- 237 되돌리기: 저절로 이은 시그널을 지우고 적재 함수 둘을 224 본문으로, 목록 함수의 바꾼 두 자리를 앞의 글로 되돌린다(236 의 내용은 남는다). 정본 시그널은 그대로다.

begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$                 'unlinked', case when p.origin = 'canon' then nullif((select count(*) from public.mfds_member_signal_target t
                                     where t.signal_id = p.id and t.item_seq is null and t.entp_key is null), 0) end,
                 -- 237: 저절로 이어진 시그널. via = 품목마다 원문과 허가 자료에 함께 적힌 성분 이름(품목 목록으로 이은 것은 없다)
                 'auto', case when p.origin = 'auto' then true end,
                 'via_role', p.match_rule ->> 'role',
                 'via', case when p.origin = 'auto' then
                   (select jsonb_object_agg(t.item_seq, to_jsonb(t.via))
                      from hits h join public.mfds_member_signal_target t on t.signal_id = h.signal_id and t.item_seq = h.item_seq
                     where h.signal_id = p.id and cardinality(t.via) > 0) end)) as obj$t$,
        $t$                 'unlinked', nullif((select count(*) from public.mfds_member_signal_target t
                                     where t.signal_id = p.id and t.item_seq is null and t.entp_key is null), 0))) as obj$t$),
    (2, $t$                         'kinds', '["term"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'board' from public.mfds_permit_sync_state st
                                    where st.job = 'product_change')),
      -- 237: 규제 공고를 날마다 읽어 제품에 잇는 작업(product_change_auto.py)이 원천을 모두 읽은 시각. 하나라도 못 읽은 날은 올리지 않는다.
      jsonb_build_object('name', '원료·품목 규제 공고', 'name_en', 'Ingredient and product rules',
                         'kinds', '["regs"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'product_change')),$t$,
        $t$                         'kinds', '["term"]'::jsonb, 'ok_at', null),$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '237: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

drop function if exists public.mfds_member_signal_auto_load(jsonb, boolean);
drop function if exists public.mfds_member_signal_auto_off(text[], text, text[]);
delete from public.mfds_member_signal where origin = 'auto';
delete from public.mfds_permit_sync_state where job = 'product_change';

create or replace function public.mfds_member_signal_counts()
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
           'id', s.id,
           'rows', (select count(*) from public.mfds_member_signal_target t where t.signal_id = s.id),
           'fingerprint', s.fingerprint,
           'computed', public.mfds_member_signal_fingerprint(s.id)) order by s.id), '[]'::jsonb)
    from public.mfds_member_signal s
   where s.active;
$$;

create or replace function public.mfds_member_signal_load(p_signals jsonb)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  e        jsonb;
  sig      public.mfds_member_signal;
  ids      text[];
  missing  text[];
  n_new    integer;
  n_old    integer;
  n_chg    integer := 0;
  n_same   integer := 0;
begin
  if p_signals is null or jsonb_typeof(p_signals) <> 'array' or jsonb_array_length(p_signals) = 0 then
    raise exception 'mfds_member_signal_load: 자료가 비었다';
  end if;
  select array_agg(x->'signal'->>'id') into ids from jsonb_array_elements(p_signals) x;
  if array_position(ids, null) is not null then
    raise exception 'mfds_member_signal_load: id 없는 시그널';
  end if;
  if (select count(distinct v) from unnest(ids) v) <> cardinality(ids) then
    raise exception 'mfds_member_signal_load: 같은 id 가 두 번';
  end if;
  select array_agg(s.id order by s.id) into missing
    from public.mfds_member_signal s where s.active and s.id <> all(ids);
  if missing is not null then
    raise exception 'mfds_member_signal_load: 정본에 없는 시그널이 표에 있다: %', missing;
  end if;

  for e in select * from jsonb_array_elements(p_signals) loop
    sig := jsonb_populate_record(null::public.mfds_member_signal, e->'signal');
    n_new := jsonb_array_length(coalesce(e->'targets', '[]'::jsonb));
    select count(*) into n_old from public.mfds_member_signal_target t where t.signal_id = sig.id;
    if n_new < n_old then
      raise exception 'mfds_member_signal_load: 대상 줄이 준다 % (% → %)', sig.id, n_old, n_new;
    end if;

    insert into public.mfds_member_signal as m (
      id, kind_code, kind, kind_en, src, src_en, title, title_en, summary, summary_en, published, url, ref,
      due, due_label, due_label_en, stages, asks, steps, steps_for, steps_for_en, refs,
      match_by, match_rule, source_name, fingerprint, active)
    values (
      sig.id, sig.kind_code, sig.kind, sig.kind_en, sig.src, sig.src_en, sig.title, sig.title_en, sig.summary,
      sig.summary_en, sig.published, sig.url, sig.ref, sig.due, sig.due_label, sig.due_label_en, sig.stages,
      sig.asks, sig.steps, sig.steps_for, sig.steps_for_en, sig.refs, sig.match_by, sig.match_rule,
      sig.source_name, sig.fingerprint, sig.active)
    on conflict (id) do update set
      kind_code = excluded.kind_code, kind = excluded.kind, kind_en = excluded.kind_en, src = excluded.src,
      src_en = excluded.src_en, title = excluded.title, title_en = excluded.title_en, summary = excluded.summary,
      summary_en = excluded.summary_en, published = excluded.published, url = excluded.url, ref = excluded.ref,
      due = excluded.due, due_label = excluded.due_label, due_label_en = excluded.due_label_en,
      stages = excluded.stages, asks = excluded.asks, steps = excluded.steps, steps_for = excluded.steps_for,
      steps_for_en = excluded.steps_for_en, refs = excluded.refs, match_by = excluded.match_by,
      match_rule = excluded.match_rule, source_name = excluded.source_name, fingerprint = excluded.fingerprint,
      active = excluded.active
    -- 같은 내용이면 줄을 고쳐 쓰지 않는다(정본 JSON·mfds_reeval.py 가 바뀔 때마다 돌아도 쓰기 0)
     where (m.kind_code, m.kind, m.kind_en, m.src, m.src_en, m.title, m.title_en, m.summary, m.summary_en, m.published, m.url, m.ref, m.due, m.due_label, m.due_label_en, m.stages, m.asks, m.steps, m.steps_for, m.steps_for_en, m.refs, m.match_by, m.match_rule, m.source_name, m.fingerprint, m.active)
       is distinct from (excluded.kind_code, excluded.kind, excluded.kind_en, excluded.src, excluded.src_en, excluded.title, excluded.title_en, excluded.summary, excluded.summary_en, excluded.published, excluded.url, excluded.ref, excluded.due, excluded.due_label, excluded.due_label_en, excluded.stages, excluded.asks, excluded.steps, excluded.steps_for, excluded.steps_for_en, excluded.refs, excluded.match_by, excluded.match_rule, excluded.source_name, excluded.fingerprint, excluded.active);

    if n_new = n_old and public.mfds_member_signal_fingerprint(sig.id) is not distinct from sig.fingerprint then
      n_same := n_same + 1;
      continue;
    end if;
    delete from public.mfds_member_signal_target t where t.signal_id = sig.id;
    insert into public.mfds_member_signal_target (signal_id, grp, no, item_seq, item_name, entp_name, entp_key, name_key)
    select sig.id, coalesce(t->>'grp', ''), (t->>'no')::integer, t->>'item_seq', t->>'item_name',
           t->>'entp_name', t->>'entp_key', t->>'name_key'
      from jsonb_array_elements(coalesce(e->'targets', '[]'::jsonb)) t;
    if public.mfds_member_signal_fingerprint(sig.id) is distinct from sig.fingerprint then
      raise exception 'mfds_member_signal_load: 넣은 뒤 지문이 정본과 다르다 %', sig.id;
    end if;
    n_chg := n_chg + 1;
  end loop;

  return jsonb_build_object('targets_changed', n_chg, 'targets_same', n_same,
                            'signals', public.mfds_member_signal_counts());
end;
$$;

alter table public.mfds_member_signal_target drop column if exists via;
alter table public.mfds_member_signal drop constraint if exists mfds_member_signal_origin_id_check;
alter table public.mfds_member_signal drop constraint if exists mfds_member_signal_kind_code_check;
alter table public.mfds_member_signal add constraint mfds_member_signal_kind_code_check
  check (kind_code in ('reevaluation', 'ingredient', 'recall', 'action'));
alter table public.mfds_member_signal drop column if exists origin;

commit;
