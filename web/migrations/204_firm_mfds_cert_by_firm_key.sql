-- 204 업체 화면 국내 기록(firm_mfds_timeline) — 유효 GMP 적합판정을 업체 키로도 잇는다 (2026-12-24 · 초안)
--
-- 문제: 203 은 적합판정을 "그 업체 공개 식약처 문서의 업체명"(names)으로만 이었다. 그래서 공개 식약처 문서가 없는
--   업체는 mfds_gmp_cert 에 그 업체 키(firm_key)로 이어진 유효 적합판정이 있어도 0 을 돌려준다(운영 13건 · 10곳 —
--   반려 지적만 남은 5곳, FDA 483 만 있는 hugel, 이름 표기가 문서와 다른 4곳).
-- 고침: certs 조건 한 곳을 `이름 일치 OR c.firm_key = any(grm_firm_group_keys(키))` 로 넓힌다. OR 이라 지금 나오는
--   적합판정은 하나도 빠지거나 바뀌지 않는다(더해지기만 한다). 그 밖은 한 글자도 안 바꾼다 — 반환 shape·정렬·
--   시그니처·security definer·search_path·권한 그대로.
-- 순서: 205(업체 건수 함수 넷의 반려 거름)보다 먼저 적용한다 — 205 로 프로필이 비는 업체 중 적합판정이 있는 5곳이
--   화면에 남으려면 이것이 먼저 있어야 한다. 화면(firm.js 빈 프로필 처리) 배포가 둘보다 먼저다.
-- 시작점: 운영 현재 본문(2026-12-24 prosrc). 되돌리기: rollback/204_firm_mfds_cert_by_firm_key_down.sql.
-- 적용은 대표 승인 뒤. 번호는 올릴 때 main 최신 다음으로 다시 맞춘다.

begin;

create or replace function public.firm_mfds_timeline(p_firm_key text)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with k as (
    select case when char_length(btrim(coalesce(p_firm_key, ''))) between 1 and 200
                then btrim(p_firm_key) else '' end as key
  ),
  docs as (
    select f.raw_signal_id as ref,
           min(f.document_type) as dtype,
           min(f.document_id) as doc_id,
           min(f.published_date) as published_on,
           max(nullif(f.inspection_date, '')) as inspected_on,
           min(f.firm_name) as firm_name,
           string_agg(nullif(f.finding_text_ko, ''), E'\n' order by f.finding_id) as text_ko,
           string_agg(nullif(f.finding_text, ''), E'\n' order by f.finding_id) as text_en
      from public.findings f, k
     where k.key <> ''
       and f.firm_key = any(public.grm_firm_group_keys(k.key))
       and f.source = 'MFDS'
       and f.document_type in ('recall-quality', 'admin-action', 'gmp-inspection')
       and f.scope_status = 'ok' and f.review_status <> 'rejected'
       and (f.finding_text_ko <> '' or f.finding_language = 'KO')
       and f.raw_signal_id is not null
       and f.published_date ~ '^\d{4}-\d{2}-\d{2}$'
     group by f.raw_signal_id
  ),
  ev as (
    select d.*, r.raw_json::jsonb as j
      from docs d left join public.raw_signals r on r.raw_signal_id = d.ref
  ),
  names as (
    select distinct public.grm_firm_event_key(firm_name) as ek
      from docs where public.grm_firm_event_key(firm_name) <> ''
  ),
  certs as (
    select c.valid_until, c.product_kind, c.dosage_group, c.factory_addr
      from public.mfds_gmp_cert c, k
     where c.valid_until >= current_date
       and (public.grm_firm_event_key(c.firm_name) in (select ek from names)
            or (k.key <> '' and c.firm_key = any(public.grm_firm_group_keys(k.key))))
  )
  select jsonb_build_object(
    'firm_key', (select key from k),
    'events', coalesce((
      select jsonb_agg(jsonb_build_object(
               'kind', case e.dtype when 'recall-quality' then 'mfds_recall'
                                    when 'admin-action'   then 'mfds_admin_action'
                                    else 'mfds_gmp_inspection' end,
               'published_on', e.published_on,
               'inspected_on', case when e.inspected_on ~ '^\d{4}-\d{2}-\d{2}$' then e.inspected_on end,
               'doc_id', e.doc_id,
               'ref', e.ref,
               'product', nullif(btrim(e.j ->> 'PRDUCT'), ''),
               'reason', nullif(btrim(e.j ->> 'RTRVL_RESN'), ''),
               'item_seq', case when btrim(coalesce(e.j ->> 'ITEM_SEQ', '')) ~ '^\d{1,12}$' then btrim(e.j ->> 'ITEM_SEQ') end,
               'sanction', nullif(btrim(e.j ->> 'ADM_DISPS_NAME'), ''),
               'text_ko', e.text_ko,
               'text_en', e.text_en
             ) order by e.published_on desc, e.ref)
        from (select * from ev order by published_on desc limit 300) e
    ), '[]'::jsonb),
    'certs', coalesce((
      select jsonb_agg(jsonb_build_object(
               'valid_until', c.valid_until,
               'product_kind', nullif(c.product_kind, ''),
               'dosage_group', nullif(c.dosage_group, ''),
               'address', nullif(btrim(c.factory_addr), '')
             ) order by c.valid_until desc)
        from certs c
    ), '[]'::jsonb)
  );
$$;

commit;
