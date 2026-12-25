-- 이름만 같은 다른 회사를 업체 화면에서 나눈다(2026-12-25).
--   delta pharma              : Ripley, Mississippi(FEI 3004034796) / Dorval, Canada(FEI 3003264747, 캐나다 보건부 문서)
--   custom compounding center : Little Rock, Arkansas(FEI 3002401385) / Los Alamitos, California(FEI 3009855773)
--   wellness pharmacy         : Birmingham, Alabama(FEI 1037746) / Winchester, Virginia(FEI 3011402879) - 별칭 105 가 묶었던 것
-- 근거는 483 머리의 주소·수령인과 FEI, 캐나다 보건부 문서의 도시다. 같은 그룹의 다른 공장은 나누지 않는다.
--
-- 방법: firm_key 생성 열의 식을 grm_firm_key(이름, FEI, 나라)로 바꾼다. 읽기 함수는 모두 firm_key 를 읽으므로 고치지 않는다.
-- 규칙에 없는 이름은 값이 그대로다. 짝: grm_findings.FIRM_KEY_SPLITS(tests/test_firm_key_split_214.py 가 고정).
--
-- 주의: 식을 바꾸면 findings(약 178MB)·fda_inspections 표를 새로 쓴다. 그동안 두 표를 읽지도 쓰지도 못한다.
-- 수집·발행이 없는 한가한 때 적용한다. 잠금을 5초 안에 못 얻으면 바뀐 것 없이 멈춘다. PostgreSQL 17 이상.
-- 되돌리기: rollback/214_firm_key_split_down.sql.
begin;
set local lock_timeout = '5s';
set local statement_timeout = '180s';

create or replace function public.grm_firm_key(p_name text, p_fei text, p_country text)
returns text
language sql
immutable
set search_path = public
as $$
  select case
    when b.k = 'delta pharma' and (b.fei = '3003264747' or (b.fei = '' and b.country = 'canada'))
      then 'delta pharma (canada)'
    when b.k = 'custom compounding center' and b.fei = '3009855773'
      then 'custom compounding center (los alamitos)'
    else b.k end
  from (select public.grm_normalize_firm_name(p_name) as k, btrim(coalesce(p_fei, '')) as fei,
               lower(btrim(coalesce(p_country, ''))) as country) b;
$$;
-- 두 표에 쓰는 역할은 service_role 뿐이다. 읽을 때는 저장된 값이라 이 함수를 부르지 않는다.
revoke all on function public.grm_firm_key(text, text, text) from public, anon, authenticated;
grant execute on function public.grm_firm_key(text, text, text) to service_role;

alter table public.findings
  alter column firm_key set expression as (public.grm_firm_key(firm_name, fei, site_country));
alter table public.fda_inspections
  alter column firm_key set expression as (public.grm_firm_key(legal_name, fei_number, country_name));

delete from public.firm_alias where alias_key = 'the wellness pharmacy' and canonical_key = 'wellness pharmacy';

-- 관심 업체: 나누기 전에는 한 키로 두 회사 소식을 다 받았다. 어느 쪽을 보려던 것인지 알 수 없으므로 나뉜 쪽도 더해
-- 알림이 끊기지 않게 한다(원래 등록은 그대로). 1인 50개 상한에 닿은 사람은 넣지 않는다(남은 자리만큼만).
insert into public.firm_watchlist (user_id, firm_key, firm_display)
select q.user_id, q.new_key, q.display
  from (
    select w.user_id, p.new_key, p.display, row_number() over (partition by w.user_id order by p.new_key) as rn,
           (select count(*) from public.firm_watchlist c where c.user_id = w.user_id) as have
      from public.firm_watchlist w
      join (values ('delta pharma', 'delta pharma (canada)', 'Delta Pharma Inc. (Dorval, Canada)'),
                   ('custom compounding center', 'custom compounding center (los alamitos)',
                    'Custom Compounding Center (Los Alamitos, California)'),
                   ('wellness pharmacy', 'the wellness pharmacy', 'The Wellness Pharmacy, LLC'),
                   ('the wellness pharmacy', 'wellness pharmacy', 'Wellness Pharmacy, Inc')
           ) as p(old_key, new_key, display) on p.old_key = w.firm_key
     where not exists (select 1 from public.firm_watchlist x where x.user_id = w.user_id and x.firm_key = p.new_key)
  ) q
 where q.have + q.rn <= 50
on conflict (user_id, firm_key) do nothing;

-- 비슷한 사례 표가 들고 있는 키도 맞춘다(같은 회사 문서를 거르는 데 쓴다).
update public.finding_similar_member m
   set firm_key = f.firm_key
  from public.findings f
 where f.finding_id = m.finding_id
   and f.firm_key in ('delta pharma (canada)', 'custom compounding center (los alamitos)')
   and m.firm_key is distinct from f.firm_key;
commit;
