-- 209 식약처 적합판정만 있는 업체도 찾고 열 수 있게 한다 (국내 업체 규제 이력 2단계, 2026-12-24)
--
-- 1단계(203)는 공개 지적 문서가 있는 업체에만 적합판정을 붙였다. 적합판정 업체 409곳 중 162곳이 빠져 있었다.
--   아래 수는 12-24 에 다시 받고 207 까지 적용한 운영에서 다시 셌다(새로 여는 146곳의 유효한 판정서 178건).
--   · 10곳 — 이미 업체 키로 이어져 있다(이름 표기가 다름 4 · 영문 업체 1 · 공개 문서가 검토에서 빠짐 5).
--            205 가 업체 키로도 이으면서 열린다. 여기서 다시 잇지 않는다.
--   · 1곳  — 에스케이바이오텍(주): 이미 있는 FDA 실사 업체 화면과 같은 제조소다. ① 연결 규칙으로 잇는다.
--   · 146곳 — 우리 쪽 업체 화면이 없다. ② 적합판정만으로 연다. 주소 키는 원천 업체명 그대로다
--            (나중에 식약처 지적이 들어오면 findings.firm_key 가 같은 이름이라 같은 주소로 이어진다).
--   · 5곳  — 열지 않는다. 이름이 같은데 사업자번호가 둘 이상이거나(동명 업체), 번호가 비었거나,
--            다른 업체의 연결 후보로 적혀 있거나, 최신 원천 목록에 없다. 규칙이 스스로 거른다(명단을 적지 않는다).
--
-- 여는 조건(grm_mfds_cert_only_rows): 업체 키 없음 · 후보 없음 · 옛 표기 아님(204) · 오늘 기준 유효 ·
--   최신 완전 스냅샷에서 본 행(205 와 같은 95% 안전판) · 이름 키 하나에 사업자번호가 꼭 하나 ·
--   같은 이름의 공개 식약처 문서가 없음(있으면 그 업체 화면이 이미 보여 준다).
-- 사업자번호는 함수 안에서만 쓰고 어디에도 돌려주지 않는다.
--
-- 가산 전용: firm_mfds_timeline(205)·findings_firm_search(206)는 고치지 않는다. 화면이 두 함수를 덧붙여 부른다.
--   이 함수들이 없거나 실패하면 화면은 종전 그대로다.
-- 순서: 204·205·206·207 과 12-24 다시 받기까지 운영에 적용돼 있다. 그 뒤에 209.
-- 되돌리기: rollback/209_firm_mfds_cert_only_down.sql.

begin;

-- ① 확정 연결 규칙 1건. 사업자번호는 원장에서 읽는다(이 파일에 적지 않는다). 번호가 둘 이상이면 넣지 않는다.
insert into public.mfds_gmp_cert_link_rule
  (bizrno, cert_firm_name, firm_key, status, method, confidence, evidence, decided_on)
select max(btrim(c.bizrno)), '에스케이바이오텍(주)', 'sk biotek (sejong plant)', 'confirmed',
       'english_name_and_site', 0.95,
       '영문 업체명 SK Biotek (Sejong Plant)(FDA 483) · 제조소 주소 같음(80, Myeonghaksandan-Ro, Yeondong-Myeon, Sejong = 판정서의 세종 연동면 명학산단로 80)',
       date '2026-12-24'
  from public.mfds_gmp_cert c
 where c.firm_name = '에스케이바이오텍(주)' and btrim(c.bizrno) ~ '^[0-9]{10}$'
having count(distinct btrim(c.bizrno)) = 1
on conflict (bizrno, cert_firm_name, firm_key) do nothing;

select public.grm_link_mfds_gmp_cert();

-- ② 적합판정만으로 열 업체의 유효한 행. 안쪽 함수라 방문자에게는 닫는다.
create or replace function public.grm_mfds_cert_only_rows()
returns table (ek text, firm_key text, firm_name text, valid_until date, product_kind text, dosage_group text,
               address text)
language sql
stable
security definer
set search_path = public
as $$
  with snap as (
    select s.snapshot_on as d, s.total_count as n
      from public.mfds_gmp_cert_snapshot s
     where s.complete
     order by s.snapshot_on desc
     limit 1
  ),
  fresh as (
    select max(snap.d) as d,
           coalesce(bool_or(snap.n > 0 and (
             select count(*) from public.mfds_gmp_cert c2 where c2.last_seen_on >= snap.d
           ) >= 0.95 * snap.n), false) as ok
      from snap
  ),
  cert as materialized (
    select c.*, public.grm_firm_event_key(c.firm_name) as ek
      from public.mfds_gmp_cert c
     where c.superseded_by is null
  ),
  -- 이름 키 하나에 사업자번호가 꼭 하나일 때만 한 업체로 본다(기한 지난 행까지 넣어 센다).
  one as (
    select cert.ek
      from cert
     group by cert.ek
    having count(distinct btrim(cert.bizrno)) = 1
       and bool_and(coalesce(btrim(cert.bizrno), '') <> '')
       and bool_and(cert.firm_key is null and cert.candidate_firm_key is null)
  ),
  shown as materialized (
    select distinct public.grm_firm_event_key(z.firm_name) as ek
      from (select distinct f.firm_name
              from public.findings f
             where f.source = 'MFDS'
               and f.scope_status = 'ok' and f.review_status <> 'rejected'
               and (f.finding_text_ko <> '' or f.finding_language = 'KO')) z
  ),
  hit as (
    select cert.*
      from cert join one on one.ek = cert.ek cross join fresh
     where cert.valid_until >= current_date
       and (not fresh.ok or cert.last_seen_on >= fresh.d)
       and not exists (select 1 from shown where shown.ek = cert.ek)
  ),
  -- 표기가 여럿이면 가장 최근에 본 이름 하나를 주소 키로 쓴다.
  named as (
    select distinct on (hit.ek) hit.ek, hit.firm_name
      from hit
     order by hit.ek, hit.last_seen_on desc, hit.first_seen_on desc, hit.firm_name
  )
  select distinct hit.ek, named.firm_name, named.firm_name, hit.valid_until,
         coalesce(hit.product_kind, ''), coalesce(hit.dosage_group, ''), coalesce(btrim(hit.factory_addr), '')
    from hit join named on named.ek = hit.ek;
