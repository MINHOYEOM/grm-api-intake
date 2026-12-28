-- 221: 회원이 자기 회사·제품·원료와 처리 메모를 담는 표. 본인만 읽고 쓰고 지운다.
-- Additive only — 기존 표·함수는 바꾸지 않는다. 화면은 아직 없다. 적용은 사람이 한다.
--
-- ★무엇이 민감한가: 어느 회원이 어느 회사의 어떤 제품·원료를 보는지 자체가 고객사의 비밀이다.
-- ★본인만: 함수는 모두 security invoker 다. 함수에 실수가 있어도 표의 RLS(auth.uid() = user_id)가 남는다.
--   함수는 회원 번호를 인자로 받지 않는다. 비로그인(anon)은 표에도 함수에도 권한이 없다.
-- ★로그에 안 남기기: 표를 REST 주소로 직접 부르면 거르는 값(?item_key=eq.…)이 API 접속 기록에 남는다.
--   화면은 아래 함수만 POST 로 부른다(값은 본문에만 실린다). 그래서 지우기도 함수다.
--   거절 문구에는 받은 값을 되돌려 적지 않는다.
-- ★방문 통계에 안 남기기: 회사·제품·원료 이름을 화면 주소(경로·물음표 뒤)나 rum_ui_bump·search_term_bump 의
--   인자로 넘기지 않는다.
-- ★운영 작업: service_role 은 읽기만 되고, 메모(memo)와 답(answer)은 읽지 못한다. 칸 이름을 대고 읽는다(select=* 는 거부된다). 실행 기록은 누구나 볼 수 있으니
--   작업은 합계만 적는다.
-- ★제품은 복사해 담지 않는다: 회사만 담으면 제품은 허가 자료(mfds_permit_item)에서 그때 나온다. 새 허가도 저절로 들어온다.
--   product 줄은 예외만 담는다 — mark 'added' = 회원이 직접 더한 제품(예: 위탁 제조), 'hidden' = 목록에서 뺀 제품.
--   보여 줄 제품 = 회사의 허가 제품 − hidden + added. 뺀 것을 되돌리려면 그 줄을 지운다.
-- ★키: company = '업체 키|업체 허가번호'(entp_key|entp_no — 이름이 같은 회사가 섞이지 않게), product = 품목기준코드(item_seq),
--   ingredient = 성분 묶음 키(group_key).
-- ★상한(잠정 — 허가 자료 전체를 받아 회사별 허가번호 수를 센 뒤 정한다): 회사 5(허가번호가 여럿이어도 업체 키가 같으면 한 회사, 줄은 50까지) · 제품 예외 500 · 원료 500 · 메모 2,000건(한 건 2,000자) · 제품별 답 20,000건.
-- ★삭제: 하나씩, 한꺼번에(member_data_clear), 계정 삭제 때 함께(on delete cascade).
--
-- 적용 후 확인:
--   select table_name, grantee, privilege_type from information_schema.role_table_grants
--    where table_name in ('member_item', 'member_note', 'member_answer') and grantee in ('anon', 'authenticated', 'service_role');
--   select table_name, column_name from information_schema.role_column_grants where grantee = 'service_role' and table_name in ('member_note', 'member_answer');
--   select routine_name, grantee from information_schema.routine_privileges where routine_name like 'member\_%';
-- 되돌리기: rollback/221_member_items_down.sql (담긴 자료도 함께 지워진다)

begin;

create table public.member_item (
  user_id    uuid not null references auth.users(id) on delete cascade,
  kind       text not null check (kind in ('company', 'product', 'ingredient')),
  item_key   text not null check (char_length(item_key) between 1 and 200),
  label      text not null check (char_length(label) between 1 and 300),
  mark       text,
  created_at timestamptz not null default now(),
  primary key (user_id, kind, item_key),
  constraint member_item_key_shape check (case kind
    when 'company' then item_key ~ '^[^|]+[|][^|]+$'
    when 'product' then item_key ~ '^[0-9]{6,12}$'
    else true end),
  constraint member_item_mark check (case kind
    when 'product' then mark is not null and mark in ('added', 'hidden')
    else mark is null end)
);

create table public.member_note (
  user_id    uuid not null references auth.users(id) on delete cascade,
  signal_id  text not null check (char_length(signal_id) between 1 and 200),
  status     text not null check (status in ('open', 'doing', 'done', 'not_applicable')),
  memo       text not null default '' check (char_length(memo) <= 2000),
  updated_at timestamptz not null default now(),
  primary key (user_id, signal_id)
);

