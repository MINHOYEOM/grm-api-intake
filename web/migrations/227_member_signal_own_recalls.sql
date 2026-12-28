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
      join firms f on i.entp_key = f.k and coalesce(i.entp_no, '-') = f.no
    union all
    -- 등록 전 미리 보기: 후보 업체 키 하나의 제품 전부(허가번호 모두). 저장·기록하지 않는다. 로그인 확인은 바깥 함수.
    -- 두 갈래를 or 로 묶으면 색인(entp_key, entp_no)을 못 타 허가 표 전체를 읽는다. 값이 있으면 firms 는 비어 겹치지 않는다.
    select i.item_seq, i.entp_key, public.mfds_name_key(i.item_name),
           public.mfds_ingr_norm(coalesce(i.main_ingr_raw, '') || '|' || coalesce(i.ingr_raw, ''))
      from public.mfds_permit_item i
     where p_entp_key is not null and i.entp_key = p_entp_key
  ), hits as (
    select t.signal_id, 'seqs'::text as how, p.item_seq
      from public.mfds_member_signal_target t join prods p on t.item_seq = p.item_seq
    union
    select t.signal_id, 'check_seqs', p.item_seq
      from public.mfds_member_signal_target t
      join prods p on t.item_seq is null and t.entp_key is not null
                  and t.name_key = p.nk and t.entp_key = p.entp_key
  ), fam as (
    select s.id
      from public.mfds_member_signal s
     where s.active and s.match_by = 'families'
       and exists (select 1
                     from prods p,
                          jsonb_array_elements(s.match_rule -> 'families') f,
                          jsonb_array_elements_text(f -> 'stems') st
                    where char_length(public.mfds_ingr_norm(st)) >= 2
                      and strpos(p.ingr, public.mfds_ingr_norm(st)) > 0)
  ), own_link as (
    -- 등록 회사 제품에 이어진 회수·처분(223). code·name = 그 제품, check = 같은 업체 제품 후보가 여럿(확인 필요).
    select sp.raw_signal_id,
           jsonb_agg(distinct sp.item_seq) filter (where sp.basis in ('code', 'name')) as seqs,
           jsonb_agg(distinct sp.item_seq) filter (where sp.basis = 'check') as check_seqs,
           -- 원문의 업체가 이 회사가 아니면(코드가 다른 회사 것) 원문 업체명을 그대로 보인다
           jsonb_agg(distinct sp.firm_name) filter (where sp.firm_name <> ''
                                                     and public.mfds_entp_key(sp.firm_name) is distinct from p.entp_key) as other_firms
      from public.mfds_signal_product sp
      join prods p on p.item_seq = sp.item_seq
     group by sp.raw_signal_id
  ), own_scope as (
    -- 그 회사가 받은 처분 가운데 제품 이름 없이 회사·적합판정·제형 전체에 미치는 것
    select sc.raw_signal_id, sc.scopes, sc.forms
      from public.mfds_signal_scope sc
     where sc.source_kind = 'admin-action'
       and sc.scopes && array['firm', 'gmp_cert', 'dosage_form']::text[]
       and public.mfds_entp_key(sc.firm_name) in (select distinct p.entp_key from prods p)
  ), own_unlisted as (
    -- 등록 회사 자신의 제품인데 허가 자료에서 이 회사 품목으로 찾지 못한 것: 품목코드가 허가 표에 없거나(223 basis code),
    -- 품목을 못 찾았거나(none), 코드가 허가 표에서 다른 회사 것인 줄(check). 이 회사 허가 품목이면 own_link 몫이다.
    select sp.raw_signal_id,
           jsonb_agg(distinct sp.mention order by sp.mention) filter (where sp.mention <> '') as names
      from public.mfds_signal_product sp
     where sp.firm_name <> ''
       and public.mfds_entp_key(sp.firm_name) <> ''
       and public.mfds_entp_key(sp.firm_name) in (select distinct p.entp_key from prods p)
       and not exists (select 1 from public.mfds_permit_item i
                        where i.item_seq = sp.item_seq and i.entp_key = public.mfds_entp_key(sp.firm_name))
     group by sp.raw_signal_id
  ), own as (
    select r.raw_signal_id, r.source_kind, r.title, r.published_date, r.official_url, r.ingested_at,
           l.seqs, l.check_seqs, l.other_firms, o.scopes, o.forms, (u.raw_signal_id is not null) as unlisted, u.names as unlisted_names
      from (select raw_signal_id from own_link union select raw_signal_id from own_scope
            union select raw_signal_id from own_unlisted) x
      join public.raw_signals r on r.raw_signal_id = x.raw_signal_id
      left join own_link l on l.raw_signal_id = x.raw_signal_id
      left join own_scope o on o.raw_signal_id = x.raw_signal_id
      left join own_unlisted u on u.raw_signal_id = x.raw_signal_id
     where r.source = 'MFDS' and r.source_kind in ('recall-quality', 'admin-action')
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
       -- 지적사항 공개 조건(findings_public_read 와 같은 식)을 만족하는 글이 하나도 없는 원문은 뺀다.
       -- 운영 12-29: 회수 16건이 모두 겹친 글로 묶여 superseded — 같은 제목·업체의 공개된 쪽이 남는다.
       and exists (select 1 from public.findings f
                    where f.raw_signal_id = r.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
  ), picked as (
    select s.*,
           case when s.match_by = 'families' then s.match_rule
                else jsonb_build_object(s.match_by,
                       (select jsonb_agg(h.item_seq order by h.item_seq) from hits h
                         where h.signal_id = s.id and h.how = s.match_by))
           end as match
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
                                    where st.job = 'signal_link'))),
    'items', coalesce((
      select jsonb_agg(obj order by pub desc, oid) from (
      select p.published as pub, p.id as oid,
               jsonb_build_object(
                 'id', p.id, 'kind_code', p.kind_code, 'kind', p.kind, 'kind_en', p.kind_en,
                 'src', p.src, 'src_en', p.src_en, 'title', p.title, 'title_en', p.title_en,
                 'summary', p.summary, 'summary_en', p.summary_en, 'published', p.published,
                 'url', p.url, 'ref', p.ref, 'match', p.match)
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
               'match', jsonb_strip_nulls(jsonb_build_object('seqs', o.seqs, 'check_seqs', o.check_seqs)))
             || jsonb_strip_nulls(jsonb_build_object(
               'reach', nullif(coalesce(to_jsonb(o.scopes), '[]'::jsonb)
                               || case when o.unlisted then '["unlisted_item"]'::jsonb else '[]'::jsonb end, '[]'::jsonb),
               'forms', case when cardinality(o.forms) > 0 then to_jsonb(o.forms) end,
               -- 허가 목록에 없는 제품: 원문에 적힌 제품명 그대로
               'unlisted_items', o.unlisted_names,
               -- 이 회사 허가 품목 코드가 다른 회사 이름으로 적힌 원문: 그 업체명 그대로
               'other_firms', o.other_firms))
        from own o
      ) all_items), '[]'::jsonb));
$$;

revoke all on function public.member_signal_list_for(uuid, text) from public, anon, authenticated, service_role;

-- 자동 연결(grm-mfds-signal-products.yml)이 이 migration 이 운영에 있는지 묻는 표지(번호가 바뀌어도 그대로 1). 서버 열쇠에만 연다.
create or replace function public.mfds_member_signal_own_ready()
returns integer
language sql
immutable
set search_path = public
as $$ select 1 $$;
revoke all on function public.mfds_member_signal_own_ready() from public, anon, authenticated;
grant execute on function public.mfds_member_signal_own_ready() to service_role;
