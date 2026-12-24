-- 204 되돌리기 (운영 적용 뒤 문제가 생겼을 때만, 적용 담당이 실행한다)
--
-- 204 는 firm_mfds_timeline(text) 의 certs 조건 한 곳만 넓혔다. 되돌리기는 적용 직전 운영 본문
-- (2026-12-24 prosrc 그대로 — 203 적용분, 본문 안 주석 없음)으로 다시 덮는다. 권한은 create or replace 가 그대로 둔다.
-- 이 폴더(web/migrations/rollback/)는 번호 마이그레이션 glob(web/migrations/*.sql) 밖이다.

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
      from public.mfds_gmp_cert c
     where c.valid_until >= current_date
       and public.grm_firm_event_key(c.firm_name) in (select ek from names)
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
