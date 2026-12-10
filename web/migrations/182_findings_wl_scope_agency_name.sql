-- ============================================================================
-- 182_findings_wl_scope_agency_name.sql — WL scope ② 비제약 대조에서 **기관명·법률명** 제외
--
-- ※ 이 파일이 081 의 `grm_classify_wl_scope` 를 create or replace 로 supersede 한다
--   (033→051→081 관례). 시그니처(3-인자) 불변 → 033(C) 트리거 재배선 없음.
--   ⓪(기기 QSR)·⓪′(BIMO 기기 임상)·①(제약 허용)·③(기본) 은 **한 글자도 바꾸지 않는다.**
--
-- ★배경(2026-12-10, docs/findings_wl_reextract_dupes_2026-12-10.md "할 일 B"):
--   Ivermectin24h.com WL(처방 없이 전문의약품 판매, 301(k))의 새 행이 non_pharma 로 들어갔다.
--   ① 에 걸릴 말('drug product' 등)이 없었고, ② 의 `\yfood\y` 가 서한마다 찍히는 발신 기관명
--   "U.S. **Food** and Drug Administration" 에 걸렸다. 같은 구조로 법률명
--   "Federal **Food**, Drug, and **Cosmetic** Act" 도 ② 의 `\yfood\y`·`cosmetic` 에 걸린다.
--   기관명·법률명은 모든 FDA 서한에 있으므로 '비제약' 근거가 될 수 없다.
--
-- ★설계 = ② 를 볼 때만 본문·상호에서 아래 이름을 공백으로 바꾼 뒤 대조한다(⓪·⓪′·① 입력은 그대로):
--     Food and Drug Administration · Commissioner of Food and Drugs ·
--     (Federal) Food, Drug(s), and Cosmetic(s) Act
--   진짜 식품·화장품 서한은 제품·업종 말(food·cosmetic·dairy·juice …)이 본문에 따로 있으므로 그대로 걸린다.
--   CFSAN 등 식품 소관 부서명은 빼지 않는다(식품 서한의 근거일 수 있다 — 범위를 넓히지 않는다).
--
-- ★불변식: 삭제가 아니라 플래그(scope_status) — 되돌릴 수 있다. 483 분류 불변.
--   superseded(166) 행은 재계산하지 않는다(되살리면 옛 덩어리가 다시 공개된다 — tests/test_findings_superseded.py).
--   사람이 직접 정한 값(종전 규칙 결과와 다른 행)도 덮지 않는다: **종전 규칙 결과 그대로인 행만** 새 규칙 값으로 바꾼다.
--
-- 실측 dry-run(2026-12-10, 운영 DB 읽기만 — 아래 (B) 와 같은 식을 SELECT 로 계산):
--   규칙 변경으로 판정이 바뀌는 WL 행 = 4 (전부 non_pharma → ok).
--     · Amgen Inc.(document 0f446242e39b) 2행 — 현재 non_pharma · **rejected** → (B) 로 ok 가 된다. 반려라 공개 변화 없음.
--     · Ivermectin24h.com(a2641f9f1ae0) 2행 — 이미 ok(12-10 수동 수정) → (B) 가 건드리지 않음(변화 없음).
--   공개 화면 변화 = 0행. 앞으로 들어오는 행(insert 트리거)에만 실효가 있다.
--   참고: 후보 3건(Glicerinas·Media Networks·Hirudin, non_pharma)은 **지금 규칙(081)으로도 ok** 로 나와
--   이 규칙과 무관하다(넣을 때의 본문이 달랐던 것으로 보임). (B) 는 종전 규칙 결과와 다른 행을 덮지 않으므로
--   이 3건도 그대로 둔다 — 사람 확인 후 docs/findings_scope_fix_2026-12-10.sql 방식으로 따로 정한다.
-- ============================================================================