-- 시그널 하나에 대한 제품별 답. 질문 이름은 화면이 정한다(예: use_grade). 'mismatch' 는 "맞지 않음" 표시이고 answer 가 까닭이다.
create table public.member_answer (
  user_id    uuid not null references auth.users(id) on delete cascade,
  signal_id  text not null check (char_length(signal_id) between 1 and 200),
  item_seq   text not null check (item_seq ~ '^[0-9]{6,12}$'),
  question   text not null check (question ~ '^[a-z][a-z0-9_]{0,39}$'),
  answer     text not null check (char_length(answer) between 1 and 300),
  updated_at timestamptz not null default now(),
  primary key (user_id, signal_id, item_seq, question)
);

comment on table public.member_item is '221: 회원이 고른 회사·원료와 제품 예외(mark: added 더한 것·hidden 뺀 것). 본인만. 화면은 member_item_* 함수로만 부른다.';
comment on table public.member_note is '221: 회원의 처리 상태와 메모. 본인만. 화면은 member_note_* 함수로만 부른다.';

comment on table public.member_answer is '221: 시그널에 대한 제품별 답과 맞지 않음 표시. 본인만. 화면은 member_answer_* 함수로만 부른다.';

alter table public.member_item enable row level security;
alter table public.member_note enable row level security;
alter table public.member_answer enable row level security;

create policy member_item_select_own on public.member_item for select to authenticated using ((select auth.uid()) = user_id);
create policy member_item_insert_own on public.member_item for insert to authenticated with check ((select auth.uid()) = user_id);
create policy member_item_update_own on public.member_item for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy member_item_delete_own on public.member_item for delete to authenticated using ((select auth.uid()) = user_id);

create policy member_note_select_own on public.member_note for select to authenticated using ((select auth.uid()) = user_id);
create policy member_note_insert_own on public.member_note for insert to authenticated with check ((select auth.uid()) = user_id);
create policy member_note_update_own on public.member_note for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy member_note_delete_own on public.member_note for delete to authenticated using ((select auth.uid()) = user_id);

create policy member_answer_select_own on public.member_answer for select to authenticated using ((select auth.uid()) = user_id);
create policy member_answer_insert_own on public.member_answer for insert to authenticated with check ((select auth.uid()) = user_id);
create policy member_answer_update_own on public.member_answer for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy member_answer_delete_own on public.member_answer for delete to authenticated using ((select auth.uid()) = user_id);

-- Supabase 는 public 의 새 표·함수에 anon·authenticated·service_role 권한을 기본으로 준다. 이름을 대고 모두 거둔다.
revoke all on public.member_item, public.member_note, public.member_answer from public, anon, authenticated, service_role;
grant select, insert, delete on public.member_item to authenticated;
grant update (label, mark) on public.member_item to authenticated;
grant select, insert, delete on public.member_note to authenticated;
grant update (status, memo, updated_at) on public.member_note to authenticated;
grant select, insert, delete on public.member_answer to authenticated;
grant update (answer, updated_at) on public.member_answer to authenticated;
-- 운영 작업에는 회원이 직접 쓴 글(메모, 답·까닭)을 열지 않는다. 행 수 세기는 칸 하나만 읽을 수 있어도 된다.
grant select on public.member_item to service_role;
grant select (user_id, signal_id, status, updated_at) on public.member_note to service_role;
grant select (user_id, signal_id, item_seq, question, updated_at) on public.member_answer to service_role;

-- 상한 — 넣은 뒤에 센다. 회원별 잠금 뒤에 세므로 동시에 넣어도 넘지 않는다.
create function private.enforce_member_item_cap() returns trigger
language plpgsql security definer set search_path = '' as $$
declare u uuid;
begin
  for u in select distinct n.user_id from new_rows n order by 1 loop
    perform pg_catalog.pg_advisory_xact_lock(221, pg_catalog.hashtext(u::text));
    if exists (select 1 from public.member_item m where m.user_id = u group by m.kind
               having count(*) > case m.kind when 'company' then 50 else 500 end
                   or (m.kind = 'company' and count(distinct split_part(m.item_key, '|', 1)) > 5)) then
      raise exception 'member_item: limit reached' using errcode = '54000';
    end if;
  end loop;
  return null;
end $$;

create function private.enforce_member_note_cap() returns trigger
language plpgsql security definer set search_path = '' as $$
declare u uuid;
begin
  for u in select distinct n.user_id from new_rows n order by 1 loop
    perform pg_catalog.pg_advisory_xact_lock(222, pg_catalog.hashtext(u::text));
    if (select count(*) from public.member_note m where m.user_id = u) > 2000 then
      raise exception 'member_note: limit reached' using errcode = '54000';
    end if;
  end loop;
  return null;
end $$;

