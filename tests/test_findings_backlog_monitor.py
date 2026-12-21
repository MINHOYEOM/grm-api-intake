#!/usr/bin/env python3
"""FIND-1 findings 백로그 모니터 테스트.

evaluate_backlog(순수 함수)는 실 페이로드 없이 직접 검증하고, run_monitor 의 HTTP 는
findings_backlog_monitor.requests.post 를 목킹한다(실 네트워크·실 Supabase 없음). 검증
대상: 격차/needs_review 산출, 임계 경계(초과=breach, 동값=통과), RPC 오류 시 status=error,
그리고 service-role 키가 report/에러 문자열 어디에도 새지 않음.
"""

from __future__ import annotations

import datetime as _dt
import unittest
from unittest import mock

import findings_backlog_monitor as mon


_BASE_URL = "https://example.supabase.co"
_SERVICE_KEY = "service-role-secret-token"


def _stats(findings: int, public_findings: int, needs_review: int = 0, rejected: int = 0):
    by_review = [{"review_status": "accepted", "cnt": max(0, findings - needs_review - rejected)}]
    if needs_review:
        by_review.append({"review_status": "needs_review", "cnt": needs_review})
    if rejected:
        by_review.append({"review_status": "rejected", "cnt": rejected})
    return {
        "totals": {"findings": findings, "public_findings": public_findings},
        "by_review_status": by_review,
    }


class _FakePostResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class EvaluateBacklogTest(unittest.TestCase):
    def test_within_thresholds_is_ok(self):
        report = mon.evaluate_backlog(
            _stats(11548, 11400, needs_review=50),
            gap_threshold=300,
            needs_review_threshold=300,
        )
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["untranslated_gap"], 148)
        self.assertEqual(report["needs_review"], 50)
        self.assertEqual(report["breaches"], [])

    def test_gap_over_threshold_breaches(self):
        report = mon.evaluate_backlog(
            _stats(11548, 9187, needs_review=181, rejected=52),
            gap_threshold=300,
            needs_review_threshold=300,
        )
        self.assertEqual(report["status"], "failure")
        self.assertEqual(report["untranslated_gap"], 2361)
        codes = {b["code"] for b in report["breaches"]}
        self.assertIn("untranslated-gap-high", codes)
        self.assertEqual(report["rejected"], 52)

    def test_needs_review_over_threshold_breaches(self):
        report = mon.evaluate_backlog(
            _stats(5000, 5000, needs_review=400),
            gap_threshold=300,
            needs_review_threshold=300,
        )
        self.assertEqual(report["status"], "failure")
        codes = {b["code"] for b in report["breaches"]}
        self.assertEqual(codes, {"needs-review-backlog-high"})

    def test_threshold_is_strict_greater_than(self):
        # value == threshold is NOT a breach (정상 하루치 경계 포함).
        report = mon.evaluate_backlog(
            _stats(1300, 1000, needs_review=300),
            gap_threshold=300,
            needs_review_threshold=300,
        )
        self.assertEqual(report["untranslated_gap"], 300)
        self.assertEqual(report["needs_review"], 300)
        self.assertEqual(report["status"], "ok")

    def test_gap_never_negative(self):
        report = mon.evaluate_backlog(
            _stats(100, 120), gap_threshold=300, needs_review_threshold=300,
        )
        self.assertEqual(report["untranslated_gap"], 0)

    def test_missing_review_status_array_is_zero(self):
        report = mon.evaluate_backlog(
            {"totals": {"findings": 10, "public_findings": 10}},
            gap_threshold=300,
            needs_review_threshold=300,
        )
        self.assertEqual(report["needs_review"], 0)
        self.assertEqual(report["status"], "ok")


