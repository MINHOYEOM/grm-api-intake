"""정밀검토 배치3 Tier1 — 오케스트레이션 핵심 회귀(D1 공백 해소, 현 동작 동결).

대상(전부 순수 로직·무네트워크):
- _dedupe_latest_rows: freshness 승자 선택·결정론 출력 정렬·소스 간 키 충돌 방지.
  (기존 test_k2_prep 은 enrich 경유 len==1 만 단언 — 승자·정렬 미검증이었음)
- _evaluate_health: failure/warning/info 전 분기와 finalize() 의 status·exit_code.
  green/red 신호의 근원이라 무회귀면 조용한 퇴행 위험(배치2가 aged-* 만 커버).
- _is_transient_source_error: warning↔failure 갈림의 단일 분류기.

테스트 전용 배치 — 프로덕션 로직 무변경, 현 동작을 동결한다.
"""
import os
import sys
import unittest
from datetime import date
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collect_intake as ci
import collect_mfds_admin_action as mfds_admin


# ─────────────────────────────────────────────────────────────────────────────
# T1-a. _dedupe_latest_rows
# ─────────────────────────────────────────────────────────────────────────────
def _row(source="MFDS", doc="d1", run_date="2026-06-01", collected_at="",
         page_id="p1", tier="Tier 2"):
    return {"source": source, "document_id": doc, "run_date": run_date,
            "collected_at": collected_at, "page_id": page_id, "signal_tier": tier}


class DedupeLatestRowsTest(unittest.TestCase):
    def test_freshness_winner_is_latest_run_date(self) -> None:
        # 같은 키(source::document_id) → (run_date, collected_at, page_id) 최댓값 승자.
        # stale(과거 run_date)이 아니라 latest 가 남아야 한다 — 입력 순서 무관.
        stale = _row(run_date="2026-06-01", page_id="p-stale")
        fresh = _row(run_date="2026-06-08", page_id="p-fresh")
        for ordering in ([stale, fresh], [fresh, stale]):
            with self.subTest(first=ordering[0]["page_id"]):
                out = ci._dedupe_latest_rows(ordering)
                self.assertEqual(len(out), 1)
                self.assertEqual(out[0]["page_id"], "p-fresh")

    def test_run_date_tie_breaks_on_collected_at(self) -> None:
        # run_date 동일 → collected_at 사전순 최댓값(=최신 수집 시각)이 승자.
        early = _row(collected_at="2026-06-08T03:00:00", page_id="p-early")
        late = _row(collected_at="2026-06-08T09:00:00", page_id="p-late")
        out = ci._dedupe_latest_rows([late, early])
        self.assertEqual([r["page_id"] for r in out], ["p-late"])

    def test_output_sorted_tier_then_source_then_doc_id(self) -> None:
        # 셔플 입력 → (tier_order, source, document_id) 오름차순 결정론 정렬.
        # Tier 3(0) < Tier 2(1) < Tier 1(2) < 미상(9, 말미).
        rows = [
            _row(source="MFDS", doc="z9", tier="Tier 1", page_id="p1"),
            _row(source="EMA", doc="b2", tier="알수없음", page_id="p2"),
            _row(source="MFDS", doc="a1", tier="Tier 3", page_id="p3"),
            _row(source="EMA", doc="a1", tier="Tier 2", page_id="p4"),
            _row(source="MFDS", doc="b2", tier="Tier 2", page_id="p5"),
        ]
        out = ci._dedupe_latest_rows(rows)
        got = [(r["signal_tier"], r["source"], r["document_id"]) for r in out]
        self.assertEqual(got, [
            ("Tier 3", "MFDS", "a1"),       # tier 0
            ("Tier 2", "EMA", "a1"),        # tier 1 — source 사전순
            ("Tier 2", "MFDS", "b2"),
            ("Tier 1", "MFDS", "z9"),       # tier 2
            ("알수없음", "EMA", "b2"),       # 미상 tier → 말미(9)
        ])

    def test_same_doc_id_different_source_both_preserved(self) -> None:
        # dedup 키는 source::document_id — 소스가 다르면 같은 doc_id 도 별개 row.
        out = ci._dedupe_latest_rows([
            _row(source="MFDS", doc="shared", page_id="p-mfds"),
            _row(source="EMA", doc="shared", page_id="p-ema"),
        ])
        self.assertEqual(len(out), 2)
        self.assertEqual({r["page_id"] for r in out}, {"p-mfds", "p-ema"})

    def test_empty_input_returns_empty(self) -> None:
        self.assertEqual(ci._dedupe_latest_rows([]), [])


# ─────────────────────────────────────────────────────────────────────────────
# T1-c. _is_transient_source_error — warning↔failure 갈림의 단일 분류기
# ─────────────────────────────────────────────────────────────────────────────
class TransientSourceErrorTest(unittest.TestCase):
    def test_network_transients_are_transient(self) -> None:
        # MFDS 계열 코드 + 일시 네트워크 마커 → True(→ health warning).
        cases = [
            ("mfds-rss", "ReadTimeoutError: read timed out"),
            ("mfds-recall", "HTTP 429 Too Many Requests"),
            ("mfds-admin", "Connection reset by peer"),
            ("mfds-gmp-inspection", "HTTP 503 Service Unavailable"),
            ("mfds-rss", "Max retries exceeded with url"),
        ]
        for code, detail in cases:
            with self.subTest(code=code, detail=detail[:30]):
                self.assertTrue(ci._is_transient_source_error(code, detail))

    def test_public_endpoint_403_is_transient_but_api_403_is_not(self) -> None:
        # nedrug/RSS 공개 endpoint 403 = WAF성(transient). data.go.kr API 403 =
        # 키/권한 문제일 가능성 → failure 유지(코드 주석의 의도된 비대칭).
        self.assertTrue(ci._is_transient_source_error("mfds-rss", "HTTP 403 Forbidden"))
        self.assertTrue(ci._is_transient_source_error(
            "mfds-gmp-inspection", "403 Forbidden"))
        self.assertFalse(ci._is_transient_source_error("mfds-recall", "HTTP 403 Forbidden"))
        self.assertFalse(ci._is_transient_source_error("mfds-admin", "HTTP 403 Forbidden"))
        # T1: ICH/WHO/HC 도 키 없는 공개 endpoint — 403 은 WAF/IP 차단성(transient).
        for code in ("ich", "who", "health-canada"):
            with self.subTest(code=code):
                self.assertTrue(ci._is_transient_source_error(
                    code, f"HTTP 403 for https://example/{code}"))

    def test_config_errors_are_never_transient(self) -> None:
        # 설정 오류(환경변수/키)는 마커와 무관하게 failure — 사람이 고쳐야 함.
        for detail in ("DATA_GO_KR_SERVICE_KEY 환경변수 필요",
                       "invalid api key", "service_key not registered"):
            with self.subTest(detail=detail):
                self.assertFalse(ci._is_transient_source_error("mfds-recall", detail))

    def test_structure_change_is_not_transient(self) -> None:
        # 구조 변경/스키마 오류 → failure(transient 마커 없음).
        self.assertFalse(ci._is_transient_source_error(
            "mfds-gmp-inspection", "결과 테이블 컬럼 구조 변경 감지"))

    def test_global_public_sources_transient_is_transient(self) -> None:
        # T1: 활성 글로벌 소스(ich/who/health-canada) 일시오류=warning 으로 정정 —
        # 배치3 이 동결했던 "MFDS 외 무조건 False" 는 활성화(2026-06-05) 이전 스코프 누락.
        for code in ("ich", "who", "health-canada"):
            with self.subTest(code=code):
                self.assertTrue(ci._is_transient_source_error(code, "read timed out"))
                self.assertTrue(ci._is_transient_source_error(
                    code, "HTTP GET final failure: https://x (503 Server Error: "
                          "Service Unavailable)"))

    def test_global_public_sources_structural_error_stays_failure(self) -> None:
        # T1 경계: 마커 없는 구조/형식 오류는 ich/who/hc 도 여전히 failure.
        for code, detail in (
            ("who", "WHO WHOPIR 0건 — 구조/렌더 변경 의심(수동 확인 필요)"),
            ("health-canada", "HC 오픈데이터 형식 이상(배열 아님/0레코드)"),
            ("ich", "ICH 토픽 섹션 0건 — 코드 패턴 불일치"),
        ):
            with self.subTest(code=code):
                self.assertFalse(ci._is_transient_source_error(code, detail))

    def test_whitelist_outside_codes_are_never_transient(self) -> None:
        # transient 적격 화이트리스트 밖(brave 등)은 timeout 이어도 False.
        for code in ("brave-search", "ema", "wl"):
            with self.subTest(code=code):
                self.assertFalse(ci._is_transient_source_error(code, "read timed out"))

    def test_empty_detail_is_not_transient(self) -> None:
        self.assertFalse(ci._is_transient_source_error("mfds-rss", ""))


