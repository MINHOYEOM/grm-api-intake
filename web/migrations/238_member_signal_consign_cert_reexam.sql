-- 238 회원 시그널 — 위탁 제조소가 받은 처분, 자기 GMP 적합판정서 만료 예정, 재심사 종료 (2026-12-30, 미적용, 대표 승인 뒤)
--
-- 앞선 것: 235(메일)·236(mfds_item_form)·237(자동 시그널) 다음에 적용한다. 목록 함수는 통째로 다시 쓰지 않고 지금 본문에서 네 자리만 바꾼다.
--   자리가 없거나 둘이면 멈추고 아무것도 바꾸지 않는다. ★236 이나 237 을 이 뒤에 다시 적용하면 네 자리가 지워진다. 그때는 238 을 한 번 더 실행한다.
-- ① 위탁 제조소 처분(kind_code action, id 'mfds-consign:<원문>', consign true) — '회수·처분' 칸.
--   범위와 기간은 표 mfds_signal_stop(매일 수집 뒤 link_mfds_signal_products.py 가 mfds_consign_stop.py 로 채운다)에서 읽고,
--   제품은 조회할 때 허가 자료의 위탁제조업체(cnsgn_manuf)와 업체 키 전체가 같고 mfds_item_form 이 같은 정상 제품만 잇는다.
--   한 줄 = 제조소와 처분. 한 제조소의 두 처분이 이 회원의 같은 제품에 겹치면 제조소 하나로 묶는다(번호는 가장 최근 처분의 것 — 새 처분이 오면 새 소식이 된다).
--   한계: 허가 자료는 지금 것뿐이라 처분 때의 위탁 관계와 다를 수 있다. 제조소가 여럿인 제품(several)은 어느 곳에서 만들었는지 모른다.
--         그래서 생산이 멈춘다고 적지 않는다.
--   처분문에 위탁사 제품으로 이름이 나와 이미 own 으로 보이던 줄은 그 제품이 이 묶음에 모두 들어 있으면 뺀다(같은 처분 두 줄 방지).
-- ② GMP 적합판정서 만료 예정(kind_code cert, id 'mfds-cert:…') — 마지막으로 끝까지 받은 목록(mfds_gmp_cert_snapshot.complete)에 있는 것만.
--   업체 키 전체가 같은 등록 회사 자신의 것. 앞으로 12개월. 지난 것과 목록에서 사라진 것은 보이지 않는다.
--   매달 2일에 받는다. 그 달 받기가 끝나지 않으면 원천 줄의 late 가 true 이고 화면은 '확인하지 못함'으로 적는다.
-- ③ 재심사 종료(kind_code reexam, id 'mfds-reexam:<날짜>[:law]') — 허가 자료 reexam_date 에 적힌 종료일 가운데 가장 늦은 것. 앞으로 12개월, 같은 날짜는 한 줄.
--   법률 제20328호 부칙 제4조가 종전 약사법 제32조를 남긴 품목(2025-02-21 앞에 재심사 기간이 시작된 것)에만 '종료 뒤 3개월 안' 글을 붙인다. 날짜로 계산하지 않는다.
-- 메일(225·235): 세 갈래 모두 목록 함수의 줄로 들어간다. ①은 새 소식(added_at = 원문 적재 시각), ②③은 added_at 이 없어 새 소식이 되지 않고
--   stages 의 기한으로 90·30·7일 전만 나간다(member_alert_service.py).
-- ④ mfds_item_form(236) 한 줄: 이름 끝이 CR정·SR정·XR정·XL정(씨알·에스알·엑스알·엑스엘)인 제품을 서방정으로 읽는다. 전에는 그냥 정제로 읽혔다(12-30 운영 대조, 130여 품목).
--   다른 회사 사례도 같은 함수를 쓰므로 함께 바로잡힌다. 'ER·이알'은 '아이알'(속방)·상표와 갈리지 않아 넣지 않는다.
-- 되돌리기: rollback/238_member_signal_consign_cert_reexam_down.sql

begin;

