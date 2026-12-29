-- 229 되돌리기 — 보관 표를 지운다. ★먼저 data_fixes/mhra_summary_1229/rollback.sql 로 원문을 findings 에 되돌린 뒤에만.
-- (표를 먼저 지우면 되돌릴 원문이 사라진다 — 원문은 raw_signals.raw_json 에도 있어 재추출로 복구는 가능하다.)

begin;
drop table if exists public.findings_withheld_original;
commit;