create function private.enforce_member_answer_cap() returns trigger
language plpgsql security definer set search_path = '' as $$
declare u uuid;
begin
  for u in select distinct n.user_id from new_rows n order by 1 loop
    perform pg_catalog.pg_advisory_xact_lock(223, pg_catalog.hashtext(u::text));
    if (select count(*) from public.member_answer m where m.user_id = u) > 20000 then
      raise exception 'member_answer: limit reached' using errcode = '54000';
    end if;
  end loop;
  return null;
end $$;

revoke all on function private.enforce_member_item_cap(), private.enforce_member_note_cap(), private.enforce_member_answer_cap()
  from public, anon, authenticated;

create trigger member_item_cap after insert on public.member_item
  referencing new table as new_rows for each statement execute function private.enforce_member_item_cap();
create trigger member_note_cap after insert on public.member_note
  referencing new table as new_rows for each statement execute function private.enforce_member_note_cap();
create trigger member_answer_cap after insert on public.member_answer
  referencing new table as new_rows for each statement execute function private.enforce_member_answer_cap();

-- 담기: [{"kind":"company","key":"업체 키|허가번호","label":"…"}, {"kind":"product","key":"품목기준코드","label":"…","mark":"hidden"}, …]
-- 한 번에 500개까지. 이미 있으면 label·mark 만 새 값으로 바꾼다(한 묶음에 같은 것이 둘이면 뒤의 것). 새로 담기거나 바뀐 수를 돌려준다.
create function public.member_item_add(p_items jsonb) returns integer
language plpgsql security invoker set search_path = '' as $$
declare n integer;
begin
  if auth.uid() is null then raise exception 'member_item: sign in' using errcode = '42501'; end if;
  if p_items is null or jsonb_typeof(p_items) <> 'array' or jsonb_array_length(p_items) > 500 then
    raise exception 'member_item: bad list' using errcode = '22023';
  end if;
  if exists (
    select 1 from jsonb_array_elements(p_items) e
     where coalesce(e->>'kind', '') not in ('company', 'product', 'ingredient')
        or char_length(btrim(coalesce(e->>'key', ''))) not between 1 and 200
        or char_length(btrim(coalesce(e->>'label', ''))) not between 1 and 300
        or (e->>'kind' = 'company' and btrim(e->>'key') !~ '^[^|]+[|][^|]+$')
        or (e->>'kind' = 'product' and btrim(e->>'key') !~ '^[0-9]{6,12}$')
        or (e->>'kind' = 'product' and coalesce(e->>'mark', '') not in ('added', 'hidden'))
        or (e->>'kind' <> 'product' and e->>'mark' is not null)) then
    raise exception 'member_item: bad item' using errcode = '22023';
  end if;
  insert into public.member_item as t (user_id, kind, item_key, label, mark)
  select distinct on (e->>'kind', btrim(e->>'key'))
         auth.uid(), e->>'kind', btrim(e->>'key'), btrim(e->>'label'), e->>'mark'
    from jsonb_array_elements(p_items) with ordinality as x(e, pos)
   order by e->>'kind', btrim(e->>'key'), pos desc
  on conflict (user_id, kind, item_key) do update set label = excluded.label, mark = excluded.mark
   where (t.label, t.mark) is distinct from (excluded.label, excluded.mark);
  get diagnostics n = row_count;
  return n;
end $$;

create function public.member_item_remove(p_kind text, p_keys text[]) returns integer
language plpgsql security invoker set search_path = '' as $$
declare n integer;
begin
  if auth.uid() is null then raise exception 'member_item: sign in' using errcode = '42501'; end if;
  delete from public.member_item m
   where m.user_id = auth.uid() and m.kind = p_kind and m.item_key = any (p_keys);
  get diagnostics n = row_count;
  return n;
end $$;

create function public.member_item_list() returns jsonb
language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(jsonb_build_object('kind', m.kind, 'key', m.item_key, 'label', m.label, 'mark', m.mark, 'created_at', m.created_at)
                            order by m.kind, m.label, m.item_key), '[]'::jsonb)
    from public.member_item m where m.user_id = auth.uid();
$$;

create function public.member_note_set(p_signal text, p_status text, p_memo text default '') returns void
language plpgsql security invoker set search_path = '' as $$
begin
  if auth.uid() is null then raise exception 'member_note: sign in' using errcode = '42501'; end if;
  if char_length(btrim(coalesce(p_signal, ''))) not between 1 and 200
     or coalesce(p_status, '') not in ('open', 'doing', 'done', 'not_applicable')
     or char_length(coalesce(p_memo, '')) > 2000 then
    raise exception 'member_note: bad note' using errcode = '22023';
  end if;
  insert into public.member_note as t (user_id, signal_id, status, memo)
  values (auth.uid(), btrim(p_signal), p_status, coalesce(p_memo, ''))
  on conflict (user_id, signal_id) do update
  set status = excluded.status, memo = excluded.memo, updated_at = now();
end $$;

