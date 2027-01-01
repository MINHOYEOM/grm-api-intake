-- 237 규제 공고를 허가 제품에 저절로 잇는 시그널 (미적용)
--
-- 앞선 것: 224(시그널 표)·233(member_signal_list_for). 235(메일)·236(다른 회사 사례) 다음에 적용한다.
--   목록 함수는 통째로 다시 쓰지 않고 지금 본문에서 두 자리만 바꾼다. 233 위에도 236 위에도 그대로 얹히고, 자리가 없거나 둘이면 멈춘다.
--   ★236 를 237 뒤에 적용하면 이 두 자리가 지워진다. 그때는 237 을 한 번 더 실행한다(두 자리가 이미 바뀌어 있으면 아무것도 바꾸지 않고 멈춘다).
-- 넣는 길은 하나: product_change_auto.py --apply → mfds_member_signal_auto_load. 사람이 적는 정본(224 load)과 서로 건드리지 않는다.
--   origin = 'canon' 정본 · 'auto' 저절로 이은 것. id 는 'auto:<문서 번호>'.
-- 이 함수가 지키는 것(코드가 틀려도 표에서 한 번 더 막는다)
--   - 원문 주소는 https, 공고일은 오늘까지, 대상 품목은 모두 허가 자료(mfds_permit_item)에 있어야 한다. 하나라도 없으면 그 글 전체를 넣지 않는다.
--   - 제품명·업체명은 보내지 않고 허가 자료에서 채운다.
--   - 처음 들어온 때(created_at)는 다시 넣어도 그대로다. p_backfill 이면 공고일로 적어 옛 글이 '새 시그널' 메일로 나가지 않는다.
--   - 끈 시그널(active=false)은 다시 넣어도 켜지지 않는다(갱신 기한 묶음만 예외).
--   - 고시의 refs 에 적힌 행정예고(draft)는 고시와 같은 순간에 끈다. 나중에 들어와도 켜지지 않는다.
--   - 갱신 기한(kind_code renewal)은 '새 시그널' 메일로 나가지 않는다(created_at 을 1970년으로). 기한 알림 90·30·7일 전만 나간다.
-- 메일(225·236)은 고치지 않는다: 이 표와 목록 함수를 그대로 읽는다.
-- 되돌리기: rollback/237_member_signal_auto_down.sql

begin;

alter table public.mfds_member_signal add column if not exists origin text not null default 'canon'
  check (origin in ('canon', 'auto'));
alter table public.mfds_member_signal drop constraint if exists mfds_member_signal_kind_code_check;
alter table public.mfds_member_signal add constraint mfds_member_signal_kind_code_check
  check (kind_code in ('reevaluation', 'ingredient', 'recall', 'action', 'notice', 'renewal'));
alter table public.mfds_member_signal drop constraint if exists mfds_member_signal_origin_id_check;
alter table public.mfds_member_signal add constraint mfds_member_signal_origin_id_check
  check ((origin = 'auto') = (id like 'auto:%') and (origin = 'canon' or (url is not null and match_by = 'seqs')));
-- 이어진 성분 이름(허가 자료에 적힌 그대로). 품목 목록이 있는 공고는 비어 있다.
alter table public.mfds_member_signal_target add column if not exists via text[] not null default '{}';

-- 정본 적재와 셈은 정본만 본다(224 본문에서 origin 조건만 더했다).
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
   where s.active and s.origin = 'canon';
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
  if exists (select 1 from unnest(ids) v where v like 'auto:%') then
    raise exception 'mfds_member_signal_load: 자동 시그널 번호는 정본에 쓸 수 없다';
  end if;
  select array_agg(s.id order by s.id) into missing
    from public.mfds_member_signal s where s.active and s.origin = 'canon' and s.id <> all(ids);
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

-- p_signals: [{signal: {칸}, targets: [{"s": 품목기준코드, "v": [성분 이름]}]}]
create or replace function public.mfds_member_signal_auto_load(p_signals jsonb, p_backfill boolean default false)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '60s'
as $$
declare
  e      jsonb;
  sig    public.mfds_member_signal;
  n_want integer;
  n_got  integer;
  n_new  integer := 0;
  n_chg  integer := 0;
  n_same integer := 0;
  is_new boolean;
  fp     text;
