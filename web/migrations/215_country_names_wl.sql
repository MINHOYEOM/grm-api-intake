-- ============================================================================
-- 215_country_names_wl.sql — 나라 이름표 보강 (055 → 057 → 이 파일)
--
-- 무엇: grm_normalize_country 에 when 절 10개를 더한다. 나라 9곳(Turks & Caicos Islands·Albania·Russia·
--   Honduras·Armenia·Ukraine·Guatemala·Panama·Vanuatu)과 푸에르토리코의 영문 표기('Puerto Rico' → PR).
--   바탕은 2026-12-26 운영 함수 정의다(본문이 057 과 글자까지 같음을 확인). 기존 107개는 그대로 둔다.
-- 이름·인수·반환형·속성이 같아 함수 번호(OID)와 권한이 유지된다.
-- 표는 건드리지 않는다: country_key 는 저장된 계산 칸(findings·fda_inspections·fda_inspection_citations)이라
--   함수만 바꾸면 이미 저장된 값은 그대로이고, 표 재작성도 표 잠금도 없다. 새 이름은 행이 들어오거나 고쳐질 때 읽힌다.
-- 백필 UPDATE 를 두지 않는 이유: site_country 가 적혔는데 country_key 가 빈 행이 세 표 모두 0행이다(2026-12-26).
--   057 처럼 'set site_country = site_country' 로 다시 계산시키는 방법은 findings 에서 이제 통하지 않는다 —
--   바뀐 칸이 없는 UPDATE 는 트리거 zz_findings_skip_unchanged_bu 가 건너뛴다.
-- 적용 순서: 이 파일을 먼저 적용하고, 그다음 빈칸 행의 site_country 를 채운다(반대면 country_key 가 빈 채 저장된다).
-- 적용 후 확인:
--   select public.grm_normalize_country('Honduras'), public.grm_normalize_country('Puerto Rico');  → HN, PR
--   select public.findings_country_unmapped();                                                    → []
-- 되돌리기: rollback/215_country_names_wl_down.sql
-- ============================================================================

