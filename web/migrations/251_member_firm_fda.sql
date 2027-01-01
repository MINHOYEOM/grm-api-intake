-- 251 국내 회사와 FDA 시설번호(FEI) 잇기 (2027-01-01, 미적용)
--
-- 앞선 것: 247·249·250. 249 나 250 을 다시 적용하면 이 잇기가 빠진다. 이어서 251 을 한 번 더 실행한다(몇 번 실행해도 같다).
-- 까닭: foreign_signals_for_entp(249)는 미국·EU 허가 회사와 이어진 국내 회사만 FDA 자료를 찾는다. 해외 허가가 없는 제조사는 483 을 받았어도 0줄이었다.
-- ① member_firm_fda  국내 회사 열쇠 ↔ FEI. 공식 문서에 FEI 와 주소가 함께 적혀 있고 그 주소가 그 회사의 제조소일 때만 사람이 넣는다.
--    이름이 비슷하다는 것만으로는 넣지 않는다. FEI 하나는 한 회사에만 든다. 한 회사에 FEI 가 여럿이면 여러 줄이다.
-- ② foreign_signals_of  FEI 가 같은 483·경고서한(firm_event 의 match_basis 'fei')과 시설이 확인된 수입경보를 더한다. 표기가 달라도 이어진다(by 'fei').
--    이름이 완전히 같은 것은 249 와 같은 규칙으로 잇는다. 이름과 FEI 가 모두 맞아도 문서 하나는 한 줄이다. FEI 를 넣지 않은 회사의 답은 249 와 같다.
-- ③ foreign_signals_for_entp  fda_linked(FDA 자료를 찾을 길이 있는가)를 더한다. false 면 0줄이 '없음'이 아니라 아직 잇지 않은 것이다. checked(250)는 그대로다.
-- 나가지 않는 것: 근거 메모(basis·evidence_url·checked_on).
-- 되돌리기: rollback/251_member_firm_fda_down.sql. 249·250 을 내리려면 251 을 먼저 내린다.

begin;

create table if not exists public.member_firm_fda (
  fei            text primary key check (fei ~ '^[0-9]{7,10}$'),
  entp_key       text not null check (entp_key <> '' and entp_key = public.mfds_entp_key(entp_key)),
  fda_name       text not null check (btrim(fda_name) <> ''),              -- 그 문서에 적힌 회사 이름 그대로
  basis          text not null check (btrim(basis) <> ''),                 -- 무엇을 보고 확인했는가
  evidence_url   text not null check (evidence_url like 'https://%'),
  checked_on     date not null
);
create index if not exists member_firm_fda_entp_idx on public.member_firm_fda (entp_key);
alter table public.member_firm_fda enable row level security;
revoke all on table public.member_firm_fda from public, anon, authenticated;
grant all on table public.member_firm_fda to service_role;

insert into public.member_firm_fda (fei, entp_key, fda_name, basis, evidence_url, checked_on) values
  ('3010479596', '삼성바이오로직스', 'Samsung Biologics Co., Ltd.',
   'FDA 483(2022-06 실사)에 회사 이름, 주소 300 Songdo bio-daero, Yeonsu-gu, Incheon 21987, FEI 가 함께 적혀 있다. 회사 누리집의 주소(인천 연수구 송도바이오대로 300)와 같다.',
   'https://www.fda.gov/media/180086/download', '2027-01-01'),
  ('3014286622', '에스케이바이오텍', 'SK Biotek Co., Ltd. (Sejong Plant)',
   'FDA 483(2026-06 실사)에 회사 이름, 주소 80 Myeonghaksandan-Ro, Yeondong-Myeon, Sejong 30068, FEI 가 함께 적혀 있다. 식약처 GMP 적합판정서의 제조소(세종특별자치시 연동면 명학산단로 80)와 같다.',
   'https://www.fda.gov/media/196547/download', '2027-01-01')
on conflict (fei) do update set entp_key = excluded.entp_key, fda_name = excluded.fda_name, basis = excluded.basis,
  evidence_url = excluded.evidence_url, checked_on = excluded.checked_on;