-- 호출자는 이 파일 전체를 한 트랜잭션·한 세션으로 실행한다(094 와 같은 임시표 방식).
-- (A0) 종전 규칙(081) 판정을 먼저 적어 둔다 — (B) 에서 "종전 규칙 결과 그대로인 행"만 고르기 위해.
create temporary table _wl182_before as
with wl_doc as (
  select distinct f.raw_signal_id,
    coalesce(nullif(rs.raw_json::jsonb ->> 'wl_body_full', ''),
             rs.raw_json::jsonb ->> 'wl_body_excerpt', '') as body
  from public.findings f
  join public.raw_signals rs on rs.raw_signal_id = f.raw_signal_id
  where f.source = 'FDA Warning Letter'
)
select f.finding_id,
  public.grm_classify_wl_scope(
    length(f.finding_text),
    coalesce(nullif(d.body, ''), f.finding_text),
    coalesce(f.firm_name, '')
  ) as old_scope
from public.findings f
join wl_doc d on d.raw_signal_id = f.raw_signal_id
where f.source = 'FDA Warning Letter'
  and f.scope_status <> 'superseded';

create or replace function public.grm_classify_wl_scope(
  p_len integer,
  p_doc_text text,
  p_firm text
)
returns text
language sql
immutable
set search_path = public
as $$
  select case
    -- ⓪ [051] 명백한 기기 + 의약품 특정 근거 전무 → non_pharma. ① 보다 **먼저** 본다.
    when coalesce(p_doc_text, '') ~*
           '(21 CFR ?820|\y820\.[0-9]|section 201\(h\)|21 U\.?S\.?C\.? ?§? ?321\(h\))'
     and coalesce(p_doc_text, '') !~*
           '(21 CFR ?21[01]\.|drug product|drug substance|active pharmaceutical|\yAPI\y|section 503\(b\)|section 503A|compounding pharmac|\yNDC\y|new animal drug)'
      then case when coalesce(p_len, 0) < 30 then 'fragment' else 'non_pharma' end
    -- ⓪′ [081] BIMO 기기 임상(21 CFR 812 / investigational device) + 약물 임상·의약품 특정 근거
    --    전무 → non_pharma. ① 보다 **먼저** 본다 — CBER 기관명의 "Biologics" 가 ① 에 걸리기 전에.
    when coalesce(p_doc_text, '') ~*
           '(21 CFR ?812\.|\y812\.[0-9]|investigational device)'
     and coalesce(p_doc_text, '') !~*
           '(21 CFR ?312\.|\y312\.[0-9]|investigational (new )?drug|21 CFR ?21[01]\.|drug product|drug substance|active pharmaceutical|\yAPI\y|\yNDC\y)'
      then case when coalesce(p_len, 0) < 30 then 'fragment' else 'non_pharma' end
    -- ① 제약/의약품/생물의약품/미승인drug 신호가 하나라도 → ok (비대칭 안전 — 483 ③과 동형).
    --    OTC·미승인 새 의약품(505/355)·생물의약품·임상 investigational drug 포함.
    when (coalesce(p_doc_text, '') || ' ' || coalesce(p_firm, '')) ~*
         '(drug product|drug substance|active pharmaceutical|\yAPI\y|21 CFR 21[0-2]|21[0-2]\.[0-9]|compound|\ysterile|aseptic|\yUSP\y|\yOTC\y|monograph|pharmaceutic|\yNDC\y|injectable|\ytablet|\ycapsule|homeopath|hand sanitizer|antiseptic|sunscreen|drug facts|\ybiolog|vaccine|\yplasma|heparin|active ingredient|dietary supplement|section 505|\y505\(|\y355\(|21 U\.?S\.?C\.? ?355|\ynew drug\y|unapproved.{0,4}drug|investigational drug)'
      then case when coalesce(p_len, 0) < 30 then 'fragment' else 'ok' end
    -- ② 제약 신호 전무 + 기기(21 CFR 820)/식품/화장품/IRB/임상시험자 신호만 → non_pharma
    --    (483 ②④ 비제약 버킷과 동형). [182] 기관명·법률명(FDA·FD&C Act)은 지우고 대조한다.
    when regexp_replace(
           coalesce(p_doc_text, '') || ' ' || coalesce(p_firm, ''),
           '((federal )?food,? drugs?,? (and|&) cosmetics? act|food and drug administration|commissioner of food and drugs)',
           ' ', 'gi') ~*
         '(21 CFR 820|\y820\.[0-9]|medical device|device master record|device history record|\yMDR\y|design history file|premarket|510\(k\)|\ydevice\y|cosmetic|shampoo|\ylotion|makeup|mascara|\yfood\y|dairy|\yjuice|seafood|\ycheese|pet food|animal food|tobacco|\yvape|clinical investigat|informed consent|\yIRB\y)'
      then 'non_pharma'
    -- ③ 신호 없음 → 안전측 기본 'ok'(30자 미만 추출 단편만 fragment). 483 ⑤와 동형.
    when coalesce(p_len, 0) < 30 then 'fragment'
    else 'ok'
  end;
