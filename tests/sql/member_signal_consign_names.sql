-- 별도 빈 테스트 DB 에서만 실행한다. 240(처분문에 이름이 적힌 위탁 제품)을 239 까지 올린 자리에 얹는다. 업체·제품·처분은 지어낸 것이다.
\set ON_ERROR_STOP on
\ir member_signal_ema_nitrosamine.sql

create temp table q3 (seq text, name text, firm text, maker text, chart text, ago integer default 900);
insert into q3 values
  ('500000001', '이름당의정', '이름제약(주)', '정우리제조(주)', E'(내수용) 장용피를 한 필름코팅정\n(수출용) 장용피를 한 당의정', 900),   -- 이름이 적혔다
  ('500000002', '옆집당의정', '이름제약(주)', '정우리제조(주)', '장용피를 한 당의정', 900),                                             -- 적히지 않았다
  ('500000003', '이름액', '이름제약(주)', '정우리제조(주)', '갈색의 액제', 900),
  ('500000004', '이름연조엑스', '이름제약(주)', '정우리제조(주)', '갈색의 연조엑스', 900),
  ('500000005', '이름단', '이름제약(주)', '정우리제조(주)', '갈색의 소형환제', 900),
  ('500000006', '이름모름', '이름제약(주)', '정우리제조(주)', '흰색', 900),
  ('500000011', '장용든캡슐(가성분)', '이름제약(주)', '캡슐제조(주)', '원형 장용정이 들어있는 경질캡슐제', 900),   -- 이름이 적혔다
  ('500000012', '같은모양캡슐', '옆집제약(주)', '캡슐제조(주)', '원형 장용정이 들어있는 경질캡슐제', 900),         -- 모양이 같다
  ('500000013', '장용연질캡슐', '옆집제약(주)', '캡슐제조(주)', '장용성 연질캡슐', 900),
  ('500000014', '서방캡슐', '옆집제약(주)', '캡슐제조(주)', '서방성 펠렛이 든 경질캡슐', 900),
  ('500000015', '나중캡슐', '이름제약(주)', '캡슐제조(주)', '경질캡슐', -200),                                   -- 이름이 같아도 처분이 끝난 뒤 허가
  ('500000021', '쌍둥이정(5mg)', '이름제약(주)', '여럿제조(주)', '흰색', 900),
  ('500000022', '쌍둥이정(10mg)', '이름제약(주)', '여럿제조(주)', '흰색', 900),
  ('500000023', '갈래캡슐', '이름제약(주)', '여럿제조(주)', '경질캡슐', 900),                                    -- 정제·캡슐제 두 정지, 이름은 하나
  ('500000024', '남이맡긴시럽', '이름제약(주)', '딴곳제조(주)', '시럽', 900),                                    -- 이름은 적혔으나 다른 제조소
  ('500000025', '붙는첩부제', '이름제약(주)', '첩부제조(주)', '첩부제', 900),
  ('500000026', '붙는패치', '이름제약(주)', '첩부제조(주)', '패치', 900),
  ('500000027', '같은상표시럽', '이름제약(주)', '여럿제조(주)', '시럽', 900),
  ('500000028', '같은상표시럽', '옆집제약(주)', '여럿제조(주)', '시럽', 900);                                    -- 위탁사까지 적혀야 하나로 정해진다
do $$ begin
  if (public.mfds_permit_upsert((select jsonb_agg(jsonb_build_object('item_seq', seq, 'item_name', name, 'entp_name', firm, 'entp_key', public.mfds_entp_key(firm),
        'entp_no', '13', 'cancel_name', '정상', 'cnsgn_manuf', maker, 'chart', chart, 'item_permit_date', t.day(-ago), 'content_sha', repeat('c', 64))) from q3), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;
create temp table d3 (id text, firm text);
insert into d3 values ('n-coat', '정우리제조(주)'), ('n-cap', '캡슐제조(주)'), ('n-two', '여럿제조(주)'), ('n-plaster', '첩부제조(주)');
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json)
  select id, 'MFDS', 'admin-action', t.day(-5), '[행정처분] ' || id || ' — ' || firm, firm, 'https://example.test/' || id, '{}' from d3;
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status, source, document_type, firm_name)
  select 'f-' || id, id, '원문', '사유', 'KO', 'ok', 'accepted', 'MFDS', 'admin-action', firm from d3;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version)
  select id, 'admin-action', firm, '{dosage_form}', '{}', repeat('1', 64), 't' from d3;
-- 위탁사가 적힌 이름은 앞에서부터 own 줄로 보였다
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name) values ('n-cap', 1, '500000011', 'name', 'consignor', '장용든캡슐', '이름제약(주)');

