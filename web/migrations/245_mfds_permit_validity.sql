-- 245 품목허가 유효기간과 갱신 신청 기한 (2026-12-31, 미적용, 대표 승인 뒤)
--
-- 원천: 공공데이터포털 15111775 '식품의약품안전처_의약품 품목 유효기간 정보'(DrugPrdlstVldPrdInfoService01). 받기는 mfds_validity_sync.py.
-- 앞선 것: 222(허가 자료)·238(기한 묶음)·244 다음에 적용한다. 목록 함수는 통째로 다시 쓰지 않고 지금 본문에서 두 자리만 바꾼다.
--   자리가 없거나 둘이면 멈추고 아무것도 바꾸지 않는다. 이미 들어 있으면 그대로 둔다(한 번 더 실행해도 같다).
--   ★목록 함수를 다시 쓰는 migration(236 등)을 이 뒤에 적용하면 두 자리가 지워진다. 그때는 236 부터 245 까지 차례로 다시 실행한다.
-- ① 표 mfds_permit_validity: 품목마다 자료에 적힌 유효기간 만료일·갱신 신청 기한(원문 글자와 날짜로 읽힌 값). 허가일로 날짜를 셈하지 않는다.
--   날짜로 읽히지 않는 글자는 원문 칸에만 두고 날짜 칸은 비운다. 끝까지 받은 판(mfds_permit_validity_finish)에서 본 품목만 화면에 쓴다.
-- ② 기한(kind_code renewal, id 'mfds-renew:<날짜>') — 정상 제품의 갱신 신청 기한. 같은 날짜는 한 줄. 지난 1년부터 앞으로 400일까지.
--   지난 기한은 화면이 날짜가 지났다는 사실만 적는다(냈는지는 모른다). 공고가 아니라 published 가 없다(새 소식이 되지 않고 90·30·7일 전만 나간다).
--   237 의 auto:renewal 묶음(product_change_auto.py)은 이 줄로 옮긴다 — 그 길은 한 번도 넣은 적이 없다(12-31 운영 0줄, '활용신청 전').
-- ③ 품목 상세(mfds_permit_item_detail)에 validity 를 더한다. 반환 모양은 가산이다.
-- ④ 확인 시각: 목록의 sources 에 '식약처 품목 유효기간'(kinds term). 끝까지 받은 지 2일이 지나면 late.
-- 되돌리기: rollback/245_mfds_permit_validity_down.sql

begin;

create table if not exists public.mfds_permit_validity (
  item_seq         text primary key check (item_seq ~ '^\d{6,12}$'),
  valid_until      date,            -- 유효기간 만료일(자료에 적힌 날짜)
  valid_until_raw  text,            -- 원문 글자 그대로
  renew_due        date,            -- 갱신 신청 기한(자료에 적힌 날짜)
  renew_due_raw    text,
  first_seen_on    date not null,
  last_seen_on     date not null,   -- 마지막으로 이 품목을 본 판의 날짜
  content_sha      text not null check (content_sha ~ '^[0-9a-f]{64}$'),
  updated_at       timestamptz not null default now()
);
create index if not exists mfds_permit_validity_seen on public.mfds_permit_validity (last_seen_on);
alter table public.mfds_permit_validity enable row level security;
revoke all on public.mfds_permit_validity from public, anon, authenticated;
grant all on public.mfds_permit_validity to service_role;

-- 한 쪽씩 넣는다. 지문이 같으면 본 날만 옮긴다. 반환 {new, changed, same, n_failed, failed}.
create or replace function public.mfds_permit_validity_upsert(p_rows jsonb, p_today date)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  n_new integer; n_changed integer; n_same integer; bad jsonb;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or p_today is null then
    raise exception 'mfds_permit_validity_upsert: 줄 배열과 날짜가 필요하다';
  end if;
  create temp table if not exists _v (item_seq text, valid_until date, valid_until_raw text, renew_due date, renew_due_raw text, content_sha text) on commit drop;
  truncate _v;
  insert into _v
  select distinct on (x.item_seq) x.item_seq, x.valid_until, nullif(btrim(x.valid_until_raw), ''), x.renew_due, nullif(btrim(x.renew_due_raw), ''), x.content_sha
    from jsonb_to_recordset(p_rows) x(item_seq text, valid_until date, valid_until_raw text, renew_due date, renew_due_raw text, content_sha text)
   order by x.item_seq;
  select coalesce(jsonb_agg(item_seq order by item_seq), '[]'::jsonb) into bad
    from _v where item_seq is null or item_seq !~ '^\d{6,12}$' or content_sha is null or content_sha !~ '^[0-9a-f]{64}$';
  delete from _v where item_seq is null or item_seq !~ '^\d{6,12}$' or content_sha is null or content_sha !~ '^[0-9a-f]{64}$';
  select count(*) filter (where v.item_seq is null), count(*) filter (where v.item_seq is not null and v.content_sha <> x.content_sha),
         count(*) filter (where v.content_sha = x.content_sha)
    into n_new, n_changed, n_same
    from _v x left join public.mfds_permit_validity v using (item_seq);
  insert into public.mfds_permit_validity as v (item_seq, valid_until, valid_until_raw, renew_due, renew_due_raw, first_seen_on, last_seen_on, content_sha)
  select item_seq, valid_until, valid_until_raw, renew_due, renew_due_raw, p_today, p_today, content_sha from _v
  on conflict (item_seq) do update set
    valid_until = excluded.valid_until, valid_until_raw = excluded.valid_until_raw,
    renew_due = excluded.renew_due, renew_due_raw = excluded.renew_due_raw,
    last_seen_on = greatest(v.last_seen_on, excluded.last_seen_on), content_sha = excluded.content_sha,
    updated_at = case when v.content_sha = excluded.content_sha then v.updated_at else now() end;
  return jsonb_build_object('new', n_new, 'changed', n_changed, 'same', n_same, 'n_failed', jsonb_array_length(bad), 'failed', bad);