# ─────────────────────────────────────────────────────────────────────────────
# T1-b. _evaluate_health 분기 + finalize() — green/red 신호의 근원
# ─────────────────────────────────────────────────────────────────────────────
def _health_kwargs(**over):
    """최소 호출 kwargs — 전 소스 비활성·에러 없음(기본 ok). over 로 분기 주입."""
    base = dict(
        stats=ci.CollectionStats(),
        active=set(),
        enable_search=False, enable_mfds=False, enable_mfds_law=False,
        enable_mfds_recall=False, enable_mfds_admin=False,
        enable_mfds_gmp_cert=False, enable_mfds_safety_letter=False,
        enable_mfds_gmp_inspection=False,
        enable_ich=False, enable_who=False, enable_hc=False,
        enable_fda483=False,
        enable_moleg_api=False, enable_scrape=False,
        event_name="schedule",
        emit_routine_handoff=False, handoff_emitted=False, handoff_failed=False,
        handoff_error_msg="",
    )
    base.update(over)
    return base


def _codes(findings):
    return [f.code for f in findings]


class EvaluateHealthFailureBranchTest(unittest.TestCase):
    def test_datago_collection_caps_count_rows_before_filter_and_raise_health_warning(self) -> None:
        import collect_mfds_gmp_cert as cert
        import collect_mfds_recall as recall
        import collect_mfds_safety_letter as safety

        collectors = (
            (mfds_admin, mfds_admin.collect_mfds_admin_actions),
            (recall, recall.collect_mfds_recall),
            (cert, cert.collect_mfds_gmp_certs),
            (safety, safety.collect_mfds_safety_letters),
        )
        day = date(2026, 11, 22)
        for module, collect in collectors:
            with (
                self.subTest(collector=module.__name__),
                patch.object(module, "MAX_PAGES", 5),
                patch.object(module, "PAGE_SIZE", 1),
                patch.object(module, "_to_item", return_value=None),
                patch.object(module, "log"),
                patch.object(module, "LAST_HEALTH", {}),
            ):
                for total, fetched, cap_hit in ((6, 5, True), (4, 4, False), (5, 5, False)):
                    with self.subTest(total=total):
                        def fake_page(_endpoint, *, params, **_kwargs):
                            return {
                                "header": {"resultCode": "00"},
                                "body": {
                                    "pageNo": params["pageNo"],
                                    "numOfRows": 1,
                                    "totalCount": total,
                                    "items": {"item": {"LAST_SETTLE_DATE": day.isoformat()}},
                                },
                            }

                        with patch.object(module, "http_get_json", side_effect=fake_page) as get:
                            items, error = collect(day, day, "fake")
                        self.assertEqual(items, [])
                        self.assertEqual(get.call_count, fetched)
                        self.assertEqual(bool(error), cap_hit)
                        cap = module.LAST_HEALTH
                        self.assertEqual((cap["source_total"], cap["fetched"], cap["cap_hit"]),
                                         (total, fetched, cap_hit))
                        stats = ci.CollectionStats()
                        ci._record_cap(stats, module.__name__, cap)
                        health = ci._evaluate_health(**_health_kwargs(stats=stats))
                        warnings = [w for w in health.warnings if w.code == "collection-cap-hit"]
                        self.assertEqual(len(warnings), int(cap_hit))
                        if cap_hit:
                            self.assertIn("[GRM 문제]", cap["cap_warning"])
                            self.assertEqual(warnings[0].message, cap["cap_warning"])
                        else:
                            self.assertEqual(cap["cap_warning"], "")

    def test_openfda_records_source_total_and_rows_at_cap(self) -> None:
        day = date(2026, 11, 22)
        for total, expected in ((7, True), (4, False)):
            with (
                self.subTest(total=total),
                patch.object(ci, "OPENFDA_MAX_TOTAL", 5),
                patch.object(ci, "LAST_CAP_HEALTH", {}),
                patch.object(ci, "http_get_json", return_value={
                    "meta": {"results": {"total": total}},
                    "results": [{}] * min(total, 5),
                }) as get,
            ):
                items, error = ci.collect_openfda_recalls(day, day, None)
                get.assert_called_once()
                cap = ci.LAST_CAP_HEALTH["recall"]
                self.assertEqual((cap["source_total"], cap["fetched"], cap["cap_hit"]),
                                 (total, len(items), expected))
                self.assertEqual(bool(error), expected)
                self.assertEqual("[GRM 문제]" in cap["cap_warning"], expected)

    def test_mfds_admin_warns_when_every_row_in_window_has_no_item_code(self) -> None:
        day = date(2026, 11, 22)
        blank, coded = {"LAST_SETTLE_DATE": "20261122", "ITEM_SEQ": ""}, {
            "LAST_SETTLE_DATE": "20261122", "ITEM_SEQ": "200000001"}
        outside = {"LAST_SETTLE_DATE": "20260801", "ITEM_SEQ": "200000002"}
        least = mfds_admin.ITEM_CODE_MIN_ROWS
        for rows, should_warn in (([blank] * least + [outside], True), ([blank] * least + [coded], False),
                                  ([blank] * (least - 1), False), ([], False)):
            with self.subTest(rows=len(rows), should_warn=should_warn):
                response = {"header": {"resultCode": "00"},
                            "body": {"totalCount": len(rows), "numOfRows": 100, "items": {"item": rows}}}
                with (
                    patch.object(mfds_admin, "http_get_json", return_value=response),
                    patch.object(mfds_admin, "LAST_HEALTH", {}),
                ):
                    mfds_admin.collect_mfds_admin_actions(day, day, "dummy")
                    warning = mfds_admin.LAST_HEALTH["item_code_warning"]
                health = ci._evaluate_health(**_health_kwargs(
                    stats=ci.CollectionStats(mfds_admin_item_code_warning=warning)))
                self.assertEqual(health.exit_code, 0)
                self.assertEqual("mfds-admin-item-code-missing" in _codes(health.warnings), should_warn)

    def test_mfds_admin_warns_only_above_source_total_count_threshold(self) -> None:
        day = date(2026, 11, 22)
        cap = mfds_admin.MAX_PAGES * mfds_admin.PAGE_SIZE
        edge = int(cap * mfds_admin.CAP_WARNING_RATIO)
        for total_count, should_warn, room in ((edge + 1, True, f"{cap - edge - 1:,}건 남음"), (edge, False, "")):
            with self.subTest(total_count=total_count):
                response = {
                    "header": {"resultCode": "00"},
                    "body": {
                        "totalCount": total_count,
                        "numOfRows": total_count,
                        "items": {"item": [{"LAST_SETTLE_DATE": "2026-11-21"}] * total_count},
                    },
                }
                with (
                    patch.object(mfds_admin, "http_get_json", return_value=response),
                    patch.object(mfds_admin, "log") as log,
                    patch.object(mfds_admin, "LAST_HEALTH", {}),
                ):
                    items, error = mfds_admin.collect_mfds_admin_actions(day, day, "dummy")
                    warning = mfds_admin.LAST_HEALTH["total_count_warning"]
                self.assertEqual(items, [])
                self.assertIsNone(error)
                stats = ci.CollectionStats(mfds_admin_total_count_warning=warning)
                health = ci._evaluate_health(**_health_kwargs(stats=stats))
                self.assertEqual(health.exit_code, 0)
                if should_warn:
                    self.assertIn("[GRM 문제]", warning)
                    self.assertIn(f"{total_count:,}", warning)
                    self.assertIn(room, warning)
                    log.assert_any_call("WARN", warning)
                    self.assertIn("mfds-admin-total-count", _codes(health.warnings))
                else:
                    self.assertEqual(warning, "")
                    self.assertTrue(all(call.args[0] != "WARN" for call in log.call_args_list))
                    self.assertNotIn("mfds-admin-total-count", _codes(health.warnings))

    def test_clean_run_is_ok_exit0(self) -> None:
        health = ci._evaluate_health(**_health_kwargs())
        self.assertEqual(health.status, "ok")
        self.assertEqual(health.exit_code, 0)
        self.assertEqual(health.failures, [])
        self.assertEqual(health.warnings, [])

    def test_insert_failures_are_failure_exit1(self) -> None:
        stats = ci.CollectionStats()
        stats.fr_insert_failed = 2
        health = ci._evaluate_health(**_health_kwargs(stats=stats))
        self.assertIn("notion-insert-failed", _codes(health.failures))
        self.assertEqual(health.status, "failure")
        self.assertEqual(health.exit_code, 1)

    def test_handoff_failed_is_failure(self) -> None:
        health = ci._evaluate_health(**_health_kwargs(
            emit_routine_handoff=True, handoff_failed=True,
            handoff_error_msg="Notion API 500"))
        self.assertIn("handoff-failed", _codes(health.failures))
        self.assertEqual(health.exit_code, 1)

    def test_phase1_both_failed_is_failure(self) -> None:
        # FR + OpenFDA 동시 실패 = 핵심 공식 API 전멸 → failure.
        stats = ci.CollectionStats()
        stats.fr_error = True
        stats.recall_error = True
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"fr", "recall"}))
        self.assertIn("phase1-all-failed", _codes(health.failures))
        self.assertEqual(health.exit_code, 1)

    def test_phase1_single_failure_is_not_all_failed(self) -> None:
        # 음성: 한쪽만 실패면 phase1-all-failed 아님(부분 실패 허용).
        stats = ci.CollectionStats()
        stats.fr_error = True
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"fr", "recall"}))
        self.assertNotIn("phase1-all-failed", _codes(health.failures))

    def test_enabled_source_nontransient_error_is_failure(self) -> None:
        stats = ci.CollectionStats()
        stats.mfds_error = True
        stats.mfds_error_msg = "RSS 구조 변경: item 태그 없음"
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"fr", "mfds"}, enable_mfds=True))
        self.assertIn("enabled-source-error:mfds-rss", _codes(health.failures))
        self.assertEqual(health.exit_code, 1)

    def test_enabled_source_transient_error_is_warning(self) -> None:
        # 같은 소스라도 transient(429) 면 warning 으로 강등 — exit 0 유지.
        stats = ci.CollectionStats()
        stats.mfds_error = True
        stats.mfds_error_msg = "HTTP 429 Too Many Requests"
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"fr", "mfds"}, enable_mfds=True))
        self.assertIn("transient-source-error:mfds-rss", _codes(health.warnings))
        self.assertNotIn("enabled-source-error:mfds-rss", _codes(health.failures))
        self.assertEqual(health.status, "warning")
        self.assertEqual(health.exit_code, 0)

    def test_all_active_sources_failed_nontransient(self) -> None:
        # Phase1 비활성 + 활성 소스(mfds)가 전부 비일시 오류 → all-active 실패.
        stats = ci.CollectionStats()
        stats.mfds_error = True
        stats.mfds_error_msg = "스키마 오류"
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"mfds"}, enable_mfds=True))
        self.assertIn("all-active-sources-failed", _codes(health.failures))

    def test_all_active_sources_failed_transient_is_warning(self) -> None:
        stats = ci.CollectionStats()
        stats.mfds_error = True
        stats.mfds_error_msg = "connection reset by peer"
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"mfds"}, enable_mfds=True))
        self.assertIn("all-active-sources-transient", _codes(health.warnings))
        self.assertNotIn("all-active-sources-failed", _codes(health.failures))
        self.assertEqual(health.exit_code, 0)

    def test_t1_active_global_source_transient_blip_is_warning_not_red(self) -> None:
        # T1 핵심 시나리오: FR/OpenFDA 정상 + ICH 단독 timeout — 종전엔 run 전체
        # failure(exit 1)로 red. 정정 후 warning(exit 0) — graceful degrade 와 일치.
        for src, set_err in (
            ("ich", ("ich_error", "ich_error_msg")),
            ("who", ("who_error", "who_error_msg")),
            ("health-canada", ("hc_error", "hc_error_msg")),
        ):
            with self.subTest(src=src):
                stats = ci.CollectionStats()
                setattr(stats, set_err[0], True)
                setattr(stats, set_err[1],
                        "HTTP GET final failure: https://x (read timed out)")
                health = ci._evaluate_health(**_health_kwargs(
                    stats=stats, active={"fr", "recall"},
                    enable_ich=(src == "ich"), enable_who=(src == "who"),
                    enable_hc=(src == "health-canada")))
                self.assertIn(f"transient-source-error:{src}",
                              _codes(health.warnings))
                self.assertNotIn(f"enabled-source-error:{src}",
                                 _codes(health.failures))
                self.assertEqual(health.exit_code, 0)

    def test_fda483_akamai_apology_block_is_warning_not_red(self) -> None:
        # 2026-11-19 실측: FDA 호스트 전체가 abuse-detection-apology 404 → 483 3단 백본 전멸.
        # IP 차단성 일시 장애라 warning(exit 0). 표식 없는 구조 변경은 failure 유지.
        stats = ci.CollectionStats()
        stats.fda483_error = True
        stats.fda483_error_msg = "fda-bot-block"
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"fr", "recall"}, enable_fda483=True))
        self.assertIn("fda-bot-block", _codes(health.warnings))
        self.assertEqual(health.exit_code, 0)
        stats.fda483_error_msg = "FDA 483 수집 실패: 백본 3단 모두 483 행 0 — 소스 구조 변경"
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"fr", "recall"}, enable_fda483=True))
        self.assertIn("enabled-source-error:fda483", _codes(health.failures))

    def test_t1_active_global_source_structural_error_stays_failure(self) -> None:
        # T1 경계: 같은 ICH 라도 구조 오류(마커 없음)는 failure(exit 1) 유지.
        stats = ci.CollectionStats()
        stats.ich_error = True
        stats.ich_error_msg = "ICH 토픽 섹션 0건 — 코드 패턴 불일치"
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"fr", "recall"}, enable_ich=True))
        self.assertIn("enabled-source-error:ich", _codes(health.failures))
        self.assertEqual(health.exit_code, 1)