$$;

comment on function public.grm_classify_wl_scope(integer, text, text) is
  'WL scope 분류(033 → 051 → 081 → 182). ⓪ 명백한 기기(21 CFR 820·201(h)) ∧ 의약품 특정 근거 전무 → '
  'non_pharma. ⓪′ BIMO 기기 임상(21 CFR 812·investigational device) ∧ 약물 임상(312)·의약품 근거 '
  '전무 → non_pharma. ① 제약 신호 → ok(미승인drug·OTC 정책 유지). ② 비제약 → non_pharma(182: '
  'FDA 기관명·FD&C Act 법률명은 지우고 대조). ③ 기본 ok.';

-- ============================================================================
-- (B) 소급 반영 — **종전 규칙 결과 그대로인 행**만 새 규칙 값으로(scope_status 만, 삭제 아님).
-- 033(B)·051(B)·081(B) 와 같은 본문 출처(wl_body_full → excerpt)·바뀌는 행만 UPDATE.
-- superseded 행 제외(166) · 사람이 정한 값(현재 값 ≠ 종전 규칙 결과)은 덮지 않는다.
-- ============================================================================
with wl_doc as (
  select distinct f.raw_signal_id,
    coalesce(nullif(rs.raw_json::jsonb ->> 'wl_body_full', ''),
             rs.raw_json::jsonb ->> 'wl_body_excerpt', '') as body
  from public.findings f
  join public.raw_signals rs on rs.raw_signal_id = f.raw_signal_id
  where f.source = 'FDA Warning Letter'
),
reclass as (
  select f.finding_id,
    public.grm_classify_wl_scope(
      length(f.finding_text),
      coalesce(nullif(d.body, ''), f.finding_text),
      coalesce(f.firm_name, '')
    ) as new_scope
  from public.findings f
  join wl_doc d on d.raw_signal_id = f.raw_signal_id
  where f.source = 'FDA Warning Letter'
    and f.scope_status <> 'superseded'
)
update public.findings f
set scope_status = r.new_scope
from reclass r
join pg_temp._wl182_before b on b.finding_id = r.finding_id
where r.finding_id = f.finding_id
  and f.scope_status <> 'superseded'
  and f.scope_status = b.old_scope
  and f.scope_status is distinct from r.new_scope;
-- 기대(12-10 dry): UPDATE 2 (Amgen rejected 2행 non_pharma → ok).

drop table pg_temp._wl182_before;

-- 검증(사람 실행용):
-- 1) 기관명만 걸리던 서한이 ok:
--    select finding_id, review_status, scope_status from public.findings where document_id in ('a2641f9f1ae0','0f446242e39b');
-- 2) 진짜 식품·화장품 서한은 그대로 non_pharma(분포가 Amgen 2행만큼만 줄어야 한다):
--    select scope_status, count(*) from public.findings where source='FDA Warning Letter' group by 1;
-- 3) superseded 그대로: select count(*) from public.findings where scope_status='superseded';  -- 적용 전과 같음
-- 4) 공개 게이트: set role anon; select count(*) from public.findings where scope_status<>'ok'; -- 0
-- 되돌리기: 081 의 함수 정의를 다시 실행하고, 위 (B) 로 바뀐 2행을 non_pharma 로 되돌린다
--   (update public.findings set scope_status='non_pharma' where document_id='0f446242e39b' and review_status='rejected' and scope_status='ok';).
