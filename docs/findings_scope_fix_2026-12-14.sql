-- 2026-12-14 WL non_pharma 후보 3건 판단안 — 대표 승인 전에는 실행하지 않는다 (DB 쓰기).
-- 3통 모두 CDER(의약품) 서한이다. 페이지 'Regulated Product(s)' 가 Drugs 이고, 지금 분류기(182)로 다시 돌려도 3통 모두 'ok' 다.
-- non_pharma 는 적재(2026-07-20) 때 판정이 남은 것이다. scope 트리거는 insert 때만 돌기 때문이다.
-- 다만 3통 모두 서한당 findings 가 1행뿐이고, 그 행이 본문 뒷부분 조각이다. 그래서 행 내용에 따라 권고를 나눈다.
--
-- ① Glicerinas Industriales (doc 93e39c8701e8, 2022-06-21) finding-23b9f172e178479dc85a636f → 권고 ok
--    근거: "Your firm is a supplier of drug components (e.g., glycerin) to manufacturers of finished drug products"
--    행 안에 위반 문장이 있다: "Under section 501(j) ... your drugs are adulterated in that they have been manufactured ...
--    in an establishment that ... refuses to permit entry or inspection" + Import Alert 66-79.
--    한계: 행이 문장 중간("current good manufacturing practice ...")에서 시작한다. 그래도 위반 내용은 온전히 들어 있다.
-- ② Media Networks Sydney (doc e5cc82ebf36c, 2025-09-23) finding-902c060fdd47f13d3d7a1f3c → 권고 유지(non_pharma)·재추출 대상
--    근거: 의약품이다. "registered ... as a manufacturer of over-the-counter (OTC) drug products"
--    그러나 이 행은 'Conclusion' 뒤 맺음말(501(j) 결과·회신 안내)뿐이다.
--    정작 위반 사실은 행 밖에 있다: 704(a)(4) 기록 요청 불응(301(e) 금지행위), 실사 회피.
--    지금 공개하면 위반 내용 없는 지적이 된다.
-- ③ North American Hirudin (doc 1e75cd6132b5, 2021-05-18) finding-4d4e9939666526663530e935 → 권고 유지(non_pharma)·재추출 대상
--    근거: 의약품이다. "the products are drugs under section 201(g)(1)(B)", 미승인 신약 505(a), 오표시 502(f)(1).
--    그러나 이 행은 "violations that may exist ... Please send your reply ..." 맺음 상투문뿐이다. 지적이 아니다.
-- ②·③ 은 서한 본문에서 위반 문단을 다시 뽑는다 — `GRM WL Findings Fix` mode=reextract doc_ids=e5cc82ebf36c,1e75cd6132b5
--    force=true (지정 문서는 #2184 전후 차이 없이도 다시 쪼갬, doc_ids 없으면 거부). 로컬 dry(지금 추출기, 운영 본문):
--      ② Media Networks → 새 행 1 (1,928자: 등록·704(a)(4) 기록 요청 불응·301(e) 금지행위·실사 회피·IA 66-79, 'Conclusion' 앞에서 끊김)
--      ③ Hirudin → 새 행 1 (10,672자: 201(g) 효능 주장·201(p)/505(a) 미승인 신약·502(f)(1) 오표시·301(a), 맺음 안내 포함 —
--         맺음 안내가 붙은 공개 WL 행은 이미 259행이라 현행 관례와 같다)
--    새 행은 insert 트리거가 지금 분류기로 판정한다(두 본문 모두 'ok'). 번역 루프가 국문을 채운 뒤 공개된다.
--    옛 조각 행 2개는 non_pharma 그대로 숨김 유지 — supersede 는 scope ok 행만 대상이라 건드리지 않는다.
--    순서: apply=false 미리보기(pending_insert 2 확인) → apply=true. supersede 는 쓰지 않는다.

-- 0) 사전 확인 (SELECT) — 3행, 모두 accepted / non_pharma, 서한당 1행.
select f.finding_id, f.document_id, f.firm_name, f.review_status, f.scope_status,
       (f.finding_text_ko is null or f.finding_text_ko = '') as ko_empty,
       (select count(*) from public.findings g where g.raw_signal_id = f.raw_signal_id) as rows_in_letter
  from public.findings f
 where f.finding_id in ('finding-23b9f172e178479dc85a636f',
                        'finding-902c060fdd47f13d3d7a1f3c',
                        'finding-4d4e9939666526663530e935');

-- 1) 적용 — ① 1행만 (트랜잭션, 가드 포함 — 이미 바뀐 행·superseded·not_finding 은 매칭 0)
begin;
update public.findings
   set scope_status = 'ok'
 where finding_id = 'finding-23b9f172e178479dc85a636f'
   and raw_signal_id = 'rawsig-eaa91a38871e125349978e71'
   and source = 'FDA Warning Letter'
   and scope_status = 'non_pharma'
   and review_status = 'accepted';
-- 기대: UPDATE 1. 아니면 rollback.
commit;

-- 2) 사후 확인 — ① 만 ok, ②·③ 은 non_pharma 그대로.
select finding_id, scope_status from public.findings
 where finding_id in ('finding-23b9f172e178479dc85a636f',
                      'finding-902c060fdd47f13d3d7a1f3c',
                      'finding-4d4e9939666526663530e935');

-- 되돌리기(필요 시):
-- update public.findings set scope_status = 'non_pharma'
--  where finding_id = 'finding-23b9f172e178479dc85a636f' and scope_status = 'ok';
