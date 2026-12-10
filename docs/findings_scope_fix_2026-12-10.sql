-- 2026-12-10 범위 판정 수정 초안 — 대표 승인 전에는 실행하지 않는다 (DB 쓰기).
-- 근거: docs/findings_wl_reextract_dupes_2026-12-10.md "할 일 B".
-- 대상: Ivermectin24h.com WL(2022-02-25) 행 1건. 처방 없이 전문의약품 판매(FD&C Act 301(k)) — 의약품 범위.
--   grm_classify_wl_scope ② 의 \yfood\y 가 서명란 기관명 "Food and Drug Administration" 에 걸려 non_pharma 로 들어갔다.
--   같은 서한의 다른 행과 'without a prescription' WL 행 60건은 모두 ok.
-- scope 트리거(findings_scope_status_biu)는 insert 때만 돌아 이 UPDATE 를 덮지 않는다.
-- 적용 효과: 이 행이 검색 화면 공개 대상이 된다(국문이 비어 있어 번역 루프가 채운 뒤 노출).

-- 0) 사전 확인 (SELECT) — 1행, accepted / non_pharma 여야 한다.
select finding_id, firm_name, review_status, scope_status, (finding_text_ko is null or finding_text_ko = '') as ko_empty
  from public.findings
 where finding_id = 'finding-5c6a330787a3a2ef6f5b8a6f';

-- 1) 적용 (트랜잭션, 가드 포함 — 이미 바뀐 행은 매칭 0)
begin;
update public.findings
   set scope_status = 'ok'
 where finding_id = 'finding-5c6a330787a3a2ef6f5b8a6f'
   and source = 'FDA Warning Letter'
   and scope_status = 'non_pharma'
   and review_status = 'accepted';
-- 기대: UPDATE 1. 아니면 rollback.
commit;

-- 2) 사후 확인 — 같은 서한 2행이 모두 ok.
select finding_id, review_status, scope_status from public.findings
 where document_id = 'a2641f9f1ae0' order by finding_id;

-- 되돌리기(필요 시):
-- update public.findings set scope_status = 'non_pharma'
--  where finding_id = 'finding-5c6a330787a3a2ef6f5b8a6f' and scope_status = 'ok';