class EvaluateHealthInfoAndWarningTest(unittest.TestCase):
    def test_handoff_only_run_is_info_ok(self) -> None:
        # handoff-only(소스 fetch 전무 + emit 성공) → info, failure 아님, exit 0.
        health = ci._evaluate_health(**_health_kwargs(
            emit_routine_handoff=True, handoff_emitted=True))
        self.assertIn("handoff-only", _codes(health.infos))
        self.assertEqual(health.status, "ok")
        self.assertEqual(health.exit_code, 0)

    def test_moleg_on_schedule_is_warning(self) -> None:
        health = ci._evaluate_health(**_health_kwargs(
            event_name="schedule", enable_moleg_api=True))
        self.assertIn("moleg-enabled-on-schedule", _codes(health.warnings))
        self.assertEqual(health.exit_code, 0)

    def test_moleg_on_dispatch_is_allowed_no_warning(self) -> None:
        # 음성: workflow_dispatch opt-in 은 허용 — schedule 에서만 경고.
        health = ci._evaluate_health(**_health_kwargs(
            event_name="workflow_dispatch", enable_moleg_api=True))
        self.assertNotIn("moleg-enabled-on-schedule", _codes(health.warnings))

    def test_scrape_enabled_is_warning(self) -> None:
        health = ci._evaluate_health(**_health_kwargs(enable_scrape=True))
        self.assertIn("scrape-enabled-unimplemented", _codes(health.warnings))

    def test_truncation_flags_are_warnings(self) -> None:
        stats = ci.CollectionStats()
        stats.fr_truncated = True
        stats.recall_truncated = True
        health = ci._evaluate_health(**_health_kwargs(stats=stats))
        self.assertIn("fr-truncated", _codes(health.warnings))
        self.assertIn("recall-truncated", _codes(health.warnings))
        self.assertEqual(health.exit_code, 0)

    def test_gmp_manual_review_is_warning_with_count(self) -> None:
        stats = ci.CollectionStats()
        stats.mfds_gmp_inspection_manual_review = 1
        stats.mfds_gmp_inspection_unreadable_tables = 1
        stats.mfds_gmp_inspection_parse_status = {"pdf-ok": 2}
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, enable_mfds_gmp_inspection=True))
        warning = next(w for w in health.warnings
                       if w.code == "gmp-attachment-manual-review")
        self.assertIn("1건", warning.message)
        self.assertIn("결함표 판독 불명 1건", warning.detail)
        self.assertIn("기타 첨부 수동 확인 0건", warning.detail)
        self.assertIn("'pdf-ok': 2", warning.detail)
        self.assertEqual(health.exit_code, 0)

    def test_gmp_row_gap_is_warning(self) -> None:
        """실사 결과서의 지적을 원문보다 적게 읽으면 수집 경보에 문서별로 나온다."""
        stats = ci.CollectionStats()
        stats.gmp_deficiency_row_gaps = ["gmpinspect-a: 읽은 줄 2", "gmpinspect-b: 읽은 줄 0"]
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, enable_mfds_gmp_inspection=True))
        details = [w.detail for w in health.warnings if w.code == "gmp-deficiency-row-gap"]
        self.assertEqual(details, stats.gmp_deficiency_row_gaps)
        self.assertEqual(health.exit_code, 0)

    def test_modality_preflight_degraded_is_warning(self) -> None:
        health = ci._evaluate_health(**_health_kwargs(
            modality_preflight_disabled=True))
        self.assertIn("modality-preflight-degraded", _codes(health.warnings))
        self.assertEqual(health.exit_code, 0)


