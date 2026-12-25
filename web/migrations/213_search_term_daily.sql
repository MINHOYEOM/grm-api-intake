-- 213: 사이트 안 검색어를 날짜별 합계로 모은다 — 무엇을 찾는지, 못 찾은 말이 무엇인지 보려고.
-- 212 는 #2468 몫. Additive only — 기존 표·보기·함수는 바꾸지 않는다.
--
-- ★저장하는 것: 날짜(KST) · 언어 · 검색어 · 찾은 횟수 · 결과를 누른 횟수 · 결과 건수(그날 마지막 값). 이것뿐이다.
-- ★저장하지 않는 것: 계정 · 메일 · IP · 방문자 번호 · 브라우저 · 시각 · 어느 화면에서 왔는지.
--   한 사람의 검색 두 개를 서로 이어 볼 수 있는 값이 없다. updated_at 도 일부러 두지 않았다.
-- ★버리는 검색어(예외도 기록도 없이 그냥 끝낸다): 2자 미만 · 100자 초과 · 허용 글자 밖(@ 포함) · 인터넷 주소 꼴 ·
--   숫자 9개 이상이 이어지는 꼴(전화 · 주민 · 사업자 · 계좌 · 카드) · 1588-1234 꼴 · 900101-1 꼴.
--   화면(partials/search_log_js.html)이 같은 규칙으로 먼저 거르고 여기서 한 번 더 막는다.
--   사람 이름은 꼴로 알아볼 수 없다 — 그래서 읽기를 관리자로 막고 90일 뒤 지운다.
-- ★남용 방어(anon 이 부른다): 하루 새 검색어 1,000개 · 하루 합계 5,000회 · 한 검색어 하루 200회. 넘으면 버린다.
--   누름은 이미 있는 줄에만 더하고 찾은 횟수를 넘지 못한다.
-- ★봇: 화면이 운영자(grm-op) · 자동화 브라우저 · 스스로 밝힌 봇 · 미리보기 주소에서는 보내지 않는다(155 와 같은 문).
--   읽을 때는 139 가 봇 급증으로 판정한 날을 통째로 뺀다.
-- ★읽기: search_term_report 하나. 함수 안에서 private.is_admin() 을 본다(가입이 열려 있어 로그인 ≠ 관리자).
-- ★보관: 90일. 매일 00:20 KST 에 지운다(pg_cron).
--
-- 적용은 사람이 한다. 적용만으로는 아무것도 모이지 않는다 — 화면 스위치(render.py SEARCH_LOG_ENABLED)가 꺼져 있다.
-- 적용 후 확인:
--   select routine_name, grantee from information_schema.routine_privileges
--    where routine_name like 'search_term_%' order by 1, 2;   -- bump: anon·authenticated / report: authenticated / purge: 둘 다 없음
--   select jobname, schedule from cron.job where jobname = 'grm-search-term-purge';
-- 되돌리기: rollback/213_search_term_daily_down.sql

begin;

create table if not exists public.search_term_daily (
  snap_date date    not null,
  lang      text    not null check (lang in ('ko', 'en')),
  term      text    not null check (char_length(term) between 2 and 100),
  searches  integer not null default 0 check (searches >= 0),
  clicks    integer not null default 0 check (clicks >= 0),
  results   integer check (results >= 0),
  primary key (snap_date, lang, term),
  check (clicks <= searches)
);
comment on table public.search_term_daily is
  '213: 사이트 안 검색어의 날짜별 합계. 사람을 알아볼 값·시각 없음. 쓰기는 search_term_bump, 읽기는 search_term_report(관리자)뿐. 90일 보관.';

alter table public.search_term_daily enable row level security;
revoke all on public.search_term_daily from public, anon, authenticated;

create or replace function public.search_term_bump(
  p_term text, p_lang text, p_results integer, p_kind text)
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  d date := (now() at time zone 'Asia/Seoul')::date;
  l text := case when lower(coalesce(p_lang, '')) = 'en' then 'en' else 'ko' end;
  t text;
  day_terms integer;
  day_total bigint;
