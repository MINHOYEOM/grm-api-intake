-- 248 등록 회사가 직접 받은 회수·처분이 회원 화면에서 말없이 빠지지 않게 한다 (2026-12-31, 미적용, 대표 승인 뒤)
--
-- 앞선 것: 244(목록 함수)·238(위탁 제조소 처분)·230(공개된 원문 표). 245·247 이 있든 없든 똑같이 돌고, 뒤에 올려도 된다(고치는 자리가 겹치지 않는다).
-- 흠: 목록 함수의 회수·처분은 세 갈래뿐이었다 — 허가 제품에 이어진 것(own_link), 회사·적합판정·제형·임상·마약류 처분(own_scope),
--     제품 이름은 읽었으나 허가 목록에 없는 것(own_unlisted). 제품을 하나도 읽지 못한 처분은 셋 다 비켜 갔다.
--     12-31 운영: 허가 회사 200곳의 회수·처분을 모두 견줘 두 건(원료의약품 처분 1, '붙임 참조' 처분 1). 회수는 없다.
-- ① 나머지 전부(own_unplaced): 처분·회수를 받은 업체가 등록 회사인데 그 회사로 세 갈래 어디에도 걸리지 않은 것. 범위 코드를 늘리지 않는다.
--    reach 에 'unplaced'. 회사 전체 처분(firm)이 아니다. 제목은 원문 그대로이고 제품은 지어내지 않는다(match 가 비어 있다).
--    허가번호가 여럿인 회사를 일부 번호로만 등록해 그 제품이 목록에 없을 때도 여기로 온다.
-- ② 원료의약품 처분이면 reach 에 'api': 제목에 '원료의약품'이 있거나 원료의약품 등록번호(제20200825-210-J-723호 꼴)가 있고, 이어진 허가 제품이 없는 것.
-- ③ 점검(member_signal_own_missing): 허가 회사마다 실제 목록을 불러, 그 회사가 받은 회수·처분 가운데 목록에 없는 문서 번호를 돌려준다.
--    위의 규칙을 되풀이하지 않고 결과를 본다. 날마다 link_mfds_signal_products.py 가 몇 곳씩 나눠 부른다. 업체 이름은 돌려주지 않는다(next 는 이어 부를 자리).
-- 알림 메일(225·235)은 kind_code recall·action 을 이어진 제품이 없어도 보낸다. 고칠 것이 없다.
-- 되돌리기: rollback/248_member_signal_own_unplaced_down.sql

begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  -- 이미 들어 있으면(248 을 한 번 더 실행) 그대로 둔다
  if position('own_unplaced as (' in d) > 0 then
    return;
  end if;
  for x in select * from (values
    (1, $t$  ), own_insp as ($t$, $t$  ), own_unplaced as (
    -- 248 나머지 전부: 이 회사가 받은 회수·처분인데 위의 세 갈래에 이 회사로 걸리지 않은 것. 범위 코드로 고르지 않는다.
    select z.raw_signal_id, z.k
      from (select sc.raw_signal_id, public.mfds_entp_key(sc.firm_name) as k from public.mfds_signal_scope sc where sc.firm_name <> '' offset 0) z
     where z.k in (select k from fkeys)
       and not exists (select 1 from own_scope o where o.raw_signal_id = z.raw_signal_id)
       and not exists (select 1 from own_link l where l.raw_signal_id = z.raw_signal_id and l.keys ? z.k)
       and not exists (select 1 from own_unlisted u where u.raw_signal_id = z.raw_signal_id and u.keys ? z.k)
  ), own_insp as ($t$),
    (2, $t$u.names as unlisted_names,$t$, $t$u.names as unlisted_names,
           (n.raw_signal_id is not null) as unplaced,
           -- 248 원료의약품 처분: 제목(처분문 그대로)에 그 말이나 원료의약품 등록번호가 있고, 이어진 허가 제품이 없는 것
           (r.source_kind = 'admin-action' and l.seqs is null and l.check_seqs is null
            and r.title ~ '원료의약품|[0-9]{8}-[0-9]{2,3}-[A-Z]-[0-9]') as api,$t$),
    (3, $t$union select jsonb_array_elements_text(u.keys)) z(k)$t$, $t$union select jsonb_array_elements_text(u.keys) union select n.k) z(k)$t$),
    (4, $t$union select raw_signal_id from own_unlisted) x$t$, $t$union select raw_signal_id from own_unlisted union select raw_signal_id from own_unplaced) x$t$),
    (5, $t$      left join own_unlisted u on u.raw_signal_id = x.raw_signal_id$t$, $t$      left join own_unlisted u on u.raw_signal_id = x.raw_signal_id
      left join own_unplaced n on n.raw_signal_id = x.raw_signal_id$t$),
    (6, $t$and not (o.scopes is null and not o.unlisted and$t$, $t$and not (o.scopes is null and not o.unlisted and not o.unplaced and$t$),
    (7, $t$|| case when o.unlisted then '["unlisted_item"]'::jsonb else '[]'::jsonb end,$t$, $t$|| case when o.unlisted then '["unlisted_item"]'::jsonb else '[]'::jsonb end
                               || case when o.unplaced then '["unplaced"]'::jsonb else '[]'::jsonb end
                               || case when o.api then '["api"]'::jsonb else '[]'::jsonb end,$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '248: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

create or replace function public.member_signal_own_missing(p_after text default '', p_limit integer default 5)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with sc as materialized (
    select z.* from (select s.raw_signal_id, public.mfds_entp_key(s.firm_name) as k from public.mfds_signal_scope s where s.firm_name <> '' offset 0) z
     where z.k > coalesce(p_after, '')
  ), firm as materialized (
    select d.k from (select distinct k from sc) d
     where exists (select 1 from public.mfds_permit_item i where i.entp_key = d.k)
     order by d.k limit least(greatest(coalesce(p_limit, 5), 1), 20)
  ), shown as materialized (
    select f.k, i.item ->> 'id' as id
      from firm f cross join lateral jsonb_array_elements(public.member_signal_list_for(null, f.k) -> 'items') i(item)
  ), gone as (
    select s.raw_signal_id,
           case when exists (select 1 from public.findings_supersessions x where x.raw_signal_id = s.raw_signal_id) then 'duplicate'
                when not exists (select 1 from public.mfds_signal_pub p where p.raw_signal_id = s.raw_signal_id) then 'unpublished'
                else 'not_shown' end as why,
           (select greatest(0, extract(day from now() - r.ingested_at))::integer from public.raw_signals r where r.raw_signal_id = s.raw_signal_id) as days
      from sc s join firm f on f.k = s.k
     where not exists (select 1 from shown v where v.k = s.k and v.id = 'mfds-raw:' || s.raw_signal_id)
       -- 겹친 글로 묶인 원문은 남긴 쪽이 이 회사 목록에 있으면 나온 것이다
       and not exists (select 1 from public.findings_supersessions x
                         cross join lateral jsonb_array_elements_text(x.superseded_by) b(id)
                         join public.findings g on g.finding_id = b.id
                         join shown v on v.k = s.k and v.id = 'mfds-raw:' || g.raw_signal_id
                        where x.raw_signal_id = s.raw_signal_id)
  )
  select jsonb_build_object(
    'firms', (select count(*) from firm),
    'documents', (select count(*) from sc s join firm f on f.k = s.k),
    'missing', coalesce((select jsonb_agg(jsonb_build_object('why', g.why, 'days', g.days, 'doc',
                           coalesce((select min(nullif(f.document_id, '')) from public.findings f where f.raw_signal_id = g.raw_signal_id), g.raw_signal_id))
                           order by g.raw_signal_id) from gone g), '[]'::jsonb),
    'next', (select max(k) from firm));
$$;
comment on function public.member_signal_own_missing(text, integer) is
  '248 점검: 허가 회사가 받은 회수·처분 가운데 그 회사의 회원 목록에 없는 문서 번호와 까닭(not_shown·duplicate·unpublished), 들어온 지 며칠인지. next 를 p_after 로 이어 부르고, firms 가 0 이면 끝. 서비스 키만.';
revoke all on function public.member_signal_own_missing(text, integer) from public, anon, authenticated;
grant execute on function public.member_signal_own_missing(text, integer) to service_role;

commit;
