-- 236 회원 시그널 — 다른 회사 사례 + 마약류·임상시험 처분을 회사 단위로 (2026-12-30, 미적용, 대표 승인 뒤)
--
-- 시작점: 233 의 member_signal_list_for(운영 본문 md5 fc68b432f3cacc35e0ebab443739385c 와 같은 233 본문). 받는 값·반환 모양·권한·시간 제한은 그대로.
-- 가산만 한다:
--   ① own_scope 에 'clinical'·'narcotic' — 그 회사가 받은 마약류·임상시험 처분이 '회수·처분'에 회사 단위로 나온다(제품에 잇지 않음).
--      운영 12-30: 26건(임상 14·마약류 12) 가운데 허가 자료의 회사와 업체명이 맞는 19건(18곳). 맞지 않는 7건은 모두 임상시험(병원·대학 등).
--   ② 다른 회사 사례(kind_code 'case', ref true): 다른 회사의 품질 회수(12개월) 가운데 주성분 코드 조합이 완전히 같고 제형이 같은
--      등록 회사 정상 제품이 있는 것. 한 줄 = 성분 조합 + 제형, 가장 최근 회수의 제목·사유(공개된 국문 그대로)·원문 + 회수 수·업체 수·원문 목록.
--      등록 회사 자신의 회수(위탁 포함)는 넣지 않는다. 행정처분은 넣지 않는다. 공개된 글이 없는 원문은 넣지 않는다(own 과 같은 조건).
--      화면에만 — 알림 메일(225·235)은 kind_code 'case' 와 match.case_seqs 를 읽지 않는다.
--      운영 12-30 측정(정상 제품 회사 550곳, 제형 규칙 고친 뒤): 해당 204곳, 회사당 줄 수 중앙값 6 · 90% 13 · 최대 19.
--   ③ 새 함수 mfds_item_form(이름, 성상, ATC, 주성분): 괄호를 뺀 제품 이름(과 성상의 서방·장용·질, ATC, 주성분)으로 읽은 제형. 못 읽으면 null.
--      제형은 화면의 '주성분·제형이 같은 제품'이 사실이도록 잘게 가른다(크림·연고·겔·로션, 시럽·현탁·건조시럽, 산·과립·세립, 점안·안연고 …).
--      운영 12-30 정상 품목 전수를 갈래마다 성분별로 묶어 훑고 고친 것은 PR 본문에 갈래별로 적었다. 그냥 '…액'은 못 읽음으로 둔다.
--   ④ 회수·행정처분 자료의 kinds 에 'cases' — 이 갈래의 확인 시각은 회수 수집 확인 시각(signal_link)이다.
-- 되돌리기: rollback/236_member_signal_other_firm_cases_down.sql

begin;

