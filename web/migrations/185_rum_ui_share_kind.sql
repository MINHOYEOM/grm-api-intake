-- [185 · 2026-12-11] 공유 버튼 클릭을 rum_ui_daily 로 센다 — ui_kind 어휘에 'share' 를 더한다.
--
-- 배경: 조항 원문·지적사항 문서 면에 '공유하기' 버튼(위 share-top · 아래 share-bottom)을 달았다. 누르면 제목·요약·주소 3줄이
--   클립보드에 복사된다. 이 클릭을 면 종류별로 보려면 기존 UI 이벤트 파이프(155: rum_ui_bump → rum_ui_daily → rum_ui_report)에
--   종류 하나가 더 필요하다(기존 어휘 expand·tab·chip·toggle·filter·view·submit 에는 '복사·공유'가 맞는 것이 없다).
--   새 표·새 함수 없음 — 184 와 같은 방식으로 check 제약과 함수 어휘만 넓힌다(ui_id='share-top'|'share-bottom', ctx='').
--
-- ★개인정보 0 은 155 와 같다: 경로·값·식별자 없음(복사된 내용·주소는 보내지 않는다). 클릭 1회 = 1건.
-- 가산만: 기존 어휘 일곱 개와 함수 시그니처·권한은 그대로. 이 migration 을 먼저 적용하고 화면을 배포한다
--   (순서가 반대여도 모르는 종류는 예외 → 클라이언트 fetch 실패는 조용히 버려져 화면은 무사).
-- 적용: 비서실(대표 승인 뒤). 적용 후 확인:
--   select public.rum_ui_bump('ko', 'clause-text', 'share', 'share-top', '');   -- 시험 행 1개
--   delete from public.rum_ui_daily where ui_kind = 'share' and ui_id = 'share-top'
--     and page_kind = 'clause-text' and total = 1;
-- 되돌리기: 184 의 정의(일곱 종류)로 두 객체를 되돌린다(먼저 share 행을 지운다).

alter table public.rum_ui_daily drop constraint if exists rum_ui_daily_ui_kind_check;
alter table public.rum_ui_daily add constraint rum_ui_daily_ui_kind_check
  check (ui_kind in ('expand', 'tab', 'chip', 'toggle', 'filter', 'view', 'submit', 'share'));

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
  -- 모르는 종류는 실패(폴백 금지) — 어휘는 여덟 개뿐이고, 틀린 값은 클라이언트 결함이다.
  if k not in ('expand', 'tab', 'chip', 'toggle', 'filter', 'view', 'submit', 'share') then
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
