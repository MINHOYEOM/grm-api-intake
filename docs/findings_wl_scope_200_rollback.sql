-- migration 200 되돌리기 — 적용 전 운영 정의 전문(2026-12-23 pg_get_functiondef 그대로). 실행은 사람이 한다.
-- 실행 뒤 md5(prosrc) = ef681b68d82a5326da30dd1140c8d8cd 여야 한다. 확인: docs/findings_wl_scope_200_verify.sql ①
-- 머리말 저장 코드가 머지된 뒤라면 이 파일만 되돌리지 말 것 — 새 편지의 공개 범위가 머리말로 판정된다(코드도 함께 되돌린다).
CREATE OR REPLACE FUNCTION public.grm_findings_scope_status_trigger()
 RETURNS trigger
 LANGUAGE plpgsql
 SET search_path TO 'public'
AS $function$
declare
  v_raw jsonb;
  v_est_type text;
  v_doc_text text;
begin
  if new.source = 'FDA 483' then
    select rs.raw_json::jsonb
      into v_raw
    from public.raw_signals rs
    where rs.raw_signal_id = new.raw_signal_id;

    if v_raw is null then
      new.scope_status := 'ok';
    else
      v_est_type := coalesce(nullif(trim(v_raw ->> 'establishment_type'), ''), '');

      select coalesce(
               string_agg(
                 coalesce(obs ->> 'deficiency', '') || ' ' || coalesce(obs ->> 'detail', ''),
                 ' '
               ),
               ''
             )
        into v_doc_text
      from jsonb_array_elements(
             case
               when jsonb_typeof(v_raw -> 'fda_483_observations') = 'array'
                 then v_raw -> 'fda_483_observations'
               else '[]'::jsonb
             end
           ) as obs;

      if coalesce(v_doc_text, '') = '' then
        v_doc_text := new.finding_text;
      end if;

      new.scope_status := public.grm_classify_483_scope(
        v_est_type,
        length(new.finding_text),
        v_doc_text,
        coalesce(new.firm_name, '')
      );
    end if;
  elsif new.source = 'FDA Warning Letter' then
    select rs.raw_json::jsonb
      into v_raw
    from public.raw_signals rs
    where rs.raw_signal_id = new.raw_signal_id;

    if v_raw is null then
      new.scope_status := 'ok';
    else
      v_doc_text := coalesce(
        nullif(v_raw ->> 'wl_body_full', ''),
        v_raw ->> 'wl_body_excerpt',
        ''
      );
      if coalesce(v_doc_text, '') = '' then
        v_doc_text := new.finding_text;
      end if;

      new.scope_status := public.grm_classify_wl_scope(
        length(new.finding_text),
        v_doc_text,
        coalesce(new.firm_name, '')
      );
    end if;
  end if;

  return new;
end;
$function$;