class RunMonitorTest(unittest.TestCase):
    def test_missing_stats_cannot_confirm_recovery(self):
        with mock.patch.object(mon.requests, "post", return_value=_FakePostResponse(200, {})):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertFalse(report["backlog_checked"])

    def test_valid_backlog_counts_survive_auxiliary_rpc_error(self):
        with mock.patch.object(mon.requests, "post", side_effect=[
            _FakePostResponse(200, _stats(27845, 27545, needs_review=266)),
            _FakePostResponse(404),
        ]):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertTrue(report["backlog_checked"])
        self.assertEqual(report["untranslated_gap"], 300)
        self.assertEqual(report["breaches"], [])

    def test_happy_path_reads_stats_and_reports(self):
        payload = _stats(11548, 9187, needs_review=181, rejected=52)
        # run_monitor 는 RPC 3개를 순서대로 부른다: findings_stats → extraction_gap_by_source
        # → findings_country_unmapped(배열 반환). 마지막은 배열이어야 하므로 return_value 로
        # 한 응답을 돌려쓸 수 없다.
        with mock.patch.object(
            mon.requests, "post", side_effect=[
                _FakePostResponse(200, payload),
                _FakePostResponse(200, _gap([])),
                _FakePostResponse(200, []),
            ]
        ) as posted:
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "failure")
        self.assertEqual(report["untranslated_gap"], 2361)
        self.assertEqual(report["needs_review"], 181)
        self.assertEqual(report["errors"], [])
        # RPC endpoint + service key header shape.
        _args, kwargs = posted.call_args
        self.assertEqual(kwargs["json"], {})
        self.assertEqual(kwargs["headers"]["apikey"], _SERVICE_KEY)

    def test_bad_base_url_is_error(self):
        report = mon.run_monitor("http://insecure.example", _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertTrue(report["errors"])

    def test_http_error_surfaces_status_not_key(self):
        with mock.patch.object(
            mon.requests, "post", return_value=_FakePostResponse(401, None)
        ):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertTrue(report["errors"])
        blob = repr(report)
        self.assertNotIn(_SERVICE_KEY, blob)
        self.assertIn("http_401", blob)

    def test_timeout_retries_then_errors(self):
        import requests as _rq
        with mock.patch.object(
            mon.requests, "post", side_effect=_rq.exceptions.Timeout()
        ) as posted:
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(posted.call_count, mon._MAX_ATTEMPTS)
        self.assertEqual(report["status"], "error")
        self.assertIn("timeout", repr(report["errors"]))

    def test_non_object_payload_is_error(self):
        with mock.patch.object(
            mon.requests, "post", return_value=_FakePostResponse(200, [1, 2, 3])
        ):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")


def _gap(rows):
    # 169 부터 모니터가 generated_at 신선도를 본다 — 픽스처는 "방금 계산한" 스냅샷으로 둔다.
    return {"generated_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "totals": {"sources": len(rows), "docs": sum(r["docs"] for r in rows),
                       "zero_findings": sum(r["zero_findings"] for r in rows)},
            "by_source": rows}


def _src(source, docs, zero, stored=0):
    return {"source": source, "docs": docs, "with_findings": docs - zero,
            "zero_findings": zero, "zero_with_stored_text": stored,
            "zero_pct": round(100.0 * zero / docs, 1)}


class EvaluateExtractionGapTest(unittest.TestCase):
    """★2026-08-01 RCA 산물. 추출 실패는 예외를 던지지 않으므로 '산출물이 0인 입력'을
    세는 것만이 유일한 탐지 수단이다. 이 감시가 없어 FDA 483 이 444건까지 조용히 쌓였다."""

    def test_healthy_source_produces_no_breach(self):
        breaches, summary = mon.evaluate_extraction_gap(
            _gap([_src("FDA Warning Letter", 1299, 0)]),
            pct_threshold=5.0, min_docs=10)
        self.assertEqual(breaches, [])
        self.assertEqual(summary[0]["zero_findings"], 0)

    def test_real_incident_shape_breaches(self):
        """실제 사고 당시 값 — 두 소스 모두 잡혀야 한다(483 은 비율이 낮고 건수가 크며,
        식약처는 그 반대라 어느 한 축만 보면 반드시 하나를 놓친다)."""
        breaches, _ = mon.evaluate_extraction_gap(
            _gap([_src("FDA 483", 2000, 124, stored=56), _src("MFDS", 113, 29, stored=12)]),
            pct_threshold=5.0, min_docs=10)
        self.assertEqual({b["source"] for b in breaches}, {"FDA 483", "MFDS"})
        self.assertTrue(all(b["code"] == "extraction-gap-high" for b in breaches))

    def test_breaches_are_per_source_never_summed(self):
        """합산은 이 사고의 원인이었던 바로 그 실수다 — 소스마다 별개 breach 여야 한다."""
        breaches, _ = mon.evaluate_extraction_gap(
            _gap([_src("A", 500, 60), _src("B", 400, 50)]), pct_threshold=5.0, min_docs=10)
        self.assertEqual(len(breaches), 2)

    def test_small_source_noise_is_suppressed(self):
        """6건 중 1건(16.7%)은 비율은 높지만 신호가 아니다 — 절대건수 임계가 막는다."""
        breaches, _ = mon.evaluate_extraction_gap(
            _gap([_src("MHRA GMP NCR", 6, 1)]), pct_threshold=5.0, min_docs=10)
        self.assertEqual(breaches, [])

    def test_large_source_with_low_ratio_is_suppressed(self):
        """2000건 중 20건(1%)은 정상 잔여다 — 비율 임계가 막는다."""
        breaches, _ = mon.evaluate_extraction_gap(
            _gap([_src("FDA 483", 2000, 20)]), pct_threshold=5.0, min_docs=10)
        self.assertEqual(breaches, [])

    def test_stored_text_steers_the_diagnosis(self):
        """★메시지가 진단 방향을 지목해야 한다 — 이 사고는 '수집이냐 파서냐'를 세 번
        틀렸다. 저장된 본문이 있으면 파서를, 없으면 수집을 먼저 보라고 말한다."""
        parser_side, _ = mon.evaluate_extraction_gap(
            _gap([_src("FDA 483", 2000, 124, stored=56)]), pct_threshold=5.0, min_docs=10)
        self.assertIn("추출 로직", parser_side[0]["message"])
        collect_side, _ = mon.evaluate_extraction_gap(
            _gap([_src("FDA 483", 2000, 124, stored=0)]), pct_threshold=5.0, min_docs=10)
        self.assertIn("수집 단계", collect_side[0]["message"])

    def test_malformed_payload_is_tolerated(self):
        for bad in ({}, {"by_source": None}, {"by_source": ["x", 3]}):
            breaches, summary = mon.evaluate_extraction_gap(
                bad, pct_threshold=5.0, min_docs=10)
            self.assertEqual((breaches, summary), ([], []))


