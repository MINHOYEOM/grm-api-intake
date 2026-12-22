"""조항 원문 개정 감시 — 호스트별 시간 상한·동시 실행(네트워크 없음).

[2026-12-23] 12-23 실행이 비교 단계에서 30분 제한에 걸려 취소됐다(run 51177776568). 진행 줄이 없어 어디서
멈췄는지도 몰랐다. 여기서 막는 것:
  - 한 호스트가 멈춰도 나머지 호스트의 결과·대조 기록은 정상으로 나온다.
  - 멈춘 호스트의 문서는 '이번에 확인 못 함'이고, 대조 날짜는 앞당기지 않는다.
  - 서로 다른 호스트는 동시에 돈다(합이 아니라 가장 느린 호스트만큼 걸린다).
  - 문서마다 시작·끝·걸린 초를 한 줄씩 남기되 주소는 적지 않는다.
"""

from __future__ import annotations

import threading
import time
import unittest
from datetime import date
from unittest import mock

import requests  # noqa: F401 - 첫 import 시간(1초 넘게)이 상한 시험에 섞이지 않게 미리 올린다

import clause_revision_watch as w

DOCS = w.load_clause_docs()
REGISTRY = w.load_registry()
META = w.load_json(w.META_FILE)["items"]
RUN = date(2026, 12, 30)
EC = "europa.eu"   # EC 두 호스트(health.ec.europa.eu·ec.europa.eu)는 같은 줄


def host_of(key: str) -> str:
    return w.fetch_host(REGISTRY["docs"][key], DOCS.get(key))


def baseline_fetchers(pdf_delay=None):
    """레지스트리 기준값을 그대로 돌려주는 가짜 원천. pdf_delay(url) 가 있으면 그만큼 지연(또는 멈춤)."""
    mfds_seq = {str(e["watch"]["baseline"]) for e in REGISTRY["docs"].values() if e["watch"]["kind"] == "mfds_admrul"}

    def pdf(url):
        if pdf_delay:
            pdf_delay(url)
        for k, e in REGISTRY["docs"].items():
            if e["watch"]["kind"] == "pdf_sha256" and DOCS[k]["url"] == url:
                b = e["watch"]["baseline"]
                return {"sha256": b["sha256"], "bytes": b["bytes"]}
        raise AssertionError(url)
    return {"pdf": pdf, "ecfr": lambda part: [], "mfds": lambda url: next(iter(mfds_seq)),
            "github_blob": lambda repo, path: DOCS["hc_c02/c02"]["source_meta"]["retrieved_from"]["blob_sha"]}


def prev_status():
    """모든 문서가 지난번(12-22)에 일치 확인된 기록."""
    return {"schema": w.STATUS_SCHEMA,
            "docs": {k: {"state": "ok", "checked": "2026-12-22", "matched": "2026-12-22"} for k in REGISTRY["docs"]}}


