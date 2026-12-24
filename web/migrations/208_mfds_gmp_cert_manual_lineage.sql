-- 208 식약처 GMP 적합판정 — 사람이 정한 잇기 (2026-12-24 추천안, 한 번 실행하는 자료 정정)
--
-- 순서: 204 → 적합판정 다시 받기(새 표기 행이 들어온 뒤) → 208. 받기 전에 돌리면 아무것도 고치지 않고 멈춘다.
-- 사업자번호는 이 파일에 적지 않는다. 한풍제약의 새 번호는 다시 받은 행에서 읽어 예외 명단에 넣는다.
--
-- 고치는 것(기대 건수)
--   예외 명단 +1        한풍제약 새 번호 → 우리 업체
--   잇는 짝 5           셀트리온 원료 1 · 부광유니파마 완제 2(옛 표기 둘 → 하나) · 한풍제약 완제 1 · 원료 1
--   처음 본 날 5        위의 새 행 4 + 셀트리온 원료의 다른 공장 1 → 2026-11-11
--   공개 판정서 -3      옛 표기 5 가 가려지고, 안 이어져 있던 한풍제약 새 행 2 가 보인다
-- 근거
--   한풍제약: 옛 번호로 회수된 품목(품목기준코드 202502660)이 식약처 품목허가에서는 새 번호로 나온다. 한풍제약
--     품목 465건의 업체허가번호는 하나이고 모두 새 번호다. 옛 번호는 법인 지점, 새 번호는 법인 본점 번호 형식이다.
--   부광유니파마: 사업자번호·주소·유효기한·제형이 같고 업체명 표기만 다르다.
--   셀트리온: 옛 행의 주소가 "인천광역시 연수구"뿐이라 두 공장 중 어느 쪽인지는 글자로 알 수 없다. 완제 판정서와
--     주소가 같은 쪽에 잇고, 다른 쪽은 처음 본 날만 맞춘다.
-- 하나라도 기대와 다르면 예외를 내고 전부 되돌아간다. 이미 적용했으면 알리고 끝난다.
-- 되돌리기: rollback/208_mfds_gmp_cert_manual_lineage_down.sql

do $$
declare
  k_first constant date := '2026-11-11';
  v_day date;            -- 새 행이 들어온 날 = 204 뒤 첫 완전한 스냅샷
  v_n integer; v_before integer; v_after integer;
