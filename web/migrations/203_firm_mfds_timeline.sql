-- 203 업체 화면 '규제 이력'의 국내(식약처) 기록 — firm_mfds_timeline(p_firm_key) (2026-12-24 · 1단계)
--
-- 1단계 범위: 이미 열리는 업체 화면(공개 식약처 문서가 있는 곳)에 식약처 회수·행정처분·GMP 실사·GMP 적합판정을
-- 같은 '규제 이력' 목록의 줄로 싣는다. 적합판정만 있는 업체를 새로 여는 일(2단계)은 이 파일 범위 밖이다.
--
-- 가산 전용: 기존 표·함수를 바꾸지 않는다(함수 1개 + firm_alias 1행). 표(findings·raw_signals·mfds_gmp_cert·firm_event)는 닫힌 채
-- 두고 anon 은 이 함수 실행만 한다.
--
-- 싣는 기준:
--   문서(회수·처분·실사) : 화면 키의 findings(firm_key ∈ grm_firm_group_keys(키)) 가운데 **방문자가 읽을 수 있는 행만** —
--                          findings_public_read 정책과 같은 세 조건(scope ok · 반려 아님 · 국문 있음). 이 함수는
--                          security definer 라 정책을 거치지 않으므로 여기서 같은 조건을 건다.
--                          firm_event(178)의 식약처 행은 이 조건 없이 담겨 있어(2026-12-23 숨김 47행) 그 표를 읽지 않는다.
--   회수 제품명·사유      : 원천 raw_signals 의 구조화 칸 PRDUCT · RTRVL_RESN 그대로(공개 회수 1,065건 모두 있음).
--   품목 번호           : 원천 칸 ITEM_SEQ(숫자만). 화면이 품목 상세 링크('품목 정보')를 만든다. 공개 회수 1,065건 모두 있음.
--   처분 내용            : 원천 칸 ADM_DISPS_NAME 그대로(236건 모두 있음). 글머리('○'·'[1]')는 화면이 뗀다 — 저장값은 손대지 않는다.
--   적합판정            : mfds_gmp_cert 가운데 **오늘 기준 유효(valid_until >= current_date)** 한 것만, 유효기간 끝(사실)만 싣는다.
--                          원천에는 판정일이 없다. firm_event 의 추정 판정일(judged_est = 유효기간 끝 − 3년 + 1일)은
--                          미래 날짜가 5건 나오고(최대 2027-02-22) 실사일과 맞는 경우가 드물어 **쓰지 않는다**.
--                          업체 연결은 화면 문서 업체명의 사건 키(grm_firm_event_key) = 적합판정 업체명의 사건 키일 때만.
-- 업체 연결 점검(2026-12-23, 사업자번호 BIZRNO 대조): 이름 키가 실제 사업자번호가 다른 두 회사를 한 화면에 묶는 경우 0.
--   같은 키에 화면 키가 둘로 갈린 경우 1곳('(주)삼현제약' / '주식회사삼현제약' — 사업자번호 같음, 문서가 두 화면으로 나뉜다).
--   → 이 파일 끝에서 firm_alias 1행으로 묶는다(정본 '주식회사삼현제약' 문서 7 · 별칭 '(주)삼현제약' 문서 1, 관심 업체 0).
--     firm_key 는 바꾸지 않으므로 주소·관심 업체는 그대로 유효하다. 정적 업체 페이지 이동은 grm_findings.FIRM_KEY_ALIASES(화면 PR).
-- 2026-12-24 재점검(적용 전 읽기): 대상 519곳(12-23 516 + 일일 수집 3). 실제 사업자번호가 둘인 화면 1곳 = 동아제약(주)
--   (회수 1건의 번호가 적합판정과 다르나 실사 주소가 적합판정 공장과 같아 같은 회사로 둔다 — 12-23 확정). 공개 응답 칸
--   (제품명·사유·처분·국/영문·공장 주소)에 사업자번호 꼴 숫자 0. 운영·main 모두 202 까지인 위에 바로 잇는다(105·142·178 과 기존 표만 쓴다).
--   이름은 다르고 사업자번호가 같은 적합판정 1건(부광유니파마 → 한국유니온제약, 같은 공장)은 싣지 않는다(이름 키만 쓴다).
-- 영문 화면은 text_en(finding_text)만 쓴다. 제품명·처분명은 원천이 국문뿐이라 영문에서는 싣지 않는다(화면 몫).
--
-- 성능: 2026-12-24 문서가 가장 많은 (주)현진제약(문서 50) 31ms, 12-23 미래바이오제약(주)(문서 49 · 적합판정 1) 37ms. findings firm_key 색인 + 적합판정 576행 순차.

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
               -- 화면 문서(findings_firm_profile.documents[].raw_signal_id)와 같은 값 — 화면이 같은 문서를 두 번 그리지 않게.
               'ref', e.ref,
               'product', nullif(btrim(e.j ->> 'PRDUCT'), ''),
               'reason', nullif(btrim(e.j ->> 'RTRVL_RESN'), ''),
               -- 품목 상세(nedrug getItemDetail?itemSeq=) 링크용. 숫자만 싣고, 없으면 null(화면은 이름만 둔다).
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

-- 권한 — revoke 가 grant 보다 먼저. public 만 revoke 하면 anon 의 EXECUTE 가 남는다(046 사례) → 셋 다 명시.
revoke all on function public.firm_mfds_timeline(text) from public, anon, authenticated;
grant execute on function public.firm_mfds_timeline(text) to anon, authenticated;

-- 삼현제약 두 표기를 한 화면으로(사업자번호 같음, 2026-12-23 대조). 정본은 문서가 많은 쪽.
insert into public.firm_alias (alias_key, canonical_key) values
  ('(주)삼현제약', '주식회사삼현제약')
on conflict (alias_key) do nothing;
