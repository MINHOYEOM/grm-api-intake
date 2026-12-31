-- 250 해외 시그널의 자료별 확인 시각
--
-- 앞서 있어야 하는 것: 132(수입경보), 222(mfds_permit_sync_state), 249. 회원 시그널 목록(236~248)의 함수는 바꾸지 않는다.
-- foreign_signals_for_entp·foreign_signals_for_firm 의 답에 checked 칸을 더한다. 시그널이 0줄인 회사에도, 이어진 해외 회사가 없어도 나온다.
--   checked = {fda_483, fda_warning_letter, fda_recall, fda_import_alert} 각각 {at, late}
--   at   = 확인을 마친 때. 새 문서가 들어온 때가 아니다. 한 번도 남지 않았으면 null.
--          앞의 셋은 시각(record_fda_checks.py 가 수집 끝에 적는다), 수입경보는 날짜(두 경보 가운데 늦게 확인한 쪽).
--   late = 매일 확인하는 자료가 사흘 넘게 확인되지 않았거나 at 이 null.
-- 249 를 다시 적용하면 checked 가 사라진다. 이어서 250 을 실행한다. 250 은 몇 번 실행해도 같다.
-- 되돌리기: rollback/250_foreign_source_checks_down.sql. 249 를 내리려면 250 을 먼저 내린다.

begin;

create or replace function public.foreign_source_checks()
returns jsonb
language sql
stable
set search_path = public
as $$
  select jsonb_object_agg(k.kind, jsonb_build_object('at', k.at, 'late', coalesce(k.seen < now() - interval '3 days', true)))
    from (select j.kind, st.state -> 'last_ok' ->> 'at' as at, (st.state -> 'last_ok' ->> 'at')::timestamptz as seen
            from (values ('fda_483'), ('fda_warning_letter'), ('fda_recall')) j(kind)
            left join public.mfds_permit_sync_state st on st.job = j.kind
          union all
          -- 그 날짜의 끝(한국 시각)부터 센다
          select 'fda_import_alert', min(d)::text, (min(d) + 1)::timestamp at time zone 'Asia/Seoul'
            from (select max(run_date) as d from public.import_alert_snapshot group by alert_no) a) k;
$$;
revoke all on function public.foreign_source_checks() from public, anon, authenticated;
grant execute on function public.foreign_source_checks() to service_role;

create or replace function public.foreign_signals_for_entp(p_entp_key text, p_limit integer default 50, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select public.foreign_signals_of(coalesce((select jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name, 'grp', grp))
                                               from public.foreign_member_links(p_entp_key)), '[]'::jsonb), p_limit, p_offset)
         || jsonb_build_object('checked', public.foreign_source_checks());
$$;

create or replace function public.foreign_signals_for_firm(p_country text, p_holder_key text, p_limit integer default 50, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select public.foreign_signals_of(coalesce((select jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name))
                                               from public.foreign_permit_firm where country = p_country and holder_key = p_holder_key), '[]'::jsonb), p_limit, p_offset)
         || jsonb_build_object('checked', public.foreign_source_checks());
$$;

revoke all on function public.foreign_signals_for_entp(text, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_signals_for_entp(text, integer, integer) to authenticated, service_role;
revoke all on function public.foreign_signals_for_firm(text, text, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_signals_for_firm(text, text, integer, integer) to authenticated, service_role;

commit;