$$;
revoke all on function public.grm_mfds_cert_only_rows() from public, anon, authenticated;

-- ③ 업체 화면: firm_mfds_timeline 과 같은 모양(events 는 늘 빈 배열). 열지 않는 업체면 certs 가 빈다.
create or replace function public.firm_mfds_cert_only(p_firm_key text)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with k as (
    select case when char_length(btrim(coalesce(p_firm_key, ''))) between 1 and 200
                then btrim(p_firm_key) else '' end as key
  )
  select jsonb_build_object(
    'firm_key', (select key from k),
    'events', '[]'::jsonb,
    'certs', coalesce((
      select jsonb_agg(jsonb_build_object(
               'valid_until', r.valid_until,
               'product_kind', nullif(r.product_kind, ''),
               'dosage_group', nullif(r.dosage_group, ''),
               'address', nullif(r.address, ''),
               'firm_name', r.firm_name
             ) order by r.valid_until desc, r.address, r.product_kind)
        from public.grm_mfds_cert_only_rows() r, k
       where k.key <> '' and r.ek = public.grm_firm_event_key(k.key)
    ), '[]'::jsonb)
  );
$$;
revoke all on function public.firm_mfds_cert_only(text) from public, anon, authenticated;
grant execute on function public.firm_mfds_cert_only(text) to anon, authenticated;

-- ④ 업체 찾기: 적합판정 업체명으로 찾는다. 업체 키로 이어진 업체는 그 화면으로 보낸다(휴젤주식회사 → hugel).
--    findings_firm_search 가 이미 찾아 주는 업체(그 화면의 공개 문서 업체명에 검색어가 있음)는 뺀다.
create or replace function public.mfds_cert_firm_search(p_q text default '', p_limit integer default 20)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with p as (
    select btrim(coalesce(p_q, '')) as q,
           '%' || replace(replace(replace(btrim(coalesce(p_q, '')), '\', '\\'), '%', '\%'), '_', '\_') || '%' as pat,
           least(greatest(coalesce(p_limit, 20), 1), 50) as lim
  ),
  snap as (
    select s.snapshot_on as d, s.total_count as n
      from public.mfds_gmp_cert_snapshot s
     where s.complete
     order by s.snapshot_on desc
     limit 1
  ),
  fresh as (
    select max(snap.d) as d,
           coalesce(bool_or(snap.n > 0 and (
             select count(*) from public.mfds_gmp_cert c2 where c2.last_seen_on >= snap.d
           ) >= 0.95 * snap.n), false) as ok
      from snap
  ),
  -- 화면(205)과 같은 행만 센다 — 최신 목록에서 사라진 행을 넣으면 찾기의 건수가 화면보다 많아진다.
  linked as (
    select c.firm_key, c.firm_name, c.valid_until, coalesce(c.product_kind, '') as product_kind,
           coalesce(c.dosage_group, '') as dosage_group, coalesce(btrim(c.factory_addr), '') as address
      from public.mfds_gmp_cert c, p, fresh
     where char_length(p.q) between 2 and 100
       and c.firm_key is not null
       and c.superseded_by is null
       and c.valid_until >= current_date
       and (not fresh.ok or c.last_seen_on >= fresh.d)
       and c.firm_name ilike p.pat
  ),
  linked_new as (
    select l.*
      from linked l
     where not exists (
       select 1 from public.findings f, p
        where f.firm_key = any(public.grm_firm_group_keys(l.firm_key))
          and f.scope_status = 'ok' and f.review_status <> 'rejected'
          and f.firm_name ilike p.pat)
  ),
  only_cert as (
    select r.firm_key, r.firm_name, r.valid_until, r.product_kind, r.dosage_group, r.address
      from public.grm_mfds_cert_only_rows() r, p
     where char_length(p.q) between 2 and 100 and r.firm_name ilike p.pat
  ),
  hit as (
    select a.firm_key, min(a.firm_name) as firm_name, count(*) as certs
      from (select * from linked_new union select * from only_cert) a
     group by a.firm_key
     order by min(a.firm_name), a.firm_key
     limit (select lim from p)
  )
  select jsonb_build_object('items', coalesce((
    select jsonb_agg(jsonb_build_object('firm_key', h.firm_key, 'firm_name', h.firm_name, 'certs', h.certs)
                     order by h.firm_name, h.firm_key)
      from hit h), '[]'::jsonb));
$$;
revoke all on function public.mfds_cert_firm_search(text, integer) from public, anon, authenticated;
grant execute on function public.mfds_cert_firm_search(text, integer) to anon, authenticated;

commit;