class ExtractionGapMigrationContractTest(unittest.TestCase):
    """`extraction_gap_by_source()` 의 **비대칭 설계**를 고정한다 — 거르는 단위는
    (source, kind), 보고 단위는 source.

    되돌리면 둘 중 하나가 반드시 깨진다:
      · source 단위로 거르면 → 식약처가 영구 적색(가이던스 17건은 0건이 정상인데 섞인다).
      · kind 단위로 보고하면 → Warning Letter 가 감시에서 사라진다(kind 가 발행부서명이라
        49종으로 쪼개져 전부 소량 억제 임계에 걸린다).

    ★검사 대상은 **함수를 정의하는 가장 최신 마이그레이션**을 자동으로 찾는다. 파일명을
      손으로 적어 두면 다음 `create or replace` 때 테스트가 낡은 파일을 붙들고 초록으로
      남는다 — 이 저장소가 이미 두 번 당한 표류(CI shim 손열거)와 같은 모양이다.
    """

    def _sql(self) -> str:
        import os
        import re as _re
        d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "web", "migrations")
        hits = []
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".sql"):
                continue
            with open(os.path.join(d, fn), encoding="utf-8") as fh:
                body = fh.read()
            if _re.search(r"create\s+or\s+replace\s+function\s+public\.extraction_gap_by_source",
                          body, _re.I):
                hits.append((fn, body))
        self.assertTrue(hits, "extraction_gap_by_source 를 정의하는 마이그레이션이 없다")
        return hits[-1][1]        # 번호가 가장 큰 것 = 프로덕션에 마지막으로 적용된 정본

    def test_producing_set_is_scoped_by_source_and_kind(self):
        sql = self._sql()
        self.assertIn("group by source, kind having bool_or(has_finding)", sql,
                      "대상 판정이 (source, kind) 단위여야 한다")
        self.assertIn("p.source = d.source and p.kind = d.kind", sql,
                      "조인이 kind 까지 맞춰야 가이던스 문서가 제외된다")

    def test_reporting_is_grouped_by_source_only(self):
        self.assertIn("group by s.source", self._sql(),
                      "보고는 source 단위여야 WL 49개 kind 가 한 덩어리로 남는다")

    def test_source_declared_zero_is_excluded_from_the_population(self):
        """★048. 원문이 '지적사항 없음'이라고 **명시한** 문서는 추출 실패가 아니다 —
        감시 모집단에서 분자·분모 양쪽에서 빠져야 한다. 안 빼면 식약처가 영구 적색이 되고,
        무시되는 알림은 진짜 신호를 가린다(식약처 12건 전수 확인 결과 누락 지적사항 0건).
        판별은 소스별 키를 열거하지 않고 `…assessment = 'none'` 관례로 유도한다."""
        sql = self._sql()
        self.assertIn("kv.key like '%assessment' and kv.value = 'none'", sql)
        self.assertIn("where not d.source_says_none", sql,
                      "제외가 모집단(scoped) 단계에서 일어나야 분모에서도 빠진다")

    def test_excluded_count_is_reported_not_hidden(self):
        """조용한 축소 금지 — 몇 건을 뺐는지 리포트에 함께 실어야 한다."""
        self.assertIn("'source_says_none'", self._sql())

    def test_contract_returns_counts_only(self):
        """원문 무반환 계약(007/041/042 동종) — 반환 키에 텍스트 필드가 없어야 한다."""
        sql = self._sql()
        for forbidden in ("finding_text", "evidence_url", "raw_json'", "excerpt'"):
            self.assertNotIn(forbidden, sql.split("jsonb_build_object", 1)[1])

    def test_anon_and_authenticated_execute_revoked(self):
        """★096. `revoke ... from public` 만으로는 Supabase 가 anon·authenticated 에 직접 준
        EXECUTE 가 남는다(046~095 가 그랬다 — 실측 routine_privileges 에 anon 이 있었다).
        함수를 마지막으로 정의한 마이그레이션 **이후**(같은 파일 포함)에 anon·authenticated
        회수가 있어야 한다 — 다음 `create or replace` 는 ACL 을 유지하니 이 순서면 충분하다."""
        import os
        import re as _re
        d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "web", "migrations")
        define = _re.compile(
            r"create\s+or\s+replace\s+function\s+public\.extraction_gap_by_source", _re.I)
        revoke = _re.compile(
            r"revoke\s+(?:all|execute)\s+on\s+function\s+public\.extraction_gap_by_source\(\)"
            r"\s+from\s+anon\s*,\s*authenticated\s*;", _re.I)
        files = []
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".sql"):
                with open(os.path.join(d, fn), encoding="utf-8") as fh:
                    files.append((fn, fh.read()))
        last_def = max(i for i, (_, body) in enumerate(files) if define.search(body))
        self.assertTrue(any(revoke.search(body) for _, body in files[last_def:]),
                        "extraction_gap_by_source 의 anon·authenticated EXECUTE 회수가 "
                        f"{files[last_def][0]} 이후에 없다")