begin
  if p_signals is null or jsonb_typeof(p_signals) <> 'array' then
    raise exception 'mfds_member_signal_auto_load: 배열이 아니다';
  end if;
  for e in select * from jsonb_array_elements(p_signals) loop
    sig := jsonb_populate_record(null::public.mfds_member_signal, e->'signal');
    if sig.id is null or sig.id not like 'auto:%' then
      raise exception 'mfds_member_signal_auto_load: 번호가 auto: 로 시작하지 않는다';
    end if;
    if sig.published > (now() at time zone 'Asia/Seoul')::date then
      raise exception 'mfds_member_signal_auto_load: 공고일이 오늘보다 뒤다 %', sig.id;
    end if;
    select count(*), count(distinct t->>'s') into n_want, n_got from jsonb_array_elements(coalesce(e->'targets', '[]'::jsonb)) t;
    if n_want = 0 or n_want <> n_got then
      raise exception 'mfds_member_signal_auto_load: 대상이 없거나 겹친다 %', sig.id;
    end if;
    select count(*) into n_got from jsonb_array_elements(e->'targets') t join public.mfds_permit_item i on i.item_seq = t->>'s';
    if n_got <> n_want then
      raise exception 'mfds_member_signal_auto_load: 허가 자료에 없는 품목이 있다 % (% / %)', sig.id, n_got, n_want;
    end if;
    select not exists (select 1 from public.mfds_member_signal m where m.id = sig.id) into is_new;

    insert into public.mfds_member_signal as m (
      id, origin, kind_code, kind, kind_en, src, src_en, title, title_en, summary, summary_en, published, url,
      due, due_label, due_label_en, stages, refs, match_by, match_rule, source_name, fingerprint, active, created_at)
    values (
      sig.id, 'auto', sig.kind_code, sig.kind, sig.kind_en, sig.src, sig.src_en, sig.title, sig.title_en, coalesce(sig.summary, ''),
      sig.summary_en, sig.published, sig.url, sig.due, sig.due_label, sig.due_label_en, coalesce(sig.stages, '[]'::jsonb),
      coalesce(sig.refs, '[]'::jsonb), 'seqs', coalesce(sig.match_rule, '{}'::jsonb), sig.source_name, sig.fingerprint,
      -- 이 예고의 고시가 이미 있으면 켜지 않는다
      not exists (select 1 from public.mfds_member_signal f where f.origin = 'auto' and f.refs @> jsonb_build_array(jsonb_build_object('id', sig.id, 'draft', true))),
      case when sig.kind_code = 'renewal' then to_timestamp(0) when p_backfill then sig.published::timestamp at time zone 'Asia/Seoul' else now() end)
    on conflict (id) do update set
      kind_code = excluded.kind_code, kind = excluded.kind, kind_en = excluded.kind_en, src = excluded.src, src_en = excluded.src_en,
      title = excluded.title, title_en = excluded.title_en, summary = excluded.summary, summary_en = excluded.summary_en,
      published = case when excluded.kind_code = 'renewal' then m.published else excluded.published end,
      url = excluded.url, due = excluded.due, due_label = excluded.due_label,
      due_label_en = excluded.due_label_en, stages = excluded.stages, refs = excluded.refs, match_rule = excluded.match_rule,
      source_name = excluded.source_name, fingerprint = excluded.fingerprint
     where (m.kind_code, m.kind, m.kind_en, m.src, m.src_en, m.title, m.title_en, m.summary, m.summary_en,
            case when m.kind_code = 'renewal' then excluded.published else m.published end, m.url,
            m.due, m.due_label, m.due_label_en, m.stages, m.refs, m.match_rule, m.source_name, m.fingerprint)
       is distinct from (excluded.kind_code, excluded.kind, excluded.kind_en, excluded.src, excluded.src_en, excluded.title,
            excluded.title_en, excluded.summary, excluded.summary_en, excluded.published, excluded.url, excluded.due,
            excluded.due_label, excluded.due_label_en, excluded.stages, excluded.refs, excluded.match_rule, excluded.source_name, excluded.fingerprint);

    -- 갱신 기한 묶음은 품목이 다 빠져 꺼졌다가 다시 생길 수 있다. 그 밖의 끈 시그널은 켜지 않는다.
    update public.mfds_member_signal s set active = true where s.id = sig.id and s.kind_code = 'renewal' and not s.active;

    -- 고시가 들어온 때 그 예고를 끈다. 예고는 고시의 근거 줄(refs)에 남는다. 같은 트랜잭션이라 둘 다 보이거나 둘 다 없는 때가 없다.
    update public.mfds_member_signal s set active = false
      from jsonb_array_elements(coalesce(sig.refs, '[]'::jsonb)) x
     where x @> '{"draft":true}' and s.id = x->>'id' and s.id <> sig.id and s.origin = 'auto' and s.active;

    fp := public.mfds_member_signal_fingerprint(sig.id);
    if fp is not distinct from sig.fingerprint
       and not exists (select t->>'s', coalesce(t->'v', '[]'::jsonb) from jsonb_array_elements(e->'targets') t
                       except select o.item_seq, to_jsonb(o.via) from public.mfds_member_signal_target o where o.signal_id = sig.id) then
      n_same := n_same + 1;
      continue;
    end if;
    delete from public.mfds_member_signal_target t where t.signal_id = sig.id;
    insert into public.mfds_member_signal_target (signal_id, grp, no, item_seq, item_name, entp_name, entp_key, name_key, via)
    select sig.id, '', t.n::integer, i.item_seq, i.item_name, i.entp_name, i.entp_key, public.mfds_name_key(i.item_name),
           array(select jsonb_array_elements_text(coalesce(t.v->'v', '[]'::jsonb)))
      from jsonb_array_elements(e->'targets') with ordinality t(v, n)
      join public.mfds_permit_item i on i.item_seq = t.v->>'s';
    if public.mfds_member_signal_fingerprint(sig.id) is distinct from sig.fingerprint then
      raise exception 'mfds_member_signal_auto_load: 넣은 뒤 지문이 다르다 %', sig.id;
    end if;
    if is_new then n_new := n_new + 1; else n_chg := n_chg + 1; end if;
  end loop;
  return jsonb_build_object('new', n_new, 'changed', n_chg, 'same', n_same);
