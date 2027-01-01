-- 245 되돌리기 — 목록 함수의 두 자리를 앞 것으로 돌리고, 품목 상세를 222 의 것으로, 245 가 만든 함수와 표를 지운다.
-- 표는 mfds_validity_sync.py --apply 로 다시 받는 것이라 지워도 잃는 자료가 없다.
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$      union all
      -- 245 품목허가 갱신 신청 기한
      select c.pub, c.oid, c.obj from public.member_signal_renewals(array(select item_seq from prods)) c
$t$, ''),
    (2, $t$      -- 245: 의약품 품목 유효기간 정보를 끝까지 받은 시각. 매일 받는다 — 2일이 지나면 late
      (select jsonb_build_object('name', '식약처 품목 유효기간', 'name_en', 'MFDS licence validity', 'kinds', '["term"]'::jsonb,
                                 'ok_at', max(st.state ->> 'last_ok'),
                                 'late', coalesce(max((st.state ->> 'last_ok')::timestamptz) < now() - interval '2 days', true))
         from public.mfds_permit_sync_state st where st.job = 'validity'),
$t$, '')) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '245 되돌리기: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

create or replace function public.mfds_permit_item_detail(p_item_seq text)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  select case when i.item_seq is null then null else
    (to_jsonb(i) - 'content_sha') || jsonb_build_object(
      'doc_links', jsonb_build_object(
        'ee', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/EE',
        'ud', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/UD',
        'nb', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/NB'),
      'detail_url', 'https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=' || i.item_seq,
      'ingredients', coalesce((
        select jsonb_agg(jsonb_build_object('m_code', c.m_code, 'name', c.name_raw, 'group_key', c.group_key,
                                            'kind', case when c.m_code = any(i.main_codes) then 'main' else 'excipient' end)
                         order by c.m_code)
          from public.mfds_ingredient_code c
         where c.m_code = any(i.main_codes || i.ingr_codes)), '[]'::jsonb),
      'changes', coalesce((
        select jsonb_agg(jsonb_build_object('id', ch.id, 'change_key', ch.change_key, 'seen_on', ch.seen_on, 'kind', ch.kind, 'fields', ch.fields,
                                            'before', ch.before, 'after', ch.after) order by ch.seen_on desc, ch.id desc)
          from (select * from public.mfds_permit_item_change x
                 where x.item_seq = i.item_seq order by x.seen_on desc, x.id desc limit 20) ch), '[]'::jsonb),
      'synced', (select s.state -> 'last_ok' from public.mfds_permit_sync_state s where s.job = 'delta'))
  end
  from (select 1) one
  left join public.mfds_permit_item i on i.item_seq = p_item_seq;
$$;

drop function if exists public.member_signal_renewals(text[]);
drop function if exists public.mfds_permit_validity_current();
drop function if exists public.mfds_permit_validity_finish(date, integer, integer);
drop function if exists public.mfds_permit_validity_upsert(jsonb, date);
drop table if exists public.mfds_permit_validity;
delete from public.mfds_permit_sync_state where job = 'validity';

commit;
