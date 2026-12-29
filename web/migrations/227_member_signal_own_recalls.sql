-- 227 회원 시그널: 직접 해당하는 회수·행정처분 + sources[].kinds (미적용, 대표 승인 뒤)
--
-- 앞선 것: 221·222·223·224. 224 의 member_signal_list_for 를 같은 서명으로 바꿔 넣는다(권한은 224 그대로).
-- 더하는 것
--   - 등록 회사 제품에 223 이 이은 회수·처분(match.seqs = 그 제품, match.check_seqs = 같은 업체 제품 후보가 여럿).
--   - 그 회사가 받은 처분 가운데 회사·적합판정·제형 전체에 미치는 것(reach 코드 배열·forms 를 원문 범위 그대로, 판정하지 않는다). 화면 계약의 scope(공고 대상 글)와 겹치지 않게 이 줄들엔 scope 를 내보내지 않는다.
--   - 등록 회사 자신의 제품인데 허가 자료(222)에 없는 품목(한약제제·의약외품 등, 또는 223 이 품목을 찾지 못한 제품)의
--     회수·처분: 그 제품 줄의 업체 키가 회원 회사 키와 같을 때만. reach 에 'unlisted_item', unlisted_items 에 원문 제품명 그대로.
--     같은 원문이 허가 목록 제품에도 이어졌으면 한 줄로 나온다(match 와 reach 가 함께). 업체 키가 비거나 다른 줄은 잇지 않는다.
--     품목코드가 허가 자료에서 다른 회사 것인 줄(223 basis check)도 처분·회수 받은 회사 쪽에서는 여기로 나온다.
--   - 그 코드의 허가 회사 쪽에서는 match.check_seqs(확인 필요)로만 나오고, other_firms 에 원문 업체명을 그대로 싣는다.
--   - sources[].kinds: 그 자료로 확인한 갈래. 재평가 공고 term, 회수·처분 own. 허가 자료는 갈래가 아니다([]).
--     회수·처분의 ok_at 은 sync_state job='signal_link'. 없으면 null(화면은 '확인하지 못함').
--   - summary: 이미 공개된 국문 지적(findings.finding_text_ko, 공개 조건 그대로)을 그대로 잇는다. 공개된 글이 없는 원문은 싣지 않는다.
--   - 허가 자료에 없는 회사(한약제제·의약외품만 만드는 곳 등): 회사 전체 처분과 '허가 목록에서 찾지 못한 제품'은 허가 제품이 아니라
--     등록한 회사 키로 잇는다. 허가 제품이 0개여도 그 회사 이름으로 받은 회수·처분이 나온다.
--   - '업체 키|-' 로 등록한 회사: 그 키의 허가번호가 하나뿐일 때만 그 번호 제품을 잇는다(둘 이상이면 이름만 같은 다른 회사일 수 있다).
--   - sources[] 회수·처분의 held: 이 회사에 이어졌지만 공개된 국문 지적이 아직 없어 싣지 않은 원문 수(겹친 글로 묶인 것은 세지 않는다).
--     0건이 '확인했고 없음'(ok_at 있음·held 0)인지 '이어졌으나 아직 못 보임'(held > 0)인지 가른다.
--   - member_firm_search: 222 회사 찾기 + 회수·처분을 받았으나 허가 자료에 없는 업체(permits false). 같은 업체 키는 한 줄.
--   - 식약처 GMP 실사(kind_code 'inspection'): 공개 지적(findings)의 제조소명 업체 키가 등록 회사 키와 같을 때만. 한 실사 문서 한 줄,
--     inspected_on(실사일)·site(제조소 원문)·observations(그 문서 지적이 모두 공개일 때만 수, 아니면 null)·원문 주소·document_id(findings.document_id 그대로 —
--     화면이 공개된 문서 화면 명단에서 찾아 잇는다). 지적 글은 싣지 않는다 — DB 에는 원문 차례가 없어(문서 화면은 원문 차례로 놓는다) 두 화면이 어긋나고,
--     지적이 10건 넘는 실사도 있다. summary 는 ''.
--     ok_at 은 sync_state job='gmp_inspection'(앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각, link_mfds_signal_products.py 가 적는다).
--     held 는 지적 줄은 있으나 공개 글이 아직 없는 실사. 지적 줄이 하나도 없는 실사(운영 12-29 국문 제조소 66건)는 세지 않는다 —
--     지적이 없었던 것인지 추출 전인지 DB 로 가를 수 없다(원문 지적 목록이 있는데 줄이 없는 것은 3건, 수집 쪽 몫).
--     수탁 제조소가 다른 회사 이름이면 그 회사 실사다(등록 회사의 제품이 거기서 만들어져도 잇지 않는다). 영문 제조소명은 국문 업체 키와
--     맞지 않아 잇지 않는다(확인된 짝이 생기면 따로). 공개 글이 아직 없는 실사는 sources '식약처 GMP 실사' 의 held 로 센다.
--   - items[].firm_keys: 그 줄이 걸린 등록 회사 업체 키(mfds_entp_key 값) 배열, 정렬·중복 없음. 원문의 다른 회사(other_firms)는 넣지 않는다.
--     미리 보기는 [그 키]. 알림(225)이 회사별 등록 시각으로 '새 시그널'을 가른다. 본인이 등록한 키뿐이라 새로 드러나는 것은 없다.
--     원료 규제(families)는 등록 회사마다 exists 로 본다(회사 5곳 상한 — 최대 5번).
-- 옮기지 않는 것: raw_signals 원문 본문, 다른 회사 사례·같은 성분 회수(뒤 PR — 회사 크기별 수를 센 뒤).
-- 회수·처분 ok_at 은 앞선 수집이 식약처 회수·행정처분 원천을 오류 없이 읽은 시각이다(연결 시각이 아니다).
-- 되돌리기: rollback/227_member_signal_own_recalls_down.sql(224 함수 본문으로 돌리고 표지 함수를 지운다).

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
    select sc.raw_signal_id, sc.scopes, sc.forms, public.mfds_entp_key(sc.firm_name) as k
      from public.mfds_signal_scope sc
     where sc.source_kind = 'admin-action'
       and sc.scopes && array['firm', 'gmp_cert', 'dosage_form']::text[]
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
                         'kinds', '["own"]'::jsonb,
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
               'summary', coalesce((select string_agg(f.finding_text_ko, E'\n' order by f.finding_id)
                                      from public.findings f
                                     where f.raw_signal_id = o.raw_signal_id and f.scope_status = 'ok'
                                       and f.review_status <> 'rejected' and f.finding_text_ko <> ''), ''),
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
      ) all_items), '[]'::jsonb));
