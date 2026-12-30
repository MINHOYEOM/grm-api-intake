-- 233 국문 칸이 빈 식약처 공개 글을 업체 이력·회원 시그널에서도 보이게 (2026-12-30, 미적용)
--
-- 식약처 글은 원문이 국문이라 국문 칸(finding_text_ko)이 비어도 공개다(공개 조건: 국문 칸이 있거나 finding_language = 'KO').
-- 두 함수는 공개 조건으로 줄을 고르고도 글은 국문 칸만 읽어, 매일 국문 다듬기가 채울 때까지 글이 비었다.
--   firm_mfds_timeline      events[].text_ko  — 운영 12-30: 지적이 모두 빈 칸인 문서 41건(업체 40곳)
--   member_signal_list_for  items[].summary   — 같은 때 처분 3건·회수 2건
-- 고침: 국문 칸이 비고 finding_language = 'KO' 이면 finding_text 를 쓴다. 그 밖의 줄은 글자까지 같다.
-- 반환 모양·받는 값·security definer·search_path·시간 제한은 그대로다. create or replace 라 권한도 그대로 남는다.
-- 시작점: 운영 본문(12-30 prosrc). md5 firm_mfds_timeline 0013144c9c2322e24f186cb6e1f97b87 · member_signal_list_for 40d7e8b4a48c991f36a7d51cb0979492
-- 되돌리기: rollback/233_mfds_ko_original_text_down.sql

begin;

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
           -- 233: 국문 칸이 비었고 원문이 국문이면 원문을 쓴다
           string_agg(case when f.finding_text_ko <> '' then f.finding_text_ko
                           when f.finding_language = 'KO' then nullif(f.finding_text, '') end,
                      E'\n' order by f.finding_id) as text_ko,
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
  snap as (
    select s.snapshot_on as d, s.total_count as n
      from public.mfds_gmp_cert_snapshot s
     where s.complete
     order by s.snapshot_on desc
     limit 1
  ),
  fresh as (
    -- 집계라 스냅샷 기록이 없어도 한 줄(d null · ok false)이 나온다.
    select max(snap.d) as d,
           coalesce(bool_or(snap.n > 0 and (
             select count(*) from public.mfds_gmp_cert c2 where c2.last_seen_on >= snap.d
           ) >= 0.95 * snap.n), false) as ok
      from snap
  ),
  gkeys as materialized (
    select case when k.key <> '' then public.grm_firm_group_keys(k.key) else '{}'::text[] end as g from k
  ),
  hit as (
    select c.cert_id, c.valid_until, c.product_kind, c.dosage_group, c.factory_addr, c.firm_name,
           c.first_seen_on, c.last_seen_on,
           coalesce(nullif(btrim(c.bizrno), ''), 'n:' || public.grm_firm_event_key(c.firm_name)) as ident
      from public.mfds_gmp_cert c, gkeys, fresh
     where c.valid_until >= current_date
       and c.superseded_by is null
       and (public.grm_firm_event_key(c.firm_name) in (select ek from names)
            or c.firm_key = any(gkeys.g))
       and (not fresh.ok or c.last_seen_on >= fresh.d)
  ),
  certs as (
    select distinct on (h.ident, h.valid_until, h.product_kind, h.dosage_group, h.factory_addr)
           h.valid_until, h.product_kind, h.dosage_group, h.factory_addr, h.firm_name
      from hit h
     order by h.ident, h.valid_until, h.product_kind, h.dosage_group, h.factory_addr,
              h.last_seen_on desc, h.first_seen_on desc, h.cert_id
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
               'ref', e.ref,
               'product', nullif(btrim(e.j ->> 'PRDUCT'), ''),
               'reason', nullif(btrim(e.j ->> 'RTRVL_RESN'), ''),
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
               'address', nullif(btrim(c.factory_addr), ''),
               'firm_name', nullif(btrim(c.firm_name), '')
             ) order by c.valid_until desc)
        from certs c
    ), '[]'::jsonb)
  );
$$;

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
      ) all_items), '[]'::jsonb));
$$;

commit;
