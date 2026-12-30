-- 231 search_term_rows — 통합 검색의 용어·낱말 검색을 한 번에 답하고, 한 번 답한 것은 저장해 둔다. + 뜻이 다른 용어 연결 55건 삭제.
-- ★미적용 — 대표 승인 뒤 적용한다. 화면(web/assets/search.js)은 아직 이 함수를 부르지 않는다(적용 뒤 따로 잇는다).
--
-- ★왜(2026-12-28 실측):
--   · 화면이 findings 를 두 번 물어(첫 화면용·건수용) 한 번에 0.5~1초씩 걸린다. 많이 찾는 말도 매번 다시 훑는다.
--   · 조항으로 찾으면 문서에 번호가 적힌 글만 나온다. 21 CFR 211.192: 글 211건, 조항 연결표(finding_clause)는 765건.
--     연결표는 공개 권한이 없어 화면이 직접 읽지 못한다.
--   · 용어 연결표(finding_term)에 뜻이 다른 말로 이어진 55건이 있다(발작 seizure → 압류·금지명령 등).
-- ★어떻게:
--   · 정규식은 화면이 만들던 것을 그대로 받는다 — 같은 말의 표(web/data/search_synonyms.json)는 한 곳에만 있다.
--   · 답을 search_term_cache 에 '자료 판'과 함께 저장하고, 지금 판과 같은 답만 쓴다. 저장은 새것부터 200건까지, 6시간까지.
--     답은 서버가 인자로 계산한 것뿐이라 부르는 쪽이 내용을 넣을 수 없다.
--   · 자료 판 = search_data_change 의 줄 모음. findings·finding_clause 를 고치는 거래가 자기 줄 하나를 더할 뿐이라
--     거래끼리도, 검색과도 서로 기다리지 않는다. 줄은 자료와 같은 순간에 보이므로 낡은 답이 쓰이지 않는다.
--     (판은 계산하기 전에 읽는다 — 계산하는 사이 자료가 바뀌면 옛 판으로 저장되어 다시는 쓰이지 않는다.)
--   · 저장은 덤이다: 0.1초 안에 못 하거나 실패하면 그만두고 답만 돌려준다.
--   · 두 접속이 겹치는 시험: tests/sql/search_term_rows_two_sessions.sh
--   · security definer 라 공개 조건(findings_public_read 의 세 조건)을 함수 안에 적는다.
-- 되돌리기: rollback/231_search_term_rows_down.sql

begin;

create table if not exists public.search_term_cache (
  key          text primary key,
  version      text not null,
  payload      jsonb not null,
  refreshed_at timestamptz not null default now()
);
comment on table public.search_term_cache is
  '231: 통합 검색이 한 번 계산한 답. search_term_rows 만 읽고 쓴다. version 이 지금 자료 판과 같을 때만 쓴다.';
alter table public.search_term_cache enable row level security;
revoke all on table public.search_term_cache from public, anon, authenticated;

create table if not exists public.search_data_change (
  xid xid8        not null default pg_current_xact_id(),
  at  timestamptz not null default now(),
  primary key (xid, at)
);
comment on table public.search_data_change is
  '231: findings·finding_clause 를 고친 거래마다 한 줄. 줄이 하나라도 늘거나 줄면 저장한 검색 답을 쓰지 않는다.';
alter table public.search_data_change enable row level security;
revoke all on table public.search_data_change from public, anon, authenticated;

create or replace function public.search_data_changed() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  -- 줄의 이름이 자기 거래 번호라 부딪칠 상대는 같은 거래의 앞 문장뿐이다(기다리지 않는다).
  insert into public.search_data_change default values on conflict do nothing;
  return null;
end $$;
revoke execute on function public.search_data_changed() from public, anon, authenticated;

drop trigger if exists search_data_changed on public.findings;
create trigger search_data_changed after insert or update or delete or truncate on public.findings
  for each statement execute function public.search_data_changed();
