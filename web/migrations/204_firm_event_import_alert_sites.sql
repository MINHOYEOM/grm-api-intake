-- 204 업체 사건: 수입경보에 공장이 여러 번 오른 업체는 등재일마다 한 줄(2026-12-23).
--
-- 왜: 원장(import_alert_listing)은 (경보, 업체) 한 줄이라 firm_event 도 업체의 첫 등재일만 가졌다.
--     휴온스는 2026-04-03(제천 100번지)에 이어 2026-12-22 에 다른 공장(제천 137번지)이 올랐는데 두 번째가 업체 이력에 없었다.
--
-- 바꾸는 것: firm_event_source_v 의 수입경보 갈래만. 나머지 갈래는 192 와 글자까지 같다(tests/test_firm_event_sites.py 가 대조).
--   · 첫 등재 줄: event_id·날짜·detail 그대로.
--   · addresses 원소({address, published})의 게시일이 첫 등재일과 다르면 날짜마다 한 줄 추가. event_id 끝에 '|날짜', detail.sites = 그 날 오른 주소.
--   · active·delisted_on 은 업체 단위 값이다(FDA 원문도 공장별 해제일을 따로 주지 않는다).
--
-- 적용 순서: 원장 addresses 가 {address, published} 모양으로 바뀐 뒤(#2458 머지 후 첫 적재)라야 줄이 늘어난다.
--   그 전에 적용해도 안전하다(글자 목록이면 지금과 같은 결과).
-- 적용 뒤: select public.grm_refresh_firm_event(p_dry_run => true); 로 줄 수를 보고 실제 갱신(매일 22:30 UTC cron 도 돈다).
-- 되돌리기: 192 의 firm_event_source_v 정의를 다시 실행하고 grm_refresh_firm_event 를 돌린다.

begin;

create or replace view public.firm_event_source_v as
 WITH doc AS (
         SELECT f.raw_signal_id,
            f.source,
            min(COALESCE(f.issuing_office, f.document_type)) AS document_type,
            min(f.document_id) AS document_id,
            min(f.published_date) AS published_date,
            min(f.firm_name) AS firm_name,
            max(
                CASE
                    WHEN (f.fei ~ '^[0-9]{7,10}$'::text) THEN f.fei
                    ELSE NULL::text
                END) AS fei,
            max(
                CASE
                    WHEN (f.inspection_date ~ '^\d{4}-\d{2}-\d{2}$'::text) THEN f.inspection_date
                    ELSE NULL::text
                END) AS inspection_date,
            COALESCE(max(NULLIF(f.country_key, ''::text)), ''::text) AS country_key
           FROM findings f
          WHERE ((f.source = ANY (ARRAY['FDA 483'::text, 'FDA Warning Letter'::text, 'MFDS'::text])) AND (f.published_date ~ '^\d{4}-\d{2}-\d{2}$'::text))
          GROUP BY f.raw_signal_id, f.source
        )
 SELECT ('fda483|'::text || d.raw_signal_id) AS event_id,
    'fda_483'::text AS event_kind,
    (d.published_date)::date AS event_date,
    (d.inspection_date)::date AS occurred_on,
    'published'::text AS date_basis,
    d.raw_signal_id AS source_ref,
    d.document_id AS doc_id,
    d.firm_name,
    grm_firm_event_key(d.firm_name) AS firm_key,
    d.fei AS own_fei,
    d.country_key,
    ''::text AS city_key,
    NULL::text AS verdict,
    NULL::text AS center_group,
    '{}'::jsonb AS detail
   FROM doc d
  WHERE (d.source = 'FDA 483'::text)
UNION ALL
 SELECT ('fdawl|'::text || d.raw_signal_id) AS event_id,
    'fda_warning_letter'::text AS event_kind,
    (d.published_date)::date AS event_date,
    NULL::date AS occurred_on,
    'published'::text AS date_basis,
    d.raw_signal_id AS source_ref,
    d.document_id AS doc_id,
    d.firm_name,
    grm_firm_event_key(d.firm_name) AS firm_key,
    d.fei AS own_fei,
    d.country_key,
    ''::text AS city_key,
    NULL::text AS verdict,
    grm_wl_center_group(d.document_type) AS center_group,
    '{}'::jsonb AS detail
   FROM doc d
  WHERE (d.source = 'FDA Warning Letter'::text)
UNION ALL
 SELECT ('mfds|'::text || d.raw_signal_id) AS event_id,
        CASE d.document_type
            WHEN 'gmp-inspection'::text THEN 'mfds_gmp_inspection'::text
            WHEN 'admin-action'::text THEN 'mfds_admin_action'::text
            ELSE 'mfds_recall'::text
        END AS event_kind,
    (d.published_date)::date AS event_date,
    (d.inspection_date)::date AS occurred_on,
    'published'::text AS date_basis,
    d.raw_signal_id AS source_ref,
    d.document_id AS doc_id,
    d.firm_name,
    grm_firm_event_key(d.firm_name) AS firm_key,
    NULL::text AS own_fei,
    'KR'::text AS country_key,
    ''::text AS city_key,
    NULL::text AS verdict,
    NULL::text AS center_group,
    '{}'::jsonb AS detail
   FROM doc d
  WHERE ((d.source = 'MFDS'::text) AND (d.document_type = ANY (ARRAY['gmp-inspection'::text, 'admin-action'::text, 'recall-quality'::text])))
UNION ALL
 SELECT ('fdainsp|'::text || i.inspection_id) AS event_id,
    'fda_inspection'::text AS event_kind,
    i.inspection_end_date AS event_date,
    i.inspection_end_date AS occurred_on,
    'inspection_end'::text AS date_basis,
    i.inspection_id AS source_ref,
    NULL::text AS doc_id,
    i.legal_name AS firm_name,
    grm_firm_event_key(i.legal_name) AS firm_key,
        CASE
            WHEN (i.fei_number ~ '^[0-9]{7,10}$'::text) THEN i.fei_number
            ELSE NULL::text
        END AS own_fei,
    COALESCE(i.country_key, ''::text) AS country_key,
    regexp_replace(upper(COALESCE(i.city, ''::text)), '[^A-Z0-9]'::text, ''::text, 'g'::text) AS city_key,
    i.classification_code AS verdict,
    NULL::text AS center_group,
    jsonb_build_object('fiscal_year', i.fiscal_year) AS detail
   FROM fda_inspections i
  WHERE (i.inspection_end_date IS NOT NULL)
UNION ALL
 SELECT (((('ia|'::text || a.alert_no) || '|'::text) || a.firm_key) || s.id_suffix) AS event_id,
    'fda_import_alert'::text AS event_kind,
    s.event_date,
    NULL::date AS occurred_on,
        CASE
            WHEN (a.firm_published IS NOT NULL) THEN 'listed'::text
            ELSE 'first_seen'::text
        END AS date_basis,
    ((a.alert_no || '|'::text) || a.firm_key) AS source_ref,
    a.alert_no AS doc_id,
    a.firm_name,
    grm_firm_event_key(a.firm_name) AS firm_key,
    NULL::text AS own_fei,
    COALESCE(grm_normalize_country(a.country), ''::text) AS country_key,
    regexp_replace(upper(COALESCE(a.city, ''::text)), '[^A-Z0-9]'::text, ''::text, 'g'::text) AS city_key,
    NULL::text AS verdict,
    NULL::text AS center_group,
    (jsonb_build_object('alert_no', a.alert_no, 'active', a.active, 'delisted_on', a.delisted_on) || s.extra) AS detail
   FROM (import_alert_listing a
     CROSS JOIN LATERAL (
         -- 업체의 첫 등재: 지금까지의 한 줄(id·날짜·detail 그대로).
         SELECT ''::text AS id_suffix, COALESCE(a.firm_published, a.first_seen) AS event_date, '{}'::jsonb AS extra
         UNION ALL
         -- 뒤에 오른 다른 공장: 게시일마다 한 줄. 날짜 없는 옛 모양(글자 목록)은 줄을 만들지 않는다.
         SELECT ('|'::text || (e.v ->> 'published')), (e.v ->> 'published')::date,
                jsonb_build_object('sites', jsonb_agg(DISTINCT (e.v ->> 'address')))
           FROM jsonb_array_elements(CASE WHEN (jsonb_typeof(a.addresses) = 'array') THEN a.addresses ELSE '[]'::jsonb END) e(v)
          WHERE ((a.firm_published IS NOT NULL)
             AND (jsonb_typeof(e.v) = 'object')
             AND ((e.v ->> 'published') ~ '^\d{4}-\d{2}-\d{2}$')
             AND ((e.v ->> 'published') <> to_char(a.firm_published, 'YYYY-MM-DD')))
          GROUP BY (e.v ->> 'published')
     ) s)
UNION ALL
 SELECT ('mfdscert|'::text || c.cert_id) AS event_id,
    'mfds_gmp_cert'::text AS event_kind,
    (((c.valid_until - '3 years'::interval) + '1 day'::interval))::date AS event_date,
    NULL::date AS occurred_on,
    'judged_est'::text AS date_basis,
    c.cert_id AS source_ref,
    NULL::text AS doc_id,
    c.firm_name,
    grm_firm_event_key(c.firm_name) AS firm_key,
    NULL::text AS own_fei,
    'KR'::text AS country_key,
    ''::text AS city_key,
    NULL::text AS verdict,
    NULL::text AS center_group,
    jsonb_build_object('valid_until', c.valid_until) AS detail
   FROM mfds_gmp_cert c
  WHERE (c.valid_until IS NOT NULL);

commit;
