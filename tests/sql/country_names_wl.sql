\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 057 함수를 쓰는 저장된 계산 칸 위에 215 를 얹어
-- 함수 번호·권한·표 파일·이미 저장된 값이 그대로인지, 잠금이 없는지, 새 이름이 읽히는지 본다. 값은 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
end $$;

-- 057 의 함수(되돌리기 파일이 같은 본문이다)
\ir ../../web/migrations/rollback/215_country_names_wl_down.sql
revoke all on function public.grm_normalize_country(text) from public;
grant execute on function public.grm_normalize_country(text) to anon;

create table public.t (id int primary key, site_country text, note text,
  country_key text generated always as (public.grm_normalize_country(site_country)) stored);
insert into public.t (id, site_country) values (1, 'India'), (2, 'Honduras'), (3, ''), (4, 'Puerto Rico');

create temporary table before as
select p.oid as fn, p.proacl::text as acl, pg_relation_filenode('public.t') as node
  from pg_proc p where p.proname = 'grm_normalize_country';

begin;
\ir ../../web/migrations/215_country_names_wl.sql
do $$ begin
  if exists (select 1 from pg_locks where relation = 'public.t'::regclass and pid = pg_backend_pid()) then
    raise exception '표에 잠금이 걸렸다';
  end if;
end $$;
commit;

do $$
declare b record;
begin
  select * into b from before;
  if (select count(*) from pg_proc where proname = 'grm_normalize_country') <> 1
     or not exists (select 1 from pg_proc where oid = b.fn and proname = 'grm_normalize_country' and proacl::text = b.acl) then
    raise exception '함수 번호나 권한이 바뀌었다';
  end if;
  if pg_relation_filenode('public.t') <> b.node then raise exception '표가 다시 쓰였다'; end if;
  if (select string_agg(country_key, ',' order by id) from public.t) <> 'IN,,,' then
    raise exception '저장된 값이 저절로 바뀌었다';
  end if;
  if public.grm_normalize_country('HONDURAS') <> 'HN' or public.grm_normalize_country('Puerto Rico') <> 'PR'
     or public.grm_normalize_country('푸에르토리코') <> 'PR' or public.grm_normalize_country('Georgia') <> '' then
    raise exception '새 이름을 읽지 못했다';
  end if;
  update public.t set site_country = 'Honduras' where id = 3;
  if (select country_key from public.t where id = 3) <> 'HN' then raise exception '채운 행의 코드가 비었다'; end if;
end $$;

\ir ../../web/migrations/rollback/215_country_names_wl_down.sql
do $$ begin
  if public.grm_normalize_country('Honduras') <> '' or public.grm_normalize_country('India') <> 'IN' then
    raise exception '되돌리기가 안 됐다';
  end if;
end $$;
select 'country_names_wl OK' as result;