class EvaluateHealthExcerptDegradedTest(unittest.TestCase):
    """WHY-1 P1 — excerpt 실패/cap 은 warning-only 표면화(절대 failure 승격 금지).

    카드 자체는 graceful degrade(WHOPIR=링크 카드, WL=메타 카드 유지)이므로 수집
    성공이며, 조용한 실패만 막는다. flag off(시도 0)면 카운터 0 → finding 미발생.
    """

    def test_whopir_excerpt_failed_is_warning_not_failure(self) -> None:
        stats = ci.CollectionStats()
        stats.whopir_excerpt_attempted = 5
        stats.whopir_excerpt_failed = 2
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_who=True))
        self.assertIn("whopir-excerpt-degraded", _codes(health.warnings))
        self.assertEqual(health.failures, [])           # failure 승격 0
        self.assertEqual(health.status, "warning")
        self.assertEqual(health.exit_code, 0)
        warning = next(w for w in health.warnings
                       if w.code == "whopir-excerpt-degraded")
        self.assertIn("2건", warning.message)
        self.assertIn("링크 카드 유지", warning.message)

    def test_whopir_excerpt_capped_alone_is_warning(self) -> None:
        # 실패 0 이어도 cap 도달이면 이후 항목 excerpt 생략 사실을 표면화.
        stats = ci.CollectionStats()
        stats.whopir_excerpt_attempted = 40
        stats.whopir_excerpt_capped = 1
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_who=True))
        self.assertIn("whopir-excerpt-degraded", _codes(health.warnings))
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)
        warning = next(w for w in health.warnings
                       if w.code == "whopir-excerpt-degraded")
        self.assertIn("cap", warning.message)

    def test_whopir_dateless_is_warning_naming_the_findings_loss(self) -> None:
        # [실사일 결손 2026-08-10] 실사일이 비면 published_date 필수 검증에 걸려 그 문서의
        # findings raw_signals 가 아예 안 생긴다 — 경고 문구가 그 사실을 말해야 한다
        # (종전에는 WARN 로그 한 줄뿐이라 3개월간 아무도 몰랐다).
        stats = ci.CollectionStats()
        stats.whopir_dateless = 3
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_who=True))
        self.assertIn("whopir-inspection-date-missing", _codes(health.warnings))
        self.assertEqual(health.failures, [])           # failure 승격 0(항목은 카드로 유지)
        self.assertEqual(health.exit_code, 0)
        warning = next(w for w in health.warnings
                       if w.code == "whopir-inspection-date-missing")
        self.assertIn("3건", warning.message)
        self.assertIn("raw_signals", warning.message)

    def test_whopir_dateless_zero_emits_no_warning(self) -> None:
        health = ci._evaluate_health(**_health_kwargs(
            stats=ci.CollectionStats(), enable_who=True))
        self.assertNotIn("whopir-inspection-date-missing", _codes(health.warnings))

    def test_hc_unknown_org_is_warning_per_name(self) -> None:
        # 기관 이름이 바뀌면 의약품 공지가 조용히 빠진다(2026-11 'Controlled substances and cannabis').
        stats = ci.CollectionStats()
        stats.hc_unknown_orgs = {"New branch": 2, "Other branch": 1}
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_hc=True))
        codes = _codes(health.warnings)
        self.assertIn("hc-unknown-org:New branch", codes)
        self.assertIn("hc-unknown-org:Other branch", codes)
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)
        message = next(w for w in health.warnings if w.code == "hc-unknown-org:New branch").message
        self.assertIn("New branch", message)
        self.assertIn("2건", message)

    def test_hc_known_orgs_emit_no_warning(self) -> None:
        health = ci._evaluate_health(**_health_kwargs(stats=ci.CollectionStats(), enable_hc=True))
        self.assertFalse([c for c in _codes(health.warnings) if c.startswith("hc-unknown-org")])

    def test_wl_body_failed_is_warning_not_failure(self) -> None:
        stats = ci.CollectionStats()
        stats.wl_body_attempted = 3
        stats.wl_body_failed = 3
        health = ci._evaluate_health(**_health_kwargs(
            stats=stats, active={"fr", "recall", "wl"}))
        self.assertIn("wl-body-degraded", _codes(health.warnings))
        self.assertEqual(health.failures, [])           # failure 승격 0
        self.assertEqual(health.status, "warning")
        self.assertEqual(health.exit_code, 0)
        warning = next(w for w in health.warnings if w.code == "wl-body-degraded")
        self.assertIn("3건", warning.message)
        self.assertIn("메타 카드 유지", warning.message)

    def test_flag_off_or_clean_counters_no_excerpt_warning(self) -> None:
        # flag off(시도 0) 또는 전건 성공(failed=0·cap 미도달) → finding 미발생.
        for attempted in (0, 7):
            with self.subTest(attempted=attempted):
                stats = ci.CollectionStats()
                stats.whopir_excerpt_attempted = attempted
                stats.wl_body_attempted = attempted
                health = ci._evaluate_health(**_health_kwargs(
                    stats=stats, active={"fr", "recall", "wl"}, enable_who=True))
                self.assertNotIn("whopir-excerpt-degraded", _codes(health.warnings))
                self.assertNotIn("wl-body-degraded", _codes(health.warnings))
                self.assertEqual(health.status, "ok")
                self.assertEqual(health.exit_code, 0)