class StalledHostTest(unittest.TestCase):
    """EC 사이트가 응답하지 않아도 나머지 결과·기록은 나오고, EC 문서는 '이번에 확인 못 함'."""

    def setUp(self):
        self.release = threading.Event()

    def tearDown(self):
        self.release.set()   # 멈춰 둔 가짜 요청을 풀어 준다(데몬 스레드)

    def test_stalled_host_does_not_block_others(self):
        ec_keys = [k for k in REGISTRY["docs"] if host_of(k) == EC]
        self.assertGreater(len(ec_keys), 10)
        f = baseline_fetchers(pdf_delay=lambda u: self.release.wait(30) if EC in u else None)
        logs: list[str] = []
        t0 = time.monotonic()
        rep = w.build_report(RUN, REGISTRY, DOCS, META, f, {}, sleep=lambda s: None,
                             host_budget=0.3, host_grace=0.2, log=logs.append)
        self.assertLess(time.monotonic() - t0, 5.0)   # 멈춘 호스트를 기다리지 않았다
        res = {r["doc"]: r for r in rep["results"]}
        self.assertEqual(set(res), set(REGISTRY["docs"]))
        for k in ec_keys:
            self.assertEqual(res[k]["state"], "manual", k)
            self.assertTrue(res[k].get("timed_out"), k)
            self.assertIn("이번에 확인 못 함", res[k]["detail"])
        others = [k for k in REGISTRY["docs"] if host_of(k) and host_of(k) != EC]
        self.assertTrue(others)
        for k in others:
            self.assertEqual(res[k]["state"], "ok", k)
        self.assertIn("이번에 확인 못 함", rep["body"])
        self.assertTrue(any("남은 문서는 이번에 확인 못 함" in line for line in logs))

        st = w.update_status(prev_status(), rep["results"], RUN)["docs"]
        for k in ec_keys:   # 확인 못 한 문서의 대조 날짜는 앞당기지 않는다
            self.assertEqual(st[k], {"state": "ok", "checked": "2026-12-22", "matched": "2026-12-22"}, k)
        for k in others:
            self.assertEqual(st[k], {"state": "ok", "checked": "2026-12-30", "matched": "2026-12-30"}, k)


class SlowHostBudgetTest(unittest.TestCase):
    """느린 호스트는 상한에서 스스로 멈추고, 그때까지 확인한 문서는 기록된다."""

    def test_slow_host_stops_at_budget(self):
        f = baseline_fetchers(pdf_delay=lambda u: time.sleep(0.05) if EC in u else None)
        t0 = time.monotonic()
        rep = w.build_report(RUN, REGISTRY, DOCS, META, f, {}, sleep=lambda s: None,
                             host_budget=0.4, host_grace=30, log=lambda m: None)
        self.assertLess(time.monotonic() - t0, 3.0)   # 여유(30초)까지 가지 않고 상한에서 멈췄다
        ec = [r for r in rep["results"] if host_of(r["doc"]) == EC]
        done = [r for r in ec if r["state"] == "ok"]
        cut = [r for r in ec if r.get("timed_out")]
        self.assertTrue(done and cut, (len(done), len(cut)))
        self.assertEqual(len(done) + len(cut), len(ec))


class ParallelHostsTest(unittest.TestCase):
    def test_hosts_run_at_the_same_time(self):
        delay = {EC: 0.04, "www.fda.gov": 0.15, "database.ich.org": 0.3}

        def slow(url):
            for h, s in delay.items():
                if h in url:
                    time.sleep(s)
        counts = {h: sum(1 for k in REGISTRY["docs"] if host_of(k) == h) for h in delay}
        serial = sum(counts[h] * delay[h] for h in delay)
        slowest = max(counts[h] * delay[h] for h in delay)
        self.assertGreater(serial, slowest * 2.2, (serial, slowest))   # 시험이 차이를 볼 수 있는 크기인지
        t0 = time.monotonic()
        rep = w.build_report(RUN, REGISTRY, DOCS, META, baseline_fetchers(slow), {}, sleep=lambda s: None,
                             log=lambda m: None)
        took = time.monotonic() - t0
        self.assertEqual(rep["counts"]["drift"] + rep["counts"]["manual"], 0)
        self.assertLess(took, (serial + slowest) / 2, (took, serial, slowest))


class ProgressLogTest(unittest.TestCase):
    def test_each_fetched_doc_logs_start_and_end_without_urls(self):
        logs: list[str] = []
        w.build_report(RUN, REGISTRY, DOCS, META, baseline_fetchers(), {}, sleep=lambda s: None, log=logs.append)
        fetched = [k for k in REGISTRY["docs"] if host_of(k)]
        for k in fetched:
            self.assertTrue(any(line.startswith(f"시작 {k} (") for line in logs), k)
            self.assertTrue(any(line.startswith(f"끝 {k} ok ") and line.endswith("초") for line in logs), k)
        self.assertFalse([line for line in logs if "http" in line.lower() or "proxy" in line.lower()])


