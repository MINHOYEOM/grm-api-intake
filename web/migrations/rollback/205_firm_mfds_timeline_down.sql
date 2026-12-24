-- 205 되돌리기 (운영 적용 뒤 문제가 생겼을 때만, 적용 담당이 실행한다)
--
-- 205 는 가산 전용이라 되돌릴 것은 둘뿐이다:
--   1) 함수 firm_mfds_timeline(text) — 지운다. 화면(firm.js)은 이 함수가 없거나 실패하면 국내 기록 칸을
--      그리지 않고 기존 해외 이력만 보이게 되어 있다(화면 PR). 화면 PR 을 먼저 되돌릴 필요는 없다.
--   2) firm_alias 1행 ('(주)삼현제약' → '주식회사삼현제약') — 지운다. firm_key 는 205 가 바꾸지 않았으므로
--      두 화면이 다시 따로 열릴 뿐 잃는 데이터는 없다.
-- 다른 표·함수·권한은 205 가 건드리지 않았다.
--
-- 이 폴더(web/migrations/rollback/)는 번호 마이그레이션 glob(web/migrations/*.sql) 밖이다.

begin;

drop function if exists public.firm_mfds_timeline(text);

delete from public.firm_alias
 where alias_key = '(주)삼현제약' and canonical_key = '주식회사삼현제약';

commit;