create function public.member_note_remove(p_signals text[]) returns integer
language plpgsql security invoker set search_path = '' as $$
declare n integer;
begin
  if auth.uid() is null then raise exception 'member_note: sign in' using errcode = '42501'; end if;
  delete from public.member_note m where m.user_id = auth.uid() and m.signal_id = any (p_signals);
  get diagnostics n = row_count;
  return n;
end $$;

create function public.member_note_list() returns jsonb
language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(jsonb_build_object('signal', m.signal_id, 'status', m.status, 'memo', m.memo, 'updated_at', m.updated_at)
                            order by m.updated_at desc, m.signal_id), '[]'::jsonb)
    from public.member_note m where m.user_id = auth.uid();
$$;

-- 여러 제품에 같은 답을 한 번에 넣는다(제품 2,000개까지). 이미 있으면 답만 바꾼다. 새로 담기거나 바뀐 수를 돌려준다.
create function public.member_answer_set(p_signal text, p_items text[], p_question text, p_answer text) returns integer
language plpgsql security invoker set search_path = '' as $$
declare n integer;
begin
  if auth.uid() is null then raise exception 'member_answer: sign in' using errcode = '42501'; end if;
  if char_length(btrim(coalesce(p_signal, ''))) not between 1 and 200
     or coalesce(p_question, '') !~ '^[a-z][a-z0-9_]{0,39}$'
     or char_length(btrim(coalesce(p_answer, ''))) not between 1 and 300
     or coalesce(cardinality(p_items), 0) not between 1 and 2000
     or exists (select 1 from unnest(p_items) i where coalesce(i, '') !~ '^[0-9]{6,12}$') then
    raise exception 'member_answer: bad answer' using errcode = '22023';
  end if;
  insert into public.member_answer as t (user_id, signal_id, item_seq, question, answer)
  select distinct auth.uid(), btrim(p_signal), i, p_question, btrim(p_answer) from unnest(p_items) i
  on conflict (user_id, signal_id, item_seq, question) do update set answer = excluded.answer, updated_at = now()
   where t.answer is distinct from excluded.answer;
  get diagnostics n = row_count;
  return n;
end $$;

-- 지우기. p_question 을 비우면 그 제품들의 답을 모두 지운다(맞지 않음 표시 포함).
create function public.member_answer_remove(p_signal text, p_items text[], p_question text default null) returns integer
language plpgsql security invoker set search_path = '' as $$
declare n integer;
begin
  if auth.uid() is null then raise exception 'member_answer: sign in' using errcode = '42501'; end if;
  delete from public.member_answer m
   where m.user_id = auth.uid() and m.signal_id = btrim(p_signal) and m.item_seq = any (p_items)
     and (p_question is null or m.question = p_question);
  get diagnostics n = row_count;
  return n;
end $$;

-- 읽기. p_signal 을 비우면 모든 시그널의 답을 돌려준다.
create function public.member_answer_list(p_signal text default null) returns jsonb
language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(jsonb_build_object('signal', m.signal_id, 'item', m.item_seq, 'question', m.question, 'answer', m.answer, 'updated_at', m.updated_at)
                            order by m.signal_id, m.item_seq, m.question), '[]'::jsonb)
    from public.member_answer m where m.user_id = auth.uid() and (p_signal is null or m.signal_id = btrim(p_signal));
$$;

-- 한꺼번에 지우기 — 세 표의 내 자료 전부. 지운 수를 돌려준다.
create function public.member_data_clear() returns integer
language plpgsql security invoker set search_path = '' as $$
declare a integer; b integer; c integer;
begin
  if auth.uid() is null then raise exception 'member_data: sign in' using errcode = '42501'; end if;
  delete from public.member_item m where m.user_id = auth.uid();
  get diagnostics a = row_count;
  delete from public.member_note m where m.user_id = auth.uid();
  get diagnostics b = row_count;
  delete from public.member_answer m where m.user_id = auth.uid();
  get diagnostics c = row_count;
  return a + b + c;
end $$;

revoke all on function
  public.member_item_add(jsonb), public.member_item_remove(text, text[]), public.member_item_list(),
  public.member_note_set(text, text, text), public.member_note_remove(text[]), public.member_note_list(),
  public.member_answer_set(text, text[], text, text), public.member_answer_remove(text, text[], text), public.member_answer_list(text),
  public.member_data_clear()
  from public, anon, authenticated, service_role;
grant execute on function
  public.member_item_add(jsonb), public.member_item_remove(text, text[]), public.member_item_list(),
  public.member_note_set(text, text, text), public.member_note_remove(text[]), public.member_note_list(),
  public.member_answer_set(text, text[], text, text), public.member_answer_remove(text, text[], text), public.member_answer_list(text),
  public.member_data_clear()
  to authenticated;

commit;