class RunMonitorExtractionGapTest(unittest.TestCase):
    def _posts(self, stats_payload, gap_payload, unmapped_payload=None):
        return [_FakePostResponse(200, stats_payload),
                _FakePostResponse(200, gap_payload),
                _FakePostResponse(200, unmapped_payload if unmapped_payload is not None else [])]

    def test_extraction_breach_turns_report_red(self):
        with mock.patch.object(mon.requests, "post", side_effect=self._posts(
                _stats(100, 100), _gap([_src("FDA 483", 2000, 124, stored=56)]))):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "failure")
        self.assertEqual([b["code"] for b in report["breaches"]], ["extraction-gap-high"])
        self.assertEqual(report["extraction_gap"][0]["source"], "FDA 483")

    def test_clean_extraction_keeps_report_green(self):
        with mock.patch.object(mon.requests, "post", side_effect=self._posts(
                _stats(100, 100), _gap([_src("FDA Warning Letter", 1299, 0)]))):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["breaches"], [])

    def test_extraction_rpc_failure_is_never_silent(self):
        """★감시가 꺼진 줄 모르고 초록을 믿는 것이 이 저장소가 이미 두 번 당한 함정이다
        (CI shim 표류 2사례). 두 번째 RPC 가 죽으면 반드시 red."""
        with mock.patch.object(mon.requests, "post", side_effect=[
                _FakePostResponse(200, _stats(100, 100)), _FakePostResponse(404, None)]):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertIn("extraction_gap_by_source", repr(report["errors"]))
        self.assertNotIn(_SERVICE_KEY, repr(report))

    def test_second_rpc_targets_the_extraction_function(self):
        with mock.patch.object(mon.requests, "post", side_effect=self._posts(
                _stats(100, 100), _gap([]))) as posted:
            mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        urls = [c.args[0] if c.args else c.kwargs["url"] for c in posted.call_args_list]
        self.assertTrue(urls[0].endswith("/rpc/findings_stats"), urls)
        self.assertTrue(urls[1].endswith("/rpc/extraction_gap_by_source"), urls)
        self.assertTrue(urls[2].endswith("/rpc/findings_country_unmapped"), urls)


def _unmapped(rows):
    """findings_country_unmapped RPC 반환 형태 — `[{site_country, findings}]` 배열."""
    return [{"site_country": name, "findings": cnt} for name, cnt in rows]