begin
  -- search = 찾음 · click = 앞서 보낸 검색의 결과를 누름 · both = 보내기 전에 눌러 한 번에 보냄
  if coalesce(p_kind, '') not in ('search', 'click', 'both') then
    raise exception 'search_term_bump: unknown kind';
  end if;
  if p_term is null or char_length(p_term) > 400 then return; end if;
  t := btrim(regexp_replace(lower(normalize(p_term, NFC)), '\s+', ' ', 'g'));
  if char_length(t) not between 2 and 100 then return; end if;
  if t !~ '^[a-z0-9가-힣ㄱ-ㅎㅏ-ㅣà-öø-ÿ .,:;()/&+%§·ㆍ''"‘’“”–—~_#*?!-]+$' then return; end if;
  if t ~ '(www\.|://|\.(com|net|org|kr|io|co|me|gov|eu|int)([^a-z0-9]|$))' then return; end if;
  if t ~ '([0-9][^a-z0-9가-힣]{0,3}){9}' then return; end if;
  if t ~ '(^|[^0-9])[0-9]{3,4}[-.][0-9]{4}([^0-9]|$)' then return; end if;
  if t ~ '[0-9]{6}-[1-8]' then return; end if;

  if p_kind = 'click' then
    update public.search_term_daily s set clicks = s.clicks + 1
     where s.snap_date = d and s.lang = l and s.term = t and s.clicks < s.searches;
    return;
  end if;

  select count(*), coalesce(sum(s.searches), 0) into day_terms, day_total
    from public.search_term_daily s where s.snap_date = d;
  if day_total >= 5000 then return; end if;
  if day_terms >= 1000 and not exists (
       select 1 from public.search_term_daily s where s.snap_date = d and s.lang = l and s.term = t) then
    return;
  end if;

  insert into public.search_term_daily as s (snap_date, lang, term, searches, clicks, results)
  values (d, l, t, 1, case when p_kind = 'both' then 1 else 0 end,
          case when p_results between 0 and 1000000 then p_results end)
  on conflict (snap_date, lang, term) do update
  set searches = s.searches + 1,
      clicks   = s.clicks + excluded.clicks,
      results  = coalesce(excluded.results, s.results)
  where s.searches < 200;
end;
$$;
revoke all on function public.search_term_bump(text, text, integer, text) from public, anon, authenticated;
grant execute on function public.search_term_bump(text, text, integer, text) to anon, authenticated;

create or replace function public.search_term_report(p_days integer default 30)
returns jsonb
language plpgsql
stable
security definer
set search_path = public
as $$
declare
  today  date := (now() at time zone 'Asia/Seoul')::date;
  since  date := today - (least(greatest(coalesce(p_days, 30), 1), 90) - 1);
begin
  if not coalesce(private.is_admin(), false) then
    raise exception 'search_term_report: admin only' using errcode = '42501';
  end if;
  return (
    with r as (
      select s.* from public.search_term_daily s
       where s.snap_date between since and today
         and not exists (select 1 from public.rum_anomaly_days a where a.snap_date = s.snap_date)),
    g as (
      select r.lang, r.term, sum(r.searches) as searches, sum(r.clicks) as clicks,
             (array_agg(r.results order by r.snap_date desc) filter (where r.results is not null))[1] as results
        from r group by r.lang, r.term),
    top as (select * from g order by searches desc, term, lang limit 100),
    zero as (select * from g where results = 0 order by searches desc, term, lang limit 100)
    select jsonb_build_object(
      'since', since, 'until', today,
      'searches', (select coalesce(sum(searches), 0) from g),
      'terms', (select count(*) from g),
      'top',  coalesce((select jsonb_agg(to_jsonb(top)  order by searches desc, term, lang) from top),  '[]'::jsonb),
      'zero', coalesce((select jsonb_agg(to_jsonb(zero) order by searches desc, term, lang) from zero), '[]'::jsonb)));
end;
$$;
revoke all on function public.search_term_report(integer) from public, anon, authenticated;
grant execute on function public.search_term_report(integer) to authenticated;

create or replace function public.search_term_purge()
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  n integer;
begin
  delete from public.search_term_daily
   where snap_date < (now() at time zone 'Asia/Seoul')::date - 89;   -- 오늘 포함 90일
  get diagnostics n = row_count;
  return n;
end;
$$;
revoke all on function public.search_term_purge() from public, anon, authenticated;

-- 00:20 KST = 15:20 UTC. 같은 이름으로 다시 부르면 시각만 갱신된다.
select cron.schedule('grm-search-term-purge', '20 15 * * *', 'select public.search_term_purge()');

commit;
