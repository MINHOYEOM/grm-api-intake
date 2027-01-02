#!/usr/bin/env python3
"""예약 지각 보완기 — 중요한 예약 워크플로가 '예정 시각 + 허용 지각' 안에 안 돌았으면 대신 workflow_dispatch 한다.

[2026-11-24] GitHub Actions 예약(schedule)은 best-effort 다. 11-22 부터 지각·누락이 커졌다:
  - grm-fda483-body-full-backfill(22:07 KST) 11-22 분이 7시간 늦게, 11-23 분은 이튿날 오전까지 실행 기록 없음.
  - 링크드인 해부 슬롯 PR #1879 가 워치독(grm-stranded-batch-pr) 예약 지연으로 3시간 미머지.
일어나지 않은 실행은 경보를 울리지 않는다. 이 모듈은 대상 목록(TARGETS)의 '가장 최근 예정 시각(슬롯)'마다
그 시각 이후 만들어진 실행이 있는지 보고, 없으면 대상별로 적용·점검을 기동하거나 경보만 남긴다.

깨우는 경로(grm-schedule-catchup.yml) — 보완기 자신도 GitHub 예약 하나에만 기대지 않는다:
  ① 자기 cron(30분마다) ② workflow_run: GRM CI(push·PR 이벤트로 돈다 — 예약 큐와 무관) 와
  30분·1시간 주기 운영 워크플로 3개의 완료. 클라우드 Routine 은 /actions 403, PC 예약작업은 11-14 로 백업 종료라 쓰지 않는다.

멱등:
  - 슬롯 이후 만들어진 실행(schedule·workflow_dispatch, 진행 중 포함)이 하나라도 있으면 아무것도 안 한다.
    보완 dispatch 로 생긴 실행도 그 슬롯을 덮으므로 같은 슬롯을 두 번 기동하지 않는다.
  - 워크플로 concurrency 그룹으로 보완기 실행끼리 겹치지 않는다. dispatch 뒤 새 실행이 목록에 보일 때까지 잠깐 기다린다.
  - 슬롯이 max_late 보다 오래됐으면 건드리지 않는다(다음 슬롯이 대신한다 — 하루 지난 일을 몰래 돌리지 않는다).
지각과 고장을 가른다([2026-12-22] 이슈 2105 댓글 182건 중 실제 고장은 2건뿐이라 진짜 고장이 묻혔다):
  - 지각(late·dispatch·capped·deferred) = 로그와 실행 요약에만 남긴다. 초록이고 이슈에 적지 않는다.
  - 고장 = 빨강 + 이슈: alarm-missed(누락 기한 miss_min 까지 본실행 없음) · alarm-failed(보완 실행 실패) · alarm-request-failed(다른 봇이 요청한 실행의 실패) ·
    alarm-dispatch-failed(기동 실패) · disabled(워크플로 꺼짐). 이슈에 못 적었거나 GitHub 조회가 실패해도 빨강이다.
  - CHECK_INPUTS 대상의 보완은 점검(dry-run)일 뿐 본작업이 아니다. 점검이 돌았어도 기한까지 본실행이 없으면 누락이다.
  - 이슈는 슬롯·결과별 1회, 누락이 이어지면 하루에 한 번 다시 적는다(그 회차만 빨강).
  - 예약표가 바뀐 때([2026-12-23]): 새 cron 이 main 에 들어오기 전의 슬롯은 판정하지 않는다(#2460 이 새로 만든
    월 05:43Z 를 이틀 전 월요일에 소급해 이슈 2105 에 누락으로 적었다). 시행 시각은 사람이 적지 않고 워크플로 파일의
    main 커밋 이력에서 읽는다(cron_since) — 빠뜨릴 값이 없다. 이력을 못 읽으면 경보를 줄이지 않고 그대로 판정한다.
  - 다른 봇이 요청한 실행([2026-12-23]): 재수집 봇·발행 전 결손 점검도 같은 봇 계정으로 기동해 계정으로는 못 가른다.
    요청한 쪽이 requested_by 입력을 넘기고 run-name 이 [by:이름] 표지를 단다. 지목 문서만 다시 읽는 실행이라 그날
    슬롯을 덮지 않고, 실패하면 보완 실패(alarm-failed)가 아니라 요청한 이름으로 alarm-request-failed 를 남긴다.
  예약 실행 자체의 실패는 각 워크플로의 기존 경보 몫이라 여기서 중복으로 울리지 않는다.
fda.gov 보호(11-24): www.fda.gov 를 두드리는 대상(fda_host)은 한 틱에 1개만 dispatch 하고, FDA 계열 실행이 큐·진행
  중이면 0개 — 나머지는 deferred(다음 틱). 진행 중 판정은 대상 밖 FDA 작업(FDA_NEIGHBORS)도 본다(12-29).
  수집은 dispatch_cap(12시간 1건, 사람 수동·보완기 본 수집 포함)으로 하루 상한을 둔다.
수집은 본 수집으로 보완한다([2026-12-29]). 11-25~12-28 은 점검(dry-run)만 띄웠는데, 저장이 없고 보유 문서 목록을 읽지
  않아 483 을 78~80건씩 다시 받았다(본 수집은 2건). 늦게 온 예약은 그날 본 수집이 이미 성공했으면 원천을 읽지 않고
  끝난다(already_collected — grm-intake.yml 의 gate 잡). 보완기가 github.token 으로 띄운 수집은 workflow_run 을 깨우지
  못하므로, 뒤따르는 작업(FOLLOW_UPS)을 다음 틱에 보완기가 한 번씩 띄운다.
  부분 실행(sources 지정)·dry_run 은 상한에도 '슬롯 이후 실행 있음'에도 치지 않는다(run-name 표지로 가른다).

판정은 표준 라이브러리만 쓴다(러너에 의존성 설치 불필요). tests/test_schedule_catchup.py 가
분류표에서 빠진 예약과 TARGETS 의 cron 불일치를 막는다.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

BOT_LOGIN = "github-actions[bot]"
ALARM_LABEL = "automation-failure"          # web/ops_alarm_sync.py LABEL_TEAM → infra 팀 업무
ALARM_TITLE = "GRM 예약 지각 보완기 경보"
COVERING_EVENTS = ("schedule", "workflow_dispatch")
# 실행 목록 API 는 입력값을 주지 않는다. 그래서 grm-intake.yml 의 run-name 이 부분 실행(sources 지정)과 dry_run 에
# 아래 표지를 붙이고, 여기서는 display_title 로 가른다(tests/test_schedule_catchup.py 가 둘의 일치를 고정).
# 12-22 01:05 KST sources="who ema" 수동 실행이 12시간 상한에 걸려 그날 03:17 슬롯 보완이 멈췄다.
PARTIAL_RUN_MARK = "[partial]"
DRY_RUN_MARK = "[dry-run]"
REQUESTER_RE = re.compile(r"\[by:([\w-]+)\]")    # 다른 봇이 요청한 실행 — run-name 이 붙인다
FAILED_CONCLUSIONS = ("failure", "timed_out", "startup_failure")
SINCE_45D = "{slot_minus_45d}"              # 483 전문 소급: 예약 실행은 '최근 45일'(실행 날 기준)
PUBLISH_DATE_KST = "{slot_date_kst}"

# 키가 실제 작업을 기동할 수 있는 허용 목록이다. DB 백업에는 apply 입력이 없다.
APPLY_INPUTS: dict[str, dict[str, str]] = {
    "grm-intake.yml": {},                   # 입력 없음 = 예약과 같은 전체 수집(12-29)
    "grm-fda483-body-full-backfill.yml": {"apply": "true", "since": SINCE_45D, "ocr_page_budget": "1500"},
    "grm-db-backup.yml": {},
    "grm-en-search-demand-refresh.yml": {},
    "grm-fda483-ocr-recovery.yml": {
        "apply": "true", "mode": "recoverable", "target": "all", "ocr_page_budget": "600",
    },
}
CHECK_INPUTS: dict[str, dict[str, str]] = {
    "grm-delta-bridge.yml": {"compare_only": "true", "publish_date": PUBLISH_DATE_KST},
    "grm-mfds-gmp-cert-monthly.yml": {"mode": "dry-run"},
    "grm-rum-analytics.yml": {"probe": "true"},
    # 발행 감시는 그대로 띄우면 브릿지·조립까지 기동한다. 감시만 대신하고, 복구를 겸한 본실행의 누락은 계속 알린다.
    "grm-publish-watchdog.yml": {"monitor_only": "true"},
}


@dataclass(frozen=True)
class Target:
    workflow: str                 # .github/workflows/ 파일명
    crons: tuple[str, ...]        # 워크플로 on.schedule 과 같아야 한다(시험이 고정)
    grace_min: int                # 허용 지각(분) — 이 시간이 지나도 실행이 없으면 보완
    max_late_min: int             # 슬롯이 이보다 오래되면 보완하지 않는다(다음 슬롯 몫)
    fda_host: bool = False        # www.fda.gov 를 두드린다 — 한 틱에 FDA 계열은 1개만 깨운다(시험이 워크플로에서 다시 판정)
    dispatch_cap: int = 0         # >0 이면 cap_window_min 안 dispatch 실행(사람 수동 + 보완기 합산)이 이만큼 있으면 더 깨우지 않는다
    cap_window_min: int = 0
    miss_min: int = 0             # 누락 기한(분) — 이때까지 본실행이 없으면 고장으로 알린다. 0 이면 max_late_min
    urgent_crons: tuple[str, ...] = ()   # 발행 마감이 걸린 슬롯 — 더 짧은 urgent_miss_min 을 따로 적용한다
    urgent_miss_min: int = 0

    def miss_rules(self) -> tuple[tuple[tuple[str, ...], int], ...]:
        rules = ((self.crons, self.miss_min or self.max_late_min),)
        return ((self.urgent_crons, self.urgent_miss_min),) + rules if self.urgent_crons else rules


# www.fda.gov 에 직접 요청을 보내는 모듈. 워크플로가 실행하는 진입 스크립트가 이 중 하나이거나 이것을 직접 import 하면
# FDA 계열이다(tests/test_schedule_catchup.py 가 TARGETS 의 fda_host 와 대조). 11-22 Akamai 차단은 같은 날 수동 run 이
# 몰린 직후였다(데이터품질팀 조사 11-24) — 보완기가 지각 슬롯을 모아 동시에 두드리지 않게 한다.
FDA_FETCH_MODULES = ("collect_fda_483", "collect_intake")
ACTIVE_STATUSES = ("queued", "in_progress", "waiting", "pending", "requested")
# 보완 대상은 아니지만 FDA 를 읽는 작업. 이 가운데 하나라도 돌고 있으면 FDA 계열을 새로 띄우지 않는다.
# .github/scripts/fda_manual_run_warning.py 의 WORKFLOWS 에서 TARGETS 를 뺀 것과 같다(시험이 고정).
FDA_NEIGHBORS = (
    "grm-fda-citations.yml", "grm-fda-import-alert.yml", "grm-fda-inspections-backfill.yml",
    "grm-fda483-detail-refresh.yml", "grm-fda483-inspector-backfill.yml", "grm-fda483-ocr-backfill.yml",
    "grm-findings-backfill-fetch.yml", "grm-source-reconcile.yml", "grm-source-verification.yml",
)
FDA_NEIGHBOR_LOOKBACK = timedelta(hours=12)

INTAKE_WORKFLOW = "grm-intake.yml"
INTAKE_DAILY_CRON = "17 18 * * *"
KST = timezone(timedelta(hours=9))


@dataclass(frozen=True)
class FollowUp:
    workflow: str
    needs_run_id: bool = False    # dispatch 입력 intake_run_id 로 그 수집을 가리킨다
    fda_host: bool = False
    monday_only: bool = False     # 월요일(KST) 수집만 보는 작업


# 수집이 끝나면 workflow_run 으로 도는 작업. github.token 으로 띄운 수집은 이 이벤트를 만들지 않아 보완기가 대신 띄운다
# (workflow_dispatch 는 그 제한의 예외다). 새 비밀값·권한은 쓰지 않는다.
FOLLOW_UPS: tuple[FollowUp, ...] = (
    FollowUp("grm-queue-handoff-mirror.yml", needs_run_id=True),
    FollowUp("grm-scaffold-mirror.yml", needs_run_id=True),
    FollowUp("grm-ops-status.yml"),
    FollowUp("grm-mfds-signal-products.yml", needs_run_id=True),
    FollowUp("grm-fda-coverage-gate.yml", needs_run_id=True, monday_only=True),
    FollowUp("grm-source-reconcile.yml", fda_host=True),
)
FOLLOW_UP_EXEMPT = {
    "grm-ops-alarm.yml": "매시간 예약이 최근 수집 실행을 다시 읽는다.",
}
FOLLOW_UP_WINDOW = timedelta(hours=12)


# 예약 전수 분류. 근거는 각 워크플로의 주석·실행 스크립트 머리말을 요약한다.
# A: 데이터·발행 결손 → TARGETS. B: 후속 실행이 회수. C: 감시·알림. D: 외부 발송 → 보완 금지.
CRON_AUDIT: dict[str, tuple[str, str]] = {
    # A — 시점별 기록, 발행 마감, 또는 원문 회수 경로.
    "grm-completeness-daily.yml": ("A", "그날 마감 뒤 사람 필요 목록을 내는 하루 한 번의 지점이다. 빠진 날은 다음 날 일보가 그날 판정을 대신 못 한다."),
    "grm-db-backup.yml": ("A", "암호화 주간 덤프. 다음 주 덤프로 빠진 주의 복구 지점을 만들 수 없다."),
    "grm-fda-citations-snapshot.yml": ("A", "월간 조항 스냅샷 예약 누락은 경보만 남긴다. 생성된 PR은 사람이 머지한다."),
    "grm-fda-citation-firms-refresh.yml": ("A", "월간 지적 조항 × 업체 스냅샷 예약 누락은 경보만 남긴다. 생성된 PR은 사람이 머지한다."),
    "grm-en-search-demand-refresh.yml": ("A", "매주 화요일 명단 갱신 PR 을 받아야 하므로 빠진 화요일은 같은 날 다시 기동한다. PR 만 열고 머지는 사람이 하며, 열린 PR 이 있으면 새로 열지 않는다."),
    "grm-delta-bridge.yml": ("A", "월요일 발행에 필요한 해당 슬롯의 Notion 델타를 main 에 이관한다."),
    "grm-fda483-body-full-backfill.yml": ("A", "최근 45일 483 전문을 채워 월요일 handoff 전에 본문을 확보한다."),
    "grm-fda483-ocr-recovery.yml": ("A", "일일 수집이 다시 받지 않는 483·WL 본문을 정해진 회수 창과 상한 안에서 채운다."),
    "grm-intake.yml": ("A", "최근 7일을 수집하지만 월요일 발행은 해당 handoff 마감에 의존한다."),
    "grm-mfds-gmp-cert-monthly.yml": ("A", "전체 현황 재수집과 별개로 mfds_gmp_cert_snapshot.py 가 관측일별 적재 건수를 기록한다."),
    "grm-publish-watchdog.yml": ("A", "해당 월요일의 델타 누락·발행 정체를 감시하고 가능한 발행 단계를 복구한다."),
    "grm-rum-analytics.yml": ("A", "RUM 은 8일 재수집하지만 collect_newsletter_subscribers.py 는 KST 당일 구독자 수만 기록한다."),
    "grm-stranded-batch-pr.yml": ("A", "미머지 번역 배치로 생긴 적재 공백과 월요일 링크드인 초안 PR 정체를 해소한다."),
    # B — 다음 실행에서 이전 작업분을 포함하거나 최신 상태로 다시 만든다.
    "grm-automerge.yml": ("B", "15분 회차가 열린 automerge 라벨 PR 전부를 다시 판정하므로 빠진 회차는 다음 회차가 잡는다."),
    "grm-ci-shard-timings.yml": ("B", "매번 최근 성공 CI 실행의 실측으로 다시 만들므로 빠진 주는 다음 실행이 덮는다."),
    "grm-completeness-refill.yml": ("B", "매시 회차가 직전 상태의 남은 번호를 이어 받아 다시 대조·재수집한다."),
    "grm-deficiency-examples.yml": ("B", "날짜 증분 대신 SOURCES 원본을 다시 읽어 멱등 적재한다."),
    "grm-fda-citations.yml": ("B", "활성 상태의 다음 월간 실행이 최근 7개 회계연도 전량을 다시 upsert 한다."),
    "grm-fda-inspections-backfill.yml": ("B", "8·15·22일 복구 예약이 미갱신 월을 확인하며 매번 최근 7개 회계연도 전량을 갱신한다."),
    "grm-feedback-retention.yml": ("B", "정리 시점에 완료 후 365일을 넘긴 전체 행을 대상으로 하므로 누락분도 다시 잡힌다."),
    "grm-findings-backfill-fetch.yml": ("B", "자동 백필은 적재 상태에서 다음 구간을 계산하므로 실행이 빠져도 건너뛰지 않는다."),
    "grm-findings-docs.yml": ("B", "findings_docs_refresh.py 가 문서 색인 정본을 현재 공개 데이터로 다시 만든다."),
    "grm-findings-embed.yml": ("B", "매일 신규분만 계산하되 미임베딩 행은 다음 회차에 남는다. 회차 상한은 2,000행이다."),
    "grm-findings-facets.yml": ("B", "모음 페이지의 건수·최근 사례를 현재 데이터에서 재측정한다."),
    "grm-findings-review-promote.yml": ("B", "남아 있는 needs_review 행을 다음 회차에도 조회한다."),
    "grm-findings-search-cache-sync.yml": ("B", "사전 파일 변경 push 와 금요일 백스톱이 같은 최신 검색어 목록을 동기화한다."),
    "grm-glossary-cases.yml": ("B", "다음 실행에서 사례 건수를 다시 측정한다. CI 대기 중 중단된 PR은 장기 미머지 경보에서 센다."),
    "grm-hc-inspection-backfill.yml": ("B", "주간 실행이 겹치는 최근 60일 창을 멱등 재수집한다."),
    "grm-kg-link.yml": ("B", "일일 그래프 연결은 최근 7일을 다시 처리한다."),
    "grm-mfds-permit-sync.yml": ("B", "delta 는 마지막 성공(last_ok.until)의 3일 전부터 받으므로 빠진 날은 다음 회차가 잡고, 매달 3일 full 이 전체를 다시 대조한다. 보완 기동은 data.go.kr 요청만 더하므로 넣지 않는다."),
    "grm-mfds-validity-sync.yml": ("B", "매일 전체를 다시 받아 판을 새로 닫으므로 빠진 날은 다음 회차가 덮는다. 화면은 앞 판을 쓰고 2일이 지나면 확인하지 못함으로 적는다. 보완 기동은 data.go.kr 요청만 더하므로 넣지 않는다."),
    "grm-mfds-quasi-dmf-sync.yml": ("B", "매일 의약외품·DMF 전체를 다시 받아 판을 새로 닫으므로 빠진 날은 다음 회차가 덮는다. 화면은 앞 판을 쓴다. 예약 실행은 저장소 변수가 켜져 있을 때만 돈다. 보완 기동은 data.go.kr 요청만 더하므로 넣지 않는다."),
    "grm-mfds-recall-sweep.yml": ("B", "매주 2015-01-01 부터 원천 전체를 다시 훑어 정본에 없는 id 만 넘기므로 빠진 주는 다음 주 실행이 그대로 잡는다. 예약 실행은 변수가 꺼져 있으면 dry-run(쓰기 없음), 켜져도 없는 id 만 적재해 되풀이해도 같다. 보완 기동은 식약처 프록시에 전체 훑기를 한 번 더 얹을 뿐이라 넣지 않는다."),
    "grm-clause-revision-watch.yml": ("C", "감시·알림 — 조항 원문 개정 신호를 이슈로만 알린다. 한 주 걸러도 다음 주 실행이 같은 기준값과 비교하므로 결손이 쌓이지 않는다."),
    "grm-library-staging.yml": ("B", "월요일 예약이 지연·누락돼도 다른 요일 예약이 generated_on으로 주간 결손을 복구한다."),
    "grm-monthly-topics.yml": ("B", "monthly_topics_refresh.py 가 완성된 달 전체를 현재 공개 데이터로 다시 만든다. 빠진 주는 다음 실행이 새 달을 올린다."),
    "grm-news-refresh.yml": ("B", "raw_signals 에서 소식 정본을 매일 다시 만들고 브리프 요약도 갱신한다."),
    "grm-ops-alarm.yml": ("B", "이슈 이벤트와 시간당 재대조가 열린 경보·완료 상태를 운영 업무에 반영한다."),
    "grm-schedule-catchup.yml": ("B", "후속 30분 예약과 workflow_run 이 아직 유효한 보완 슬롯을 재검사한다."),
    "grm-supabase-keepalive.yml": ("B", "월·수·금 중 한 회를 놓쳐도 다음 ping 까지 최대 5일로 7일 휴면 기준 안이다."),
    # C — 관측·상태 보고·경보.
    "grm-brief-audit.yml": ("C", "발행된 웹 브리프의 출처 근거를 사후 검증한다."),
    "grm-db-size-health.yml": ("C", "별도 pg_cron 이 기록한 용량을 읽어 한도·기록 정지를 알린다."),
    "grm-db-io-health.yml": ("C", "별도 pg_cron 이 30분마다 기록한 pg_wal·보관 지연·체크포인트 표본을 읽어 이상을 알린다(놓친 회차는 다음 30분 표본이 대신한다)."),
    "grm-findings-backlog-monitor.yml": ("C", "미번역 격차와 검수 백로그가 임계를 넘으면 이슈로 알린다."),
    "grm-findings-detail-stale-monitor.yml": ("C", "483 상세 재번역 대기 행 수를 읽기 전용으로 세고 3일 넘게 줄지 않으면 이슈로 알린다(빠진 날은 다음 실행이 가장 최근 3일 전 기록과 비교). 상세가 아예 빈 행은 들어온 날로 판정하므로 빠진 날이 있어도 다음 실행이 같은 판정을 한다."),
    "grm-findings-classification-audit.yml": ("C", "지적 분류 표류를 읽기 전용으로 점검한다."),
    "grm-findings-review-queue.yml": ("C", "검수 대기 건수와 최장 대기 시간을 재고 이슈로 알린다."),
    "grm-findings-search-cache-health.yml": ("C", "검색 캐시 적재는 별도 pg_cron 이 하고 이 잡은 신선도를 감시한다."),
    "grm-findings-taxonomy-drift.yml": ("C", "현행 분류기와 저장된 분류 차이를 조회한다."),
    "grm-gsc-quality-weekly.yml": ("C", "Google 색인 표본과 주간 품질 보고서를 요약과 아티팩트로 남긴다."),
    "grm-linkedin-anatomy-watch.yml": ("C", "코드가 고른 해부 순위만큼 링크드인 해부 슬롯이 main 에 있는지 대조해 어긋나면 이슈로 알린다(놓친 날은 다음 회차가 같은 판정을 다시 한다)."),
    "grm-product-change-candidates.yml": ("C", "새 규제 글을 허가 제품에 이어 회원 시그널 표에 넣고, 조건에 못 미친 글은 이슈로 알린다. 원천마다 마지막으로 성공한 날부터 다시 읽으므로 놓친 날은 다음 날 잡는다."),
    "grm-foreign-permit-sync.yml": ("B", "미국·EU 허가 제품 묶음 파일을 매주 전체로 받아 바뀐 줄만 저장하므로 빠진 주는 다음 주 실행이 그대로 잡는다. 변수가 꺼져 있으면 예약 실행이 아무것도 하지 않는다. 보완 기동은 같은 파일을 한 번 더 받을 뿐이라 넣지 않는다."),
    "grm-foreign-maker-sync.yml": ("B", "미국 라벨 묶음을 매달 전체로 받아 제조소로 적힌 국내 회사를 다시 만든다. 빠진 달은 다음 달 실행이 그대로 잡는다. 변수가 꺼져 있으면 예약 실행이 아무것도 하지 않는다."),
    "grm-ema-nitrosamines.yml": ("C", "EMA 니트로사민 허용량 표를 매주 통째로 다시 받는다. 한 주 빠지면 9일 뒤 회원 화면이 확인하지 못함으로 적고, 다음 주 실행이 메운다. 실패하면 이슈가 열린다."),
    "grm-ema-signals.yml": ("C", "EMA 신호 권고 목록에서 아직 읽지 않은 회의의 권고 PDF 만 읽는다. 놓친 주의 회의는 다음 주 실행이 읽고, 한 주 빠지면 9일 뒤 회원 화면이 확인하지 못함으로 적는다. 실패하면 이슈가 열린다."),
    "grm-mhra-signals.yml": ("C", "MHRA 안전성 안내 목록을 한 번 읽어 새 글과 고친 글을 이슈로 알린다. 놓친 주의 글은 다음 주 실행이 알리고, 한 주 빠지면 9일 뒤 회원 화면이 확인하지 못함으로 적는다. 실패하면 이슈가 열린다."),
    "grm-import-alerts-freshness.yml": ("C", "화면용 수입경보 자료가 원장보다 3일 넘게 뒤처졌는지 읽기 전용으로 비교해 이슈로 알린다(놓친 날은 다음 날 같은 비교를 다시 한다)."),
    "grm-library-linkcheck.yml": ("C", "library_linkcheck.py 가 기존 자료실 URL의 상태를 점검해 상태 스냅샷을 쓴다."),
    "grm-newsletter-rehearsal.yml": ("C", "일요일 저녁 발송 경로를 발송 0 으로 미리 밟아 실패를 이슈로 알린다. 빠지면 월요일 발송이 첫 시험일 뿐이다."),
    "grm-newsletter-freshness.yml": ("C", "해당 호 실발송 여부를 사후 확인하고 지연 이슈를 연다."),
    "grm-ops-measure.yml": ("C", "ops_measure_github.py 가 운영 목표의 현재 측정값과 최근 성공 시각을 갱신한다."),
    "grm-ops-status.yml": ("C", "클라우드가 읽도록 최근 Actions 실행 요약을 상태 브랜치에 복사한다."),
    "grm-quiz-freshness.yml": ("C", "별도 데스크톱 작업의 주간 퀴즈 생성 여부를 감시한다."),
    "grm-signup-path-alarm.yml": ("C", "최근 24시간 신규 구독 중 가입 경로 빈칸 비율을 읽기 전용으로 재서 직접 요청 가입이 쌓이면 알린다(놓친 날은 다음 실행이 24시간 창으로 다시 잰다)."),
    "grm-signup-quarantine-sweep.yml": ("C", "구독 리스트의 가입 경로 없는 신규 가입을 격리 리스트에 추가만 한다(멱등 — 놓친 실행은 다음 실행이 같은 규칙으로 따라잡는다)."),
    "grm-reconciliation.yml": ("C", "주간 소스별 수집량 급락과 근거 URL 오염을 감시한다."),
    "grm-site-error-watch.yml": ("C", "Cloudflare 실요청의 전날 오류 급증과 최근 배포 실패를 감시한다."),
    "grm-site-probe.yml": ("C", "공개 화면·브리프 신선도·RPC 지연을 합성 점검한다."),
    "grm-source-verification.yml": ("C", "발행된 483·WL 카드를 원문과 사후 대조해 이슈로 알린다."),
    # D — 받은편지함에 실제로 발송한다.
    "grm-newsletter-send.yml": ("D", "발행된 브리프 뉴스레터를 Brevo 로 발송한다."),
    "grm-ops-decision-mail.yml": ("D", "새 운영 결정의 결재 요청을 대표 메일함으로 발송한다."),
    "grm-watchlist-notify.yml": ("D", "관심 업체에 새 지적이 있는 사용자에게 다이제스트를 발송한다."),
    "grm-clause-watch-notify.yml": ("D", "조항 알림을 신청한 구독자에게 그 조항을 인용한 새 지적 알림을 발송한다(기본 dry-run)."),
    "grm-member-alert-mail.yml": ("D", "회사를 등록한 회원에게 시그널·기한 알림을 하루 한 통 발송한다(기본 꺼짐)."),
}


# CRON_AUDIT 의 A군. 두 입력 목록에 없는 대상은 경보만 남긴다.
# 순서 = 같은 틱에 FDA 계열이 여럿 밀렸을 때의 우선순위(Intake 점검이 먼저).
# 누락 기한은 12-01~12-22 실측(GitHub 예약 지각 중앙값 4~11시간)을 보고 '다음 회차가 와도 안 돈 상태'에 맞췄다.
# 지각이 심하다고 기한을 더 늘리지 말 것 — 늘리는 만큼 진짜 누락을 늦게 안다.
TARGETS: tuple[Target, ...] = (
    # Intake 예약은 평소 3~6.5시간 지각한다. FDA 요청 누적을 막기 위해 수동 기동도 상한에 포함한다.
    Target("grm-intake.yml", ("17 18 * * *", "7 15 * * 0", "43 15 * * 0", "19 16 * * 0"), 240, 18 * 60,
           fda_host=True, dispatch_cap=1, cap_window_min=12 * 60,
           # 월요일 발행분: 마지막 슬롯 일 16:19Z + 6시간 = 월 07:19 KST(발행 준비 07:30 직전)
           urgent_crons=("7 15 * * 0", "43 15 * * 0", "19 16 * * 0"), urgent_miss_min=6 * 60),
    Target("grm-fda483-body-full-backfill.yml", ("7 13 * * *",), 90, 20 * 60, fda_host=True),
    Target("grm-fda483-ocr-recovery.yml", ("37 23 * * *",), 90, 20 * 60, fda_host=True),
    Target("grm-stranded-batch-pr.yml", ("41 */6 * * *", "41 6,8,10 * * 1"), 60, 5 * 60, miss_min=12 * 60,
           urgent_crons=("41 6,8,10 * * 1",), urgent_miss_min=5 * 60),
    Target("grm-delta-bridge.yml", ("7,37 22-23 * * 0", "7,37 0-5 * * 1"), 45, 4 * 60),
    Target("grm-publish-watchdog.yml", ("43 4,5,7 * * 1",), 60, 6 * 60),
    Target("grm-db-backup.yml", ("37 20 * * 0",), 60, 6 * 60),
    Target("grm-fda-citations-snapshot.yml", ("47 16 2 * *",), 90, 24 * 60),
    Target("grm-fda-citation-firms-refresh.yml", ("13 16 2 * *",), 90, 24 * 60),
    Target("grm-mfds-gmp-cert-monthly.yml", ("40 18 1 * *",), 90, 12 * 60),
    Target("grm-completeness-daily.yml", ("7 14 * * *",), 90, 8 * 60, miss_min=24 * 60),
    Target("grm-rum-analytics.yml", ("30 4 * * *", "30 16 * * *"), 90, 6 * 60, miss_min=12 * 60),
    Target("grm-en-search-demand-refresh.yml", ("41 1 * * 2",), 120, 12 * 60),
)


# ── cron ─────────────────────────────────────────────────────────────────────

def _field(spec: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
            if step <= 0:
                raise ValueError(f"cron step: {spec}")
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            a, b = int(x), int(y)
        else:
            a = int(part)
            b = hi if step != 1 else a
        if a < lo or b > hi or a > b:
            raise ValueError(f"cron range: {spec}")
        out.update(range(a, b + 1, step))
    return out


@dataclass(frozen=True)
class Cron:
    minutes: frozenset[int]
    hours: frozenset[int]
    doms: frozenset[int]
    months: frozenset[int]
    dows: frozenset[int]
    dom_star: bool
    dow_star: bool

    @classmethod
    def parse(cls, expr: str) -> "Cron":
        parts = expr.split()
        if len(parts) != 5:
            raise ValueError(f"cron 5칸 아님: {expr!r}")
        m, h, dom, mon, dow = parts
        dows = {d % 7 for d in _field(dow, 0, 7)}
        return cls(frozenset(_field(m, 0, 59)), frozenset(_field(h, 0, 23)),
                   frozenset(_field(dom, 1, 31)), frozenset(_field(mon, 1, 12)),
                   frozenset(dows), dom.startswith("*"), dow.startswith("*"))

    def matches(self, t: datetime) -> bool:
        if t.minute not in self.minutes or t.hour not in self.hours or t.month not in self.months:
            return False
        dom_ok = t.day in self.doms
        dow_ok = ((t.weekday() + 1) % 7) in self.dows      # cron: 0=일
        if self.dom_star or self.dow_star:
            return dom_ok and dow_ok
        return dom_ok or dow_ok                             # 둘 다 지정되면 OR(표준 cron)


def latest_slot(crons: Iterable[str], before: datetime, lookback_min: int,
                since: dict[str, datetime] | None = None) -> datetime | None:
    """before 이하의 가장 최근 예정 시각(UTC). lookback_min 분 안에 없으면 None. since = cron 별 시행 시각(그 전은 슬롯이 아니다)."""
    parsed = [(Cron.parse(c), (since or {}).get(c)) for c in crons]
    t = before.astimezone(timezone.utc).replace(second=0, microsecond=0)
    for _ in range(lookback_min + 1):
        if any((start is None or t >= start) and c.matches(t) for c, start in parsed):
            return t
        t -= timedelta(minutes=1)
    return None


def schedule_crons(text: str) -> tuple[str, ...]:
    """워크플로 본문의 on.schedule cron 목록(주석 줄 제외). PyYAML 없이 읽는다 — 러너에 의존성을 설치하지 않는다."""
    out, inside = [], False
    for line in text.splitlines():
        if re.match(r"^  schedule:\s*(#.*)?$", line):
            inside = True
        elif inside:
            m = re.match(r"""^\s+-\s*cron:\s*['"]([^'"]+)['"]""", line)
            if m:
                out.append(m.group(1).strip())
            elif re.match(r"^ {0,2}[^\s#]", line):
                break
    return tuple(out)


def cron_since(crons: Iterable[str], versions: list[tuple[datetime | None, tuple[str, ...]]]) -> dict[str, datetime]:
    """cron 별 시행 시각. versions = 오래된 순 (main 에 들어온 시각, 그때의 cron 목록), 첫 칸은 창 이전 판(시각 None).

    창 이전부터 그대로인 cron 은 넣지 않는다(= 제한 없음). 뺐다가 다시 넣은 cron 은 마지막으로 들어온 때부터다."""
    out: dict[str, datetime] = {}
    for cron in crons:
        if not versions or cron not in versions[-1][1]:
            continue                                        # 지금 판과 어긋나면 줄이지 않는다
        start = None
        for at, listed in reversed(versions):
            if cron not in listed:
                break
            start = at
        if start is not None:
            out[cron] = start
    return out


MISS_LOOKBACK_MIN = 2 * 24 * 60          # 기한이 지난 슬롯을 이만큼까지 계속 알린다(하루 1회)
MISS_CHAIN = timedelta(days=7)           # 이어진 누락의 첫 슬롯을 찾는 최대 범위


# ── 판정 ─────────────────────────────────────────────────────────────────────

@dataclass
class Decision:
    workflow: str
    action: str                   # ok | check-recorded | late | dispatch | not-due | disabled | capped | deferred | alarm-* | error
    slot: datetime | None = None
    reason: str = ""
    inputs: dict[str, str] = field(default_factory=dict)
    run_url: str = ""
    alerted: bool = False         # 이번 실행에서 경보를 새로 올렸나(같은 슬롯 재경보는 False)
    repeat: int = 0               # 누락이 이어진 날 수 — 하루에 한 번 다시 알린다


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def resolve_inputs(inputs: dict[str, str], slot: datetime) -> dict[str, str]:
    out = {}
    for k, v in inputs.items():
        if v == SINCE_45D:
            v = (slot - timedelta(days=45)).strftime("%Y-%m-%d")
        elif v == PUBLISH_DATE_KST:
            v = slot.astimezone(timezone(timedelta(hours=9))).date().isoformat()
        out[k] = v
    return out


def _is_partial_or_dry(r: dict[str, Any]) -> bool:
    """사람이 띄운 부분 실행·dry_run — 그날 수집으로도, 하루 상한으로도 치지 않는다."""
    title = str(r.get("display_title") or "")
    return PARTIAL_RUN_MARK in title or DRY_RUN_MARK in title


def _requester(r: dict[str, Any]) -> str:
    """이 실행을 요청한 다른 봇의 이름. 예약·사람·보완기가 띄운 실행은 빈 문자열."""
    m = REQUESTER_RE.search(str(r.get("display_title") or ""))
    return m.group(1) if m else ""


def _actor(r: dict[str, Any]) -> str:
    return ((r.get("triggering_actor") or r.get("actor") or {}).get("login") or "")


def _is_real_run(target: Target, r: dict[str, Any]) -> bool:
    """본작업으로 칠 실행인가. 점검 대상의 봇 dispatch 는 dry-run 이라 본작업이 아니다(API 는 입력값을 주지 않는다)."""
    if r.get("event") not in COVERING_EVENTS or not r.get("created_at"):
        return False
    if _is_partial_or_dry(r) or _requester(r):
        return False
    return not (target.workflow in CHECK_INPUTS and r["event"] == "workflow_dispatch" and _actor(r) == BOT_LOGIN)


def failed_requests(target: Target, now: datetime, runs: list[dict[str, Any]]) -> list[Decision]:
    """다른 봇이 요청한 실행의 실패. 보완기의 실패와 섞지 않고 요청한 쪽 이름으로 한 번씩 남긴다(slot = 요청 시각)."""
    out = []
    for r in runs:
        who = _requester(r)
        if not who or r.get("status") != "completed" or r.get("conclusion") not in FAILED_CONCLUSIONS:
            continue
        at = _ts(r["created_at"])
        if now - at <= timedelta(minutes=MISS_LOOKBACK_MIN):
            out.append(Decision(target.workflow, "alarm-request-failed", at,
                                f"{who} 가 요청한 실행이 {r['conclusion']} 로 끝남", run_url=str(r.get("html_url") or "")))
    return out


def find_missed(target: Target, now: datetime, runs: list[dict[str, Any]], state: str = "active",
                since: dict[str, datetime] | None = None) -> Decision | None:
    """누락 기한이 지났는데 본실행이 없는 슬롯. 순수 함수 — 시험 대상. 꺼진 워크플로는 disabled 경보 몫이다."""
    if state != "active":
        return None
    real = [_ts(r["created_at"]) for r in runs if _is_real_run(target, r)]
    for crons, limit in target.miss_rules():
        slot = latest_slot(crons, now - timedelta(minutes=limit), MISS_LOOKBACK_MIN, since)
        if slot is None or any(t >= slot for t in real):
            continue
        # 30분 간격 슬롯이 줄줄이 빠져도 한 건으로 묶는다: 이어진 누락의 첫 슬롯을 이름으로 쓴다.
        while True:
            prev = latest_slot(crons, slot - timedelta(minutes=1), limit, since)
            if prev is None or now - prev > MISS_CHAIN or any(t >= prev for t in real):
                break
            slot = prev
        over = int((now - slot).total_seconds() // 60)
        return Decision(target.workflow, "alarm-missed", slot,
                        f"누락 기한 {limit}분을 넘겨 {over}분째 본실행 없음(점검 실행은 치지 않는다)",
                        repeat=(over - limit) // (24 * 60))
    return None


def decide(target: Target, now: datetime, runs: list[dict[str, Any]], state: str = "active",
           since: dict[str, datetime] | None = None) -> Decision:
    """runs = GitHub API workflow_runs(이 워크플로, 최근 것). 순수 함수 — 시험 대상."""
    slot = latest_slot(target.crons, now - timedelta(minutes=target.grace_min), target.max_late_min, since)
    if slot is None:
        return Decision(target.workflow, "not-due", reason="허용 지각 안이거나 보완 기한(max_late)이 지난 슬롯뿐"
                        + (" · 새 예약표 시행 전 슬롯은 제외" if since else ""))
    # 점검 대상(CHECK_INPUTS)은 보완기 자신의 점검 실행이 슬롯을 덮는다 — 빼면 틱마다 다시 띄운다(check-recorded 판정 몫).
    covering = [r for r in runs
                if r.get("event") in COVERING_EVENTS and r.get("created_at") and _ts(r["created_at"]) >= slot
                and not (_is_partial_or_dry(r) and not (_actor(r) == BOT_LOGIN and target.workflow in CHECK_INPUTS))
                and not _requester(r)]
    if covering:
        latest = max(covering, key=lambda r: _ts(r["created_at"]))
        actor = ((latest.get("triggering_actor") or latest.get("actor") or {}).get("login") or "")
        run_url = str(latest.get("html_url") or "")
        if latest.get("event") == "workflow_dispatch" and actor == BOT_LOGIN:
            if latest.get("status") == "completed" and latest.get("conclusion") in FAILED_CONCLUSIONS:
                return Decision(target.workflow, "alarm-failed", slot,
                                f"보완 실행이 {latest.get('conclusion')} 로 끝남", run_url=run_url)
            if target.workflow in CHECK_INPUTS and not any(r.get("event") == "schedule" for r in covering):
                return Decision(target.workflow, "check-recorded", slot,
                                f"슬롯 이후 점검 실행 있음({latest.get('status')})", run_url=run_url)
        late = int((min(_ts(r["created_at"]) for r in covering) - slot).total_seconds() // 60)
        return Decision(target.workflow, "ok", slot,
                        f"슬롯 이후 실행 있음({latest.get('event')}·{latest.get('status')}, 첫 실행 {late}분 뒤)",
                        run_url=run_url)
    if state != "active":
        return Decision(target.workflow, "disabled", slot, f"워크플로 상태 {state} — 보완하지 않음")
    if target.dispatch_cap > 0:
        window_start = now - timedelta(minutes=target.cap_window_min)
        recent = [r for r in runs if r.get("event") == "workflow_dispatch" and r.get("created_at")
                  and _ts(r["created_at"]) >= window_start and not _is_partial_or_dry(r)]
        if len(recent) >= target.dispatch_cap:
            return Decision(target.workflow, "capped", slot,
                            f"최근 {target.cap_window_min // 60}시간 dispatch {len(recent)}건 ≥ 상한 {target.dispatch_cap} — 보완하지 않음")
    late = int((now - slot).total_seconds() // 60)
    reason = f"슬롯 {slot:%m-%d %H:%MZ} 후 {late}분 실행 없음"
    inputs = APPLY_INPUTS.get(target.workflow, CHECK_INPUTS.get(target.workflow))
    if inputs is None:
        return Decision(target.workflow, "late", slot, reason + " — 지각 기록만(누락 기한 전)")
    return Decision(target.workflow, "dispatch", slot, reason, inputs=resolve_inputs(inputs, slot))


def already_collected(now: datetime, runs: list[dict[str, Any]], self_id: int) -> dict[str, Any] | None:
    """늦게 온 예약 수집이 건너뛰어도 되는 근거 — 오늘(KST) 이 회차 뒤에 시작해 성공한 본 수집. 없으면 None.

    시험(dry-run)·부분 실행, 다른 봇이 요청한 지목 수집, 실패·진행 중은 근거가 아니다. 월요일(KST)은 발행 준비로 여러 번
    도는 날이라 건너뛰지 않는다. 날짜까지 같아야 한다 — 자정을 넘겨 온 예약을 건너뛰면 그 성공 기록이 다음 날 수집으로
    읽힌다(company/ops/cloud_request.py intake_skip_reason)."""
    today = now.astimezone(KST).date()
    if today.weekday() == 0:
        return None
    slot = latest_slot((INTAKE_DAILY_CRON,), now, 24 * 60)
    for r in sorted(runs, key=lambda x: str(x.get("created_at") or ""), reverse=True):
        if (r.get("event") not in COVERING_EVENTS or not r.get("created_at") or r.get("id") == self_id
                or r.get("head_branch", "main") != "main"):
            continue
        if _is_partial_or_dry(r) or _requester(r) or (r.get("status"), r.get("conclusion")) != ("completed", "success"):
            continue
        at = _ts(r["created_at"])
        if slot is not None and at >= slot and at.astimezone(KST).date() == today:
            return r
    return None


def follow_ups(gh: Any, now: datetime, intake_runs: list[dict[str, Any]]) -> list[tuple[Target, Decision]]:
    """보완기가 띄운 본 수집이 성공했으면 뒤따르는 작업을 한 번씩 띄울 계획. 이미 띄운 것은 넣지 않는다."""
    done = [r for r in intake_runs if r.get("event") == "workflow_dispatch" and _actor(r) == BOT_LOGIN and r.get("id")
            and r.get("created_at") and not _is_partial_or_dry(r) and not _requester(r)
            and (r.get("status"), r.get("conclusion")) == ("completed", "success")
            and now - _ts(r["created_at"]) <= FOLLOW_UP_WINDOW]
    if not done:
        return []
    src = max(done, key=lambda r: _ts(r["created_at"]))
    began = _ts(src["created_at"])
    out: list[tuple[Target, Decision]] = []
    for f in FOLLOW_UPS:
        if f.monday_only and began.astimezone(KST).weekday() != 0:
            continue
        t = Target(f.workflow, (), 1, 2, fda_host=f.fda_host)
        try:
            # 늦게 와서 건너뛴 예약도 workflow_run 을 만든다. 그것은 이 수집을 보지 않았으므로 보완기가 띄운 것만 센다.
            if any(r.get("event") == "workflow_dispatch" and _actor(r) == BOT_LOGIN for r in gh.runs_since(f.workflow, began)):
                continue
        except Exception as exc:  # noqa: BLE001
            out.append((t, Decision(f.workflow, "error", reason=f"조회 실패 {type(exc).__name__}: {exc}")))
            continue
        out.append((t, Decision(f.workflow, "dispatch", began, f"보완 수집 {src['id']} 뒤따르는 작업",
                                inputs={"intake_run_id": str(src["id"])} if f.needs_run_id else {})))
    return out


def active_neighbors(gh: Any, now: datetime) -> list[str]:
    """지금 큐·진행 중인 대상 밖 FDA 작업. 조회가 안 되면 도는 것으로 본다(겹치지 않는 쪽)."""
    out = []
    for wf in FDA_NEIGHBORS:
        try:
            if any(r.get("status") in ACTIVE_STATUSES for r in gh.runs_since(wf, now - FDA_NEIGHBOR_LOOKBACK)):
                out.append(wf)
        except Exception as exc:  # noqa: BLE001
            out.append(f"{wf} 조회 실패 {type(exc).__name__}")
    return out


# ── GitHub API(표준 라이브러리) ──────────────────────────────────────────────

class GitHub:
    def __init__(self, repo: str, token: str, api: str = "https://api.github.com") -> None:
        self.repo, self.token, self.api = repo, token, api.rstrip("/")

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        req = urllib.request.Request(f"{self.api}/repos/{self.repo}{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode())
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
        return json.loads(raw) if raw else {}

    def workflow_state(self, wf: str) -> str:
        return str(self.call("GET", f"/actions/workflows/{wf}").get("state") or "unknown")

    def runs_since(self, wf: str, since: datetime) -> list[dict[str, Any]]:
        q = f"created=%3E%3D{since.strftime('%Y-%m-%dT%H:%M:%SZ')}&per_page=50"
        return list(self.call("GET", f"/actions/workflows/{wf}/runs?{q}").get("workflow_runs") or [])

    def cron_versions(self, wf: str, since: datetime, ref: str) -> list[tuple[datetime | None, tuple[str, ...]]]:
        """since 뒤 ref 에 들어온 워크플로 파일의 판들(오래된 순). 첫 칸은 그 직전 판. 바뀐 적이 없으면 빈 목록.

        시각은 커밋의 committer 시각이다 — squash 머지에서는 main 에 합쳐진 시각과 같다."""
        path = f".github/workflows/{wf}"
        commits = self.call("GET", f"/commits?path={path}&sha={ref}&since={since.strftime('%Y-%m-%dT%H:%M:%SZ')}&per_page=100")
        if not commits:
            return []
        if len(commits) >= 100:
            raise RuntimeError("예약표 이력이 한 쪽을 넘는다")

        def crons_at(sha: str) -> tuple[str, ...]:
            try:
                got = self.call("GET", f"/contents/{path}?ref={sha}")
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return ()                               # 그 판에는 파일이 없었다(새 워크플로)
                raise
            return schedule_crons(base64.b64decode(got["content"]).decode("utf-8"))

        commits = sorted(commits, key=lambda k: _ts(k["commit"]["committer"]["date"]))
        parents = commits[0].get("parents") or []
        out: list[tuple[datetime | None, tuple[str, ...]]] = [(None, crons_at(parents[0]["sha"]) if parents else ())]
        return out + [(_ts(k["commit"]["committer"]["date"]), crons_at(k["sha"])) for k in commits]

    def dispatch(self, wf: str, ref: str, inputs: dict[str, str]) -> None:
        self.call("POST", f"/actions/workflows/{wf}/dispatches", {"ref": ref, "inputs": inputs})

    def alarm(self, marker: str, text: str) -> str:
        """경보 이슈에 슬롯·처리 결과별 1회 기록한다.

        이슈 목록 API 는 방금 만든 이슈를 바로 돌려주지 않는다. 한 실행에서 고장 두 건을 잇달아 적으면
        이슈가 둘 생겼다(2026-12-02 의 2104·2105, 1초 차이). 이 실행에서 만든 이슈는 기억해 두고 쓴다."""
        issues = self.call("GET", f"/issues?state=open&labels={ALARM_LABEL}&per_page=100")
        issue = next((i for i in issues if i.get("title") == ALARM_TITLE and "pull_request" not in i),
                     getattr(self, "_made_alarm", None))
        body = f"{marker}\n{text}"
        if issue is None:
            made = self.call("POST", "/issues", {"title": ALARM_TITLE, "labels": [ALARM_LABEL], "body":
                             "중요 예약 워크플로의 고장(기한을 넘긴 누락·보완 실패·꺼짐)을 모은다. 단순 지각은 실행 요약에만 남는다.\n\n" + body})
            self._made_alarm = {"number": made.get("number"), "body": body}
            return f"이슈 #{made.get('number')} 생성"
        n = issue["number"]
        if marker in str(issue.get("body") or ""):
            return f"이슈 #{n} 이미 표기됨"
        page = 1
        while True:
            comments = self.call("GET", f"/issues/{n}/comments?per_page=100&page={page}")
            if any(marker in str(c.get("body") or "") for c in comments):
                return f"이슈 #{n} 이미 표기됨"
            if len(comments) < 100:
                break
            page += 1
        self.call("POST", f"/issues/{n}/comments", {"body": body})
        return f"이슈 #{n} 댓글"


def run_all(gh: Any, now: datetime, *, ref: str, dry_run: bool,
            targets: Iterable[Target] = TARGETS, sleeper: Callable[[float], None] = time.sleep,
            log: Callable[[str], None] = print) -> list[Decision]:
    targets = list(targets)
    planned: list[tuple[Target, Decision]] = []
    missed: list[tuple[Target, Decision]] = []      # 새 슬롯의 보완과 별개로 알린다(누락·다른 봇 요청의 실패)
    fda_busy: list[str] = []          # 지금 큐·진행 중인 FDA 계열 실행
    intake_runs: list[dict[str, Any]] = []
    for t in targets:
        longest = max(limit for _, limit in t.miss_rules()) + MISS_LOOKBACK_MIN
        since = now - max(timedelta(minutes=max(t.grace_min + t.max_late_min + 60, t.cap_window_min, longest)), MISS_CHAIN)
        try:
            runs = gh.runs_since(t.workflow, since)
            if t.workflow == INTAKE_WORKFLOW:
                intake_runs = runs
            state = gh.workflow_state(t.workflow)
            d = decide(t, now, runs, state)
            m = find_missed(t, now, runs, state)
            if m is not None or d.action not in {"ok", "check-recorded", "not-due"}:
                # 손댈 일이 있을 때만 예약표 이력을 본다. 바뀐 적이 없으면(대부분) 조회 1회로 끝난다.
                try:
                    started = cron_since(t.crons, gh.cron_versions(t.workflow, since, ref))
                except Exception as exc:  # noqa: BLE001 — 이력을 못 읽었다고 누락을 가리지 않는다
                    note = f" · 예약표 이력 조회 실패({type(exc).__name__}) — 시행 시각 확인 없이 판정"
                    for x in (d, m):
                        if x is not None:
                            x.reason += note
                else:
                    if started:
                        d = decide(t, now, runs, state, started)
                        m = find_missed(t, now, runs, state, started)
            if m is not None:
                missed.append((t, m))
            missed.extend((t, x) for x in failed_requests(t, now, runs))
            if t.fda_host and any(r.get("status") in ACTIVE_STATUSES for r in runs):
                fda_busy.append(t.workflow)
        except Exception as exc:  # noqa: BLE001 — 한 대상 실패가 나머지를 막지 않게
            d = Decision(t.workflow, "error", reason=f"조회 실패 {type(exc).__name__}: {exc}")
        planned.append((t, d))
    planned += follow_ups(gh, now, intake_runs)
    if not fda_busy and any(t.fda_host and d.action == "dispatch" for t, d in planned):
        fda_busy = active_neighbors(gh, now)
    return _act(gh, planned + missed, fda_busy, now, ref=ref, dry_run=dry_run, sleeper=sleeper, log=log)


def gate_fda(planned: list[tuple[Target, Decision]], fda_busy: list[str]) -> None:
    """한 틱에 FDA 계열 dispatch 는 1개. 이미 FDA 계열이 큐·진행 중이면 0개. 밀린 것은 다음 틱(deferred)."""
    started = bool(fda_busy)
    for t, d in planned:
        if not (t.fda_host and d.action == "dispatch"):
            continue
        if started:
            d.action = "deferred"
            d.reason += " → FDA 계열 " + (f"진행 중({', '.join(fda_busy)})" if fda_busy else "이번 틱 1건 기동") + " — 다음 틱"
        else:
            started = True


def is_fault(d: Decision) -> bool:
    """이슈와 빨강으로 남길 고장인가. 그 밖(지각·보완 기동·미룸)은 로그와 실행 요약에만 남는다."""
    return d.action == "disabled" or d.action.startswith("alarm")


def _act(gh: Any, planned: list[tuple[Target, Decision]], fda_busy: list[str], now: datetime, *, ref: str,
         dry_run: bool, sleeper: Callable[[float], None], log: Callable[[str], None]) -> list[Decision]:
    gate_fda(planned, fda_busy)
    out: list[Decision] = []
    for t, d in planned:
        if d.action == "dispatch" and not dry_run:
            try:
                gh.dispatch(t.workflow, ref, d.inputs)
            except Exception as exc:  # noqa: BLE001
                d.action = "alarm-dispatch-failed"
                d.reason += f" → dispatch 실패 {type(exc).__name__}: {exc}"
            else:
                d.reason += " → dispatch 요청 수락"
        if is_fault(d) and d.slot is not None:
            mode = "경보"
            if d.action in {"alarm-failed", "alarm-dispatch-failed"}:
                mode = "후속" if not t.crons else "apply" if t.workflow in APPLY_INPUTS else "점검"
            again = f":{d.repeat}" if d.repeat else ""
            marker = f"<!-- catchup:{t.workflow}:{d.slot:%Y-%m-%dT%H:%MZ}:{mode}:{d.action}{again} -->"
            when = "요청 시각" if d.action == "alarm-request-failed" else "슬롯"
            text = (f"- `{t.workflow}` {when} {d.slot:%Y-%m-%d %H:%M} UTC · 모드 {mode} · "
                    f"{d.action} · {d.reason} {d.run_url}").rstrip()
            if dry_run:
                d.reason += f" (모드 {mode}, dry-run: 경보 생략)"
            else:
                try:
                    res = gh.alarm(marker, text)
                    d.alerted = "이미" not in res
                    d.reason += f" · {res}"
                except Exception as exc:  # noqa: BLE001
                    d.alerted = True                       # 이슈에 못 남긴 고장을 초록으로 끝내지 않는다
                    d.reason += f" · 경보 실패 {type(exc).__name__}"
        if d.action == "dispatch" and not dry_run:
            try:
                for _ in range(6):                         # 다음 보완기 실행이 이 실행을 보도록(멱등)
                    sleeper(5)
                    if any(r.get("event") == "workflow_dispatch" for r in gh.runs_since(t.workflow, now - timedelta(minutes=1))):
                        break
            except Exception as exc:  # noqa: BLE001
                d.reason += f" · dispatch 실행 조회 실패 {type(exc).__name__}: {exc}"
        log(f"[catchup] {t.workflow}: {d.action} — {d.reason}")
        out.append(d)
    return out


def intake_gate(gh: Any, now: datetime, self_id: int, output: str, summary: str) -> int:
    """grm-intake.yml gate 잡. 확인하지 못하면 건너뛰지 않는다(수집을 놓치는 것보다 한 번 더 도는 편이 낫다)."""
    try:
        hit = already_collected(now, gh.runs_since(INTAKE_WORKFLOW, now - timedelta(hours=26)), self_id)
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::이미 수집됐는지 확인하지 못해 그대로 수집한다: {type(exc).__name__}")
        hit = None
    if hit:
        line = f"이미 수집됨 — 오늘 본 수집 {hit.get('id')} 이 성공해 이 예약은 원천을 읽지 않고 끝낸다. {hit.get('html_url') or ''}".rstrip()
        print(f"::notice title=이미 수집됨::{line}")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(f"### 이미 수집됨\n\n{line}\n")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(f"skip={'true' if hit else 'false'}\n")
    return 0


def main(argv: list[str] | None = None, *, gh: Any = None, now: datetime | None = None,
         targets: Iterable[Target] = TARGETS, sleeper: Callable[[float], None] = time.sleep) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="판정만 출력(dispatch·경보 없음)")
    ap.add_argument("--ref", default=os.environ.get("CATCHUP_REF", "main"))
    ap.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY", ""))
    ap.add_argument("--intake-gate", type=int, metavar="RUN_ID", help="예약 수집이 이미 수집된 날인지 확인해 skip 을 낸다")
    args = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    if gh is None and (not repo or not token):
        print("::error::GITHUB_REPOSITORY·GH_TOKEN 필요")
        return 2
    if args.intake_gate is not None:
        return intake_gate(gh or GitHub(repo, token), now or datetime.now(timezone.utc), args.intake_gate,
                           os.environ.get("GITHUB_OUTPUT", ""), args.summary)
    decisions = run_all(gh or GitHub(repo, token), now or datetime.now(timezone.utc), ref=args.ref,
                        dry_run=args.dry_run, targets=targets, sleeper=sleeper)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write(f"### 예약 지각 보완기{' (dry-run)' if args.dry_run else ''}\n\n| 워크플로 | 판정 | 슬롯(UTC) | 사유 |\n|---|---|---|---|\n")
            for d in decisions:
                fh.write(f"| `{d.workflow}` | {d.action} | {d.slot:%m-%d %H:%M} | {d.reason} |\n" if d.slot
                         else f"| `{d.workflow}` | {d.action} | - | {d.reason} |\n")
    # 새로 알린 고장·조회 오류만 빨강(같은 고장이 30분마다 빨강을 반복하지 않게). 단순 지각은 초록이다.
    bad = [d for d in decisions if d.alerted or d.action == "error"
           or (args.dry_run and is_fault(d))]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