class EvaluateCountryUnmappedTest(unittest.TestCase):
    """★2026-08-11 국가 축(055)의 짝. 정규화 사전은 반드시 낡는다 — 새 표기가 들어오면
    country_key='' 로 조용히 떨어져 그 나라가 국가 축에서 통째로 빠진다. 추출 격차와 달리
    **비율이 아니라 존재 자체가 신호**다."""

    def test_no_unmapped_is_green(self):
        breaches, summary = mon.evaluate_country_unmapped([], min_rows=1)
        self.assertEqual(breaches, [])
        self.assertEqual(summary, [])

    def test_single_new_variant_breaches_at_one_row(self):
        breaches, summary = mon.evaluate_country_unmapped(
            _unmapped([("Korea, Republic of", 1)]), min_rows=1)
        self.assertEqual([b["code"] for b in breaches], ["country-unmapped"])
        self.assertEqual(breaches[0]["site_country"], "Korea, Republic of")
        self.assertEqual(breaches[0]["value"], 1)
        self.assertEqual(summary[0]["findings"], 1)

    def test_breaches_are_per_variant_never_summed(self):
        """변종마다 수리(매핑 추가)가 따로다 — 합산하면 무엇을 고칠지 알 수 없다."""
        breaches, _ = mon.evaluate_country_unmapped(
            _unmapped([("Viet Nam", 4), ("Korea, Republic of", 2)]), min_rows=1)
        self.assertEqual(len(breaches), 2)
        self.assertEqual([b["site_country"] for b in breaches],
                         ["Viet Nam", "Korea, Republic of"])  # 건수 내림차순

    def test_threshold_can_suppress_low_volume_noise(self):
        breaches, summary = mon.evaluate_country_unmapped(
            _unmapped([("XX-garbage", 1)]), min_rows=5)
        self.assertEqual(breaches, [])
        self.assertEqual(len(summary), 1, "임계 미달이어도 요약에는 남아야 한다")

    def test_mass_event_is_capped_but_never_silently(self):
        """★조용한 절단 금지 — 잘라낸 개수를 마지막 메시지에 적는다."""
        rows = _unmapped([(f"Country {i:02d}", 100 - i) for i in range(25)])
        breaches, summary = mon.evaluate_country_unmapped(rows, min_rows=1)
        self.assertEqual(len(breaches), mon._MAX_COUNTRY_UNMAPPED_BREACHES)
        self.assertEqual(len(summary), 25)
        self.assertIn("15종이 더 있습니다", breaches[-1]["message"])

    def test_malformed_payload_is_tolerated(self):
        breaches, summary = mon.evaluate_country_unmapped(
            [None, "x", {}, {"site_country": "", "findings": 9},
             {"site_country": "Norge", "findings": 3}], min_rows=1)
        self.assertEqual([b["site_country"] for b in breaches], ["Norge"])
        self.assertEqual(len(summary), 1, "빈 site_country 는 요약에서도 제외")

    def test_message_names_both_implementations_to_fix(self):
        """SQL 함수와 Python 사전 **양쪽**을 고쳐야 파리티가 유지된다 — 메시지가 그걸 말해야
        수리하는 사람이 한쪽만 고치고 끝내지 않는다."""
        breaches, _ = mon.evaluate_country_unmapped(_unmapped([("Norge", 3)]), min_rows=1)
        msg = breaches[0]["message"]
        self.assertIn("grm_normalize_country", msg)
        self.assertIn("_COUNTRY_CODE_MAP", msg)


class RunMonitorCountryUnmappedTest(unittest.TestCase):
    def _posts(self, unmapped_payload):
        return [_FakePostResponse(200, _stats(100, 100)),
                _FakePostResponse(200, _gap([])),
                _FakePostResponse(200, unmapped_payload)]

    def test_unmapped_variant_turns_report_red(self):
        with mock.patch.object(mon.requests, "post", side_effect=self._posts(
                _unmapped([("Korea, Republic of", 12)]))):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "failure")
        self.assertEqual([b["code"] for b in report["breaches"]], ["country-unmapped"])
        self.assertEqual(report["country_unmapped"][0]["site_country"], "Korea, Republic of")

    def test_clean_mapping_keeps_report_green(self):
        with mock.patch.object(mon.requests, "post", side_effect=self._posts([])):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["breaches"], [])
        self.assertEqual(report["country_unmapped"], [])

    def test_country_rpc_failure_is_never_silent(self):
        """★감시가 꺼진 줄 모르고 초록을 믿지 않는다 — 세 번째 RPC 가 죽어도 red.

        5xx 는 _MAX_ATTEMPTS 만큼 재시도하므로 응답을 그만큼 준비한다(재시도 계약도 함께 고정).
        """
        with mock.patch.object(mon.requests, "post", side_effect=[
                _FakePostResponse(200, _stats(100, 100)),
                _FakePostResponse(200, _gap([])),
                *([_FakePostResponse(500, None)] * mon._MAX_ATTEMPTS)]) as posted:
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertIn("findings_country_unmapped", repr(report["errors"]))
        self.assertNotIn(_SERVICE_KEY, repr(report))
        self.assertEqual(posted.call_count, 2 + mon._MAX_ATTEMPTS)

    def test_country_rpc_hard_error_does_not_retry(self):
        """4xx 는 재시도 대상이 아니다 — 한 번 만에 red."""
        with mock.patch.object(mon.requests, "post", side_effect=[
                _FakePostResponse(200, _stats(100, 100)),
                _FakePostResponse(200, _gap([])),
                _FakePostResponse(404, None)]) as posted:
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertIn("findings_country_unmapped", repr(report["errors"]))
        self.assertEqual(posted.call_count, 3)

    def test_non_array_payload_is_error(self):
        """RPC 는 배열을 준다. dict 가 오면 계약 위반이므로 조용히 0건 처리하지 않는다."""
        with mock.patch.object(mon.requests, "post", side_effect=self._posts({"oops": 1})):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertIn("non-array", repr(report["errors"]))

    def test_threshold_is_reported_for_traceability(self):
        with mock.patch.object(mon.requests, "post", side_effect=self._posts([])):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["thresholds"]["country_unmapped_min_rows"],
                         mon.DEFAULT_COUNTRY_UNMAPPED_MIN_ROWS)


