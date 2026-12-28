-- [231 2026-12-29] 업체 화면 — 캐나다 실사 보고서의 시설 이름·도시.
--
-- 같은 날 여러 도시를 실사한 보고서가 화면에서 똑같은 줄로 보였다. 도시는 원문 저장분(raw_signals.raw_json)에 있으나
-- 그 표는 공개하지 않으므로, 화면에 이미 있는 공개 문서의 이름·도시·주만 돌려주는 읽기 함수를 더한다.
--   * 나라는 돌려주지 않는다 — 원문에 나라 칸이 없고 캐나다 밖 시설(인도·미국 등)의 보고서도 섞여 있다.
--   * 표·예약·데이터·기존 함수 변경 없음. 화면은 이 함수가 없으면(404) 종전 그대로다.
-- 되돌리기: web/migrations/rollback/231_firm_hc_sites_down.sql
-- 상태: 미적용 — 대표 승인 뒤 적용 담당이 실행한다.

begin;

create or replace function public.firm_hc_sites(p_refs text[])
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with q as (select distinct x from unnest(p_refs) x where x <> '' order by x limit 200),
  g as (
    select r.raw_signal_id, r.raw_json::jsonb as j
      from public.raw_signals r
     where r.raw_signal_id in (select x from q)
       and r.source = 'Health Canada Inspection'
       -- 방문자가 읽을 수 있는 지적이 있는 문서만(findings_public_read 와 같은 조건 — security definer 라 정책을 거치지 않는다).
       and exists (
         select 1 from public.findings f
          where f.raw_signal_id = r.raw_signal_id
            and f.scope_status = 'ok' and f.review_status <> 'rejected'
            and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
  )
  select coalesce(jsonb_object_agg(g.raw_signal_id, jsonb_build_object(
           'name', coalesce(btrim(g.j ->> 'establishment_name'), ''),
           'city', btrim(g.j ->> 'city'),
           'state', case when upper(btrim(coalesce(g.j ->> 'province', ''))) = 'N/A' then '' else coalesce(btrim(g.j ->> 'province'), '') end)), '{}'::jsonb)
    from g
   where btrim(coalesce(g.j ->> 'city', '')) not in ('', 'N/A');
$$;
revoke all on function public.firm_hc_sites(text[]) from public, anon, authenticated;
grant execute on function public.firm_hc_sites(text[]) to anon, authenticated;

commit;