class EvaluateHealthFda483DegradedTest(unittest.TestCase):
    """FDA 483 excerpt/Observation/source degrade 는 warning-only(failure 승격 금지).

    카드 자체는 graceful degrade(메타 카드 유지)이므로 수집 성공이며, 조용한 실패/
    완전성 미보장만 표면화한다. flag off(시도 0·truncated 0)면 finding 미발생.
    """

    def test_fda483_fulltext_gap_warns_from_one_stored_document(self) -> None:
        from findings_supabase_backfill import count_fda483_fulltext_gaps

        row = {"source": "FDA 483", "raw_json": {"fda_483_observations": [{"deficiency": "x"}]}}
        for rows, expected in (([], 0), ([row], 1)):
            with self.subTest(count=expected):
                count = count_fda483_fulltext_gaps(rows)
                health = ci._evaluate_health(**_health_kwargs(
                    stats=ci.CollectionStats(), enable_fda483=True, fda483_fulltext_gap_count=count,
                ))
                warnings = [item for item in health.warnings if item.code == "fda483-fulltext-gap"]
                self.assertEqual(len(warnings), expected)
                self.assertEqual(health.exit_code, 0)
                if warnings:
                    self.assertIn("483 전문 결손 1건", warnings[0].message)

    def test_fda483_fulltext_gap_query_failure_is_unmeasured(self) -> None:
        health = ci._evaluate_health(**_health_kwargs(
            stats=ci.CollectionStats(), enable_fda483=True, fda483_fulltext_gap_query_failed=True,
        ))
        self.assertIn("fda483-fulltext-gap-query-failed", _codes(health.warnings))
        self.assertNotIn("fda483-fulltext-gap", _codes(health.warnings))
        self.assertEqual(health.exit_code, 0)

    def test_fda483_excerpt_failed_is_warning_not_failure(self) -> None:
        stats = ci.CollectionStats()
        stats.fda483_excerpt_attempted = 5
        stats.fda483_excerpt_failed = 2
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        self.assertIn("fda483-excerpt-degraded", _codes(health.warnings))
        self.assertEqual(health.failures, [])           # failure 승격 0
        self.assertEqual(health.status, "warning")
        self.assertEqual(health.exit_code, 0)
        warning = next(w for w in health.warnings if w.code == "fda483-excerpt-degraded")
        self.assertIn("2건", warning.message)
        self.assertIn("메타 카드 유지", warning.message)

    def test_fda483_excerpt_capped_alone_is_warning(self) -> None:
        stats = ci.CollectionStats()
        stats.fda483_excerpt_attempted = 40
        stats.fda483_excerpt_capped = 1
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        self.assertIn("fda483-excerpt-degraded", _codes(health.warnings))
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)

    def test_fda483_ocr_engine_missing_is_warning(self) -> None:
        """[2026-07-30] 엔진 부재가 경보로 올라온다 — 종전엔 아무 신호도 없었다.

        failure 로 올리지 않는 이유는 다른 483 degrade 와 동일하다(수집은 graceful,
        12개 소스의 정상분까지 실패로 물들이면 안 된다). 다만 **보이긴 해야** 한다.
        """
        stats = ci.CollectionStats()
        stats.fda483_ocr_engine_unavailable = 31
        stats.fda483_ocr_engine_reason = (
            "scan-ocr-unavailable:No tessdata specified and Tesseract is not installed")
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        self.assertIn("fda483-ocr-engine-missing", _codes(health.warnings))
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)
        warning = next(w for w in health.warnings if w.code == "fda483-ocr-engine-missing")
        self.assertIn("31건", warning.message)
        self.assertIn("tesseract", warning.detail)

    def test_fda483_ocr_budget_exhausted_is_warning(self) -> None:
        """예산 소진도 표면화한다 — 소진 뒤 문서는 dedup 때문에 재시도 기회가 없다."""
        stats = ci.CollectionStats()
        stats.fda483_ocr_exhausted = 1
        stats.fda483_ocr_pages_used = 200
        stats.fda483_ocr_budget_skipped = 11
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        self.assertIn("fda483-ocr-budget-exhausted", _codes(health.warnings))
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)

    def test_no_ocr_warning_when_engine_healthy(self) -> None:
        """엔진 정상 + 예산 여유면 경보 0 — 상시 경보는 경보를 무의미하게 만든다."""
        stats = ci.CollectionStats()
        stats.fda483_ocr_pages_used = 12
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        codes = _codes(health.warnings)
        self.assertNotIn("fda483-ocr-engine-missing", codes)
        self.assertNotIn("fda483-ocr-budget-exhausted", codes)

    def test_fda483_source_degraded_is_warning(self) -> None:
        # DataTables AJAX 실패 → 정적 HTML fallback(부분) = warning(완전성 미보장 표면화).
        stats = ci.CollectionStats()
        stats.fda483_source_degraded = 1
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        self.assertIn("fda483-source-degraded", _codes(health.warnings))
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)

    def test_fda483_json_backbone_fallback_is_warning(self) -> None:
        # 2차 전수 JSON 백본 가동(신선) — 전수 유지이므로 warning-only 관측 신호.
        stats = ci.CollectionStats()
        stats.fda483_backbone = "legacy-json"
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        self.assertIn("fda483-backbone-json-fallback", _codes(health.warnings))
        self.assertNotIn("fda483-source-degraded", _codes(health.warnings))
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)

    def test_fda483_stale_json_backbone_is_degraded_warning(self) -> None:
        # 2차 JSON 동결(stale) 의심 → degraded warning(전용 문구)·fallback warning 미중복.
        stats = ci.CollectionStats()
        stats.fda483_source_degraded = 1
        stats.fda483_backbone = "legacy-json"
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        self.assertIn("fda483-source-degraded", _codes(health.warnings))
        self.assertNotIn("fda483-backbone-json-fallback", _codes(health.warnings))
        warning = next(w for w in health.warnings if w.code == "fda483-source-degraded")
        self.assertIn("동결", warning.message)
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)

    def test_fda483_observations_failed_is_warning(self) -> None:
        stats = ci.CollectionStats()
        stats.fda483_observations_enabled = True
        stats.fda483_observations_attempted = 3
        stats.fda483_observations_extracted = 1
        stats.fda483_observations_failed = 2
        health = ci._evaluate_health(**_health_kwargs(stats=stats, enable_fda483=True))
        self.assertIn("fda483-observations-degraded", _codes(health.warnings))
        self.assertEqual(health.failures, [])
        self.assertEqual(health.exit_code, 0)

    def test_flag_off_or_clean_counters_no_fda483_warning(self) -> None:
        # flag off(시도 0·degraded 0) 또는 전건 성공 → finding 미발생.
        for attempted in (0, 7):
            with self.subTest(attempted=attempted):
                stats = ci.CollectionStats()
                stats.fda483_excerpt_attempted = attempted
                health = ci._evaluate_health(**_health_kwargs(
                    stats=stats, enable_fda483=True))
                self.assertNotIn("fda483-excerpt-degraded", _codes(health.warnings))
                self.assertNotIn("fda483-source-degraded", _codes(health.warnings))
                self.assertNotIn("fda483-backbone-json-fallback", _codes(health.warnings))
                self.assertNotIn("fda483-observations-degraded", _codes(health.warnings))
                self.assertEqual(health.status, "ok")
                self.assertEqual(health.exit_code, 0)