class CountryUnmappedWiringTest(unittest.TestCase):
    """★이 RPC 는 055 에서 만들어졌지만 2026-08-11 검증 전까지 **호출자가 0건**이었다
    (만들어만 두고 아무도 안 보는 슬롯). 그 상태로 되돌아가지 않도록 배선을 고정한다."""

    def test_monitor_declares_the_rpc(self):
        self.assertEqual(mon._COUNTRY_UNMAPPED_RPC, "findings_country_unmapped")

    def test_run_monitor_actually_calls_it(self):
        with mock.patch.object(mon.requests, "post", side_effect=[
                _FakePostResponse(200, _stats(1, 1)),
                _FakePostResponse(200, _gap([])),
                _FakePostResponse(200, [])]) as posted:
            mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        urls = [c.args[0] if c.args else c.kwargs["url"] for c in posted.call_args_list]
        self.assertEqual(len(urls), 3, "RPC 3개를 모두 불러야 한다")
        self.assertTrue(any(u.endswith("/rpc/findings_country_unmapped") for u in urls), urls)


class RpcTimingGuard1126Test(unittest.TestCase):
    """★11-26: extraction_gap_by_source() 가 문서 증가로 8s(statement_timeout)를 넘겨 http_500 →
    감시 전체가 꺼졌다. 넘기 전에 알리는 장치(rpc-near-timeout)와 500 의 원인 코드를 고정한다."""

    def _posts(self):
        return [_FakePostResponse(200, _stats(100, 100)),
                _FakePostResponse(200, _gap([_src("FDA 483", 2000, 1)])),
                _FakePostResponse(200, [])]

    def test_threshold_boundary(self):
        self.assertEqual(mon.evaluate_rpc_timings({"a": 4000}, near_timeout_ms=4000), [])
        b = mon.evaluate_rpc_timings({"a": 4001}, near_timeout_ms=4000)
        self.assertEqual([x["code"] for x in b], ["rpc-near-timeout"])
        self.assertEqual(b[0]["rpc"], "a")

    def test_default_is_half_of_postgrest_timeout(self):
        self.assertEqual(mon.DEFAULT_RPC_NEAR_TIMEOUT_MS * 2, mon.POSTGREST_STATEMENT_TIMEOUT_MS)

    def test_slow_rpc_turns_report_red_and_records_ms(self):
        # 호출마다 monotonic 두 번(시작·끝). 두 번째 RPC(추출 격차)만 5초 걸린다.
        clock = [0.0, 0.1, 10.0, 15.0, 20.0, 20.2]
        with mock.patch.object(mon.requests, "post", side_effect=self._posts()), \
                mock.patch.object(mon.time, "monotonic", side_effect=clock):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "failure")
        self.assertEqual(report["rpc_ms"]["extraction_gap_by_source"], 5000)
        self.assertEqual(report["rpc_ms"]["findings_stats"], 100)
        codes = [b["code"] for b in report["breaches"]]
        self.assertEqual(codes, ["rpc-near-timeout"])
        self.assertEqual(report["breaches"][0]["rpc"], "extraction_gap_by_source")

    def test_fast_rpcs_stay_green(self):
        clock = [0.0, 0.1, 1.0, 2.0, 3.0, 3.1]
        with mock.patch.object(mon.requests, "post", side_effect=self._posts()), \
                mock.patch.object(mon.time, "monotonic", side_effect=clock):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "ok", report["breaches"])
        self.assertEqual(sorted(report["rpc_ms"]), sorted(
            ["findings_stats", "extraction_gap_by_source", "findings_country_unmapped"]))

    def test_500_reports_postgrest_timeout_code(self):
        err = {"code": "57014", "message": "canceling statement due to statement timeout",
               "details": None, "hint": None}
        posts = [_FakePostResponse(200, _stats(100, 100)),
                 _FakePostResponse(500, err), _FakePostResponse(500, err)]
        with mock.patch.object(mon.requests, "post", side_effect=posts):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["status"], "error")
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("http_500 code=57014", report["errors"][0])
        self.assertIn("statement_timeout", report["errors"][0])
        self.assertNotIn("canceling", report["errors"][0], "본문 message 는 싣지 않는다")

    def test_500_without_json_body_keeps_plain_status(self):
        posts = [_FakePostResponse(200, _stats(100, 100)),
                 _FakePostResponse(500), _FakePostResponse(500)]
        with mock.patch.object(mon.requests, "post", side_effect=posts):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY)
        self.assertEqual(report["errors"], ["extraction_gap_by_source RPC failed (http_500)"])


