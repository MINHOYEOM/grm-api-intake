-- 229 findings_withheld_original — 공개에서 거둔 규제기관 원문을 되돌릴 수 있게 따로 보관하는 비공개 표.
-- Max local web/migrations prefix was 228 on main 57e50d4. Additive only — 기존 표·함수·권한 불변.
--
-- ★왜: MHRA GMP 비준수 성명서(출처 'MHRA GMP NCR')의 영문 위반내용·당국조치 원문과 그 번역을 공개 화면·검색·
--   캐시에서 거두고 우리가 쓴 요약으로 바꾼다(이용 조건 — source_text_policy.py). 옛 글을 지우지 않고 이 표에 둔다.
--   되돌리기: web/data_fixes/mhra_summary_1229/rollback.sql.
-- ★무엇을: 표 하나. RLS 를 켜고 public·anon·authenticated 권한을 전면 회수한다(raw_signals 와 같은 관례 — 002/058).
--   service_role·postgres 만 읽고 쓴다. 공개 RPC·정책·함수는 건드리지 않는다.
-- ★이 migration 은 데이터를 옮기지 않는다 — 보관(insert)·교체는 data_fixes/mhra_summary_1229/apply.sql 과
--   translations/outbox/2026-12-29-m-mhra-summary.json 이 순서대로 한다.

create table if not exists public.findings_withheld_original (
  finding_id         text        primary key,
  source             text        not null,
  finding_text       text        not null,
  finding_text_ko    text        not null default '',
  translation_method text        not null default '',
  reason             text        not null,
  withheld_at        timestamptz not null default now()
);
comment on table public.findings_withheld_original is
  '229: 공개에서 거둔 규제기관 원문(MHRA 비준수 성명서 등)의 비공개 보관본. 클라이언트 직접 접근 불가. 되돌리기 전용.';
alter table public.findings_withheld_original enable row level security;
revoke all on table public.findings_withheld_original from public, anon, authenticated;