class HealthFinalizeTest(unittest.TestCase):
    """finalize(): failure > warning > ok 우선순위와 exit_code 결정."""

    def test_failure_wins_over_warning(self) -> None:
        # failure + warning 공존 → status=failure, exit 1.
        stats = ci.CollectionStats()
        stats.fr_insert_failed = 1
        stats.fr_truncated = True
        health = ci._evaluate_health(**_health_kwargs(stats=stats))
        self.assertTrue(health.failures and health.warnings)
        self.assertEqual(health.status, "failure")
        self.assertEqual(health.exit_code, 1)

    def test_finalize_direct(self) -> None:
        r = ci.HealthCheckResult()
        self.assertEqual(r.finalize().status, "ok")
        r2 = ci.HealthCheckResult()
        r2.add_warning("w", "src", "msg")
        self.assertEqual(r2.finalize().status, "warning")
        self.assertEqual(r2.exit_code, 0)
        r3 = ci.HealthCheckResult()
        r3.add_warning("w", "src", "msg")
        r3.add_failure("f", "src", "msg")
        self.assertEqual(r3.finalize().status, "failure")
        self.assertEqual(r3.exit_code, 1)


class IntakeSourceGateCoverageTest(unittest.TestCase):
    """★[손목록 재발 방지 2026-08-12] 소스별 오류 보고는 이제 INTAKE_SOURCE_SPECS 를
    순회한다. 남은 손목록은 `_evaluate_health` 안의 `source_enabled`(소스 → "이번 실행에
    켜졌나") 하나뿐이고, 그것이 레지스트리와 어긋나면 여기서 걸린다.

    왜 필요한가 — 이 결함은 **두 번 났다**. 2026-07-27 ECA 7일 침묵을 고칠 때 빠진 5종을
    손으로 덧붙였는데, 그 수리가 같은 손목록을 다시 만든 것이라 열흘 뒤 추가된 EU/영국
    GMP NCR 에서 똑같이 재발했다(발행 중인 소스가 오류 보고 경로에 아예 없었다).
    """

    def _source_enabled_keys(self) -> set:
        """`grm_health.source_enabled_map` 이 돌려주는 dict 리터럴의 키를 뽑는다(AST 잠금).

        [2026-09-14] 매핑은 `_evaluate_health` 안의 지역 리터럴에서 모듈 함수로 옮겨졌다 —
        무음 감시(coverage 줄)가 health 와 **같은 매핑**을 써야 해서다. 리터럴을 AST 로
        읽는 이유는 종전과 같다: 호출해서 키를 얻으면 기본값 True 로 빠진 prefix 를 못 본다.
        """
        import ast
        import inspect as _inspect
        import textwrap as _textwrap
        import grm_health
        src = _textwrap.dedent(_inspect.getsource(grm_health.source_enabled_map))
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
                return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
        self.fail("source_enabled_map 의 dict 리터럴을 찾지 못함 — 파싱 기준이 낡았는지 확인할 것")

    def test_every_registered_source_has_a_gate(self):
        keys = self._source_enabled_keys()
        registry = {s.prefix for s in ci.INTAKE_SOURCE_SPECS}
        self.assertEqual(
            registry - keys, set(),
            "레지스트리에 있는데 활성 판정이 없는 소스 — 기본값 True 로 시끄럽게 보고되지만 "
            "게이트를 명시할 것",
        )
        self.assertEqual(registry ^ keys, set(), f"레지스트리에 없는 유령 게이트: {keys - registry}")

    def test_every_source_has_a_severity_policy(self):
        """★[2026-08-12] 레지스트리의 모든 소스는 warn_only 이거나 transient 강등 자격이
        있어야 한다 — 둘 다 아니면 **어떤 오류든 곧바로 exit 1** 이고, 그러면
        `grm-web-publish.yml` 이 그 run 을 스캐폴드 후보에서 빼 그 주 발행이 막힌다.

        실측상 23종 중 `brave-search` 하나만 그 상태였다(요율 제한이 일상인 3rd-party API
        인데 `http 429` 마커조차 강등되지 않았다). `ENABLE_SEARCH` 기본값이 false 라 피해는
        0 이었지만, **코드 리뷰를 거치지 않는 repo 변수 하나**가 뒤집히면 터지는 지뢰였다."""
        codes = {s.health_code for s in ci.INTAKE_SOURCE_SPECS}
        self.assertGreaterEqual(len(codes), 20, "레지스트리 파생이 비었다 — 가드 침묵")
        import grm_health
        unpolicied = codes - set(grm_health._WARN_ONLY_SOURCE_CODES) \
            - set(grm_health._TRANSIENT_ELIGIBLE_SOURCE_CODES)
        self.assertEqual(
            unpolicied, set(),
            f"등급 정책이 없는 소스 {sorted(unpolicied)} — 오류 한 번에 exit 1 이 되어 "
            "그 주 발행이 막힌다. warn_only=True 로 두거나 transient 강등 자격을 줄 것")

    def test_brave_search_error_surfaces_without_blocking_publish(self):
        """Brave 는 warn_only 로 푼다 — 오류 종류와 무관하게 표면화하되 적색은 아니다.

        `_is_transient_source_error` 의 화이트리스트를 넓히는 대신 warn_only 를 쓴 이유:
        그 경계는 이미 `test_whitelist_outside_codes_are_never_transient` 가 못박은 계약이라,
        건드리면 **테스트가 지키던 의미를 내가 바꾸는 것**이 된다. ECA·WL 이 2026-07-27 에
        쓴 것과 같은 기구를 쓴다(등급 판단은 소스 레지스트리 한 곳에서)."""
        for msg in ("HTTP 429 Too Many Requests", "Read timed out",
                    "BRAVE_API_KEY 환경변수 필요"):
            with self.subTest(msg=msg):
                st = ci.CollectionStats()
                st.search_error, st.search_error_msg = True, msg
                h = ci._evaluate_health(**_health_kwargs(stats=st, enable_search=True))
                self.assertIn("source-error:brave-search", _codes(h.warnings))
                self.assertEqual(h.exit_code, 0, "부차 검색 실패가 그 주 발행을 막으면 안 된다")

    def test_health_codes_are_unique_and_hyphenated(self):
        codes = [s.health_code for s in ci.INTAKE_SOURCE_SPECS]
        self.assertEqual(len(codes), len(set(codes)), f"health_code 중복: {codes}")
        for s in ci.INTAKE_SOURCE_SPECS:
            self.assertNotIn("_", s.health_code, f"{s.prefix}: health_code 는 `-` 표기")

    def test_previously_silent_sources_now_report(self):
        """★이 단언이 결함의 본질이다 — 아래 4종은 오류가 나도 완전 무음이었다."""
        for prefix, code in (("eu_gmp_ncr", "eu-gmp-ncr"), ("mhra_gmp_ncr", "mhra-gmp-ncr"),
                             ("ispe", "ispe"), ("mhra_alert", "mhra-alert")):
            with self.subTest(prefix=prefix):
                st = ci.CollectionStats()
                setattr(st, f"{prefix}_error", True)
                setattr(st, f"{prefix}_error_msg", "boom")
                h = ci._evaluate_health(**_health_kwargs(
                    stats=st, active={"mhra"},
                    enable_ispe=True, enable_eu_gmp_ncr=True, enable_mhra_gmp_ncr=True))
                self.assertIn(f"source-error:{code}", _codes(h.warnings))
                self.assertEqual(h.exit_code, 0, "표면화는 하되 발행을 막지 않는다")

    def test_single_phase1_failure_is_surfaced_but_not_red(self):
        """fr/recall 단독 실패는 종전에 무음이었다(둘 다 죽어야 phase1-all-failed).
        경고로 표면화하되 exit 0 — 적색이면 그 주 발행 스캐폴드가 배제된다."""
        st = ci.CollectionStats()
        st.fr_error, st.fr_error_msg = True, "boom"
        h = ci._evaluate_health(**_health_kwargs(stats=st, active={"fr", "recall"}))
        self.assertIn("source-error:fr", _codes(h.warnings))
        self.assertNotIn("phase1-all-failed", _codes(h.failures))
        self.assertEqual(h.exit_code, 0)


