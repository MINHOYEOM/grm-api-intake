-- 243 회원 시그널 — 영국 MHRA 안전성 안내(Drug Safety Update) (2026-12-30, 미적용, 대표 승인 뒤)
--
-- 앞선 것: 242(표 ema_signal 과 목록 함수의 자리), 239(이름 규칙). 다시 적용하는 순서와 확인은 checks/member_signal_order.sql.
--   ★화면(member-company.js)이 먼저 나가야 한다. 앞의 화면은 날짜를 'EMA 표의 공개일'로 적는다.
--   ★ema_signals.py 도 이 migration 과 같은 판이어야 한다. 앞의 것은 표에서 영국 줄을 만나면 읽지 못하고 멈춘다.
-- 자료: mhra_signals.py 의 RULES. 사람이 본문을 읽고 적은 글만 있다. 매주 목록을 확인한 시각은 job 'mhra_signal' 에 적고, 9일이 지나면 late.
-- 줄: 242 의 표를 그대로 쓴다. id 'mhra:<이름>', held 는 늘 'mhra'(242 의 함수는 held 가 빈 줄만 싣는다). 공개한 지 12개월 안의 것만.
--   facts: url, title, substance, lines[[제품, 제품(영문), 안내, 안내(영문)]], only(범위가 성분보다 좁을 때의 정규식), joins(같은 권고인 EMA 줄의 번호)
-- 잇기: 성분 이름은 239 의 규칙. only 가 있으면 'ATC 코드|제품명|성상|주성분 영문명'이 그 식에도 맞아야 한다.
--   joins 가 있는 글은 줄을 만들지 않고 그 EMA 줄의 근거에 더한다.
-- 화면에만 보인다: 242 와 같이 알림 메일이 읽지 않는 갈래(kind_code limit)이고 기한 칸도 없다.
-- 'MHRA 가 안내했다'까지만 말한다. 국내 허가사항에 들어 있는지, 바꿔야 하는지는 말하지 않는다.
-- 되돌리기: rollback/243_member_signal_mhra_down.sql

begin;

alter table public.ema_signal drop constraint if exists ema_signal_id_check;
alter table public.ema_signal add constraint ema_signal_id_check check (id ~ '^\d{4,6}@20\d\d-\d\d$' or id ~ '^mhra:[a-z0-9-]+$' and held = 'mhra');