end;
$$;

-- 끄기: 틀린 것이 나왔을 때(번호를 주고), 또는 갱신 기한처럼 묶음 전체를 다시 받을 때(p_prefix 안에서 p_keep 에 없는 것).
create or replace function public.mfds_member_signal_auto_off(p_ids text[] default null, p_prefix text default null, p_keep text[] default null)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare n integer;
begin
  if (p_ids is null) = (p_prefix is null) or (p_prefix is not null and (p_prefix not like 'auto:_%:' or coalesce(cardinality(p_keep), 0) = 0)) then
    raise exception 'mfds_member_signal_auto_off: 번호 목록이나 묶음 가운데 하나';
  end if;
  update public.mfds_member_signal s set active = false
   where s.origin = 'auto' and s.active
     and (s.id = any(p_ids) or (starts_with(s.id, p_prefix) and s.id <> all(p_keep)));
  get diagnostics n = row_count;
  return n;
end;
$$;

revoke all on function public.mfds_member_signal_auto_load(jsonb, boolean) from public, anon, authenticated;
revoke all on function public.mfds_member_signal_auto_off(text[], text, text[]) from public, anon, authenticated;
grant execute on function public.mfds_member_signal_auto_load(jsonb, boolean) to service_role;
grant execute on function public.mfds_member_signal_auto_off(text[], text, text[]) to service_role;

-- 목록: 확인 시각과 auto·via 칸만 더한다. 반환 모양은 가산이다.
do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$                         'kinds', '["term"]'::jsonb, 'ok_at', null),$t$,
        $t$                         'kinds', '["term"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'board' from public.mfds_permit_sync_state st
                                    where st.job = 'product_change')),
      -- 237: 규제 공고를 날마다 읽어 제품에 잇는 작업(product_change_auto.py)이 원천을 모두 읽은 시각. 하나라도 못 읽은 날은 올리지 않는다.
      jsonb_build_object('name', '원료·품목 규제 공고', 'name_en', 'Ingredient and product rules',
                         'kinds', '["regs"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'product_change')),$t$),
    (2, $t$                 'unlinked', nullif((select count(*) from public.mfds_member_signal_target t
                                     where t.signal_id = p.id and t.item_seq is null and t.entp_key is null), 0))) as obj$t$,
        $t$                 'unlinked', case when p.origin = 'canon' then nullif((select count(*) from public.mfds_member_signal_target t
                                     where t.signal_id = p.id and t.item_seq is null and t.entp_key is null), 0) end,
                 -- 237: 저절로 이어진 시그널. via = 품목마다 원문과 허가 자료에 함께 적힌 성분 이름(품목 목록으로 이은 것은 없다)
                 'auto', case when p.origin = 'auto' then true end,
                 'via_role', p.match_rule ->> 'role',
                 'via', case when p.origin = 'auto' then
                   (select jsonb_object_agg(t.item_seq, to_jsonb(t.via))
                      from hits h join public.mfds_member_signal_target t on t.signal_id = h.signal_id and t.item_seq = h.item_seq
                     where h.signal_id = p.id and cardinality(t.via) > 0) end)) as obj$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '237: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

commit;
