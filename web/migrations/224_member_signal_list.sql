-- 224 회원 시그널 목록 — member_signal_list() (미적용, 대표 승인 뒤)
--
-- 앞선 것: 221 회원 표(member_item, PR #2802)·222 허가 자료(mfds_permit_item, PR #2804). 둘이 먼저 적용돼야 한다.
-- 회사는 화면이 보내지 않는다. auth.uid() 로 회원이 등록한 회사(member_item kind='company', 키 '업체 키|업체 허가번호',
-- 221 상한: 회사 5곳·허가번호 줄 50개)를 모두 읽어 그 회사들의 허가 품목과 맞춘다. 주소·요청 본문·기록에 회사가 실리지 않는다.
-- 돌려주는 모양(회원 화면 web/member/member-company-data.js 머리와 같다):
--   {sources:[{name, name_en, ok_at}], items:[{id, kind_code, kind, kind_en, src, src_en, title, title_en,
--     summary, summary_en, published, url, ref, match:{seqs|check_seqs|families…}, due, due_label(_en),
--     stages[{due, label, label_en}], asks[], steps[], steps_for(_en), refs[]}]}
--   - id 는 시그널마다 하나(공고마다 하나). 회원 답·처리 기록이 여기에 붙는다. '|' 를 넣지 않는다.
--   - match.seqs = 공고 목록에 품목코드로 있는 품목(곧바로 해당). match.check_seqs = 제품명·업체명이 둘 다 맞은 품목(확인 필요).
--     등록한 회사의 품목만, 취하·유효기간만료 품목도 그대로 넣는다(상태는 화면이 허가 자료로 구분).
--   - stages 는 지난 단계까지 모두. 지난 기한·다음 기한은 화면이 정한다.
--   - 원료 규제(families)는 그 회사 품목의 성분 원문에 이름 앞부분이 있을 때만 싣는다. 판정은 asks 로 회원이 한다.
--   - sources.ok_at = 원천마다 마지막으로 정상 수집한 시각. 정기 수집이 아직 없는 원천은 null(지어내지 않는다).
-- 회수·처분(223)은 223 이 들어온 뒤 같은 함수에 더한다.

create table if not exists public.mfds_member_signal (
  id            text primary key check (char_length(id) between 1 and 200 and position('|' in id) = 0),
  kind_code     text not null check (kind_code in ('reevaluation', 'ingredient', 'recall', 'action')),
  kind          text not null,
  kind_en       text,
  src           text not null,
  src_en        text,
  title         text not null,
  title_en      text,
  summary       text not null default '',
  summary_en    text,
  published     date not null,
  url           text check (url is null or url ~ '^https://'),
  ref           boolean not null default false,
  due           date,
  due_label     text,
  due_label_en  text,
  stages        jsonb not null default '[]'::jsonb check (jsonb_typeof(stages) = 'array'),
  asks          jsonb not null default '[]'::jsonb check (jsonb_typeof(asks) = 'array'),
  steps         jsonb not null default '[]'::jsonb check (jsonb_typeof(steps) = 'array'),
  steps_for     text,
  steps_for_en  text,
  refs          jsonb not null default '[]'::jsonb check (jsonb_typeof(refs) = 'array'),
  created_at    timestamptz not null default now(),   -- 이 표에 들어온 때(회원 등록 뒤 새 시그널인지 가린다. 공고일로는 늦게 받은 공고를 놓친다)
  -- 어떻게 맞추나: seqs(품목코드 목록)·check_seqs(제품명+업체명)·families(성분 이름 앞부분, match_rule 그대로 화면에)
  match_by      text not null check (match_by in ('seqs', 'check_seqs', 'families')),
  match_rule    jsonb not null default '{}'::jsonb,
  source_name   text not null,
  fingerprint   text,                      -- 공고 대상 묶음 지문(공고 변경 감지용)
  active        boolean not null default true
);

create table if not exists public.mfds_member_signal_target (
  signal_id  text not null references public.mfds_member_signal (id) on delete cascade,
  grp        text not null default '',
  no         integer not null,
  item_seq   text check (item_seq is null or item_seq ~ '^[0-9]{6,12}$'),
  item_name  text not null,
  entp_name  text,
  entp_key   text,                         -- mfds_entp_key(entp_name). 원문 업체명이 비면 null → 이름으로 잇지 않는다
  name_key   text not null,                -- mfds_name_key(item_name)
  primary key (signal_id, grp, no)
);
create index if not exists mfds_member_signal_target_seq_idx on public.mfds_member_signal_target (item_seq);
create index if not exists mfds_member_signal_target_name_idx on public.mfds_member_signal_target (name_key, entp_key);

alter table public.mfds_member_signal enable row level security;
alter table public.mfds_member_signal_target enable row level security;
revoke all on public.mfds_member_signal, public.mfds_member_signal_target from public, anon, authenticated;
grant all on public.mfds_member_signal, public.mfds_member_signal_target to service_role;

-- 제품명 비교: 전각 대괄호를 반각으로, 공백 제거(mfds_reeval.name_key 와 같은 규칙). 글자 포함 비교는 하지 않는다.
create or replace function public.mfds_name_key(p text)
returns text
language sql
immutable
parallel safe
set search_path = public
as $$
  select regexp_replace(replace(replace(coalesce(p, ''), '［', '['), '］', ']'), '\s+', '', 'g');
$$;

-- 맞춤은 안쪽 함수 하나에만 둔다. 화면(member_signal_list)과 메일(service_role)이 같은 규칙을 쓴다.
create or replace function public.member_signal_list_for(p_user uuid, p_entp_key text default null)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with firms as (
    select split_part(m.item_key, '|', 1) as k, split_part(m.item_key, '|', 2) as no
      from public.member_item m
     where p_entp_key is null and m.user_id = p_user and m.kind = 'company'
     -- 줄 수로 자르지 않는다: 한 회사가 허가번호 여럿이면 줄이 5개를 넘는다(회사 5곳 상한은 221 이 지킨다).
  ), prods as (
    select i.item_seq, i.entp_key, public.mfds_name_key(i.item_name) as nk,
           public.mfds_ingr_norm(coalesce(i.main_ingr_raw, '') || '|' || coalesce(i.ingr_raw, '')) as ingr
      from public.mfds_permit_item i
      -- 허가번호가 빈 품목은 222 가 null 로 둔다. 221 회사 키는 번호 칸을 비울 수 없어 '업체 키|-' 로 받는다.
      join firms f on i.entp_key = f.k and coalesce(i.entp_no, '-') = f.no
    union all
    -- 등록 전 미리 보기: 후보 업체 키 하나의 제품 전부(허가번호 모두). 저장·기록하지 않는다. 로그인 확인은 바깥 함수.
    -- 두 갈래를 or 로 묶으면 색인(entp_key, entp_no)을 못 타 허가 표 전체를 읽는다. 값이 있으면 firms 는 비어 겹치지 않는다.
    select i.item_seq, i.entp_key, public.mfds_name_key(i.item_name),
           public.mfds_ingr_norm(coalesce(i.main_ingr_raw, '') || '|' || coalesce(i.ingr_raw, ''))
      from public.mfds_permit_item i
     where p_entp_key is not null and i.entp_key = p_entp_key
  ), hits as (
    select t.signal_id, 'seqs'::text as how, p.item_seq
      from public.mfds_member_signal_target t join prods p on t.item_seq = p.item_seq
    union
    select t.signal_id, 'check_seqs', p.item_seq
      from public.mfds_member_signal_target t
      join prods p on t.item_seq is null and t.entp_key is not null
                  and t.name_key = p.nk and t.entp_key = p.entp_key
  ), fam as (
    select s.id
      from public.mfds_member_signal s
     where s.active and s.match_by = 'families'
       and exists (select 1
                     from prods p,
                          jsonb_array_elements(s.match_rule -> 'families') f,
                          jsonb_array_elements_text(f -> 'stems') st
                    where char_length(public.mfds_ingr_norm(st)) >= 2
                      and strpos(p.ingr, public.mfds_ingr_norm(st)) > 0)
  ), picked as (
    select s.*,
           case when s.match_by = 'families' then s.match_rule
                else jsonb_build_object(s.match_by,
                       (select jsonb_agg(h.item_seq order by h.item_seq) from hits h
                         where h.signal_id = s.id and h.how = s.match_by))
           end as match
      from public.mfds_member_signal s
     where s.active
       and ((s.match_by in ('seqs', 'check_seqs')
             and exists (select 1 from hits h where h.signal_id = s.id and h.how = s.match_by))
            or s.id in (select id from fam))
  )
  select jsonb_build_object(
    'sources', jsonb_build_array(
      jsonb_build_object('name', '식약처 허가 자료', 'name_en', 'MFDS product permits',
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'delta')),
      jsonb_build_object('name', '식약처 재평가 공고', 'name_en', 'MFDS re-evaluation notices', 'ok_at', null)),
    'items', coalesce((
      select jsonb_agg(
               jsonb_build_object(
                 'id', p.id, 'kind_code', p.kind_code, 'kind', p.kind, 'kind_en', p.kind_en,
                 'src', p.src, 'src_en', p.src_en, 'title', p.title, 'title_en', p.title_en,
                 'summary', p.summary, 'summary_en', p.summary_en, 'published', p.published,
                 'url', p.url, 'ref', p.ref, 'match', p.match)
               || jsonb_strip_nulls(jsonb_build_object(
                 'due', p.due, 'due_label', p.due_label, 'due_label_en', p.due_label_en,
                 'stages', nullif(p.stages, '[]'::jsonb), 'asks', nullif(p.asks, '[]'::jsonb),
                 'steps', nullif(p.steps, '[]'::jsonb), 'steps_for', p.steps_for, 'steps_for_en', p.steps_for_en,
                 'refs', nullif(p.refs, '[]'::jsonb),
                 -- 원문 업체명이 비어 어느 회원에게도 이어지지 않는 대상 줄 수(빠진 줄로 보이게)
                 'unlinked', nullif((select count(*) from public.mfds_member_signal_target t
                                     where t.signal_id = p.id and t.item_seq is null and t.entp_key is null), 0)))
               order by p.published desc, p.id)
        from picked p), '[]'::jsonb));