drop trigger if exists search_data_changed on public.finding_clause;
create trigger search_data_changed after insert or update or delete or truncate on public.finding_clause
  for each statement execute function public.search_data_changed();

-- 답을 저장하고 오래된 줄을 치운다. 어떤 까닭으로든 못 하면 조용히 그만둔다(부른 검색은 답을 그대로 준다).
create or replace function public.search_term_cache_put(p_key text, p_version text, p_payload jsonb) returns void
language plpgsql volatile security definer
set search_path = public
set lock_timeout = '100ms'
as $$
begin
  insert into public.search_term_cache (key, version, payload) values (p_key, p_version, p_payload)
    on conflict (key) do update set version = excluded.version, payload = excluded.payload, refreshed_at = now();
  delete from public.search_term_cache where key in (
    select key from public.search_term_cache
     where key in (select key from public.search_term_cache order by refreshed_at desc offset 200)
       for update skip locked);
  -- 하루 지난 줄을 치울 때는 자기 줄을 하나 남긴다 — 줄 모음이 예전 모습으로 돌아가 옛 답이 되살아나는 일이 없다.
  with old as (select xid, at from public.search_data_change where at < now() - interval '1 day' for update skip locked),
       gone as (delete from public.search_data_change c using old where c.xid = old.xid and c.at = old.at returning 1)
  insert into public.search_data_change select where exists (select 1 from gone) on conflict do nothing;
exception when others then
  return;
end $$;
revoke execute on function public.search_term_cache_put(text, text, jsonb) from public, anon, authenticated;

-- p_groups: [{"ko": 정규식, "en": 정규식, "k": ["21 CFR 211.192"]}, …]  묶음끼리 '그리고', 묶음 안은 '또는'.
--   ko 는 국문 번역과 식약처 원문, en 은 원문에서 찾는다. 기관·기간 조건은 화면이 받은 목록에서 건다.
--   ★업체로 좁힌 검색('휴온스 세척')에는 쓰지 않는다: 지금 방식 18쪽, 이 함수 24,476쪽(2026-12-30 실측).
-- 답: n 건수(5,000 까지) · list [[finding_id, source, document_type, agency, published_date, firm_name, firm_key], …] 새것부터
--     · first 첫 화면에 쓸 글 60건(본문 포함. 한 낱말이면 경고서한은 뒤로 — 긴 글이 흔한 말을 스치듯 적는 일이 많다).
create or replace function public.search_term_rows(p_groups jsonb, p_lang text default 'ko') returns jsonb
language plpgsql volatile security definer
set search_path = public
as $function$
declare
  en   boolean := lower(coalesce(p_lang, '')) = 'en';
  g    jsonb;
  ko_  text;
  en_  text;
  ks   text[];
  one  text;
  hit  text := '';   -- 찾는 조건
  see  text := '';   -- 화면에 보이는 말에 그 낱말이 있는 글
  ng   integer;
  ck   text;
  ver  text;
  out_ jsonb;
