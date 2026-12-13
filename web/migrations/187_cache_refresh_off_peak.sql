-- 187 cache_refresh_off_peak — 매시 캐시 갱신 3개를 검색이 많은 낮 시간에서 빼고 밤 묶음으로 옮긴다.
-- Max web/migrations prefix on main 655020d5 was 186. 표·함수 변경 없음 — pg_cron 잡 3개의 스케줄(과 예산 인자)만.
-- 2026-12-14 대표 결정("전부 추천대로", 속도 A안: 시각 분산·횟수 조정, 비용 0, 색인 추가 안 함).
--
-- ★왜(2026-12-13 실측):
--   · /findings/ 검색(findings_search_ranked)은 DB 단독 1.2~1.4초인데 사이트 경로로 2~11초, 8초 제한에서 500.
--     같은 일(버퍼 전부 hit)이 1.1·3.6·6.2초로 들쭉날쭉 — 작은 컴퓨트의 CPU 경합. 첫 500(21:40 KST)은
--     extraction-gap-snapshot 32.8초와 겹쳤다. 매시 :00~:04 에 스냅샷 8초 + 유사 캐시 20초 + 실사관 프로필 20초,
--     :30 에 스냅샷 8초가 돌아 낮에도 시간당 약 56초를 CPU 에 붙잡는다.
--   · findings_similar_cache 는 이미 못 따라간다: 2,034행·한 행 평균 4.7초(최대 35초) — 3일 주기를 지키려면 하루
--     ~3,200초가 필요한데 지금 예산은 24×20초=480초라 하루 186행만 갱신·3일 지난 행 1,563·가장 오래된 행 11-29
--     (읽기 한도 8일 초과). 그래서 밤으로 옮기면서 하루 예산을 480→900초로 늘린다(검색 없는 시각이라 비용 0).
--   · 실사관 프로필 172키 한 바퀴 합계 66초(평균 0.39초) — 한 회차가 전부 갱신한다(오래된 것부터·예산 안에서).
--     하루 2회면 최대 공백 17시간 < 읽기 한도 24h.
--
-- ★바꾸는 것(UTC cron · KST = UTC+9 · 명령의 함수·인자 순서는 그대로, 예산 숫자만)
--   잡                                       종전                    → 새                                 하루 CPU(대략)
--   grm-rpc-snapshot-refresh                 0,30 * * * *  (48회)    → 0 2,5,8,11,14,23 * * *  (6회)       384s → 48s
--                                            KST 08·11·14·17·20·23시 — 읽기 신선도 24h(174). 수집(03:17 KST) 뒤 첫 갱신 08시.
--   grm-findings-similar-cache               2 * * * *  예산 20s      → 2 15,16,22 * * *  예산 300s          480s → 900s
--                                            KST 00·01·07시 — 밤에만, 하루 예산은 늘린다(위 "왜").
--   grm-findings-inspector-profile-cache     3 * * * *  예산 20s      → 10 15,22 * * *  예산 120s            480s → ~132s
--                                            KST 00·07시 — 회차마다 172키 전부(~66초). similar(:02, 300s) 끝난 뒤 :10.
--   grm-findings-search-cache-hot            1,31 (그대로)            — 읽기 한도 hot 75분이라 30분 주기 유지(4초).
--   낮(KST 08~23시) 시간당 무거운 갱신: 약 56초 → 약 11초(hot 4s×2 + 3시간마다 스냅샷 8s).
--
-- ★피한 시각: 02:17~04:17 KST(17:17~19:17 UTC, 수집 grm-intake 18:17 UTC 와 그 앞뒤 배치) ·
--   GitHub 크론 UTC 20:00 임베딩·20:30 승격·20:40·21:00·21:30 KG 연결·21:40·22:30 업체 이벤트(DB) ·
--   일요일 수집 15:07·15:43·16:19 UTC(수집은 주로 외부 HTTP 대기라 15:02~15:11 묶음과 가볍게 겹친다).
-- ★174(디스크 가득 재발 방지)와의 관계: 174 는 잡을 연속 분에 몰아 "쓰기가 있는 2분 창" 수를 줄였다.
--   이 파일도 밤 묶음을 :02~:11 에 붙여 두고, 낮의 :00~:04 묶음 창(시간당 3개)을 없앤다 → 창 수는 늘지 않고 준다.
-- ★제한 시간: 예산이 20초를 넘으므로 명령 앞에 statement_timeout 을 둔다(169·180 잡과 같은 방식).
--
-- ★되돌리기(전문):
--   select cron.alter_job((select jobid from cron.job where jobname='grm-rpc-snapshot-refresh'),
--          schedule := '0,30 * * * *', command := 'select public.rpc_snapshot_refresh()');
--   select cron.alter_job((select jobid from cron.job where jobname='grm-findings-similar-cache'),
--          schedule := '2 * * * *', command := 'select public.findings_similar_cache_refresh(20000, 200)');
--   select cron.alter_job((select jobid from cron.job where jobname='grm-findings-inspector-profile-cache'),
--          schedule := '3 * * * *', command := 'select public.findings_inspector_profile_cache_refresh(20000)');

create extension if not exists pg_cron;
do $$
declare
  r record;
begin
  for r in
    select * from (values
      ('grm-rpc-snapshot-refresh',
       '0 2,5,8,11,14,23 * * *',
       'select public.rpc_snapshot_refresh()'),
      ('grm-findings-similar-cache',
       '2 15,16,22 * * *',
       $c$set statement_timeout = '420s'; select public.findings_similar_cache_refresh(300000, 2000)$c$),
      ('grm-findings-inspector-profile-cache',
       '10 15,22 * * *',
       $c$set statement_timeout = '180s'; select public.findings_inspector_profile_cache_refresh(120000)$c$)
    ) as t(jobname, sched, cmd)
  loop
    if exists (select 1 from cron.job j where j.jobname = r.jobname) then
      perform cron.alter_job((select j.jobid from cron.job j where j.jobname = r.jobname),
                             schedule := r.sched, command := r.cmd);
    end if;
  end loop;
end;
$$;