begin
  create temp table _pair (old_id text primary key, new_id text, lin text, firm text, kind text, valid date) on commit drop;
  insert into _pair values
    ('gmpcert-c7a54b4f2f4dfe9ae779ca495f8805235c1ca6a8', 'gmpcert-af0477dc433509ea215e522d63835ac5da68300c',
     'gmpcert-c7a54b4f2f4dfe9ae779ca495f8805235c1ca6a8', '(주)셀트리온', '원료의약품', '2028-02-17'),
    ('gmpcert-d3814ca70b98aec111383dd77c65271eb08c65cc', 'gmpcert-d68933cd37908290f0a945cefc09d7c0e2fb1273',
     'gmpcert-d3814ca70b98aec111383dd77c65271eb08c65cc', '한국유니온제약(주)', '완제의약품', '2028-11-22'),
    ('gmpcert-3961c678fae6aa91c4d38380cb8887388ebe8abc', 'gmpcert-d68933cd37908290f0a945cefc09d7c0e2fb1273',
     'gmpcert-d3814ca70b98aec111383dd77c65271eb08c65cc', '부광유니파마(주)', '완제의약품', '2028-11-22'),
    ('gmpcert-c29b456e2b46347e8dc4b428953954ddc1aed738', 'gmpcert-c223947dc84c414561f8ad3d6cf7693ab33f74a0',
     'gmpcert-c29b456e2b46347e8dc4b428953954ddc1aed738', '(주)한풍제약', '완제의약품', '2028-02-15'),
    ('gmpcert-351302a7a8fdb6d1717b8e9dfc473cda894ea38e', 'gmpcert-fe4e5231580996abc7efb17df019ddcb458833e2',
     'gmpcert-351302a7a8fdb6d1717b8e9dfc473cda894ea38e', '(주)한풍제약', '원료의약품', '2028-02-15');
  -- 새 행 5: 짝의 새 행 넷 + 셀트리온 원료의 다른 공장(묶음은 그대로, 처음 본 날만).
  create temp table _new (new_id text primary key, lin text, firm text, kind text, valid date) on commit drop;
  insert into _new
    select distinct new_id, lin, case when firm like '한국유니온%' then '부광유니파마(주)' else firm end, kind, valid from _pair
    union all select 'gmpcert-e988deffc6c85eed2ed32d83ffbc3b4a34a265f2', 'gmpcert-e988deffc6c85eed2ed32d83ffbc3b4a34a265f2',
                     '(주)셀트리온', '원료의약품', date '2028-02-17';

  -- 이미 적용했는가(다섯 짝이 모두 기대한 새 행을 가리킨다).
  select count(*) into v_n from _pair p join public.mfds_gmp_cert o on o.cert_id = p.old_id and o.superseded_by = p.new_id;
  if v_n = 5 then
    raise notice '208: 이미 적용돼 있다';
    return;
  end if;

  -- 지금 값 확인
  select min(snapshot_on) into v_day from public.mfds_gmp_cert_snapshot where complete and snapshot_on > '2026-12-03';
  if v_day is null then
    raise exception '208: 적합판정을 다시 받은 기록이 없다 — 받은 뒤에 돌린다';
  end if;
  select count(*) into v_n from _pair p join public.mfds_gmp_cert o on o.cert_id = p.old_id
   where o.superseded_by is null and o.lineage_id = o.cert_id and o.firm_key is not null
     and (o.firm_name, o.product_kind, o.valid_until) = (p.firm, p.kind, p.valid) and o.last_seen_on < v_day;
  if v_n <> 5 then raise exception '208: 옛 행이 기대와 다르다(% / 5)', v_n; end if;
  select count(*) into v_n from _new x join public.mfds_gmp_cert n on n.cert_id = x.new_id
   where n.superseded_by is null and n.lineage_id = n.cert_id and n.first_seen_on = v_day
     and (n.firm_name, n.product_kind, n.valid_until) = (x.firm, x.kind, x.valid);
  if v_n <> 5 then raise exception '208: 새 행이 기대와 다르다(% / 5)', v_n; end if;
  -- 한풍제약: 새 행 둘은 번호가 같고, 옛 행의 번호와는 다르며, 그 까닭으로 이어지지 않았다.
  if (select count(distinct n.bizrno) = 1 and bool_and(n.bizrno <> '' and n.bizrno <> o.bizrno and n.firm_key is null
             and n.link_note = 'bizrno_conflict' and o.firm_key = '(주)한풍제약') and count(*) = 2
        from _pair p join public.mfds_gmp_cert o on o.cert_id = p.old_id join public.mfds_gmp_cert n on n.cert_id = p.new_id
       where p.firm = '(주)한풍제약') is not true then
    raise exception '208: 한풍제약 번호·연결 상태가 기대와 다르다';
  end if;
  -- 그 밖의 짝은 번호가 같다.
  if exists (select 1 from _pair p join public.mfds_gmp_cert o on o.cert_id = p.old_id join public.mfds_gmp_cert n on n.cert_id = p.new_id
              where p.firm <> '(주)한풍제약' and (o.bizrno <> n.bizrno or n.bizrno = '')) then
    raise exception '208: 같은 업체여야 할 짝의 번호가 다르다';
  end if;

  perform public.grm_link_mfds_gmp_cert();       -- 비교 기준을 지금 연결로 맞춘다
  select count(*) into v_before from public.mfds_gmp_cert_public();

  insert into public.mfds_gmp_cert_link_rule
    (bizrno, cert_firm_name, firm_key, status, method, confidence, evidence, decided_on)
  select distinct n.bizrno, n.firm_name, '(주)한풍제약', 'confirmed', 'name_and_address', 0.95,
         '208: 옛 번호로 회수된 품목(품목기준코드 202502660)이 식약처 품목허가에서 새 번호로 나온다 · 업체허가번호 하나 · 제조소 주소 같음',
         date '2026-12-24'
    from public.mfds_gmp_cert n
   where n.cert_id in ('gmpcert-c223947dc84c414561f8ad3d6cf7693ab33f74a0', 'gmpcert-fe4e5231580996abc7efb17df019ddcb458833e2');
  get diagnostics v_n = row_count;
  if v_n <> 1 then raise exception '208: 예외 명단 % (기대 1)', v_n; end if;

  update public.mfds_gmp_cert n set lineage_id = x.lin, first_seen_on = k_first from _new x where n.cert_id = x.new_id;
  get diagnostics v_n = row_count;
  if v_n <> 5 then raise exception '208: 새 행 갱신 % (기대 5)', v_n; end if;
  update public.mfds_gmp_cert o set lineage_id = p.lin from _pair p where o.cert_id = p.old_id and o.lineage_id <> p.lin;
  get diagnostics v_n = row_count;
  if v_n <> 1 then raise exception '208: 옛 행 묶음 갱신 % (기대 1)', v_n; end if;

  perform public.grm_link_mfds_gmp_cert();
  if (select count(*) from _pair p join public.mfds_gmp_cert o on o.cert_id = p.old_id
        join public.mfds_gmp_cert n on n.cert_id = p.new_id and n.firm_key = o.firm_key) <> 5 then
    raise exception '208: 새 행이 옛 행과 같은 업체로 이어지지 않았다';
  end if;
  v_n := public.grm_mfds_gmp_cert_supersede((select jsonb_object_agg(old_id, new_id) from _pair));
  if v_n <> 5 then raise exception '208: 옛 표기 표시 % (기대 5)', v_n; end if;

  select count(*) into v_after from public.mfds_gmp_cert_public();
  if v_after <> v_before - 3 then raise exception '208: 공개 판정서 % → % (기대 -3)', v_before, v_after; end if;
  raise notice '208: 예외 명단 1 · 잇기 5 · 처음 본 날 5 · 공개 판정서 % → %', v_before, v_after;
end $$;