class ExtractionGapNoUnguardedParse1126Test(unittest.TestCase):
    """★11-26: 함수가 행마다 raw_json::jsonb 를 무조건 파싱하면 문서가 늘수록 선형으로 느려져
    결국 8s 를 넘는다(095 = 웜 10.1s). 최신 정의에서 jsonb_each_text 는 **값싼 사전 판정
    (case when … then exists) 뒤에서만** 불려야 하고, findings 탐침은 행마다가 아니라 한 번이어야 한다."""

    _sql = ExtractionGapMigrationContractTest._sql

    def test_every_jsonb_parse_is_behind_a_prefilter(self):
        import re as _re
        sql = self._sql()
        body = sql.split("$$")[1]
        lines = body.splitlines()
        parses = [i for i, ln in enumerate(lines) if "jsonb_each_text(" in ln]
        self.assertTrue(parses, "판정식이 사라졌다 — 095 와 같은 exists 판정이 있어야 한다")
        for i in parses:
            self.assertRegex(lines[i], r"^\s*then exists \(select 1 from jsonb_each_text\(",
                             f"사전 판정 없이 파싱한다: {lines[i].strip()}")
            self.assertTrue(_re.search(r"case when ", lines[i - 1]),
                            f"바로 앞 줄이 case when 사전 판정이 아니다: {lines[i - 1].strip()}")

    def test_findings_probe_is_not_per_row(self):
        body = self._sql().split("$$")[1]
        self.assertNotIn("exists (select 1 from public.findings f", body)
        self.assertIn("select distinct f.raw_signal_id from public.findings f", body)


class TranslationStale1220Test(unittest.TestCase):
    """★12-20: 양(격차)만 보던 감시는 12-13 에 들어온 WL 약 100행이 2주 가까이 비공개로 남는 동안 초록이었다.
    공개 대상(scope ok·rejected 아님)인데 국문 제목이 빈 행이 적재 후 N일을 넘기면 적색."""

    _NOW = _dt.datetime(2026, 12, 20, 12, 0, 0, tzinfo=_dt.timezone.utc)

    class _Get:
        def __init__(self, total, rows, status=200):
            self.status_code = status
            self.headers = {"Content-Range": f"0-0/{total}"}
            self._rows = rows

        def json(self):
            return self._rows

    def test_none_stale_is_green(self):
        self.assertEqual(mon.evaluate_translation_stale(
            0, None, now=self._NOW, max_age_days=7), [])

    def test_stale_rows_are_red_with_age(self):
        b = mon.evaluate_translation_stale(
            88, "2026-12-13T06:00:00+00:00", now=self._NOW, max_age_days=7)
        self.assertEqual([x["code"] for x in b], ["translation-stale"])
        self.assertEqual(b[0]["value"], 88)
        self.assertIn("7일째", b[0]["message"])

    def test_unreadable_oldest_still_red(self):
        b = mon.evaluate_translation_stale(3, None, now=self._NOW, max_age_days=7)
        self.assertEqual(len(b), 1)

    def test_query_filters_match_the_translation_queue(self):
        with mock.patch.object(mon.requests, "get", return_value=self._Get(0, [])) as g:
            mon._fetch_translation_stale(_BASE_URL, _SERVICE_KEY, cutoff_iso="2026-12-13T00:00:00Z")
        params = g.call_args.kwargs["params"]
        self.assertEqual(params["finding_text_ko"], "eq.")
        self.assertEqual(params["scope_status"], "eq.ok")
        self.assertEqual(params["review_status"], "neq.rejected")
        self.assertEqual(params["ingested_at"], "lt.2026-12-13T00:00:00Z")

    def _posts(self):
        gap = _gap([])
        gap["generated_at"] = "2026-12-20T00:00:00Z"
        return [_FakePostResponse(200, _stats(100, 100)), _FakePostResponse(200, gap),
                _FakePostResponse(200, [])]

    def test_run_monitor_turns_red_on_stale_translation(self):
        with mock.patch.object(mon.requests, "post", side_effect=self._posts()), \
                mock.patch.object(mon.requests, "get",
                                  return_value=self._Get(88, [{"ingested_at": "2026-12-13T06:00:00+00:00"}])):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY, now=self._NOW, translation_stale_days=7)
        self.assertEqual(report["status"], "failure")
        self.assertEqual([b["code"] for b in report["breaches"]], ["translation-stale"])
        self.assertEqual(report["translation_stale"]["rows"], 88)
        self.assertNotIn(_SERVICE_KEY, str(report))

    def test_run_monitor_query_failure_is_error_not_green(self):
        with mock.patch.object(mon.requests, "post", side_effect=self._posts()), \
                mock.patch.object(mon.requests, "get", return_value=self._Get(0, [], status=500)):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY, now=self._NOW, translation_stale_days=7)
        self.assertEqual(report["status"], "error")

    def test_workflow_routes_translation_stale_to_backlog_issue(self):
        import os
        wf = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          ".github", "workflows", "grm-findings-backlog-monitor.yml")
        with open(wf, encoding="utf-8") as fh:
            self.assertIn("'translation-stale'", fh.read())


