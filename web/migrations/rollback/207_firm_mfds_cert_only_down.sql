-- 207 되돌리기 (운영 적용 뒤 문제가 생겼을 때만, 적용 담당이 실행한다)
--
-- 함수 셋을 지우고, 207 이 넣은 연결 규칙 1건과 그 규칙으로 이은 행의 연결을 푼다. 원천 행은 지우지 않는다.
-- 화면(firm.js)은 이 함수들이 없으면 종전대로 돈다 — 화면을 먼저 되돌릴 필요는 없다.
-- 이 폴더(web/migrations/rollback/)는 번호 마이그레이션 glob(web/migrations/*.sql) 밖이다.

begin;

drop function if exists public.mfds_cert_firm_search(text, integer);
drop function if exists public.firm_mfds_cert_only(text);
drop function if exists public.grm_mfds_cert_only_rows();

delete from public.mfds_gmp_cert_link_rule
 where cert_firm_name = '에스케이바이오텍(주)' and firm_key = 'sk biotek (sejong plant)'
   and method = 'english_name_and_site';

update public.mfds_gmp_cert
   set firm_key = null, link_method = null, link_confidence = null, linked_at = null
 where firm_name = '에스케이바이오텍(주)' and firm_key = 'sk biotek (sejong plant)'
   and link_method = 'english_name_and_site';

commit;
