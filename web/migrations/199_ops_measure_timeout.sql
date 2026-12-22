-- 199 ops_measure_timeout — 매일 03:30 KST 운영 측정의 제한 시간을 5초 → 20초로 늘린다. cron 1개의 명령만 바꾼다.
-- 197·198 과 독립이다. ★적용은 사람이 한다.
-- ★왜: 최근 7일 평균 3.9초·최대 4.7초라 제한 5초까지 0.3초만 남았다. 한 번 넘기면 그날 측정이 통째로 빠진다.
-- ★검증: select schedule, command, active from cron.job where jobname = 'grm-ops-measure';
-- ★되돌리기: 아래에서 20s 를 5s 로 바꿔 다시 실행.
do $$
begin
  if exists (select 1 from cron.job j where j.jobname = 'grm-ops-measure') then
    perform cron.alter_job((select j.jobid from cron.job j where j.jobname = 'grm-ops-measure'),
      command := $c$set statement_timeout = '20s'; select public.ops_measure_all()$c$);
  end if;
end;
$$;
