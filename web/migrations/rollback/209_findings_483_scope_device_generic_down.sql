-- 209 되돌리기 — grm_classify_483_scope 를 146 본문으로 되돌린다(적용 담당이 실행). 이미 바뀐 행의 scope_status 는 되돌리지 않는다
-- (별도 update 로 바꾼 행은 승인 기록의 이전 값으로 되돌린다).
create or replace function public.grm_classify_483_scope(p_est_type text, p_len integer, p_doc_text text, p_firm_name text)
 returns text
 language sql
 immutable
 set search_path to 'public'
as $function$
  select case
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