create or replace function public.mfds_item_form(p_name text, p_chart text default null, p_atc text default null, p_main text default null)
returns text
language sql
immutable
parallel safe
set search_path = ''
as $$
  -- 236 제품 이름 끝(과 성상·ATC·주성분)에서 읽은 제형. 못 읽으면 null — 다른 회사 사례에 넣지 않는다. 짐작으로 채우지 않는다.
  -- 갈려야 하는 쌍: 서방정·정, 장용정·정, 연질캡슐·캡슐, 주사·점안, 점안·안연고, 점안·점이·점비, 크림·연고·겔·로션,
  --   스프레이·에어로솔, 시럽·현탁·엘릭서·내용액·건조시럽, 산·과립·세립, 패치·플라스타·카타플라스마, 피부에 바르는 것·입 안에 쓰는 것.
  -- '…질정·…질크림'은 질에 쓰는 것과 이름이 '질'로 끝나는 성분(도네페질·세프프로질)·상표가 섞인다:
  --   성상이 질에 쓴다고 적거나 ATC 가 G01·G02 면 질(정·캡슐·좌제·크림·겔·액으로 다시 가른다),
  --   ATC 가 G 밖이거나 주성분 이름에 '질'이 들면 '질'을 제형으로 읽지 않고, 둘 다 아니면 못 읽음.
  -- 괄호 안(성분명·수출명·향)은 읽지 않는다(아젤라스틴의 '젤' 같은 것). 제형 낱말 뒤에 숫자·공백·끝이 오는 것만 본다.
  select case
    when n ~ '안연고|눈연고' then 'eye-oint'
    when n ~ '점안' then case when n ~ '점안(겔|젤)' then 'eye-gel' when n ~ '현탁' then 'eye-susp' when n ~ '연고' then 'eye-oint' else 'eye' end
    when n ~ '점이' then 'ear'
    when n ~ '점비|비강|나잘(스프레이|연고|겔|젤|크림|액|워시|분무)' or (n ~ '스프레이|분무' and a ~ '^R01') then case
      when n ~ '스프레이|분무' then 'nasal-spray' when n ~ '연고|겔|크림|젤(?=[0-9\s]|$)' then 'nasal-semi' else 'nasal-sol' end
    when n ~ '흡입|분무용|네뷸' then case
      when n ~ '캡슐' then 'inhal-cap' when n ~ '분말|가루|디스커스|엘립타|터부헬러' then 'inhal-pow'
      when n ~ '에어로솔|에어로졸|에보헬러|미스트|하이드로플루오로' then 'inhal-aer' when n ~ '현탁' then 'inhal-susp' when n ~ '액' then 'inhal-sol' end
    when n ~ '주사|프리필드|바이알|주(?=[0-9(\s]|$)' then 'inj'
    when jil and (c ~ '질정|질좌|질용|질내|질\s*(에|으로|속)|질\s*(삽입|투여)' or a ~ '^G0[12]' or n ~ '질(세정|연질|좌)' or (n ~ '질크림' and a ~ '^G')) then case
      when n ~ '질좌' then 'vag-supp' when n ~ '질(연질)?캡슐' then 'vag-cap' when n ~ '질정' then 'vag-tab'
      when n ~ '질크림' then 'vag-cream' when n ~ '질겔' then 'vag-gel' when n ~ '질세정|질용액|질용' then 'vag-sol' end
    when jil and not ((a <> '' and a !~ '^G') or m ~ '질') then null
    when n ~ '좌제|좌약|좌(?=[0-9(\s]|$)' then 'supp'
    when n ~ '구강붕해' then 'odt'
    when n ~ '츄어블|저작' then 'chew'
    when n ~ '발포' then 'eff'
    when n ~ '서방|지속' or (c ~ '서방' and n ~ '정|캡슐|캅셀') then case when n ~ '캡슐|캅셀' then 'sr-cap' else 'sr-tab' end
    when n ~ '장용' or (c ~ '장용' and n ~ '정|캡슐|캅셀') then case when n ~ '캡슐|캅셀' then 'ec-cap' else 'ec-tab' end
    when n ~ '연질캡슐|연질캅셀' then 'softcap'
    when n ~ '캡슐|캅셀' then 'cap'
    when n ~ '현탁정|분산정' then 'disp-tab'
    when n ~ '정(?=[0-9(\sA-Za-z]|$)' then 'tab'
    when n ~ '환(?=[0-9(\s]|$)' then 'pill'
    when n ~ '건조시럽' then 'drysyr'
    when n ~ '시럽' then 'syrup'
    when n ~ '현탁용' then case when n ~ '과립' then 'susp-gran' else 'susp-pow' end
    when n ~ '현탁' then 'susp'
    when n ~ '엘릭서' then 'elixir'
    when n ~ '카타플라스마' then 'cata'
    when n ~ '플라스타|플라스터' then 'plaster'
    when n ~ '패치|첩부|테이프' then 'patch'
    -- 입 안·먹는 것은 피부에 바르는 같은 이름의 제형과 가른다
    when n ~ '(크림|연고|겔|젤|페이스트)' and n ~ '치과|구강|경구|오랄|가글' then 'oral-semi'
    when n ~ '크림' then 'cream'
    when n ~ '연고' then 'oint'
    when n ~ '(겔|젤)(?=[0-9\s]|$)' then 'gel'   -- '…겔액'(먹는 액)·'…겔정'은 겔이 아니다
    when n ~ '로션' then 'lotion'
    when n ~ '에어로솔|에어로졸' then 'aerosol'
    when n ~ '스프레이' then case when n ~ '인후|구강|목' then 'oral-spray' else 'spray' end
    when n ~ '내용액' then 'oral-sol'
    when n ~ '외용액' then 'ext-sol'
    -- 그냥 '액'은 마시는 것·바르는 것·뿌리는 것이 섞여 못 읽음으로 둔다
    when n ~ '세립' then 'fgran'
    when n ~ '과립' then 'gran'
    when n ~ '산(?=[0-9(\s]|$)|분말' then 'pow'
  end
  from (select n, coalesce(p_chart, '') as c, upper(btrim(coalesce(p_atc, ''))) as a,
               regexp_replace(regexp_replace(coalesce(p_main, ''), '\[[^\]]*\]', '', 'g'), '\s', '', 'g') as m,
               n ~ '(?<![연경])질(정|좌|연질|크림|겔|캡슐|용|세정)' as jil
          from (select regexp_replace(regexp_replace(regexp_replace(regexp_replace(coalesce(p_name, ''),
                         '[(\[][^()\[\]]*[)\]]', ' ', 'g'), '[(\[][^()\[\]]*[)\]]', ' ', 'g'), '[()\[\]]', ' ', 'g'), '\s+', ' ', 'g') as n) y) x
