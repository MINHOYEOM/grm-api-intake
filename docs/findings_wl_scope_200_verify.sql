-- migration 200 확인 — 실행은 사람이 한다. 운영에 행을 남기지 않는다.

-- ① 지문. 적용 전 ef681b68d82a5326da30dd1140c8d8cd · 적용 뒤 03541593dbf720f6898580c8f08785be
select md5(prosrc) as fingerprint, case md5(prosrc)
         when 'ef681b68d82a5326da30dd1140c8d8cd' then '적용 전'
         when '03541593dbf720f6898580c8f08785be' then '적용됨'
         else '모르는 정의 — 멈추고 차이를 볼 것' end as state
from pg_proc where oid = 'public.grm_findings_scope_status_trigger()'::regprocedure;

-- ② 판정이 '판정 구간'만 보는가. 가짜 편지의 머리말에는 의약품 말, 판정 구간에는 기기 말을 넣었다.
--   성공해도 마지막 raise exception 으로 끝난다 — 그 예외가 넣은 행을 모두 되돌린다.
--   기대 문구(적용 뒤): CHECK200 PASS with_position=non_pharma without_position=ok (rolled back)
--   적용 전에 돌리면 with_position=ok 라 CHECK200 FAIL 이 나온다.
begin;
set local statement_timeout = '8s';
set local lock_timeout = '2s';
do $check$
declare
  v_lead text := 'Your website offers a drug product for sale. ';
  v_main text := 'Your medical device is adulterated under 21 CFR 820.';
  v_id text;
  v_scope text;
  v_with text;
  v_without text;
begin
  foreach v_id in array array['__check200_with__', '__check200_without__'] loop
    insert into public.raw_signals
      (schema_version, raw_signal_id, source, source_kind, document_id, title, raw_sha256, raw_json, row_json,
       extraction_status)
    values
      ('grm-raw-signal/v1', v_id, 'FDA Warning Letter', 'Warning Letter', v_id, 'check 200', repeat('0', 64),
       (jsonb_build_object('wl_body_full', v_lead || v_main)
        || case when v_id = '__check200_with__' then jsonb_build_object('wl_body_main_start', length(v_lead))
                else '{}'::jsonb end)::text,
       '{}', 'ok');
    insert into public.findings
      (schema_version, taxonomy_version, finding_id, raw_signal_id, source, agency, document_type, document_id,
       published_date, firm_name, category_code, category_label_ko, finding_text, evidence_level, evidence_url,
       extraction_method, confidence, review_status)
    values
      ('grm-finding/v1', 'grm-finding-taxonomy/v10', v_id, v_id, 'FDA Warning Letter', 'FDA', 'warning-letter', v_id,
       '2026-01-01', 'Check Firm', 'other_quality_system', 'check', 'Check row long enough to pass the length rule.', 'A',
       'https://example.invalid/', 'deterministic', 1, 'needs_review')
    returning scope_status into v_scope;
    if v_id = '__check200_with__' then v_with := v_scope; else v_without := v_scope; end if;
  end loop;
  raise exception 'CHECK200 % with_position=% without_position=% (rolled back)',
    case when v_with = 'non_pharma' and v_without = 'ok' then 'PASS' else 'FAIL' end, v_with, v_without;
end
$check$;
rollback;

-- ③ 남은 행이 없는가(0 이어야 한다).
select count(*) as leftovers from public.raw_signals where raw_signal_id like '\_\_check200\_%';
