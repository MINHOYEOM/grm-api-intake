-- 208 FDA 483 범위 분류기(grm_classify_483_scope) — 시설 유형이 일반어인 의료기기 483·기기 임상시험 스폰서 483 을 거른다.
-- 가산만 한다: 시그니처(4-인자)·반환형(text) 불변, 맨 앞 분기 하나만 더한다. 나머지 본문은 146 그대로.
--
-- 배경(2026-12-24, 12-24 15:35 재수집 유입 11행): 시설 유형이 'Manufacturer'(일반어)·'Medical Device and Pharmaceutical
--   Manufacturer'(의약품 낱말 포함)·'Sponsor' 인 의료기기·기기 임상 483 이 scope ok 로 들어왔다(Mercator 196356·DePuy 80738·
--   Synergy Spine 196443). 이유:
--   · 'Manufacturer' → 규칙④ 본문 축으로 가는데 기기 신호 목록에 낱말 `device` 자체가 없다(21 CFR 820 조항번호가 본문에 없으면 못 잡음).
--   · 'Medical Device and Pharmaceutical Manufacturer' → 규칙①('pharmac')이 먼저 ok 를 준다.
--   · 'Sponsor' → ④ 로 가지만 본문의 `sterile`(기기 멸균)이 의약품 신호로 읽혀 막힌다.
-- 변경: 업체명이 의약품·바이오 낱말(146)이 아니고, 시설 유형이 (일반 제조소 | 기기·의약품 병기 | 스폰서)이며,
--   본문에 의약품 신호가 하나도 없고 `device(s)` 가 있으면 non_pharma. 의약품 신호가 하나라도 있으면 종전대로(ok).
--   · 제조소·병기 쪽 의약품 신호: 146 의 ④ 목록 + aseptic + 낱말 sterile/sterilit + IND 계열.
--   · 스폰서 쪽은 기기 임상에서 흔한 `sterile` 을 의약품 신호에서 뺀다(IND·drug product 등은 그대로 막음).
-- 영향(운영 실측, 현재 공개 483 문서 2,268 중): 새 분기에 걸리는 공개 문서 14(+유입 3). 목록은 PR 본문.
--   트리거(findings_scope_status_biu)는 INSERT 에만 걸려 있어 **기존 행은 자동으로 안 바뀐다** — 대상 행 update 는 별도(승인 뒤).
-- 되돌리기: rollback/208_findings_483_scope_device_generic_down.sql (146 본문으로 되돌림).

create or replace function public.grm_classify_483_scope(p_est_type text, p_len integer, p_doc_text text, p_firm_name text)
 returns text
 language sql
 immutable
 set search_path to 'public'
