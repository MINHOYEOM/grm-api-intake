-- MHRA 비준수 성명서 원문 걷기 (2026-12-29 준비 · ★적용 안 함 · 대표 승인 뒤에만)
-- 순서(어기면 안 된다):
--   (migration 없음 — 보관은 이미 있는 비공개 표 axis_fix_backup(RLS·anon/authenticated 권한 없음)을 쓴다)
--   1) 이 파일의 [1] 보관 — 원문 8행(영문·국문 2칸씩 16줄)을 axis_fix_backup 에 복사하고 16줄인지 확인
--   2) translations/outbox/2026-12-29-m-mhra-summary.json 을 일일 번역 반영(apply)으로 적용 — 8행의 영문·국문을 요약으로 교체
--      (finding_text 의 md5 가 준비 때와 같을 때만 쓴다 = 이미 바뀐 행·다른 글은 건드리지 않는다)
--   3) 이 파일의 [3] 캐시 정리 — 옛 원문이 든 검색·유사 사례 캐시를 비운다
-- 되돌리기: rollback.sql
-- 운영 DB 에 쓰는 것은 이 파일과 outbox 반영뿐이다. 공개 RPC·정책은 바꾸지 않는다.

-- [1] 보관 ---------------------------------------------------------------------------------------
begin;
set local statement_timeout='30s';
set local lock_timeout='5s';

insert into public.axis_fix_backup (table_name, row_key, column_name, old_value, new_value, reason)
select 'findings', f.finding_id, c.col,
       case c.col when 'finding_text' then f.finding_text else f.finding_text_ko end,
       null,
       'mhra_summary_1229: MHRA 이용 조건(cms.mhra.gov.uk/terms-and-conditions §3.1.3) — 공개 자리에서 원문 걷기'
  from public.findings f
 cross join (values ('finding_text'), ('finding_text_ko')) as c(col)
 where f.source = 'MHRA GMP NCR'
   and not exists (select 1 from public.axis_fix_backup b
                    where b.table_name = 'findings' and b.row_key = f.finding_id
                      and b.column_name = c.col and b.reason like 'mhra_summary_1229:%');

-- 확인: 16 이어야 한다(다르면 commit 하지 말고 rollback).
select count(*) as archived from public.axis_fix_backup where reason like 'mhra_summary_1229:%';
commit;

-- [3] 캐시 정리 (outbox 반영 뒤) -------------------------------------------------------------------
-- 유사 사례 캐시: 대상 목록을 payload 에서 다시 뽑는 표라 지워도 다음 갱신(20분 주기)이 새로 채운다.
-- 검색 캐시: 행 자체가 갱신 대상 목록이라 지우지 않고 그 행만 지금 다시 계산한다.
begin;
set local statement_timeout='120s';
set local lock_timeout='5s';

delete from public.findings_similar_cache
 where payload::text ~ 'finding-(c0c26537|82f8abca|70d914b5|4c43d318|1100d854|404d1018|56aacd88|e2803691)';

select public.findings_search_cache_refresh_row(args)
  from public.findings_search_cache
 where payload::text ~ 'finding-(c0c26537|82f8abca|70d914b5|4c43d318|1100d854|404d1018|56aacd88|e2803691)';
commit;

-- 확인: 둘 다 0 이어야 한다(요약 글에는 옛 원문 문장이 없다).
-- select count(*) from public.findings_similar_cache where payload::text like '%Statement of Non Compliance does not include%';
-- select count(*) from public.findings_search_cache  where payload::text like '%Statement of Non Compliance does not include%';