class GetRespectsBudgetTest(unittest.TestCase):
    """_get 은 상한을 넘겨 429 휴지를 쌓지 않는다(예전: 문서 하나에 6회 × (90초 + 휴지))."""

    def tearDown(self):
        w._TLS.deadline = None

    def test_429_does_not_sleep_past_deadline(self):
        resp = mock.Mock(status_code=429, headers={"Retry-After": "0"})
        w._TLS.deadline = time.monotonic() + 2.0
        with mock.patch("requests.get", return_value=resp) as g:
            t0 = time.monotonic()
            with self.assertRaises(w.FetchError):
                w._get("https://example.invalid/x.pdf")
            self.assertLess(time.monotonic() - t0, 2.5)
        _args, kw = g.call_args
        self.assertLessEqual(kw["timeout"], 2.0)   # 요청 timeout 도 남은 시간으로 줄인다


class SameSourceOnceTest(unittest.TestCase):
    def test_same_pdf_url_is_fetched_once(self):
        keys = [k for k in REGISTRY["docs"] if REGISTRY["docs"][k]["watch"]["kind"] == "pdf_sha256"][:2]
        reg = {"docs": {k: REGISTRY["docs"][k] for k in keys}}
        docs = {k: dict(DOCS[k]) for k in keys}
        docs[keys[1]]["url"] = docs[keys[0]]["url"]   # 두 문서가 같은 PDF 를 본다
        reg["docs"][keys[1]] = dict(reg["docs"][keys[1]], watch=REGISTRY["docs"][keys[0]]["watch"])
        calls = []
        base = baseline_fetchers()
        f = dict(base, pdf=lambda u: (calls.append(u), base["pdf"](u))[1])
        res = w.run_drift(reg, docs, f, {}, sleep=lambda s: None, log=lambda m: None)
        self.assertEqual([r["state"] for r in res], ["ok", "ok"])
        self.assertEqual(len(calls), 1)


class OnlyDocsTest(unittest.TestCase):
    """--only: 식약처 문서만 먼저 대조할 때, 다른 문서의 기록은 그대로 둔다."""

    def test_partial_run_keeps_unlisted_records(self):
        mf = {k: e for k, e in REGISTRY["docs"].items() if k.startswith("mfds_gmp/")}
        rep = w.build_report(RUN, {"docs": mf}, DOCS, META, baseline_fetchers(), {}, sleep=lambda s: None,
                             log=lambda m: None)
        self.assertEqual({r["doc"] for r in rep["results"]}, set(mf))
        prev = prev_status()
        prev["docs"]["mfds_gmp/rule"] = {"state": "drift", "checked": "2026-12-22"}
        st = w.update_status(prev, rep["results"], RUN, keep_unlisted=True)["docs"]
        self.assertEqual(set(st), set(REGISTRY["docs"]))
        self.assertEqual(st["mfds_gmp/rule"], {"state": "ok", "checked": "2026-12-30", "matched": "2026-12-30"})
        self.assertEqual(st["eu_gmp/annex1"], prev["docs"]["eu_gmp/annex1"])
        self.assertEqual(list(st), sorted(st))
        full = w.update_status(prev, rep["results"], RUN)["docs"]   # 전체 실행 규칙은 그대로
        self.assertEqual(set(full), set(mf))

    def test_cli_only_unknown_key_stops(self):
        with self.assertRaises(SystemExit):
            w.main(["--only", "no_such/doc"])