create function t.stops3(p_names boolean) returns jsonb language sql stable as $$
  select t.stops() || jsonb_agg(jsonb_build_object('raw_signal_id', id, 'ordinal', ord, 'firm_name', firm, 'label', label, 'label_en', 'Manufacturing suspended',
           'stop_from', t.day(-1), 'stop_to', t.day(14), 'forms', forms, 'near', near) || case when p_names then jsonb_build_object('names', names) else '{}' end)
    from (values
      ('n-coat', 1, '정우리제조(주)', '장용성필름코팅정 제조업무정지', '["ec-tab"]'::jsonb, '[]'::jsonb, '[{"name":"이름당의정"},{"name":"품질관리 업무규정"}]'::jsonb),
      ('n-cap', 1, '캡슐제조(주)', '캡슐제 제조업무정지', '["cap"]', '["ec-cap","softcap","sr-cap"]', '[{"name":"장용든캡슐","firm":"이름제약(주)"},{"name":"나중캡슐"}]'),
      ('n-two', 1, '여럿제조(주)', '정제 제조업무정지', '["tab"]', '["sr-tab"]', '[{"name":"갈래캡슐"},{"name":"남이맡긴시럽"},{"name":"같은상표시럽","firm":"옆집제약(주)"}]'),
      ('n-two', 2, '여럿제조(주)', '캡슐제 제조업무정지', '["cap"]', '["ec-cap"]', '[{"name":"갈래캡슐"},{"name":"남이맡긴시럽"},{"name":"같은상표시럽","firm":"옆집제약(주)"}]'),
      ('n-plaster', 1, '첩부제조(주)', '첩부제 제조업무정지', '["plaster"]', '["patch","cata"]', '[]')) v(id, ord, firm, label, forms, near, names) $$;
create function t.v(p_raw text) returns jsonb language sql as $$
  select jsonb_object_agg(k, s) from (select substr(item_seq, 8) || ':' || ordinal as k, verdict as s
    from public.member_consign_links(array(select item_seq from public.mfds_permit_item)) where raw_signal_id = p_raw) x $$;

-- 앞(238): 이름이 적혀 있어도 제형만 본다
select public.mfds_signal_stop_replace(t.stops3(false), 12);
select t.ok(t.v('n-coat') = '{"01:1":"near","02:1":"near","03:1":"noform","04:1":"noform","05:1":"noform","06:1":"noform"}', '238 의 필름코팅정 ' || t.v('n-coat')::text);
select t.ok(t.v('n-cap') = '{"11:1":"near","12:1":"near","13:1":"near","14:1":"near","15:1":"late"}' and t.v('n-plaster') = '{"25:1":"near","26:1":"near"}', '238 의 캡슐제와 첩부제');
select t.ok(t.item('mfds-raw:n-cap', '이름제약') is not null and t.item('mfds-consign:n-cap', '이름제약') is null, '238 에서는 이름 줄로만 보였다');
insert into t.snap select 'names0', public.member_signal_list_for(null, '이름제약'), null;
insert into t.snap select 'names1', public.member_signal_list_for(null, '가상제약'), null;

\ir ../../web/migrations/240_member_signal_consign_names.sql

-- 표를 다시 채우기 전: 이름 칸이 비어 있어도 오류가 없다
select t.ok(t.v('n-cap') = '{"11:1":"near","12:1":"near","13:1":"near","14:1":"near","15:1":"late"}', '채우기 전');
select t.ok(public.mfds_signal_stop_replace(t.stops3(true), 12) @> '{"rows":13,"removed":0,"named":5}', '채움 ' || public.mfds_signal_stop_replace(t.stops3(true), 12)::text);
select t.ok(public.mfds_signal_stop_replace(t.stops3(true), 12) @> '{"written":0}', '같으면 쓰지 않는다');
select t.ok(public.mfds_item_name_key('‘가나 캅셀’(다라)[마바]') = '가나캡슐' and public.mfds_item_name_key('가나 정(다라)', true) = '가나정(다라)'
        and public.mfds_item_name_key('가나정(다(라)마)') = '가나정' and public.mfds_item_name_key(null) = '', '이름 견주는 꼴');

select t.ok(t.v('n-coat') = '{"01:1":"link","02:1":"near","06:1":"noform"}', '이름이 적힌 것만, 액·연조엑스·환은 세지 않는다 ' || t.v('n-coat')::text);
select t.ok(t.v('n-cap') = '{"11:1":"link","12:1":"link","13:1":"near","14:1":"near","15:1":"late"}', '모양이 같은 캡슐까지, 연질·서방은 그대로 ' || t.v('n-cap')::text);
select t.ok(t.v('n-two') = '{"21:1":"link","22:1":"link","23:2":"link","28:1":"link","28:2":"link"}', '정지가 둘이면 제형이 맞는 쪽에만, 다른 제조소와 다른 위탁사는 빼고 ' || t.v('n-two')::text);
select t.ok(t.v('n-plaster') = '{"25:1":"link","26:1":"near"}' and public.mfds_item_form('가나첩부제스트롱(다)') = 'plaster' and public.mfds_item_form('가나패치') = 'patch', '첩부제');

