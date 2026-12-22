-- ============================================================================
-- 200_findings_wl_scope_main_body.sql — 경고서한 공개 범위 판정이 '판정 구간'만 읽게 한다
--
-- ★적용은 사람이 한다. 순서: 이 파일 적용 → 머리말 저장 코드 머지. 거꾸로면 그 사이 들어온 편지가 머리말로 판정된다.
-- ★왜: 수집기가 `wl_body_full` 앞에 머리말(검토한 웹사이트·업체 소재지·제품 종류)까지 저장하게 된다. 지금 트리거는
--   그 전문을 통째로 분류 함수에 넣으므로, 머리말의 'drug product' 한 마디가 기기·식품 서한을 ok(공개)로 뒤집는다.
--   실측(2026-12-23): 실제 머리말 8개를 저장본 1,446건 앞에 붙이면 6개가 non_pharma 58건을 전부 ok 로 바꾼다.
-- ★무엇: 033(C) 트리거 함수에서 **WL 본문을 고르는 부분만** 바꾼다. 분류 함수(182)·483 경로·트리거 배선은 그대로다.
--     wl_body_main_start  판정 구간 시작(0부터, 코드포인트) → substr 는 1부터라 +1
--     wl_body_main_skip   [시작, 끝) 건너뛸 도입구 — 있으면 앞뒤를 공백 하나로 잇는다
--   파이썬 `wl_body_text.main_body` 와 같은 규칙이다. PG text 와 파이썬 str 은 둘 다 코드포인트로 센다.
-- ★불변: 두 칸이 없는 행은 지금과 같은 글을 읽는다. 값이 이상하면(문자열·소수·음수·범위 밖) 버리고 전문을 읽으며
--   어떤 값에도 예외를 내지 않는다(수집을 막지 않는다). 저장된 행은 고치지 않는다 — 앞으로 INSERT 되는 행에만 듣는다.
-- ★적용 전 확인: 운영 함수의 md5(prosrc) = ef681b68d82a5326da30dd1140c8d8cd (2026-12-23 실측).
--   다르면 그 사이 누가 함수를 바꾼 것이다 — 적용하지 말고 차이부터 본다.
-- ★적용 뒤 확인: docs/findings_wl_scope_200_verify.sql (새 지문 + 되돌려지는 가짜 행 검사).
-- ★되돌리기: docs/findings_wl_scope_200_rollback.sql (적용 전 운영 정의 전문 · 지문까지 돌아온다).
--   033(C) 의 함수 정의를 다시 실행해도 동작은 같다. 다만 033 에는 주석이 있어 지문은 달라진다.
-- ============================================================================
create or replace function public.grm_findings_scope_status_trigger()
returns trigger
language plpgsql
set search_path = public
as $$
declare
  v_raw jsonb;
  v_est_type text;
  v_doc_text text;
  v_full text;
  v_start integer := 0;
  v_cut integer;
  v_resume integer;
begin
  if new.source = 'FDA 483' then
    select rs.raw_json::jsonb
      into v_raw
    from public.raw_signals rs
    where rs.raw_signal_id = new.raw_signal_id;

    if v_raw is null then
      -- raw_signal 이 같은 트랜잭션 내에서 아직 보이지 않는 등 방어적 예외 상황 —
      -- 명시된 기본값 'ok' 로 둔다(오탐으로 신규 데이터를 숨기지 않는 안전 측 기본값).
      new.scope_status := 'ok';
    else
      v_est_type := coalesce(nullif(trim(v_raw ->> 'establishment_type'), ''), '');

      -- jsonb_typeof 가드: 배열이 아닌 값이 들어와도 트리거가 절대 죽지 않게 한다
      -- (수집 파이프라인 전체를 막는 사고 방지 — 최악의 경우 본문 없이 판정한다).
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
        v_doc_text := new.finding_text;   -- 관찰 배열이 없으면 최소한 본 행으로 판정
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
      new.scope_status := 'ok';   -- 방어적 기본값(안전측 — 신규 숨김 방지)
    else
      -- [200 판정 구간 시작] tests/test_wl_scope_main_body_200.py 가 이 블록을 그대로 검사한다.
      v_full := coalesce(v_raw ->> 'wl_body_full', '');
      if (v_raw -> 'wl_body_main_start')::text ~ '^[0-9]{1,9}$' then
        v_start := (v_raw ->> 'wl_body_main_start')::integer;
        if v_start >= length(v_full) then
          v_start := 0;
        end if;
      end if;
      v_doc_text := substr(v_full, v_start + 1);
      if (v_raw -> 'wl_body_main_skip')::text ~ '^\[[0-9]{1,9}, [0-9]{1,9}\]$' then
        v_cut := (v_raw -> 'wl_body_main_skip' ->> 0)::integer;
        v_resume := (v_raw -> 'wl_body_main_skip' ->> 1)::integer;
        if v_start < v_cut and v_cut < v_resume and v_resume < length(v_full) then
          v_doc_text := btrim(substr(v_full, v_start + 1, v_cut - v_start), E' \t\n\r')
                        || ' ' || substr(v_full, v_resume + 1);
        end if;
      end if;
      v_doc_text := coalesce(nullif(v_doc_text, ''), v_raw ->> 'wl_body_excerpt', '');
      -- [200 판정 구간 끝]
      if coalesce(v_doc_text, '') = '' then
        v_doc_text := new.finding_text;   -- 본문 없으면 최소한 본 행으로 판정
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
$$;