$$;
revoke all on function public.mfds_item_form(text, text, text, text) from public, anon, authenticated;
grant execute on function public.mfds_item_form(text, text, text, text) to service_role;

create or replace function public.member_signal_list_for(p_user uuid, p_entp_key text default null)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with firms as (
    select split_part(m.item_key, '|', 1) as k, split_part(m.item_key, '|', 2) as no
      from public.member_item m
     where p_entp_key is null and m.user_id = p_user and m.kind = 'company'
     -- 줄 수로 자르지 않는다: 한 회사가 허가번호 여럿이면 줄이 5개를 넘는다(회사 5곳 상한은 221 이 지킨다).
  ), prods as (
    select i.item_seq, i.entp_key, public.mfds_name_key(i.item_name) as nk,
           public.mfds_ingr_norm(coalesce(i.main_ingr_raw, '') || '|' || coalesce(i.ingr_raw, '')) as ingr
      from public.mfds_permit_item i
      -- 허가번호가 빈 품목은 222 가 null 로 둔다. 221 회사 키는 번호 칸을 비울 수 없어 '업체 키|-' 로 받는다.
      join firms f on i.entp_key = f.k
                  and (coalesce(i.entp_no, '-') = f.no
                       -- '키|-' 로 등록(찾기 후보로 등록했다가 뒤에 허가가 생긴 회사 등): 그 키의 허가번호가 하나뿐일 때만 잇는다.
                       or (f.no = '-' and (select count(distinct coalesce(j.entp_no, '-')) from public.mfds_permit_item j
                                            where j.entp_key = f.k) = 1))
    union all
    -- 등록 전 미리 보기: 후보 업체 키 하나의 제품 전부(허가번호 모두). 저장·기록하지 않는다. 로그인 확인은 바깥 함수.
    -- 두 갈래를 or 로 묶으면 색인(entp_key, entp_no)을 못 타 허가 표 전체를 읽는다. 값이 있으면 firms 는 비어 겹치지 않는다.
    select i.item_seq, i.entp_key, public.mfds_name_key(i.item_name),
           public.mfds_ingr_norm(coalesce(i.main_ingr_raw, '') || '|' || coalesce(i.ingr_raw, ''))
      from public.mfds_permit_item i
     where p_entp_key is not null and i.entp_key = p_entp_key
  ), fkeys as (
    -- 회사 단위로 잇는 열쇠: 허가 제품이 아니라 등록한(미리 보는) 회사 키. 허가 제품이 0개인 회사도 여기서 잡힌다.
    select f.k from firms f where f.k <> ''
    union
    select p_entp_key where coalesce(p_entp_key, '') <> ''
  ), hits as (
    select t.signal_id, 'seqs'::text as how, p.item_seq, p.entp_key as k
      from public.mfds_member_signal_target t join prods p on t.item_seq = p.item_seq
    union
    select t.signal_id, 'check_seqs', p.item_seq, p.entp_key
      from public.mfds_member_signal_target t
      join prods p on t.item_seq is null and t.entp_key is not null
                  and t.name_key = p.nk and t.entp_key = p.entp_key
  ), fam as (
    -- 등록 회사마다 exists(처음 맞는 제품에서 멈춘다). 회사 5곳 상한이라 최대 5번.
    select s.id, pk.k
      from public.mfds_member_signal s
     cross join (select distinct p.entp_key as k from prods p) pk
     where s.active and s.match_by = 'families'
       and exists (select 1
                     from prods p,
                          jsonb_array_elements(s.match_rule -> 'families') f,
                          jsonb_array_elements_text(f -> 'stems') st
                    where p.entp_key = pk.k
                      and char_length(public.mfds_ingr_norm(st)) >= 2
                      and strpos(p.ingr, public.mfds_ingr_norm(st)) > 0)
  ), own_link as (
    -- 등록 회사 제품에 이어진 회수·처분(223). code·name = 그 제품, check = 같은 업체 제품 후보가 여럿(확인 필요).
    select sp.raw_signal_id,
           jsonb_agg(distinct sp.item_seq) filter (where sp.basis in ('code', 'name')) as seqs,
           jsonb_agg(distinct sp.item_seq) filter (where sp.basis = 'check') as check_seqs,
           -- 원문의 업체가 이 회사가 아니면(코드가 다른 회사 것) 원문 업체명을 그대로 보인다
           jsonb_agg(distinct sp.firm_name) filter (where sp.firm_name <> ''
                                                     and public.mfds_entp_key(sp.firm_name) is distinct from p.entp_key) as other_firms,
           jsonb_agg(distinct p.entp_key) as keys
      from public.mfds_signal_product sp
      join prods p on p.item_seq = sp.item_seq
     group by sp.raw_signal_id
  ), own_scope as (
    -- 그 회사가 받은 처분 가운데 제품 이름 없이 회사·적합판정·제형 전체에 미치는 것
    -- 236: 마약류(narcotic)·임상시험(clinical) 처분도 회사 단위로 잇는다. 제품에는 잇지 않는다(seqs 없음).
    select sc.raw_signal_id, sc.scopes, sc.forms, public.mfds_entp_key(sc.firm_name) as k
      from public.mfds_signal_scope sc
     where sc.source_kind = 'admin-action'
       and sc.scopes && array['firm', 'gmp_cert', 'dosage_form', 'clinical', 'narcotic']::text[]
       and public.mfds_entp_key(sc.firm_name) in (select k from fkeys)
  ), own_unlisted as (
    -- 등록 회사 자신의 제품인데 허가 자료에서 이 회사 품목으로 찾지 못한 것: 품목코드가 허가 표에 없거나(223 basis code),
    -- 품목을 못 찾았거나(none), 코드가 허가 표에서 다른 회사 것인 줄(check). 이 회사 허가 품목이면 own_link 몫이다.
    select sp.raw_signal_id,
           jsonb_agg(distinct sp.mention order by sp.mention) filter (where sp.mention <> '') as names,
           jsonb_agg(distinct public.mfds_entp_key(sp.firm_name)) as keys
      from public.mfds_signal_product sp
     where sp.firm_name <> ''
       and public.mfds_entp_key(sp.firm_name) <> ''
       and public.mfds_entp_key(sp.firm_name) in (select k from fkeys)
       and not exists (select 1 from public.mfds_permit_item i
                        where i.item_seq = sp.item_seq and i.entp_key = public.mfds_entp_key(sp.firm_name))
     group by sp.raw_signal_id
  ), own_insp as (
    -- 등록 회사 이름의 제조소가 받은 식약처 GMP 실사(지적 줄은 운영 색인 (source, document_type, …) 로 1천여 줄만 읽는다)
    select f.raw_signal_id,
           min(f.firm_name) as site,
           max(f.inspection_date) filter (where f.inspection_date ~ '^\d{4}-\d{2}-\d{2}$') as inspected_on,
           count(*) as n_all,
           count(*) filter (where f.finding_text_ko <> '' or f.finding_language = 'KO') as n_pub,
           min(nullif(f.document_id, '')) as document_id,
           jsonb_agg(distinct public.mfds_entp_key(f.firm_name)) as keys
      from public.findings f
     where f.source = 'MFDS' and f.document_type = 'gmp-inspection'
       and f.scope_status = 'ok' and f.review_status <> 'rejected'
       and coalesce(f.firm_name, '') <> ''
       and public.mfds_entp_key(f.firm_name) in (select k from fkeys)
     group by f.raw_signal_id
  ), insp_all as (
    select r.raw_signal_id, r.title, r.published_date, r.official_url, r.ingested_at,
           i.site, i.inspected_on, i.n_all, i.n_pub, i.document_id, i.keys
      from own_insp i
      join public.raw_signals r on r.raw_signal_id = i.raw_signal_id
     where r.source = 'MFDS' and r.source_kind = 'gmp-inspection'
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
  ), own_all as (
    select r.raw_signal_id, r.source_kind, r.title, r.published_date, r.official_url, r.ingested_at,
           l.seqs, l.check_seqs, l.other_firms, o.scopes, o.forms, (u.raw_signal_id is not null) as unlisted, u.names as unlisted_names,
           (select jsonb_agg(distinct z.k order by z.k)
              from (select jsonb_array_elements_text(l.keys) union select o.k
                    union select jsonb_array_elements_text(u.keys)) z(k)
             where coalesce(z.k, '') <> '') as firm_keys,
           -- 지적사항 공개 조건(findings_public_read 와 같은 식)을 만족하는 글이 하나라도 있는가
           exists (select 1 from public.findings f
                    where f.raw_signal_id = r.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO')) as pub,
           -- 겹친 글로 묶여 공개된 쪽이 따로 있는 원문(운영 12-29: 회수 16건)
           exists (select 1 from public.findings f
                    where f.raw_signal_id = r.raw_signal_id and f.scope_status = 'superseded') as dup
      from (select raw_signal_id from own_link union select raw_signal_id from own_scope
            union select raw_signal_id from own_unlisted) x
      join public.raw_signals r on r.raw_signal_id = x.raw_signal_id
      left join own_link l on l.raw_signal_id = x.raw_signal_id
      left join own_scope o on o.raw_signal_id = x.raw_signal_id
      left join own_unlisted u on u.raw_signal_id = x.raw_signal_id
     where r.source = 'MFDS' and r.source_kind in ('recall-quality', 'admin-action')
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
  ), own as (
    -- 공개된 글이 하나도 없는 원문은 뺀다(held 로 수만 센다). 겹친 글로 묶인 쪽은 공개된 쪽이 남는다.
    select * from own_all where pub
  ), mine as (
    -- 236 다른 회사 사례: 등록 회사의 정상 제품 가운데 주성분 코드 조합과 제형(mfds_item_form)을 읽은 것
    select p.item_seq, p.entp_key, i.main_codes as codes, public.mfds_item_form(i.item_name, i.chart, i.atc_code, i.main_ingr_raw) as form
      from prods p join public.mfds_permit_item i on i.item_seq = p.item_seq
     where btrim(i.cancel_name) = '정상' and cardinality(i.main_codes) > 0
  ), case_src as (
    -- 다른 회사의 품질 회수, 공개일 12개월 안. 제품은 코드·이름이 정확히 이어진 것만(basis check 는 넣지 않는다).
    -- 등록 회사 자신의 회수(위탁 제조로 '내 회사 회수'에 나오는 것 포함 — own_all)는 넣지 않는다. 공개된 글이 있는 원문만.
    select distinct r.raw_signal_id, r.title, r.published_date, r.official_url, q.entp_key as k, q.main_codes as codes,
           public.mfds_item_form(q.item_name, q.chart, q.atc_code, q.main_ingr_raw) as form
      from public.mfds_signal_scope sc
      join public.raw_signals r on r.raw_signal_id = sc.raw_signal_id
      join public.mfds_signal_product sp on sp.raw_signal_id = sc.raw_signal_id and sp.basis in ('code', 'name')
      join public.mfds_permit_item q on q.item_seq = sp.item_seq
     where sc.source_kind = 'recall-quality'
       and r.source = 'MFDS' and r.source_kind = 'recall-quality'
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
       and r.published_date >= (((now() at time zone 'Asia/Seoul')::date) - 365)::text
       and cardinality(q.main_codes) > 0
       and q.entp_key not in (select k from fkeys)
       and exists (select 1 from mine)
       and not exists (select 1 from own_all a where a.raw_signal_id = r.raw_signal_id)
       and exists (select 1 from public.findings f
                    where f.raw_signal_id = r.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
  ), case_hit as (
    -- 주성분 코드 조합이 완전히 같고(성분 하나만 같거나 이름만 비슷한 것은 아니다) 제형이 같은 등록 회사 제품. 제형을 못 읽으면 넣지 않는다.
    select c.*, m.item_seq as mine_seq, m.entp_key as mine_k,
           c.form || ':' || array_to_string(array(select x from unnest(c.codes) x order by x), '+') as gk
      from case_src c join mine m on m.form = c.form and m.codes @> c.codes and m.codes <@ c.codes
  ), case_grp as (
    -- 한 줄 = 성분 조합 + 제형. 가장 최근 회수의 제목·사유·원문, 회수 수·업체 수, 같은 등록 회사 제품
    select h.gk, count(distinct h.raw_signal_id) as n, count(distinct h.k) as firms, max(h.published_date) as latest,
           (array_agg(h.raw_signal_id order by h.published_date desc, h.raw_signal_id desc))[1] as top_id,
           jsonb_agg(distinct h.mine_seq) as seqs, jsonb_agg(distinct h.mine_k) as keys
      from case_hit h group by h.gk
  ), picked as (
    select s.*,
           case when s.match_by = 'families' then s.match_rule
                else jsonb_build_object(s.match_by,
                       (select jsonb_agg(h.item_seq order by h.item_seq) from hits h
                         where h.signal_id = s.id and h.how = s.match_by))
           end as match,
           case when s.match_by = 'families'
                then (select jsonb_agg(distinct fm.k order by fm.k) from fam fm where fm.id = s.id)
                else (select jsonb_agg(distinct h.k order by h.k) from hits h
                       where h.signal_id = s.id and h.how = s.match_by)
           end as firm_keys
      from public.mfds_member_signal s
     where s.active
       and ((s.match_by in ('seqs', 'check_seqs')
             and exists (select 1 from hits h where h.signal_id = s.id and h.how = s.match_by))
            or s.id in (select id from fam))
  )
  select jsonb_build_object(
    'sources', jsonb_build_array(
      jsonb_build_object('name', '식약처 허가 자료', 'name_en', 'MFDS product permits', 'kinds', '[]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'delta')),
      jsonb_build_object('name', '식약처 재평가 공고', 'name_en', 'MFDS re-evaluation notices',
                         'kinds', '["term"]'::jsonb, 'ok_at', null),
      -- 앞선 수집이 회수·행정처분 원천을 오류 없이 읽은 시각. 그 뒤 연결까지 끝났을 때만 link_mfds_signal_products.py 가 적는다.
      jsonb_build_object('name', '식약처 회수·행정처분', 'name_en', 'MFDS recalls and administrative actions',
                         -- 236: 다른 회사 사례(cases)도 같은 회수 수집으로 확인한다
                         'kinds', '["own", "cases"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'signal_link'),
                         'held', (select count(*) from own_all a where not a.pub and not a.dup)),
      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각(link_mfds_signal_products.py 가 적는다). 기록이 없으면 null.
      -- 갈래는 회수·처분(own)과 따로 — 화면이 확인 시각·held 를 갈래마다 따로 적는다
      jsonb_build_object('name', '식약처 GMP 실사', 'name_en', 'MFDS GMP inspections',
                         'kinds', '["inspection"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'gmp_inspection'),
                         'held', (select count(*) from insp_all a where a.n_pub = 0))),
    'items', coalesce((
      select jsonb_agg(obj order by pub desc, oid) from (
      select p.published as pub, p.id as oid,
               jsonb_build_object(
                 'id', p.id, 'kind_code', p.kind_code, 'kind', p.kind, 'kind_en', p.kind_en,
                 'src', p.src, 'src_en', p.src_en, 'title', p.title, 'title_en', p.title_en,
                 'summary', p.summary, 'summary_en', p.summary_en, 'published', p.published,
                 'url', p.url, 'ref', p.ref, 'match', p.match, 'firm_keys', coalesce(p.firm_keys, '[]'::jsonb))
               || jsonb_strip_nulls(jsonb_build_object(
                 'due', p.due, 'due_label', p.due_label, 'due_label_en', p.due_label_en,
                 'stages', nullif(p.stages, '[]'::jsonb), 'asks', nullif(p.asks, '[]'::jsonb),
                 'steps', nullif(p.steps, '[]'::jsonb), 'steps_for', p.steps_for, 'steps_for_en', p.steps_for_en,
                 'refs', nullif(p.refs, '[]'::jsonb),
                 -- 원문 업체명이 비어 어느 회원에게도 이어지지 않는 대상 줄 수(빠진 줄로 보이게)
                 'unlinked', nullif((select count(*) from public.mfds_member_signal_target t
                                     where t.signal_id = p.id and t.item_seq is null and t.entp_key is null), 0))) as obj
        from picked p
      union all
      -- 회수·처분: 원문(raw_signals)의 제목·주소·공개일 + 공개된 국문 지적. 원문 본문은 옮기지 않는다.
      select o.published_date::date, 'mfds-raw:' || o.raw_signal_id,
             jsonb_build_object(
               'id', 'mfds-raw:' || o.raw_signal_id,
               'kind_code', case when o.source_kind = 'recall-quality' then 'recall' else 'action' end,
               'kind', case when o.source_kind = 'recall-quality' then '회수' else '행정처분' end,
               'kind_en', case when o.source_kind = 'recall-quality' then 'Recall' else 'Administrative action' end,
               'src', '식약처', 'src_en', 'MFDS', 'title', o.title, 'title_en', null,
               -- 사유 = 이미 공개된 국문 지적 그대로(새로 요약하지 않는다). 영문 공개본은 없어 null.
               -- 233: 국문 칸이 비었고 원문이 국문이면 원문을 쓴다
               'summary', coalesce((select string_agg(case when f.finding_text_ko <> '' then f.finding_text_ko
                                                           when f.finding_language = 'KO' then nullif(f.finding_text, '') end,
                                                      E'\n' order by f.finding_id)
                                      from public.findings f
                                     where f.raw_signal_id = o.raw_signal_id and f.scope_status = 'ok'
                                       and f.review_status <> 'rejected'), ''),
               'summary_en', null, 'published', o.published_date,
               'url', case when o.official_url ~ '^https://' then o.official_url end, 'ref', false,
               -- 알림(225)이 '켠 뒤에 들어온 것'을 가르는 시각. 수집 적재 시각(ignore-duplicates 라 다시 수집해도 그대로).
               'added_at', o.ingested_at,
               'match', jsonb_strip_nulls(jsonb_build_object('seqs', o.seqs, 'check_seqs', o.check_seqs)),
               'firm_keys', coalesce(o.firm_keys, '[]'::jsonb))
             || jsonb_strip_nulls(jsonb_build_object(
               'reach', nullif(coalesce(to_jsonb(o.scopes), '[]'::jsonb)
                               || case when o.unlisted then '["unlisted_item"]'::jsonb else '[]'::jsonb end, '[]'::jsonb),
               'forms', case when cardinality(o.forms) > 0 then to_jsonb(o.forms) end,
               -- 허가 목록에 없는 제품: 원문에 적힌 제품명 그대로
               'unlisted_items', o.unlisted_names,
               -- 이 회사 허가 품목 코드가 다른 회사 이름으로 적힌 원문: 그 업체명 그대로
               'other_firms', o.other_firms))
        from own o
      union all
      -- 식약처 GMP 실사: 한 문서 한 줄. 지적 글은 싣지 않고 수와 문서 화면 id 만.
      select a.published_date::date, 'mfds-raw:' || a.raw_signal_id,
             jsonb_build_object(
               'id', 'mfds-raw:' || a.raw_signal_id,
               'kind_code', 'inspection', 'kind', '실사', 'kind_en', 'GMP inspection',
               'src', '식약처', 'src_en', 'MFDS', 'title', a.title, 'title_en', null,
               'summary', '', 'summary_en', null, 'published', a.published_date,
               'url', case when a.official_url ~ '^https://' then a.official_url end, 'ref', false,
               'added_at', a.ingested_at, 'match', '{}'::jsonb,
               'firm_keys', (select coalesce(jsonb_agg(x order by x), '[]'::jsonb) from jsonb_array_elements_text(a.keys) x),
               'inspected_on', a.inspected_on, 'site', a.site, 'document_id', a.document_id,
               -- 원문 전체 지적 수로 읽히므로, 한 줄이라도 공개 전이면 null
               'observations', case when a.n_pub = a.n_all then a.n_all end)
        from insp_all a
       where a.n_pub > 0
      union all
      -- 236 다른 회사 사례: 성분 조합·제형마다 한 줄. 화면에만 보인다 — kind_code 'case' 와 match.case_seqs 는 알림 메일(225)이 읽지 않는다.
      -- 사유 = 가장 최근 회수의 공개된 국문 글 그대로(새로 요약하거나 묶어 이름 붙이지 않는다). cases = 그 회수들의 원문(최근 것부터).
      select g.latest::date, 'mfds-case:' || g.gk,
             jsonb_build_object(
               'id', 'mfds-case:' || g.gk, 'kind_code', 'case', 'kind', '다른 회사 회수', 'kind_en', 'Recall at another company',
               'src', '식약처', 'src_en', 'MFDS', 'title', t.title, 'title_en', null,
               'summary', coalesce((select string_agg(case when f.finding_text_ko <> '' then f.finding_text_ko
                                                           when f.finding_language = 'KO' then nullif(f.finding_text, '') end,
                                                      E'\n' order by f.finding_id)
                                      from public.findings f
                                     where f.raw_signal_id = g.top_id and f.scope_status = 'ok'
                                       and f.review_status <> 'rejected'), ''),
               'summary_en', null, 'published', g.latest,
               'url', case when t.official_url ~ '^https://' then t.official_url end, 'ref', true,
               'match', jsonb_build_object('case_seqs', g.seqs),
               'firm_keys', (select coalesce(jsonb_agg(x order by x), '[]'::jsonb) from jsonb_array_elements_text(g.keys) x),
               'case_count', g.n, 'case_firms', g.firms,
               'cases', (select jsonb_agg(jsonb_build_object('title', d.title, 'published', d.published_date,
                                                             'url', case when d.official_url ~ '^https://' then d.official_url end)
                                          order by d.published_date desc, d.raw_signal_id desc)
                           from (select distinct h.raw_signal_id, h.title, h.published_date, h.official_url
                                   from case_hit h where h.gk = g.gk) d))
        from case_grp g join public.raw_signals t on t.raw_signal_id = g.top_id
      ) all_items), '[]'::jsonb));
$$;

commit;