end;
$$;

-- 끝까지 받은 판을 닫는다. 이번 판에서 본 품목 수가 받은 수와 맞지 않거나 앞 판의 90% 아래면 멈추고 확인 시각을 옮기지 않는다.
-- 이번 판에 없던 품목은 지우지 않는다(gone 으로 센다). 화면은 이번 판에서 본 품목만 쓴다.
create or replace function public.mfds_permit_validity_finish(p_today date, p_total integer, p_distinct integer)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  prev integer;
  seen integer;
  st jsonb;
begin
  if p_today is null or coalesce(p_total, 0) <= 0 or coalesce(p_distinct, 0) <= 0 or p_distinct > p_total then
    raise exception 'mfds_permit_validity_finish: 받은 수가 이상하다 (%/%)', p_distinct, p_total;
  end if;
  select (s.state ->> 'distinct')::integer into prev from public.mfds_permit_sync_state s where s.job = 'validity';
  if prev is not null and p_distinct < prev * 0.9 then
    raise exception 'mfds_permit_validity_finish: 앞 판(%)보다 품목이 너무 적다 %', prev, p_distinct;
  end if;
  select count(*) into seen from public.mfds_permit_validity v where v.last_seen_on = p_today;
  if seen <> p_distinct then
    raise exception 'mfds_permit_validity_finish: 저장된 품목 %, 받은 품목 %', seen, p_distinct;
  end if;
  st := jsonb_build_object('last_ok', now(), 'full_on', p_today, 'total', p_total, 'distinct', p_distinct,
          'gone', (select count(*) from public.mfds_permit_validity v where v.last_seen_on < p_today));
  insert into public.mfds_permit_sync_state as s (job, state, updated_at) values ('validity', st, now())
  on conflict (job) do update set state = excluded.state, updated_at = excluded.updated_at;
  return st;
end;
$$;

-- 지금 쓰는 판의 줄(끝까지 받은 마지막 판에서 본 품목)
-- ★다른 함수 안에서 부르지 않는다: security definer 함수는 펼쳐지지 않아 표 전체(6만여 줄)를 훑는다(2027-01-01 운영 적용 때 회원 목록이 9초를 넘김).
--   안에서는 표를 품목코드로 바로 읽고 판 날짜(full_on)와 견준다(renewals·품목 상세). '>=' 라서 다음 판을 받는 도중(일부만 오늘 날짜)에도 줄이 빠지지 않는다.
create or replace function public.mfds_permit_validity_current()
returns setof public.mfds_permit_validity
language sql
stable
security definer
set search_path = public
as $$
  select v.* from public.mfds_permit_validity v
    join public.mfds_permit_sync_state s on s.job = 'validity' and v.last_seen_on = (s.state ->> 'full_on')::date
$$;

