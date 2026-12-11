-- [184 · 2026-12-11] 구독 칸 노출·제출을 rum_ui_daily 로 센다 — ui_kind 어휘에 'view'·'submit' 을 더한다.
--
-- 배경: 조항 원문·지적사항 문서 면으로 들어온 사람(영문·검색·챗봇 유입)에게 구독 칸을 지적 목록 바로 뒤(문맥 자리,
--   data-sub-slot="after-findings")로 옮겼다. 이 자리가 실제로 보이고(view) 눌리는지(submit)를 면 종류별로 보려면
--   기존 UI 이벤트 파이프(155: rum_ui_bump → rum_ui_daily → rum_ui_report)에 두 종류가 더 필요하다.
--   새 표·새 함수 없음 — 155 의 표·함수·보기·판독을 그대로 쓴다(ui_id='sub-after-findings', page_kind=면 종류, ctx='').
--
-- ★개인정보 0 은 155 와 같다: 경로·값·식별자 없음. view 는 칸이 화면에 들어올 때 페이지당 1회, submit 은 유효한 제출 시도 1회.
-- 가산만: 기존 어휘 다섯 개와 함수 시그니처·권한은 그대로. 이 migration 을 먼저 적용하고 화면을 배포한다
--   (순서가 반대여도 모르는 종류는 예외 → 클라이언트 fetch 실패는 조용히 버려져 화면은 무사).
-- 적용: 비서실(대표 승인 뒤). 적용 후 확인:
--   select public.rum_ui_bump('ko', 'clauses', 'view', 'sub-after-findings', '');   -- 시험 행 1개
--   delete from public.rum_ui_daily where ui_kind = 'view' and ui_id = 'sub-after-findings'
--     and page_kind = 'clauses' and total = 1;
-- 되돌리기: 155 의 정의(다섯 종류)로 두 객체를 되돌린다(먼저 view/submit 행을 지운다).

alter table public.rum_ui_daily drop constraint if exists rum_ui_daily_ui_kind_check;
alter table public.rum_ui_daily add constraint rum_ui_daily_ui_kind_check
  check (ui_kind in ('expand', 'tab', 'chip', 'toggle', 'filter', 'view', 'submit'));

create or replace function public.rum_ui_bump(p_lang text, p_page text, p_kind text, p_id text, p_ctx text)
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  d   date := (now() at time zone 'Asia/Seoul')::date;
  l   text := case when lower(coalesce(p_lang, '')) = 'en' then 'en' else 'ko' end;
  pg  text := lower(coalesce(p_page, ''));
  k   text := lower(coalesce(p_kind, ''));
  i   text := lower(coalesce(p_id, ''));
  c   text := lower(coalesce(p_ctx, ''));
  cap constant integer := 800;   -- 하루 행 상한
begin
  -- 모르는 종류는 실패(폴백 금지) — 어휘는 일곱 개뿐이고, 틀린 값은 클라이언트 결함이다.
  if k not in ('expand', 'tab', 'chip', 'toggle', 'filter', 'view', 'submit') then
    raise exception 'rum_ui_bump: unknown ui kind %', p_kind;
  end if;
  if pg !~ '^[a-z][a-z0-9-]{0,23}$' then pg := 'other'; end if;
  if i  !~ '^[a-z][a-z0-9-]{0,39}$' then i  := 'other'; end if;
  if c <> '' and c !~ '^[a-z][a-z0-9-]{0,23}$' then c := 'other'; end if;
  if not exists (select 1 from public.rum_ui_daily u
                  where u.snap_date = d and u.lang = l and u.page_kind = pg and u.ui_kind = k
                    and u.ui_id = i and u.ctx = c)
     and (select count(*) from public.rum_ui_daily u where u.snap_date = d) >= cap then
    pg := 'other'; i := 'other'; c := 'other';
  end if;
  insert into public.rum_ui_daily as u (snap_date, lang, page_kind, ui_kind, ui_id, ctx, total, updated_at)
  values (d, l, pg, k, i, c, 1, now())
  on conflict (snap_date, lang, page_kind, ui_kind, ui_id, ctx) do update
  set total = u.total + 1, updated_at = now();
end;
$$;
revoke all on function public.rum_ui_bump(text, text, text, text, text) from public, anon, authenticated;
grant execute on function public.rum_ui_bump(text, text, text, text, text) to anon, authenticated;