class PaceTest(unittest.TestCase):
    """같은 줄은 처음부터 천천히 받는다 — EC 는 15초 간격. 그 일정이 상한 안에 드는지 레지스트리로 계산한다."""

    def tearDown(self):
        w._TLS.deadline = None
        w._TLS.last_hit = None

    def test_every_lane_schedule_fits_budget(self):
        fetches: dict[str, set] = {}
        for k, e in REGISTRY["docs"].items():
            lane = host_of(k)
            if not lane:
                continue
            kind = e["watch"]["kind"]
            src = (DOCS[k]["url"] if kind == "pdf_sha256" else DOCS[k]["source_meta"]["url"] if kind == "mfds_admrul"
                   else e["watch"].get("part") if kind == "ecfr_part" else k)
            fetches.setdefault(lane, set()).add((kind, src))
        self.assertEqual(w.pace_for("europa.eu"), 15.0)
        self.assertGreaterEqual(len(fetches["europa.eu"]), 25)
        for lane, srcs in fetches.items():
            pace = w.pace_for(lane)
            # 간격 (n-1)번 + 마지막 받기 10초 + 2차 휴지 + 재시도 3건
            need = (len(srcs) - 1) * pace + 10 + w.RETRY_PAUSE + 3 * max(pace, w.RETRY_PACE)
            self.assertLess(need, w.HOST_BUDGET, (lane, len(srcs), need))

    def test_get_waits_lane_gap_from_previous_request(self):
        ok = mock.Mock(status_code=200)
        waits: list[float] = []
        w._TLS.deadline = None
        w._TLS.last_hit = None
        with mock.patch("requests.get", return_value=ok), \
             mock.patch.object(w.time, "sleep", side_effect=waits.append):
            w._get("https://health.ec.europa.eu/a.pdf")
            self.assertEqual(waits, [])                 # 첫 요청은 기다리지 않는다
            w._get("https://ec.europa.eu/b.pdf")        # 같은 줄(EC) — 15초 간격
            self.assertEqual(len(waits), 1)
            self.assertGreater(waits[0], 14.0)
            w._TLS.last_hit = None
            w._get("https://www.fda.gov/c.pdf")
            w._get("https://www.fda.gov/d.pdf")
            self.assertLessEqual(waits[-1], 2.0)        # 다른 곳은 기본 2초

    def test_gap_never_waits_past_deadline(self):
        w._TLS.deadline = time.monotonic() + 5.0
        w._TLS.last_hit = time.monotonic()
        with mock.patch("requests.get") as g:
            with self.assertRaises(w.FetchError):
                w._get("https://health.ec.europa.eu/a.pdf")   # 15초 간격 > 남은 5초 — 보내지 않고 실패
            g.assert_not_called()


class StaleNoteTest(unittest.TestCase):
    """여러 주 연속 확인 못 한 문서는 이슈 본문에서 마지막 일치 확인일·경과일로 드러난다."""

    def test_unchecked_docs_show_last_match_and_stale_mark(self):
        release = threading.Event()
        self.addCleanup(release.set)
        f = baseline_fetchers(pdf_delay=lambda u: release.wait(30) if "europa.eu" in u else None)
        ec_keys = sorted(k for k in REGISTRY["docs"] if host_of(k) == EC)
        last = {k: "2026-12-22" for k in REGISTRY["docs"]}
        last[ec_keys[0]] = "2026-12-02"
        del last[ec_keys[1]]
        rep = w.build_report(RUN, REGISTRY, DOCS, META, f, {}, sleep=lambda s: None, last_matched=last,
                             host_budget=0.2, host_grace=0.1, log=lambda m: None)
        body = rep["body"]
        self.assertIn(f"`{ec_keys[0]}` — 이번에 확인 못 함", body)
        self.assertIn("마지막 일치 확인 2026-12-02(28일 전) ★14일 넘게 대조 못 함", body)
        self.assertIn(f"`{ec_keys[1]}` — 이번에 확인 못 함", body)
        self.assertIn("일치 확인 기록 없음", body)
        self.assertIn("마지막 일치 확인 2026-12-22(8일 전)", body)
        self.assertIn("(그중 14일 넘게 대조 못 함 1개)", body)


if __name__ == "__main__":
    unittest.main()