class CoverageSourceLabelCoverageTest(unittest.TestCase):
    """★[손목록 재발 방지 2026-08-12] coverage '수집' 열은 known 소스를 **0건이어도 항상**
    표시하고(조용한 주 가시화), 미등록 소스는 count>0 일 때만 덧붙인다. 즉 라벨이 없는
    소스는 **0이 된 주에 행 자체가 사라진다** — 카드 수 1위인 FDA 483 이 그 상태였다."""

    def test_every_collectable_source_has_a_coverage_label(self):
        import grm_handoff
        known = {s for s, _ in grm_handoff.COVERAGE_SOURCE_LABELS}
        collectable = set(ci._SOURCE_TOKEN_TO_NOTION.values())
        self.assertEqual(collectable - known, set(),
                         "수집되는데 coverage 라벨이 없는 소스 — 0건인 주에 행이 사라진다")
        self.assertEqual(known - collectable, set(), "수집되지 않는 유령 라벨")

    def test_zero_count_known_source_still_rendered(self):
        import grm_handoff
        out = grm_handoff.build_coverage_collected({})
        labels = {it["source"] for it in out["items"]}
        self.assertIn(ci.SOURCE_FDA_483, labels, "483 이 0건인 주에도 행이 남아야 한다")
        self.assertEqual(out["total"], 0)