create table if not exists public.mfds_signal_stop (
  raw_signal_id  text not null,
  ordinal        integer not null check (ordinal >= 1),
  firm_name      text not null check (firm_name <> ''),     -- 처분을 받은 업체 이름 그대로
  maker_key      text not null check (maker_key <> ''),     -- mfds_entp_key(firm_name)
  label          text not null,
  label_en       text not null,
  stop_from      date,
  stop_to        date,                                      -- 취소·폐쇄는 끝이 없다
  forms          text[],                                    -- mfds_item_form 코드. null = 제형을 가리지 않는다
  near           text[],                                    -- 그 제형에 드는지 정할 수 없는 가까운 제형. 세기만 한다
  unread         text,                                      -- 범위나 기간을 읽지 못한 까닭. 있으면 잇지 않는다
  primary key (raw_signal_id, ordinal),
  check (unread is not null or stop_from is not null)
);
alter table public.mfds_signal_stop enable row level security;
revoke all on public.mfds_signal_stop from public, anon, authenticated;
grant all on public.mfds_signal_stop to service_role;

-- 통째로 바꿔 넣는다. 같은 줄은 고쳐 쓰지 않는다. p_seen = 읽은 행정처분 수(원문을 못 읽은 날 표를 비우지 않게).
create or replace function public.mfds_signal_stop_replace(p_rows jsonb, p_seen integer)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  n_put integer;
  n_del integer;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or coalesce(p_seen, 0) <= 0 then
    raise exception 'mfds_signal_stop_replace: 읽은 처분이 없다';
  end if;
  if p_seen < (select count(*) from public.mfds_signal_scope c where c.source_kind = 'admin-action') * 0.9 then
    raise exception 'mfds_signal_stop_replace: 처분을 덜 읽었다 %', p_seen;
  end if;
  delete from public.mfds_signal_stop s
   where not exists (select 1 from jsonb_to_recordset(p_rows) x(raw_signal_id text, ordinal integer)
                      where x.raw_signal_id = s.raw_signal_id and x.ordinal = s.ordinal);
  get diagnostics n_del = row_count;
  insert into public.mfds_signal_stop as s (raw_signal_id, ordinal, firm_name, maker_key, label, label_en, stop_from, stop_to, forms, near, unread)
  select x.raw_signal_id, x.ordinal, x.firm_name, public.mfds_entp_key(x.firm_name), x.label, x.label_en, x.stop_from, x.stop_to, x.forms, x.near, x.unread
    from jsonb_to_recordset(p_rows) x(raw_signal_id text, ordinal integer, firm_name text, label text, label_en text,
                                      stop_from date, stop_to date, forms text[], near text[], unread text)
  on conflict (raw_signal_id, ordinal) do update set
    firm_name = excluded.firm_name, maker_key = excluded.maker_key, label = excluded.label, label_en = excluded.label_en,
    stop_from = excluded.stop_from, stop_to = excluded.stop_to, forms = excluded.forms, near = excluded.near, unread = excluded.unread
   where (s.firm_name, s.maker_key, s.label, s.label_en, s.stop_from, s.stop_to, s.forms, s.near, s.unread)
     is distinct from (excluded.firm_name, excluded.maker_key, excluded.label, excluded.label_en, excluded.stop_from, excluded.stop_to,
                       excluded.forms, excluded.near, excluded.unread);
  get diagnostics n_put = row_count;
  return jsonb_build_object('written', n_put, 'removed', n_del, 'rows', (select count(*) from public.mfds_signal_stop));
end;
$$;

-- 위탁제조업체 칸 → 업체 키들. '[수출용]가상제약(주), 예시제약(주)(수출2)' 처럼 붙은 꼬리표를 떼고, 이름 전체를 업체 키로 만든다.
create or replace function public.mfds_consign_keys(p text)
returns text[]
language sql
immutable
parallel safe
set search_path = ''
as $$
  select coalesce(array_agg(distinct k), '{}') from (
    select public.mfds_entp_key(regexp_replace(regexp_replace(x, '\[[^\]]*\]', '', 'g'),
             '(\((?!주\)|유\)|재\)|사\))[^()]*\)|-\s*(수출|내수)용?\s*[0-9]*)\s*$', '')) as k
      from unnest(string_to_array(coalesce(p, ''), ',')) x) y
   where k <> '';
