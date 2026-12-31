-- 219 되돌리기 (적용 담당이 실행한다). 원천 표는 219 가 바꾸지 않았고, 화면은 이 함수가 없으면(404) 종전 그대로다.
drop function if exists public.firm_site_records(text[]);
drop function if exists public.grm_apply_firm_site_links(jsonb, boolean);
drop function if exists public.grm_firm_site_inputs(text, text, integer);
drop table if exists public.firm_site_link;