-- 이름이 하나로 정해지지 않으면 고르지 않는다. 규격까지 적혔으면 그것
create function t.named(p jsonb) returns text[] language plpgsql as $$ begin
  perform public.mfds_signal_stop_replace(t.stops3(true) || jsonb_build_array(jsonb_build_object('raw_signal_id', 'n-two', 'ordinal', 3, 'firm_name', '여럿제조(주)',
    'label', 'x', 'label_en', 'x', 'stop_from', t.day(-1), 'forms', '["inj"]'::jsonb, 'near', '[]'::jsonb, 'names', p)), 12);
  return (select named from public.mfds_signal_stop where raw_signal_id = 'n-two' and ordinal = 3); end $$;
select t.ok(not t.named('[{"name":"쌍둥이정"}]') && '{500000021,500000022}', '규격이 둘이면 고르지 않는다');
select t.ok(t.named('[{"name":"쌍둥이정(10 mg)"}]') @> '{500000022}' and not t.named('[{"name":"쌍둥이정(10 mg)"}]') && '{500000021}', '규격까지 같은 것');
select t.ok(not t.named('[{"name":"둥이정"}]') && '{500000021,500000022}' and not t.named('[{"name":"가"}]') && '{500000021}', '일부만 같은 것은 아니다');
select public.mfds_signal_stop_replace(t.stops3(true), 12);

-- 한 처분은 한 줄: 앞에서 이름으로 보이던 제품은 위탁 제조소 줄로 옮기고 두 번 보이지 않는다
select t.ok(t.item('mfds-raw:n-cap', '이름제약') is null and t.item('mfds-consign:n-cap', '이름제약') #> '{match,seqs}' = '["500000011"]', '이름 줄은 빠지고 위탁 줄 하나');
select t.ok(t.item('mfds-consign:n-cap', '옆집제약') #> '{match,seqs}' = '["500000012"]', '모양이 같은 제품의 회사');
select t.ok(t.item('mfds-consign:n-coat', '이름제약') #> '{match,seqs}' = '["500000001"]' and t.item('mfds-raw:n-coat', '이름제약') is null, '전에는 아무 줄도 없던 제품');
select t.ok((select max(n) from (select i ->> 'url' u, s, count(*) n from jsonb_array_elements(t.items('이름제약')) i, jsonb_array_elements_text(i #> '{match,seqs}') s
                                  where i ->> 'kind_code' = 'action' group by 1, 2) z) = 1, '같은 처분과 제품이 두 줄에 없다');
select t.ok((select count(*) = count(distinct i ->> 'id') from jsonb_array_elements(t.items('이름제약')) i), '줄 번호가 겹치지 않는다');
-- 이름을 싣지 않은 앞의 처분은 그대로
select t.ok((select s.list -> 'items' = t.items('가상제약') from t.snap s where label = 'names1'), '238 시험의 회사는 그대로');
select t.ok(public.mfds_consign_report() #>> '{held,noform}' = '2', '읽지 못함은 상관있는 것만 센다 ' || (public.mfds_consign_report() -> 'held')::text);

select t.ok(not has_function_privilege(r, f, 'execute'), '함수') from unnest(array['anon', 'authenticated']) r,
  unnest(array['public.mfds_item_name_key(text, boolean)', 'public.mfds_consign_shape(text, text, text)', 'public.member_consign_links(text[])', 'public.mfds_signal_stop_replace(jsonb, integer)']) f;
select t.ok(has_function_privilege('service_role', 'public.mfds_signal_stop_replace(jsonb, integer)', 'execute'), '작업은 부른다');

\ir ../../web/migrations/rollback/240_member_signal_consign_names_down.sql
select t.ok((select s.list = public.member_signal_list_for(null, '이름제약') from t.snap s where label = 'names0'), '되돌리면 처음과 같다');
select t.ok(to_regprocedure('public.mfds_item_name_key(text, boolean)') is null
        and not exists (select 1 from information_schema.columns where table_name = 'mfds_signal_stop' and column_name in ('named', 'shapes')), '남는 것이 없다');
\ir ../../web/migrations/240_member_signal_consign_names.sql
\ir ../../web/migrations/240_member_signal_consign_names.sql
select t.ok(public.mfds_signal_stop_replace(t.stops3(true), 12) @> '{"named":5}' and t.v('n-coat') ->> '01:1' = 'link', '두 번 올려도 같다');
\echo '240 확인 끝'