$$;

create or replace function public.member_signal_list(p_entp_key text default null)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  -- 회원은 auth.uid() 로만 정한다. 로그인이 없으면 빈 목록(미리 보기도 로그인한 사람만).
  select case when auth.uid() is null then jsonb_build_object('sources', '[]'::jsonb, 'items', '[]'::jsonb)
              else public.member_signal_list_for(auth.uid(), p_entp_key) end;
$$;

revoke all on function public.mfds_name_key(text) from public, anon, authenticated;
revoke all on function public.member_signal_list(text) from public, anon, authenticated;
-- 안쪽 함수는 아무 역할에도 열지 않는다. 소유자 권한으로 도는 member_signal_list·member_alert_inputs 만 부른다
-- (서버 열쇠로도 아무 회원 번호나 넣어 직접 부를 수 없게).
revoke all on function public.member_signal_list_for(uuid, text) from public, anon, authenticated, service_role;
grant execute on function public.mfds_name_key(text) to authenticated, service_role;
grant execute on function public.member_signal_list(text) to authenticated;

-- 공고 자료 넣기. 자료는 이 파일에 싣지 않는다.
-- 정본: web/data/mfds_reevaluation_notices.json(식약처 재평가 공고)·web/data/mfds_member_signal_ingredients.json(원료 규제).
-- 넣는 길은 하나: mfds_permit_sync.py --mode signals --apply 가 mfds_reeval.payload() 를 이 함수로 보낸다(SQL 시험도 같은 길).
-- 새 공고는 정본 JSON 에 더하고 같은 작업을 다시 돌린다(migration 을 새로 만들지 않는다).
--   - 한 번 부르면 한 트랜잭션. 정본에 없는 시그널이 표에 있거나 대상 줄 수가 줄면 아무것도 바꾸지 않고 멈춘다.
--   - 두 번 넣어도 같다. 시그널 칸은 같은 값으로 덮고 created_at 은 그대로 둔다(바뀌면 옛 시그널이 '새 시그널'로 나간다).
--     대상 줄은 줄 수나 지문이 다를 때만 지우고 다시 넣는다.
--   - 넣은 뒤 표에서 다시 센 지문이 정본 지문과 다르면 멈춘다(제품명·업체 키 규칙이 어긋난 것).
--   - 회원 표(member_*)는 읽지 않는다. 돌려주는 것은 시그널 id·대상 줄 수·지문뿐.

-- 대상 묶음 지문: mfds_reeval.item_fingerprint 와 같은 규칙(품목코드, 없으면 '제품명 키|업체 키'를 글자 순서로 잇는다).
create or replace function public.mfds_member_signal_fingerprint(p_signal text)
returns text
language sql
stable
set search_path = public
as $$
  select left(encode(sha256(convert_to(string_agg(k, E'\n' order by k collate "C"), 'UTF8')), 'hex'), 16)
    from (select coalesce(t.item_seq, t.name_key || '|' || coalesce(t.entp_key, '')) as k
            from public.mfds_member_signal_target t
           where t.signal_id = p_signal) x;
$$;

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

revoke all on function public.mfds_member_signal_fingerprint(text) from public, anon, authenticated;
revoke all on function public.mfds_member_signal_counts() from public, anon, authenticated;
revoke all on function public.mfds_member_signal_load(jsonb) from public, anon, authenticated;
grant execute on function public.mfds_member_signal_fingerprint(text) to service_role;
grant execute on function public.mfds_member_signal_counts() to service_role;
grant execute on function public.mfds_member_signal_load(jsonb) to service_role;