class PublicFeedSourceErrorReportingTest(unittest.TestCase):
    """[2026-07-27] EMA·MHRA·PIC/S·ECA·WL 수집 오류가 **경고로 표면화**돼야 한다.

    실피해: ECA RSS 가 2026-07-20~07-26 **7일 연속** 실패(`error=True`)했는데 intake run 은
    매번 success 였고 `GRM Intake 운영 경고` 이슈에도 한 줄도 안 올라왔다. 이 5종이
    `enabled_source_failures`(유일하게 소비되는 소스별 보고 리스트)에서 빠져 있었고,
    이들이 등장하는 `phase2_source_states` 는 FR 이 도는 정상 운영에선 실행조차 안 되는
    분기 안에 있었다. 발견은 사람이 브리프에서 ECA 가 사라진 걸 눈치챈 뒤였다.
    """

    # 운영 실제 구성 = FR·Recall 활성(그래서 phase2 분기는 죽어 있다).
    PROD_ACTIVE = {"fr", "recall", "ema", "mhra", "pics", "eca", "wl"}

    def _run(self, **stat_over):
        st = ci.CollectionStats()
        for k, v in stat_over.items():
            setattr(st, k, v)
        return ci._evaluate_health(**_health_kwargs(stats=st, active=self.PROD_ACTIVE))

    def test_eca_failure_surfaces_in_production_config(self):
        """07-20~07-26 을 그대로 재현 — 이 단언이 침묵 7일의 본질이다."""
        h = self._run(eca_error=True,
                      eca_error_msg="XML parse failed: not well-formed (invalid token)")
        self.assertIn("source-error:eca", _codes(h.warnings),
                      "ECA 수집 오류가 경고로 올라오지 않는다 — 7일 침묵의 재발")

    def test_all_five_public_feeds_report(self):
        for code, attr in (("ema", "ema_error"), ("mhra", "mhra_error"),
                           ("pics", "pics_error"), ("eca", "eca_error"),
                           ("wl", "wl_error")):
            with self.subTest(source=code):
                h = self._run(**{attr: True, f"{code}_error_msg": "boom"})
                self.assertIn(f"source-error:{code}", _codes(h.warnings))

    def test_stays_exit_zero_so_publish_is_not_blocked(self):
        """경고 등급 불가침 — failure 로 올리면 run 이 적색이 되고,
        `grm-web-publish.yml` 이 스캐폴드를 `--status success` 로 고르므로
        부차 피드 하나가 그 주 발행을 통째로 막는다."""
        h = self._run(eca_error=True, eca_error_msg="XML parse failed")
        self.assertEqual(h.status, "warning")
        self.assertEqual(h.exit_code, 0, "소스 오류가 intake run 을 적색으로 만들면 안 된다")
        self.assertEqual(_codes(h.failures), [])

    def test_inactive_source_does_not_warn(self):
        """비활성 소스는 error 플래그가 남아 있어도 보고하지 않는다(오탐 0)."""
        st = ci.CollectionStats()
        st.eca_error = True
        st.eca_error_msg = "stale"
        h = ci._evaluate_health(**_health_kwargs(stats=st, active={"fr", "recall"}))
        self.assertNotIn("source-error:eca", _codes(h.warnings))

    def test_healthy_run_reports_nothing(self):
        h = self._run()
        self.assertEqual(h.status, "ok")
        self.assertEqual([c for c in _codes(h.warnings) if c.startswith("source-error:")], [])


class AdminReadsToTheEndTest(unittest.TestCase):
    """행정처분 응답은 처분일 순서가 아니다 — 전체 건수만큼 끝까지 읽고, 덜 읽히면 알린다(2026-12-29)."""

    def _collect(self, total: int, *, stop_after: int = 10**6):
        day, asked = date(2026, 12, 28), []

        def get(url, params, **kw):
            page = params["pageNo"]
            asked.append(page)
            size = params["numOfRows"]
            rows = [{"LAST_SETTLE_DATE": "20260731"} for _ in range(max(0, min(size, total - size * (page - 1))))]
            if rows and page * size >= total:       # 새 처분은 마지막 쪽 한가운데 있다
                rows[len(rows) // 2] = {"LAST_SETTLE_DATE": "20261228", "ADM_DISPS_SEQ": "2026000001", "ENTP_NAME": "가나제약",
                                        "ADM_DISPS_NAME": "제조업무정지 1개월", "EXPOSE_CONT": "의약품 제조기록서 거짓 작성"}
            return {"header": {"resultCode": "00"},
                    "body": {"totalCount": total, "numOfRows": size, "pageNo": page,
                             "items": {"item": rows if page <= stop_after else []}}}

        with (patch.object(mfds_admin, "http_get_json", side_effect=get), patch.object(mfds_admin, "log") as log,
              patch.object(mfds_admin, "_violation_fallback_enabled", return_value=False),
              patch.object(mfds_admin, "LAST_HEALTH", {})):
            items, error = mfds_admin.collect_mfds_admin_actions(day, day, "dummy")
            health = dict(mfds_admin.LAST_HEALTH)
        return items, error, health, asked, [c.args[1] for c in log.call_args_list if c.args[0] == "WARN"]

    def test_reads_past_the_old_limit_whatever_the_order(self):
        items, error, health, asked, warns = self._collect(2350)     # 옛 한계 2,000건 너머
        self.assertEqual([i.document_id for i in items], ["admin-2026000001"])
        self.assertIsNone(error)
        self.assertEqual(asked, list(range(1, 25)))
        self.assertEqual((health["truncated"], health["page_warnings"], warns), (False, [], []))

    def test_an_early_empty_page_is_not_silent(self):
        _, error, health, asked, warns = self._collect(526, stop_after=3)
        self.assertIsNone(error)
        self.assertEqual(asked, [1, 2, 3, 4])
        self.assertEqual(warns, ["식약처 행정처분을 전체보다 적게 읽음 — 전체 526건, 읽음 300건"])
        self.assertEqual(health["page_warnings"], warns)

    def test_over_the_limit_is_an_error_and_says_by_how_much(self):
        with patch.object(mfds_admin, "MAX_PAGES", 2):
            _, error, health, _, _ = self._collect(250)
        self.assertIn("truncated", error)
        self.assertTrue(health["truncated"])
        self.assertIn("50건 넘음", health["total_count_warning"])


if __name__ == "__main__":
    unittest.main()