-- ② 기한 줄
create or replace function public.member_signal_renewals(p_seqs text[])
returns table (pub date, oid text, obj jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with v as (
    select v.item_seq, v.renew_due, i.entp_key
      from public.mfds_permit_validity v
      join public.mfds_permit_item i on i.item_seq = v.item_seq and btrim(i.cancel_name) = '정상'
     where v.item_seq = any(p_seqs)
       and v.last_seen_on >= (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity')
       and v.renew_due between (now() at time zone 'Asia/Seoul')::date - 365 and (now() at time zone 'Asia/Seoul')::date + 400
  ), g as (
    select renew_due, jsonb_agg(item_seq order by item_seq) as seqs, jsonb_agg(distinct entp_key) as keys from v group by 1
  )
  select g.renew_due, 'mfds-renew:' || g.renew_due,
         jsonb_build_object(
           'id', 'mfds-renew:' || g.renew_due, 'kind_code', 'renewal', 'kind', '품목허가 갱신', 'kind_en', 'Licence renewal',
           'src', '식약처', 'src_en', 'MFDS', 'title', '품목허가 갱신 신청 기한', 'title_en', 'Licence renewal application deadline',
           'summary', '', 'summary_en', null, 'published', null,
           'url', 'https://www.data.go.kr/data/15111775/openapi.do', 'ref', false,
           'match', jsonb_build_object('seqs', g.seqs), 'firm_keys', g.keys,
           'stages', jsonb_build_array(jsonb_build_object('key', 'renewal', 'due', g.renew_due, 'label', '갱신 신청 기한', 'label_en', 'Renewal application deadline')))
    from g
$$;

-- ③ 품목 상세 — 222 본문 그대로에 validity 를 더한다
create or replace function public.mfds_permit_item_detail(p_item_seq text)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  select case when i.item_seq is null then null else
    (to_jsonb(i) - 'content_sha') || jsonb_build_object(
      'doc_links', jsonb_build_object(
        'ee', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/EE',
        'ud', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/UD',
        'nb', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/NB'),
      'detail_url', 'https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=' || i.item_seq,
      'ingredients', coalesce((
        select jsonb_agg(jsonb_build_object('m_code', c.m_code, 'name', c.name_raw, 'group_key', c.group_key,
                                            'kind', case when c.m_code = any(i.main_codes) then 'main' else 'excipient' end)
                         order by c.m_code)
          from public.mfds_ingredient_code c
         where c.m_code = any(i.main_codes || i.ingr_codes)), '[]'::jsonb),
      'changes', coalesce((
        select jsonb_agg(jsonb_build_object('id', ch.id, 'change_key', ch.change_key, 'seen_on', ch.seen_on, 'kind', ch.kind, 'fields', ch.fields,
                                            'before', ch.before, 'after', ch.after) order by ch.seen_on desc, ch.id desc)
          from (select * from public.mfds_permit_item_change x
                 where x.item_seq = i.item_seq order by x.seen_on desc, x.id desc limit 20) ch), '[]'::jsonb),
      'synced', (select s.state -> 'last_ok' from public.mfds_permit_sync_state s where s.job = 'delta'),
      -- 245: 자료에 적힌 유효기간 만료일·갱신 신청 기한. 끝까지 받은 마지막 판에 없으면 null
      'validity', (select jsonb_build_object('valid_until', v.valid_until, 'valid_until_raw', v.valid_until_raw,
                                             'renew_due', v.renew_due, 'renew_due_raw', v.renew_due_raw, 'seen_on', v.last_seen_on)
                     from public.mfds_permit_validity v where v.item_seq = i.item_seq
                       and v.last_seen_on >= (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity')))
  end
  from (select 1) one
  left join public.mfds_permit_item i on i.item_seq = p_item_seq;
$$;

revoke all on function public.mfds_permit_validity_upsert(jsonb, date), public.mfds_permit_validity_finish(date, integer, integer),
  public.mfds_permit_validity_current(), public.member_signal_renewals(text[])
  from public, anon, authenticated, service_role;
grant execute on function public.mfds_permit_validity_upsert(jsonb, date), public.mfds_permit_validity_finish(date, integer, integer) to service_role;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  -- 이미 들어 있으면(245 를 한 번 더 실행) 그대로 둔다
  if position('public.member_signal_renewals(' in d) > 0 then
    return;
  end if;
  for x in select * from (values
    (1, $t$      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$, $t$      -- 245: 의약품 품목 유효기간 정보를 끝까지 받은 시각. 매일 받는다 — 2일이 지나면 late
      (select jsonb_build_object('name', '식약처 품목 유효기간', 'name_en', 'MFDS licence validity', 'kinds', '["term"]'::jsonb,
                                 'ok_at', max(st.state ->> 'last_ok'),
                                 'late', coalesce(max((st.state ->> 'last_ok')::timestamptz) < now() - interval '2 days', true))
         from public.mfds_permit_sync_state st where st.job = 'validity'),
      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$),
    (2, $t$      ) all_items), '[]'::jsonb));$t$, $t$      union all
      -- 245 품목허가 갱신 신청 기한
      select c.pub, c.oid, c.obj from public.member_signal_renewals(array(select item_seq from prods)) c
      ) all_items), '[]'::jsonb));$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '245: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

commit;