as $function$
  select case
    when coalesce(p_firm_name, '') !~* '(pharmac|biolog|therapeut|biosciences)'
         and (
           (coalesce(p_est_type, '') ~* '^\s*(contract )?manufactu?r?e?r\s*$|medical device and pharmaceutical manufacturer'
            and regexp_replace(coalesce(p_doc_text, ''), '(federal food,?\s*drug,?\s*(and|&)\s*cosmetic act|food\s+and\s+drug\s+administra|\yFD&C\y|department of health)', ' ', 'gi')
              !~* '(drug products?|drug substance|active pharmaceutical ingredient|\ysterile\y|sterilit|aseptic|compounded?|\yUSP\y|batch record|master production|\y211\.\d|finished pharmaceutical|prescription|\yNDC\y|\yOTC\y|potency|adverse drug|quality control unit|\yDSCSA\y|tablets?|capsules?|injectable|vials?|investigational new drug|\yIND\y|study drug|investigational drug|genetic|genomic|\yautologous|adipose|stem cell|cell therap|gene therap|\yHCT/P)'
            and regexp_replace(coalesce(p_doc_text, ''), '(federal food,?\s*drug,?\s*(and|&)\s*cosmetic act|food\s+and\s+drug\s+administra|\yFD&C\y|department of health)', ' ', 'gi')
              ~* '\ydevices?\y')
           or
           (coalesce(p_est_type, '') ~* '^\s*sponsor\s*$'
            and regexp_replace(coalesce(p_doc_text, ''), '(federal food,?\s*drug,?\s*(and|&)\s*cosmetic act|food\s+and\s+drug\s+administra|\yFD&C\y|department of health)', ' ', 'gi')
              !~* '(drug products?|drug substance|active pharmaceutical ingredient|compounded?|\yUSP\y|batch record|\y211\.\d|prescription|\yNDC\y|\yOTC\y|potency|adverse drug|tablets?|capsules?|injectable|vials?|investigational new drug|\yIND\y|study drug|investigational drug|genetic|genomic|\yautologous|adipose|stem cell|cell therap|gene therap|\yHCT/P)'
            and regexp_replace(coalesce(p_doc_text, ''), '(federal food,?\s*drug,?\s*(and|&)\s*cosmetic act|food\s+and\s+drug\s+administra|\yFD&C\y|department of health)', ' ', 'gi')
              ~* '\ydevices?\y')
         )
      then 'non_pharma'
    when coalesce(p_est_type, '') ~* '(drug|pharmac|active pharmaceutical|\yapi\y|outsourcing facility|compound|biolog|vaccine|dosage|homeopathic|heparin|anda sponsor|red cross|plasma derivative|viral vector|gene therap|cell therap|biotherap|monoclonal|recombinant|oral solution|pharmaceutical packag)'
      then case when coalesce(p_len, 0) < 30 then 'fragment' else 'ok' end
    when coalesce(p_est_type, '') ~* '(shell egg|egg manufacturer|cheese|peanut|sprout|pistachio|fruit processor|pet food|animal feed|infant formula|produce manufacturer|aircraft|\yfarm\y|institutional review board|clinical investigator|medical device|health care facility|\yfood\y|smoked fish|dietary supplement|veterinar|tissue)'
      then 'non_pharma'
    when coalesce(p_est_type, '') ~* '(sterile|plasma|blood|nuclear|own label|repacker/relabeler|(control|contract) testing laborator)'
      then case when coalesce(p_len, 0) < 30 then 'fragment' else 'ok' end
    when coalesce(p_firm_name, '') !~* '(pharmac|biolog|therapeut|biosciences)'
         and regexp_replace(coalesce(p_doc_text, ''), '(federal food,?\s*drug,?\s*(and|&)\s*cosmetic act|food\s+and\s+drug\s+administra|\yFD&C\y|department of health)', ' ', 'gi')
           !~* '(drug products?|drug substance|active pharmaceutical ingredient|aseptic|sterilit|\ysterile\y|compounded?|\yUSP\y|batch record|master production|\y211\.\d|finished pharmaceutical|prescription|\yNDC\y|\yOTC\y|potency|adverse drug|quality control unit|\yDSCSA\y|tablets?|capsules?|injectable|vials?)'
         and (
           regexp_replace(coalesce(p_doc_text, ''), '(federal food,?\s*drug,?\s*(and|&)\s*cosmetic act|food\s+and\s+drug\s+administra|\yFD&C\y|department of health)', ' ', 'gi')
             ~* '(\yMDR\y|medical device report|device history record|device master record|finished devices?\y|user facility|21 CFR 820|\y820\.\d|design (input|output|history file)|marketed device)'
           or regexp_replace(coalesce(p_doc_text, ''), '(federal food,?\s*drug,?\s*(and|&)\s*cosmetic act|food\s+and\s+drug\s+administra|\yFD&C\y|department of health)', ' ', 'gi')
             ~* '(food[- ]contact|\yfoods?\y|animal food|low[- ]acid canned|infant formula|\yHACCP\y|\yjuice\y|seafood|ice cream|\ycheese\y|\ymilk\y)'
           or coalesce(p_firm_name, '')
             ~* '(creamer|creamery|dairy|\yfoods?\y|\yfarms?\y|orchard|bakery|baking|tortiller|produce|beverage|brewing|nestle|juice)'
         )
      then 'non_pharma'
    when coalesce(p_len, 0) < 30
      then 'fragment'
    else 'ok'
  end;
$function$;