-- 확인한 글을 통째로 바꿔 넣는다(RULES 에서 뺀 글은 표에서도 빠진다). 돌려주는 것: 줄마다 이은 품목·회사 수
create or replace function public.mhra_signal_replace(p_rows jsonb, p_complete boolean)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '60s'
as $$
declare
  out_ jsonb;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or jsonb_array_length(p_rows) = 0 or p_complete is null
     or exists (select 1 from jsonb_array_elements(p_rows) x
                 where coalesce(x #>> '{facts,url}', '') !~ '^https://www\.gov\.uk/drug-safety-update/[a-z0-9-]+$' or coalesce(x ->> 'id', '') !~ '^mhra:'
                    or coalesce(jsonb_typeof(x #> '{facts,lines}'), '') <> 'array' or (jsonb_array_length(x #> '{facts,lines}') = 0) <> (x #>> '{facts,joins}' is not null)) then
    raise exception 'mhra_signal_replace: 자료가 없거나 틀이 다르다';
  end if;
  delete from public.ema_signal where id like 'mhra:%';
  insert into public.ema_signal (id, adopted, published, facts, names, ko, auto, held)
    select x.id, x.published, x.published, x.facts, x.names, x.ko, false, 'mhra' from jsonb_to_recordset(p_rows) x(id text, published date, facts jsonb, names text[], ko text);
  select jsonb_object_agg(z.id, z.n) into out_ from (
    select s.id, jsonb_build_array(count(distinct h.item_seq), count(distinct h.entp_key)) as n
      from public.ema_signal s
      left join (select p.part, i.item_seq, i.entp_key, concat(i.atc_code, '|', i.item_name, '|', i.chart, '|', i.main_ingr_eng) as hay
                   from public.mfds_permit_item i cross join lateral public.ema_ingr_parts(i.main_ingr_eng) p
                  where btrim(i.cancel_name) = '정상' and i.main_ingr_eng <> '') h
        on exists (select 1 from unnest(s.names) n(name) where public.ema_ingr_same(h.part, n.name)) and (s.facts ->> 'only' is null or h.hay ~* (s.facts ->> 'only'))
     where s.id like 'mhra:%' group by s.id) z;
  insert into public.mfds_permit_sync_state as st (job, state, updated_at)
  values ('mhra_signal', case when p_complete then jsonb_build_object('last_ok', jsonb_build_object('at', now())) else '{}'::jsonb end, now())
  on conflict (job) do update set state = st.state || excluded.state, updated_at = excluded.updated_at;
  return out_;
end;
$$;

create or replace function public.mhra_signal_ref(s public.ema_signal)
returns jsonb
language sql
stable
set search_path = public
as $$
  select jsonb_build_object('org', '영국 의약품·의료제품규제청(MHRA)', 'org_en', 'Medicines and Healthcare products Regulatory Agency (MHRA)',
    'text', E'출처: MHRA Drug Safety Update\n' || (s.facts ->> 'title') || E'\nContains public sector information licensed under the Open Government Licence v3.0.',
    'text_en', E'Source: MHRA Drug Safety Update\n' || (s.facts ->> 'title') || E'\nContains public sector information licensed under the Open Government Licence v3.0.',
    'date', s.published, 'url', s.facts ->> 'url')
$$;

-- 같은 권고인 EMA 줄(242)에 MHRA 의 근거를 더한다
create or replace function public.mhra_signal_joined(p_oid text, p_obj jsonb)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select case when z.refs is null then p_obj else jsonb_set(p_obj, '{refs}', (p_obj -> 'refs') || z.refs) end
    from (select jsonb_agg(public.mhra_signal_ref(s) order by s.published, s.id) as refs from public.ema_signal s
           where s.id like 'mhra:%' and 'ema-signal:' || (s.facts ->> 'joins') = p_oid) z
$$;

create or replace function public.member_signal_mhra(p_seqs text[])
returns table (pub date, oid text, obj jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with s as materialized (
    select x.* from public.ema_signal x
     where x.id like 'mhra:%' and x.facts ->> 'joins' is null
       and x.published between (now() at time zone 'Asia/Seoul')::date - 365 and (now() at time zone 'Asia/Seoul')::date
  ), items as materialized (
    select i.item_seq, i.entp_key, p.part, p.licensed, concat(i.atc_code, '|', i.item_name, '|', i.chart, '|', i.main_ingr_eng) as hay
      from public.mfds_permit_item i cross join lateral public.ema_ingr_parts(i.main_ingr_eng) p
     where i.item_seq = any(p_seqs) and btrim(i.cancel_name) = '정상' and i.main_ingr_eng <> ''
  ), h as materialized (
    select distinct s.id, i.item_seq, i.entp_key, i.licensed
      from s cross join lateral unnest(s.names) n(name)
      join items i on public.ema_ingr_same(i.part, n.name) and (s.facts ->> 'only' is null or i.hay ~* (s.facts ->> 'only'))
  ), g as (
    select h.id, jsonb_agg(distinct h.item_seq) as seqs, jsonb_agg(distinct h.entp_key) as keys from h group by 1
  )
  select s.published, s.id,
         jsonb_build_object(
           'id', s.id, 'kind_code', 'limit', 'kind', '참고 규제', 'kind_en', 'Reference',
           'src', '영국 의약품·의료제품규제청(MHRA)', 'src_en', 'Medicines and Healthcare products Regulatory Agency (MHRA)',
           'title', '영국 MHRA 안전성 안내: ' || s.ko, 'title_en', 'MHRA safety advice: ' || (s.facts ->> 'substance'),
           'summary', '', 'summary_en', null, 'published', s.published, 'url', s.facts ->> 'url', 'ref', false,
           'match', jsonb_build_object('limit_seqs', g.seqs), 'firm_keys', g.keys,
           'via', (select jsonb_object_agg(z.item_seq, z.v) from (select h.item_seq, jsonb_agg(distinct h.licensed) as v from h where h.id = s.id group by 1) z),
           'tables', jsonb_build_array(jsonb_build_object(
             'title', 'MHRA가 안내한 내용', 'title_en', 'What the MHRA advised',
             'head', '[{"text":"글에 적힌 제품","text_en":"Products named in the article"},{"text":"안내한 내용","text_en":"Advice"}]'::jsonb,
             'rows', (select jsonb_agg(jsonb_build_array(jsonb_build_object('text', l.v ->> 0, 'text_en', l.v ->> 1), jsonb_build_object('text', l.v ->> 2, 'text_en', l.v ->> 3)) order by l.n)
                        from jsonb_array_elements(s.facts -> 'lines') with ordinality l(v, n)))),
           'refs', jsonb_build_array(public.mhra_signal_ref(row(s.*)::public.ema_signal)))
    from g join s using (id)
$$;

revoke all on function public.mhra_signal_replace(jsonb, boolean), public.mhra_signal_ref(public.ema_signal), public.mhra_signal_joined(text, jsonb), public.member_signal_mhra(text[])
  from public, anon, authenticated, service_role;
grant execute on function public.mhra_signal_replace(jsonb, boolean) to service_role;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  if position('public.member_signal_mhra(' in d) > 0 then return; end if;
  for x in select * from (values
    (1, $t$      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$, $t$      -- 243: MHRA 안전성 안내 목록을 확인한 시각. 매주 본다 — 9일이 지나면 late
      (select jsonb_build_object('name', '영국 MHRA 안전성 안내', 'name_en', 'MHRA Drug Safety Update', 'kinds', '["limit"]'::jsonb,
                                 'ok_at', max(st.state -> 'last_ok' ->> 'at'),
                                 'late', coalesce(max((st.state -> 'last_ok' ->> 'at')::timestamptz) < now() - interval '9 days', true))
         from public.mfds_permit_sync_state st where st.job = 'mhra_signal'),
      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$),
    (2, $t$      select c.pub, c.oid, c.obj from public.member_signal_ema_signal(array(select item_seq from prods)) c
$t$, $t$      select c.pub, c.oid, public.mhra_signal_joined(c.oid, c.obj) from public.member_signal_ema_signal(array(select item_seq from prods)) c
      union all
      -- 243 영국 MHRA 안전성 안내
      select c.pub, c.oid, c.obj from public.member_signal_mhra(array(select item_seq from prods)) c
$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '243: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

commit;