$$;

-- 품목들 × 최근 12개월 처분. verdict: link 잇는다 · near 가까운 제형 · noform 제형을 읽지 못함 · late 처분이 끝난 뒤 허가된 제품
create or replace function public.member_consign_links(p_seqs text[])
returns table (raw_signal_id text, ordinal integer, item_seq text, entp_key text, maker_key text, several boolean, verdict text)
language sql
stable
security definer
set search_path = public
as $$
  with stops as materialized (
    select s.* from public.mfds_signal_stop s join public.raw_signals r on r.raw_signal_id = s.raw_signal_id
     where s.unread is null and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
       and r.published_date >= (((now() at time zone 'Asia/Seoul')::date) - 365)::text
       -- 공개된 글이 있는 원문만(own·cases 와 같은 조건)
       and exists (select 1 from public.findings f
                    where f.raw_signal_id = s.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
  ), items as materialized (
    select i.item_seq, i.entp_key, i.item_permit_date, i.item_name, i.chart, i.atc_code, i.main_ingr_raw,
           public.mfds_consign_keys(i.cnsgn_manuf) as makers
      from public.mfds_permit_item i
     where i.item_seq = any(p_seqs) and btrim(i.cancel_name) = '정상' and i.cnsgn_manuf is not null
       and exists (select 1 from stops)
  )
  select s.raw_signal_id, s.ordinal, i.item_seq, i.entp_key, s.maker_key, cardinality(i.makers) > 1,
         case when i.item_permit_date > s.stop_to then 'late'
              when s.forms is null then 'link'
              -- 처분은 필름코팅정인데 제품은 당의정: 함수는 둘 다 장용정으로 읽는다
              when s.label like '%필름코팅%' and i.chart like '%당의%' then 'near'
              when f.form is null then 'noform'
              when f.form = any(s.forms) then 'link'
              when f.form = any(s.near) then 'near' end
    from items i
    join stops s on s.maker_key = any(i.makers) and s.maker_key <> i.entp_key
   cross join lateral (select case when s.forms is not null then public.mfds_item_form(i.item_name, i.chart, i.atc_code, i.main_ingr_raw) end as form) f
   where s.forms is null or f.form is null or f.form = any(s.forms) or f.form = any(s.near)
$$;

-- ① 목록의 줄. raws·seqs 는 같은 처분의 own 줄을 빼는 데 쓴다.
create or replace function public.member_signal_consign(p_seqs text[])
returns table (pub date, oid text, obj jsonb, raws text[], seqs jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with l as materialized (
    select * from public.member_consign_links(p_seqs) x where x.verdict = 'link'
  ), shared as (
    -- 한 제조소의 두 처분이 같은 제품에 걸리면 그 제조소는 한 줄
    select distinct maker_key from (select maker_key, item_seq from l group by 1, 2 having count(distinct raw_signal_id) > 1) z
  ), g as (
    select l.*, case when l.maker_key in (select maker_key from shared) then l.maker_key else l.raw_signal_id end as gk from l
  ), docs as (
    -- 줄 안의 처분 하나씩(제품 수와 상관없이 한 번)
    select d.gk, d.raw_signal_id, d.ordinal, s.firm_name, s.label, s.label_en, s.stop_from, s.stop_to,
           r.title, r.published_date, r.official_url, r.ingested_at
      from (select distinct gk, raw_signal_id, ordinal from g) d
      join public.mfds_signal_stop s using (raw_signal_id, ordinal)
      join public.raw_signals r on r.raw_signal_id = d.raw_signal_id
  ), top as (
    select distinct on (gk) * from docs order by gk, published_date desc, raw_signal_id desc, ordinal
  ), p as (
    select gk, jsonb_agg(distinct item_seq) as seqs, jsonb_agg(distinct entp_key) as keys, array_agg(distinct raw_signal_id) as raws,
           jsonb_agg(distinct item_seq) filter (where several) as several
      from g group by gk
  )
  select t.published_date::date, 'mfds-consign:' || t.raw_signal_id,
         jsonb_build_object(
           'id', 'mfds-consign:' || t.raw_signal_id, 'kind_code', 'action', 'kind', '행정처분', 'kind_en', 'Administrative action',
           'src', '식약처', 'src_en', 'MFDS',
           'title', '위탁 제조소 ' || t.firm_name || ' ' || (select string_agg(x.label, ', ' order by x.f, x.label) from (select label, min(stop_from) f from docs d where d.gk = t.gk group by 1) x),
           'title_en', 'Contract manufacturer ' || t.firm_name || ': ' || (select string_agg(x.label_en, ', ' order by x.f, x.label_en) from (select label_en, min(stop_from) f from docs d where d.gk = t.gk group by 1) x),
           'summary', '', 'summary_en', null, 'published', t.published_date,
           'url', case when t.official_url ~ '^https://' then t.official_url end, 'ref', false, 'added_at', t.ingested_at,
           'match', jsonb_build_object('seqs', p.seqs), 'firm_keys', p.keys, 'consign', true,
           'lines', (select jsonb_agg(jsonb_build_object('text', case when o.n > 1 then d.label || ' ' else '' end || w.t,
                                                         'text_en', case when o.n > 1 then d.label_en || ' ' else '' end || w.t)
                                      order by d.stop_from, d.raw_signal_id, d.ordinal)
                       from docs d cross join lateral (select d.stop_from || case when d.stop_to is not null then ' ~ ' || d.stop_to else '' end) w(t)
                      cross join lateral (select count(*) as n from docs e where e.gk = t.gk) o
                      where d.gk = t.gk),
           'refs', (select jsonb_agg(jsonb_build_object('org', '식약처', 'org_en', 'MFDS', 'text', d.title, 'date', d.published_date,
                                                        'url', case when d.official_url ~ '^https://' then d.official_url end) order by d.published_date desc, d.raw_signal_id desc)
                      from (select distinct raw_signal_id, title, published_date, official_url from docs d where d.gk = t.gk) d))
         || jsonb_strip_nulls(jsonb_build_object('several', p.several)),
         p.raws, p.seqs
    from top t join p using (gk)
$$;

-- ② 등록 회사 자신의 적합판정서
create or replace function public.member_signal_certs(p_keys text[])
returns table (pub date, oid text, obj jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with last as (
    select max(s.snapshot_on) as d from public.mfds_gmp_cert_snapshot s where s.complete
  ), a as (
    select public.mfds_entp_key(c.firm_name) as k, c.firm_name, btrim(regexp_replace(c.factory_addr, '\s+', ' ', 'g')) as addr,
           c.product_kind, c.dosage_group, c.valid_until, coalesce(c.lineage_id, c.cert_id) as lin
      from public.mfds_gmp_cert c join last on c.last_seen_on = last.d
     where c.superseded_by is null and public.mfds_entp_key(c.firm_name) = any(p_keys)
  ), c as (
    -- 제조소·종류·만료일이 같으면 한 줄
    select a.k, a.firm_name, a.addr, a.product_kind, a.valid_until, min(a.lin) as lin
      from a
     where a.valid_until between (now() at time zone 'Asia/Seoul')::date and (now() at time zone 'Asia/Seoul')::date + 365
       -- 같은 제조소·종류·제형군의 더 늦은 판정서가 이미 목록에 있으면 갱신된 것이다
       and not exists (select 1 from a n where (n.k, n.addr, n.product_kind, n.dosage_group) = (a.k, a.addr, a.product_kind, a.dosage_group)
                          and n.valid_until > a.valid_until)
     group by 1, 2, 3, 4, 5
  )
  select c.valid_until, 'mfds-cert:' || c.lin,
         jsonb_build_object(
           'id', 'mfds-cert:' || c.lin, 'kind_code', 'cert', 'kind', 'GMP 적합판정서', 'kind_en', 'GMP certificate',
           'src', '식약처', 'src_en', 'MFDS',
           'title', c.product_kind || ' GMP 적합판정서 만료 예정', 'title_en', 'GMP certificate expiry'
             || case c.product_kind when '완제의약품' then ', finished products' when '원료의약품' then ', drug substances' else '' end,
           'summary', '', 'summary_en', null, 'published', null,
           'url', 'https://www.data.go.kr/data/15097207/openapi.do', 'ref', false, 'match', '{}'::jsonb,
           'firm_keys', jsonb_build_array(c.k), 'site', c.firm_name || case when c.addr <> '' then ', ' || c.addr else '' end,
           'stages', jsonb_build_array(jsonb_build_object('key', 'cert', 'due', c.valid_until, 'label', '만료 예정일', 'label_en', 'Expiry date')))
    from c
$$;

-- ③ 재심사 종료
create or replace function public.member_signal_reexams(p_seqs text[])
returns table (pub date, oid text, obj jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with i as (
    select i.item_seq, i.entp_key,
           (select max(m[1]) from regexp_matches(i.reexam_date, '~\s*(\d{4}-\d{2}-\d{2})', 'g') m) as ends,
           (select min(m[1]) from regexp_matches(i.reexam_date, '(\d{4}-\d{2}-\d{2})\s*~', 'g') m) as starts
      from public.mfds_permit_item i
     where i.item_seq = any(p_seqs) and btrim(i.cancel_name) = '정상' and i.reexam_date <> ''
  ), g as (
    select ends, coalesce(starts < '2025-02-21', false) as law, jsonb_agg(item_seq order by item_seq) as seqs, jsonb_agg(distinct entp_key) as keys
      from i where ends between ((now() at time zone 'Asia/Seoul')::date)::text and ((now() at time zone 'Asia/Seoul')::date + 365)::text
     group by 1, 2
  )
  select g.ends::date, x.id,
         jsonb_build_object(
           'id', x.id, 'kind_code', 'reexam', 'kind', '재심사', 'kind_en', 'Re-examination',
           'src', '식약처', 'src_en', 'MFDS', 'title', '재심사 종료', 'title_en', 'Re-examination period ends',
           'summary', '', 'summary_en', null, 'published', null,
           'url', 'https://www.data.go.kr/data/15095677/openapi.do', 'ref', false,
           'match', jsonb_build_object('seqs', g.seqs), 'firm_keys', g.keys,
           'stages', jsonb_build_array(jsonb_build_object('key', 'reexam', 'due', g.ends, 'label', '재심사 종료일', 'label_en', 'End of re-examination period'))
             || case when g.law then jsonb_build_array(jsonb_build_object('key', 'after', 'due', null, 'label', '재심사 신청', 'label_en', 'Re-examination application',
                  'due_text', '종료 뒤 3개월 안(종전 약사법 제32조)', 'due_text_en', 'Within 3 months after the period ends (former Pharmaceutical Affairs Act, Article 32)')) else '[]'::jsonb end)
         || case when g.law then jsonb_build_object('refs', jsonb_build_array(jsonb_build_object(
              'org', '법제처', 'org_en', 'Korean Law Information Center', 'text', '종전 약사법 제32조', 'text_en', 'Former Pharmaceutical Affairs Act, Article 32',
              'url', 'https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=259301&efYd=20250124'), jsonb_build_object(
              'org', '법제처', 'org_en', 'Korean Law Information Center', 'text', '약사법 부칙(법률 제20328호) 제4조', 'text_en', 'Pharmaceutical Affairs Act, Act No. 20328, Addenda Article 4',
              'url', 'https://www.law.go.kr/법령/약사법'))) else '{}'::jsonb end
    from g cross join lateral (select 'mfds-reexam:' || g.ends || case when g.law then ':law' else '' end as id) x
$$;

-- 실행 기록과 이슈. 이은 수, 빼고 센 수, 범위를 읽지 못한 처분(그 업체에 제조를 맡긴 다른 회사 제품이 있을 때만).
create or replace function public.mfds_consign_report()
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '30s'
as $$
  with v as materialized (
    select * from public.member_consign_links(array(select i.item_seq from public.mfds_permit_item i
                                                     where btrim(i.cancel_name) = '정상' and i.cnsgn_manuf is not null))
  ), u as (
    select s.raw_signal_id, min(s.maker_key) as mk, string_agg(s.unread, '; ' order by s.ordinal) as why
      from public.mfds_signal_stop s join public.raw_signals r on r.raw_signal_id = s.raw_signal_id
     where s.unread is not null and r.published_date >= (((now() at time zone 'Asia/Seoul')::date) - 365)::text
     group by 1
  ), makers as materialized (
    select distinct k from public.mfds_permit_item i cross join lateral unnest(public.mfds_consign_keys(i.cnsgn_manuf)) k
     where btrim(i.cancel_name) = '정상' and i.cnsgn_manuf is not null and k <> i.entp_key and exists (select 1 from u)
  )
  select jsonb_build_object(
    'dispositions', (select count(distinct raw_signal_id) from v where verdict = 'link'),
    'products', (select count(distinct item_seq) from v where verdict = 'link'),
    'firms', (select count(distinct entp_key) from v where verdict = 'link'),
    'held', (select coalesce(jsonb_object_agg(verdict, n), '{}'::jsonb)
               from (select verdict, count(distinct item_seq) as n from v where verdict <> 'link' group by 1) z),
    'unread', (select coalesce(jsonb_agg(jsonb_build_object('id', u.raw_signal_id, 'date', r.published_date, 'title', r.title,
                                                            'url', r.official_url, 'why', u.why) order by r.published_date, u.raw_signal_id), '[]'::jsonb)
                 from u join public.raw_signals r using (raw_signal_id) where u.mk in (select k from makers)))
$$;

revoke all on function public.mfds_signal_stop_replace(jsonb, integer), public.mfds_consign_keys(text), public.member_consign_links(text[]),
  public.member_signal_consign(text[]), public.member_signal_certs(text[]), public.member_signal_reexams(text[]), public.mfds_consign_report()
  from public, anon, authenticated, service_role;
grant execute on function public.mfds_signal_stop_replace(jsonb, integer), public.mfds_consign_report() to service_role;

do $form$
declare
  d text := pg_get_functiondef('public.mfds_item_form(text, text, text, text)'::regprocedure);
  a text := $t$    when n ~ '서방|지속' or$t$;
  b text := $t$    when n ~ '서방|지속|(엑스엘|엑스알|씨알|에스알|CR|SR|XR|XL)\s*(정|캡슐|캅셀)' or$t$;
begin
  if (length(d) - length(replace(d, a, ''))) <> length(a) then
    raise exception '238: mfds_item_form 의 자리를 하나로 찾지 못했다';
  end if;
  execute replace(d, a, b);
end;
$form$;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$    select * from own_all where pub
  )$t$, $t$    select * from own_all o where o.pub
       -- 238: 위탁사 제품으로 이름이 나온 처분은 위탁 제조소 줄에 그 제품이 모두 있으면 두 번 보이지 않는다
       and not (o.scopes is null and not o.unlisted and o.check_seqs is null and o.seqs is not null
                and exists (select 1 from consign c where o.raw_signal_id = any(c.raws) and c.seqs @> o.seqs))
  )$t$),
    (2, $t$  ), own as ($t$, $t$  ), consign as materialized (
    -- 238 위탁 제조소가 받은 처분
    select * from public.member_signal_consign(array(select item_seq from prods))
  ), own as ($t$),
    (3, $t$      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$, $t$      -- 238: 마지막으로 끝까지 받은 적합판정서 목록. 매달 2일에 받는다 — 그 달 것이 없으면 late(하루 여유)
      (select jsonb_build_object('name', '식약처 GMP 적합판정서', 'name_en', 'MFDS GMP certificates', 'kinds', '["term"]'::jsonb,
                                 'ok_at', max(sn.created_at),
                                 'late', coalesce(max(sn.snapshot_on) < date_trunc('month', (now() at time zone 'Asia/Seoul')::date - 2)::date + 1, true))
         from public.mfds_gmp_cert_snapshot sn where sn.complete),
      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$),
    (4, $t$      ) all_items), '[]'::jsonb));$t$, $t$      union all
      -- 238 위탁 제조소 처분 · 자기 적합판정서 만료 예정 · 재심사 종료
      select c.pub, c.oid, c.obj from consign c
      union all
      select c.pub, c.oid, c.obj from public.member_signal_certs(array(select k from fkeys)) c
      union all
      select c.pub, c.oid, c.obj from public.member_signal_reexams(array(select item_seq from prods)) c
      ) all_items), '[]'::jsonb));$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '238: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

commit;
