-- 213 되돌리기 (운영 적용 뒤 문제가 생겼을 때만, 적용 담당이 실행한다)
-- 함수만 지운다. 행은 바꾸지 않는다. 화면까지 되돌리려면 web/data/ncr_doc_notes.json 의 documents 를 비운다.
drop function if exists public.findings_ncr_documents();