begin
  if jsonb_typeof(p_groups) is distinct from 'array' then raise exception 'groups' using errcode = '22023'; end if;
  ng := jsonb_array_length(p_groups);
  if ng not between 1 and 6 or length(p_groups::text) > 12000 then raise exception 'groups' using errcode = '22023'; end if;

  ck := md5(case when en then 'en' else 'ko' end || p_groups::text);
  select md5(coalesce(string_agg(d.xid::text || ' ' || extract(epoch from d.at)::text, ',' order by d.xid, d.at), '')) into ver
    from public.search_data_change d;
  select c.payload into out_ from public.search_term_cache c where c.key = ck and c.version = ver and c.refreshed_at > now() - interval '6 hours';
  if found then return out_; end if;

  for g in select value from jsonb_array_elements(p_groups) loop
    ko_ := nullif(g->>'ko', '');
    en_ := nullif(g->>'en', '');
    ks  := case when jsonb_typeof(g->'k') = 'array' then array(select left(jsonb_array_elements_text(g->'k'), 120) limit 8) else '{}' end;
    one := concat_ws(' or ',
      case when ko_ is not null and not en then format('f.finding_text_ko ~* %L', ko_) end,
      case when coalesce(en_, case when en then ko_ end) is not null then format('f.finding_text ~* %L', coalesce(en_, ko_)) end,
      case when ko_ is not null and not en then format('(f.agency = ''MFDS'' and f.finding_text ~* %L)', ko_) end,
      case when cardinality(ks) > 0 then format('f.finding_id in (select c.finding_id from public.finding_clause c where c.confidence >= 0.7 and (c.citation_key = any(%1$L::text[]) or c.citation_key || c.citation_paragraph = any(%1$L::text[])))', ks) end);
    if one = '' then raise exception 'groups' using errcode = '22023'; end if;
    hit := hit || ' and (' || one || ')';
    if coalesce(en_, ko_) is not null then
      see := see || format(' and %s ~* %L', case when en then 'm.finding_text' else 'm.finding_text_ko' end, case when en then coalesce(en_, ko_) else coalesce(ko_, en_) end);
    end if;
  end loop;

  execute format($q$
    with m as materialized (
      select f.finding_id, f.source, f.document_type, f.agency, f.published_date, f.firm_name, f.firm_key,
             f.finding_text, f.finding_text_ko, f.evidence_url, f.document_id
        from public.findings f
       where f.scope_status = 'ok' and f.review_status <> 'rejected' and (f.finding_text_ko <> '' or f.finding_language = 'KO')
             %s %s
       order by f.published_date desc nulls last, f.finding_id limit 5000),
    t as (
      select m.* from m
       order by (m.finding_id is not null %s) desc, (%s and m.document_type = 'warning-letter'), m.published_date desc nulls last, m.finding_id limit 60)
    select jsonb_build_object(
      'n', (select count(*) from m),
      'list', coalesce((select jsonb_agg(jsonb_build_array(finding_id, source, document_type, agency, published_date, firm_name, firm_key)
                                         order by published_date desc nulls last, finding_id) from m), '[]'),
      'first', coalesce((select jsonb_agg(to_jsonb(t)) from t), '[]'))
  $q$, case when en then 'and f.original_is_english' else '' end, hit, see, (ng = 1)::text) into out_;

  -- 자료를 고치던 거래 안에서 부르면 저장하지 않는다 — 그 거래가 뒤에 더 고쳐도 판이 그대로라 낡은 답이 남는다.
  if pg_current_xact_id_if_assigned() is null then perform public.search_term_cache_put(ck, ver, out_); end if;
  return out_;
end $function$;

revoke execute on function public.search_term_rows(jsonb, text) from public, anon, authenticated;
grant execute on function public.search_term_rows(jsonb, text) to anon, authenticated, service_role;

-- ── 뜻이 다른 용어 연결 삭제 ──────────────────────────────────────────────────
-- 2026-12-28 에 저장된 55건을 모두 읽었다: Korea(나라 이름) 8 · seizure(발작) 32 · comparable(비슷한) 12 · of impurities(불순물의) 3.
-- 새로 이어지지 않게 하는 것은 kg_edges.py 의 EN_DENY 다 — 그 변경이 먼저 합쳐져 있어야 다시 생기지 않는다.
do $$
declare n integer;
begin
  delete from public.finding_term
   where (term_id, lower(surface)) in (('business-operator-recall', 'korea'), ('seizure-injunction', 'seizure'),
                                       ('comparability', 'comparable'), ('impurity-qualification', 'of impurities'));
  get diagnostics n = row_count;
  if n > 80 then raise exception '읽어 본 55건보다 훨씬 많다(%) — 새로 생긴 것을 읽고 나서 지운다', n; end if;
end $$;

commit;
notify pgrst, 'reload schema';