class ExtractionGapSnapshot1126Test(unittest.TestCase):
    """★11-26 169: 168 뒤에도 공유 인스턴스에서 같은 계산이 1~19s 로 흔들려(모니터 왕복 8,426ms)
    계산을 요청 경로에서 뺐다 — pg_cron 이 6시간마다 rpc_snapshot 에 동결, RPC 는 읽기만.
    cron 이 멈추면 RPC 는 빠르게 **낡은** 값을 준다 → generated_at 신선도를 모니터가 본다."""

    _NOW = _dt.datetime(2026, 11, 26, 12, 0, 0, tzinfo=_dt.timezone.utc)

    def test_fresh_snapshot_is_green(self):
        self.assertEqual(mon.evaluate_snapshot_age(
            {"generated_at": "2026-11-26T00:40:05Z"}, now=self._NOW, max_age_hours=24), [])

    def test_stale_snapshot_is_red(self):
        b = mon.evaluate_snapshot_age(
            {"generated_at": "2026-11-25T11:00:00Z"}, now=self._NOW, max_age_hours=24)
        self.assertEqual([x["code"] for x in b], ["extraction-gap-snapshot-stale"])
        self.assertEqual(b[0]["value"], 25.0)

    def test_missing_generated_at_is_red(self):
        for bad in ({}, {"generated_at": None}, {"generated_at": "어제"}, None):
            self.assertEqual([x["code"] for x in mon.evaluate_snapshot_age(bad, now=self._NOW)],
                             ["extraction-gap-snapshot-stale"])

    def test_run_monitor_turns_red_on_stale_snapshot(self):
        gap = _gap([_src("FDA 483", 2000, 1)])
        gap["generated_at"] = "2026-11-20T00:00:00Z"
        posts = [_FakePostResponse(200, _stats(100, 100)), _FakePostResponse(200, gap),
                 _FakePostResponse(200, [])]
        with mock.patch.object(mon.requests, "post", side_effect=posts):
            report = mon.run_monitor(_BASE_URL, _SERVICE_KEY, now=self._NOW)
        self.assertEqual(report["status"], "failure")
        self.assertEqual([b["code"] for b in report["breaches"]], ["extraction-gap-snapshot-stale"])
        self.assertEqual(report["extraction_gap_generated_at"], "2026-11-20T00:00:00Z")

    def _mig(self, name):
        import os
        d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "migrations")
        with open(os.path.join(d, name), encoding="utf-8") as fh:
            return fh.read()

    def test_public_rpc_reads_snapshot_and_compute_is_preserved_by_rename(self):
        sql = self._mig("169_extraction_gap_snapshot.sql")
        self.assertIn("alter function public.extraction_gap_by_source() rename to "
                      "extraction_gap_by_source_compute", sql, "본문은 복제하지 않고 rename 으로 보존")
        body = sql.split("create function public.extraction_gap_by_source()", 1)[1].split("$$")[1]
        self.assertIn("from public.rpc_snapshot s", body)
        self.assertIn("s.rpc = 'extraction_gap_by_source'", body)
        self.assertNotIn("jsonb_each_text", body, "공개 RPC 는 계산하지 않는다")
        self.assertNotIn("refreshed_at", body, "낡았다고 폴백 계산하지 않는다 — 신선도는 모니터가 본다")

    def test_refresh_is_scheduled_with_its_own_timeout_and_seeded(self):
        sql = self._mig("169_extraction_gap_snapshot.sql")
        self.assertRegex(sql, r"cron\.schedule\(\s*'grm-extraction-gap-snapshot'")
        self.assertIn("set statement_timeout = '120s'; select public.extraction_gap_snapshot_refresh()", sql)
        self.assertRegex(sql, r"\nselect public\.extraction_gap_snapshot_refresh\(\);")

    def test_acl_closed_to_anon_and_authenticated(self):
        sql = self._mig("169_extraction_gap_snapshot.sql")
        for fn in ("extraction_gap_by_source_compute()", "extraction_gap_snapshot_refresh()"):
            self.assertIn(f"revoke execute on function public.{fn} from public, anon, authenticated;", sql)
        self.assertIn("revoke execute on function public.extraction_gap_by_source() from anon, authenticated;", sql)
        self.assertIn("grant execute on function public.extraction_gap_by_source() to service_role;", sql)


if __name__ == "__main__":
    unittest.main()
