-- 214 EU·MHRA GMP 부적합 문서의 원문 칸 공개 읽기 — 화면에 기관이 적은 결함 개수("중대 2 · 주요 3")를 보이는 데 쓴다.
-- 가산만: 새 함수 하나. 표·행·정책·기존 함수 불변. 되돌리기 = rollback/214_findings_ncr_documents_down.sql
--
-- 왜: 이 문서들은 원문에 결함이 여러 건이라 적혀 있어도 화면은 "지적 1건"이다. 원문은 raw_signals 에만 있고 그 표는
--     anon 에 닫혀 있다. 문서 정본 갱신(findings_docs_refresh.py)은 anon 키만 쓰므로 읽을 길이 필요하다.
-- 공개 범위: 이미 사이트에 있는 문서(공개 지적이 1건 이상)만, 기관이 공개한 글 칸 셋과 나눌 자리만. 모든 칸이 지금도
--     그 문서의 지적 글로 공개돼 있다. MHRA 의 ncr_additional(제한사항)은 지금 화면에 없어 돌려주지 않는다.
-- 스위치: 적용 전에는 갱신이 404 를 받고 파일을 건드리지 않아 화면이 종전 그대로다. 적용 뒤 다음 갱신부터 개수가 보인다.
--
-- 확인(적용 뒤, 읽기만):
--   select count(*) from public.findings_ncr_documents();                                             -- 약 93
--   select has_function_privilege('anon', 'public.findings_ncr_documents()', 'EXECUTE');               -- true

create or replace function public.findings_ncr_documents()
returns table (document_id text, raw_signal_id text, source text,
               ncr_nature text, ncr_action text, ncr_additional text, ncr_items jsonb)
language sql
stable
security definer
set search_path = public, pg_temp
as $$
  select r.document_id, r.raw_signal_id, r.source,
         j.raw->>'ncr_nature', j.raw->>'ncr_action',
         case when r.source = 'EU GMP NCR (EudraGMDP)' then j.raw->>'ncr_additional' end,
         j.raw->'ncr_items'
    from public.raw_signals r
   cross join lateral (select r.raw_json::jsonb as raw) j
   where r.source in ('EU GMP NCR (EudraGMDP)', 'MHRA GMP NCR')
     and exists (select 1 from public.findings f
                  where f.raw_signal_id = r.raw_signal_id
                    and f.scope_status = 'ok' and f.review_status <> 'rejected'
                    and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
   order by r.document_id
$$;

comment on function public.findings_ncr_documents() is
  'EU·MHRA GMP 부적합 문서의 공개 원문 칸 — 공개 지적이 있는 문서만. 결함 개수 표시용. (214, 2026-12-25)';

revoke all on function public.findings_ncr_documents() from public, anon, authenticated;
grant execute on function public.findings_ncr_documents() to anon, authenticated, service_role;
