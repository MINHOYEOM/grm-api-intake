-- 212 되돌리기 (운영 적용 뒤 문제가 생겼을 때만, 적용 담당이 실행한다)
-- 모아 둔 검색어도 함께 지워진다. 화면은 함수가 없으면 조용히 실패하고 검색은 그대로 된다.

begin;

select cron.unschedule('grm-search-term-purge')
 where exists (select 1 from cron.job where jobname = 'grm-search-term-purge');
drop function if exists public.search_term_purge();
drop function if exists public.search_term_report(integer);
drop function if exists public.search_term_bump(text, text, integer, text);
drop table if exists public.search_term_daily;

commit;