do $patch$
declare
  d text := replace(pg_get_functiondef('public.foreign_signals_of(jsonb, integer, integer)'::regprocedure), E'\r\n', E'\n');
  p text[] := array[
    [$t$    select x.country, x.holder_key, x.name, x.grp
$t$,
     $t$    select x.country, x.holder_key, x.name, x.grp, x.fei
$t$],
    [$t$      from jsonb_to_recordset(p_firms) as x(country text, holder_key text, name text, grp text) where x.holder_key <> ''),
$t$,
     $t$      from jsonb_to_recordset(p_firms) as x(country text, holder_key text, name text, grp text, fei text) where x.holder_key <> ''),
  ff as materialized (select fei, min(grp) as grp from f where fei <> '' group by fei),   -- 251: 사람이 확인한 FDA 시설
$t$],
    [$t$    select holder_key, (array_agg(name order by (grp = 'own') desc nulls last, country desc))[1] as name,
$t$,
     $t$    select holder_key, (array_agg(name order by (grp = 'own') desc nulls last, country desc) filter (where name is not null))[1] as name,
$t$],
    [$t$    select e.event_id, e.event_kind, 'company', 'firm_name', e.event_date, r.title, e.firm_name, c.grp, c.name, '[]', '[]', '[]',
$t$,
     $t$    select e.event_id, e.event_kind, 'company', case when s.fei is null then 'firm_name' else 'fei' end, e.event_date, r.title, e.firm_name, coalesce(c.grp, s.grp), c.name, '[]', '[]', '[]',
$t$],
    [$t$      join fk c on c.holder_key = e.k
$t$,
     $t$      left join fk c on c.holder_key = e.k
      left join ff s on s.fei = e.fei and e.match_basis = 'fei'
$t$],
    [$t$     where g.n > 0
$t$,
     $t$     where g.n > 0 and (c.holder_key is not null or s.fei is not null)
$t$],
    [$t$             where e.event_kind in ('fda_483', 'fda_warning_letter') offset 0) e
$t$,
     $t$             where e.event_kind in ('fda_483', 'fda_warning_letter') and (public.foreign_holder_key(e.firm_name) in (select holder_key from fk)
               or e.match_basis = 'fei' and e.fei in (select fei from ff)) offset 0) e
$t$],
    [$t$             c.grp, c.name, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, null::text, null::text, null::text, null::text,
$t$,
     $t$             coalesce(c.grp, s.grp), c.name, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, null::text, null::text, null::text, null::text,
$t$],
    [$t$        join fk c on c.holder_key = public.foreign_holder_key(l.firm_name)
$t$,
     $t$        left join fk c on c.holder_key = public.foreign_holder_key(l.firm_name)
        left join ff s on s.fei = k.fei
$t$],
    [$t$       where k.kind = 'fda_import_alert' and k.basis in ('name_address', 'name_zip', 'by_hand_address')
$t$,
     $t$       where k.kind = 'fda_import_alert' and k.basis in ('name_address', 'name_zip', 'by_hand_address') and (c.holder_key is not null or s.fei is not null)
$t$]];
begin
  if position('ff as materialized' in d) > 0 then return; end if;
  for i in 1 .. array_length(p, 1) loop
    if length(d) - length(replace(d, p[i][1], '')) <> length(p[i][1]) then
      raise exception '251: foreign_signals_of 의 %번째 자리를 하나로 찾지 못했다', i;
    end if;
    d := replace(d, p[i][1], p[i][2]);
  end loop;
  execute d;
end;
$patch$;

create or replace function public.foreign_signals_for_entp(p_entp_key text, p_limit integer default 50, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with l as materialized (
    select jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name, 'grp', grp) as j
      from public.foreign_member_links(p_entp_key)
    union all
    select jsonb_build_object('country', 'US', 'holder_key', public.foreign_holder_key(m.fda_name), 'grp', 'own', 'fei', m.fei)
      from public.member_firm_fda m where m.entp_key = p_entp_key and p_entp_key <> '')
  select public.foreign_signals_of(coalesce((select jsonb_agg(j) from l), '[]'::jsonb), p_limit, p_offset)
         || jsonb_build_object('checked', public.foreign_source_checks(), 'fda_linked', exists (select 1 from l where j ->> 'country' = 'US'));
$$;

revoke all on function public.foreign_signals_of(jsonb, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_signals_of(jsonb, integer, integer) to service_role;
revoke all on function public.foreign_signals_for_entp(text, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_signals_for_entp(text, integer, integer) to authenticated, service_role;

commit;