create or replace function public.grm_normalize_country(p_raw text)
returns text
language sql
immutable
set search_path = public
as $$
  select case lower(regexp_replace(trim(coalesce(p_raw, '')), '\s+', ' ', 'g'))
    -- US -----------------------------------------------------------------
    when 'united states'                  then 'US'
    when 'usa'                             then 'US'
    when '미국'                            then 'US'
    when 'united states of america (usa)' then 'US'
    -- PR(미국령 -- 코드는 별도, 합산은 소비 측 책임) --------------------------
    when '푸에르토리코'                     then 'PR'
    -- KR -----------------------------------------------------------------
    when '대한민국'                        then 'KR'
    when 'republic of korea'               then 'KR'
    when 'south korea'                     then 'KR'
    when 'the republic of korea'           then 'KR'
    when 'korea'                           then 'KR'
    -- IN / CN / JP / DE / CA / FR --------------------------------------
    when 'india'                           then 'IN'
    when '인도'                            then 'IN'
    when 'china'                           then 'CN'
    when '중국'                            then 'CN'
    when 'japan'                           then 'JP'
    when '일본'                            then 'JP'
    when 'germany'                         then 'DE'
    when '독일'                            then 'DE'
    when 'canada'                          then 'CA'
    when '캐나다'                          then 'CA'
    when 'france'                          then 'FR'
    when '프랑스'                          then 'FR'
    -- GB / IS / IT / MY / ES / BE / HU -----------------------------------
    when 'united kingdom'                  then 'GB'
    when '영국'                            then 'GB'
    when 'iceland'                         then 'IS'
    when 'italy'                           then 'IT'
    when '이탈리아'                        then 'IT'
    when 'malaysia'                        then 'MY'
    when 'spain'                           then 'ES'
    when '스페인'                          then 'ES'
    when 'belgium'                         then 'BE'
    when '벨기에'                          then 'BE'
    when 'hungary'                         then 'HU'
    -- TW / CH / CY / AU / IE / SE / JO ------------------------------------
    when 'taiwan'                          then 'TW'
    when '대만'                            then 'TW'
    when 'switzerland'                     then 'CH'
    when 'cyprus'                          then 'CY'
    when '사이프러스'                      then 'CY'
    when 'australia'                       then 'AU'
    when '호주'                            then 'AU'
    when 'ireland'                         then 'IE'
    when '아일랜드'                        then 'IE'
    when 'sweden'                          then 'SE'
    when '스웨덴'                          then 'SE'
    when 'jordan'                          then 'JO'
    -- GR / DK / NL / MX / CZ / LT / PL / CL --------------------------------
    when 'greece'                          then 'GR'
    when '그리스'                          then 'GR'
    when 'denmark'                         then 'DK'
    when '덴마크'                          then 'DK'
    when 'netherlands'                     then 'NL'
    when '네덜란드'                        then 'NL'
    when 'mexico'                          then 'MX'
    when '멕시코'                          then 'MX'
    when 'czechia'                         then 'CZ'
    when 'lithuania'                       then 'LT'
    when 'poland'                          then 'PL'
    when 'chile'                           then 'CL'
    -- AT / RO / ZA / BD / ID / LB / PT / SK / LK / TR ----------------------
    when 'austria'                         then 'AT'
    when '오스트리아'                      then 'AT'
    when 'romania'                         then 'RO'
    when '루마니아'                        then 'RO'
    when 'south africa'                    then 'ZA'
    when '남아프리카 공화국'               then 'ZA'
    when 'bangladesh'                      then 'BD'
    when 'indonesia'                       then 'ID'
    when '인도네시아'                      then 'ID'
    when 'lebanon'                         then 'LB'
    when 'portugal'                        then 'PT'
    when '포르투갈'                        then 'PT'
    when 'slovakia'                        then 'SK'
    when 'sri lanka'                       then 'LK'
    when 'turkey'                          then 'TR'
    when 'türkiye'                         then 'TR'
    -- NO / FI / VN / BY / SI / IL -----------------------------------------
    when '노르웨이'                        then 'NO'
    when '핀란드'                          then 'FI'
    when 'vietnam'                         then 'VN'
    when '베트남'                          then 'VN'
    when '벨라루스'                        then 'BY'
    when '슬로베니아'                      then 'SI'
    when '이스라엘'                        then 'IL'
    -- [057] FDA Data Dashboard API(inspections_classifications) CountryName
    -- 확장분 27종 -- 6종은 기존 코드 재사용(KR/CZ/FI/IL/SI/NO), 21종은 신규 코드.
    when 'korea (the republic of)'         then 'KR'
    when 'singapore'                       then 'SG'
    when 'czech republic'                  then 'CZ'
    when 'finland'                         then 'FI'
    when 'israel'                          then 'IL'
    when 'brazil'                          then 'BR'
    when 'slovenia'                        then 'SI'
    when 'thailand'                        then 'TH'
    when 'malta'                           then 'MT'
    when 'argentina'                       then 'AR'
    when 'croatia'                         then 'HR'
    when 'hong kong sar'                   then 'HK'
    when 'norway'                          then 'NO'
    when 'colombia'                        then 'CO'
    when 'new zealand'                     then 'NZ'
    when 'bulgaria'                        then 'BG'
    when 'dominican republic (the)'        then 'DO'
    when 'latvia'                          then 'LV'
    when 'oman'                            then 'OM'
    when 'costa rica'                      then 'CR'
    when 'egypt'                           then 'EG'
    when 'macao'                           then 'MO'
    when 'philippines'                     then 'PH'
    when 'uruguay'                         then 'UY'
    when 'aruba'                           then 'AW'
    when 'estonia'                         then 'EE'
    when 'united arab emirates'            then 'AE'
    -- [215] 경고서한에 적혔지만 이름표에 없던 나라 9곳 + 푸에르토리코 영문 표기.
    when 'turks & caicos islands'          then 'TC'
    when 'albania'                         then 'AL'
    when 'russia'                          then 'RU'
    when 'honduras'                        then 'HN'
    when 'armenia'                         then 'AM'
    when 'ukraine'                         then 'UA'
    when 'guatemala'                       then 'GT'
    when 'panama'                          then 'PA'
    when 'vanuatu'                         then 'VU'
    when 'puerto rico'                     then 'PR'
    else ''
  end;
$$;