$$;

revoke all on function public.member_signal_list_for(uuid, text) from public, anon, authenticated, service_role;

-- 회사 찾기: 222 결과(permits true) + 회수·처분을 받았으나 허가 자료에 없는 업체(permits false).
--   후보는 223 mfds_signal_scope 의 업체명 가운데 업체 키가 허가 표에 없고, 회원 목록에 나올 원문(공개된 국문 지적)이 하나 이상인 것.
--   같은 업체 키는 한 줄(허가 회사와 후보가 같은 키면 허가 쪽 한 줄만). 키가 다르면 두 줄 — permits·회수·처분 수로 구분된다.
--   후보 줄의 numbers 는 번호 없음 하나(화면은 '키|-' 로 등록). 숫자 찾기(허가번호)는 222 만 본다.
--   원문 업체명은 223 표에 이미 있는 것을 읽기만 한다. 사업자번호·주소는 읽지 않는다.
create or replace function public.member_firm_search(p_query text, p_limit integer default 20)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with q as (
    select public.mfds_entp_key(p_query) as k, least(greatest(coalesce(p_limit, 20), 1), 50) as lim
  ), base as (
    select public.mfds_permit_firm_search(p_query, p_limit) as r
  ), sig as (
    select public.mfds_entp_key(sc.firm_name) as k, sc.firm_name, sc.source_kind, r.published_date
      from q, public.mfds_signal_scope sc
      join public.raw_signals r on r.raw_signal_id = sc.raw_signal_id
     where q.k !~ '^[0-9]+$' and char_length(q.k) >= 2
       and sc.firm_name <> ''
       and strpos(public.mfds_entp_key(sc.firm_name), q.k) > 0
       and r.source = 'MFDS' and r.source_kind in ('recall-quality', 'admin-action')
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
       and exists (select 1 from public.findings f
                    where f.raw_signal_id = r.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
  ), cand as (
    select s.k, mode() within group (order by s.firm_name) as entp_name,
           count(*) filter (where s.source_kind = 'recall-quality')::integer as recalls,
           count(*) filter (where s.source_kind = 'admin-action')::integer as actions,
           max(s.published_date) as last_published
      from sig s
     where s.k <> ''
       and not exists (select 1 from public.mfds_permit_item i where i.entp_key = s.k)
     group by s.k
  ), cand_top as (
    select c.*, row_number() over (order by c.recalls + c.actions desc, c.k) as n
      from cand c
  )
  select jsonb_build_object(
    'query', p_query,
    'items', (select coalesce(jsonb_agg(x.it order by x.ord, x.n), '[]'::jsonb) from (
        select 0 as ord, b.n, b.it || '{"permits": true}'::jsonb as it
          from base, jsonb_array_elements(base.r -> 'items') with ordinality as b(it, n)
        union all
        select 1, c.n,
               jsonb_build_object('entp_key', c.k, 'entp_name', c.entp_name, 'entp_eng_name', null,
                                  'active', 0, 'total', 0, 'sample_items', '[]'::jsonb,
                                  'numbers', jsonb_build_array(jsonb_build_object('entp_no', null, 'entp_name', c.entp_name,
                                                                                  'active', 0, 'total', 0)),
                                  'permits', false, 'recalls', c.recalls, 'actions', c.actions,
                                  'last_published', c.last_published)
          from cand_top c
         where c.n <= (select lim from q)) x),
    'more', coalesce((select (r ->> 'more')::boolean from base), false)
            or (select count(*) from cand) > (select lim from q));
$$;
revoke all on function public.member_firm_search(text, integer) from public, anon, authenticated;
grant execute on function public.member_firm_search(text, integer) to authenticated, service_role;

-- 자동 연결(grm-mfds-signal-products.yml)이 이 migration 이 운영에 있는지 묻는 표지(번호가 바뀌어도 그대로 1). 서버 열쇠에만 연다.
create or replace function public.mfds_member_signal_own_ready()
returns integer
language sql
immutable
set search_path = public
as $$ select 1 $$;
revoke all on function public.mfds_member_signal_own_ready() from public, anon, authenticated;
grant execute on function public.mfds_member_signal_own_ready() to service_role;
