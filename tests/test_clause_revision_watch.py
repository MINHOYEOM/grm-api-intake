"""clause_revision_watch — 조항 문서 ↔ 자료실 항목 매핑 완전성 게이트 + 드리프트 판정(네트워크 없음)."""

from __future__ import annotations

import copy
import unittest
from datetime import date

import clause_revision_watch as w

DOCS = w.load_clause_docs()
REGISTRY = w.load_registry()
META = w.load_json(w.META_FILE)["items"]
LIB_KEYS = w.library_keys()


class RegistryCompletenessTest(unittest.TestCase):
    """모든 조항 문서는 자료실 항목에 걸리거나, 걸리지 않는 이유가 적혀 있어야 한다."""

    def test_registry_is_complete_and_consistent(self):
        self.assertEqual(w.registry_problems(REGISTRY, DOCS, LIB_KEYS, META), [])

    def test_every_doc_has_library_item_or_reason(self):
        for key in DOCS:
            e = REGISTRY["docs"][key]
            self.assertTrue(e.get("library") or e.get("no_library_reason", "").strip(), key)

    def test_missing_doc_is_caught(self):
        reg = copy.deepcopy(REGISTRY)
        del reg["docs"]["eu_gmp/annex19"]
        problems = w.registry_problems(reg, DOCS, LIB_KEYS, META)
        self.assertTrue(any("eu_gmp/annex19" in p for p in problems))

    def test_neither_library_nor_reason_is_caught(self):
        reg = copy.deepcopy(REGISTRY)
        reg["docs"]["cfr21/211"].pop("no_library_reason")
        self.assertTrue(any("cfr21/211" in p for p in w.registry_problems(reg, DOCS, LIB_KEYS, META)))

    def test_unknown_library_item_is_caught(self):
        reg = copy.deepcopy(REGISTRY)
        reg["docs"]["ich/q7"]["library"] = ["ich:does-not-exist"]
        self.assertTrue(any("ich/q7" in p for p in w.registry_problems(reg, DOCS, LIB_KEYS, META)))

    def test_manual_needs_reason(self):
        reg = copy.deepcopy(REGISTRY)
        reg["docs"]["ich/q7"]["watch"] = {"kind": "manual"}
        self.assertTrue(any("manual" in p for p in w.registry_problems(reg, DOCS, LIB_KEYS, META)))

    def test_pdf_docs_have_baseline_for_current_url(self):
        for key, e in REGISTRY["docs"].items():
            if e["watch"]["kind"] == "pdf_sha256":
                self.assertEqual(e["watch"]["baseline"]["url"], DOCS[key]["url"], key)


def fake(pdf=None, ecfr=None, mfds=None, blob=None):
    def boom(*_a):
        raise RuntimeError("blocked")
    return {"pdf": pdf or boom, "ecfr": ecfr or boom, "mfds": mfds or boom, "github_blob": blob or boom}


class DriftTest(unittest.TestCase):
    def baseline_fetchers(self):
        def pdf(url):
            for k, e in REGISTRY["docs"].items():
                if e["watch"]["kind"] == "pdf_sha256" and DOCS[k]["url"] == url:
                    b = e["watch"]["baseline"]
                    return {"sha256": b["sha256"], "bytes": b["bytes"]}
            raise AssertionError(url)
        # [2026-12-22] 식약처 일련번호도 PDF 처럼 레지스트리 기준값에서 읽는다 — 고시가 개정돼 기준값을 갈 때마다
        # 이 시험의 상수를 손으로 바꾸지 않게(제2026-89호 rebaseline 때 상수 2100000252026 이 남아 빨개졌다).
        mfds_seq = {str(e["watch"]["baseline"]) for e in REGISTRY["docs"].values() if e["watch"]["kind"] == "mfds_admrul"}
        assert len(mfds_seq) == 1, mfds_seq   # 고시 한 건 = 문서 20개, 기준값은 하나
        return fake(pdf=pdf, ecfr=lambda part: [], mfds=lambda url: next(iter(mfds_seq)),
                    blob=lambda repo, path: DOCS["hc_c02/c02"]["source_meta"]["retrieved_from"]["blob_sha"])

    def test_unchanged_sources_report_no_drift(self):
        rep = w.build_report(date(2026, 12, 21), REGISTRY, DOCS, META, self.baseline_fetchers(), {})
        self.assertEqual(rep["counts"]["drift"], 0)
        self.assertEqual(rep["counts"]["manual"], 0)
        self.assertEqual(rep["alerts"], 0)

    def test_hash_drift_names_the_doc_and_impact(self):
        f = self.baseline_fetchers()
        good = f["pdf"]
        url = DOCS["eu_gmp/annex19"]["url"]
        f["pdf"] = lambda u: ({"sha256": "f" * 64, "bytes": 1} if u == url else good(u))
        rep = w.build_report(date(2026, 12, 21), REGISTRY, DOCS, META, f, {})
        drift = [r for r in rep["results"] if r["state"] == "drift"]
        self.assertEqual([r["doc"] for r in drift], ["eu_gmp/annex19"])
        self.assertIn("eu_gmp/annex19", rep["body"])
        self.assertIn("/clauses/eu-gmp/annex19/", rep["body"])
        self.assertEqual(drift[0]["impact"]["clauses"], len(DOCS["eu_gmp/annex19"]["clauses"]))

    def test_translated_clauses_are_counted(self):
        doc = DOCS["ich/q9"]
        c = doc["clauses"][0]
        imp = w.impact_of(doc, {c["id"]: c["sha"]})
        self.assertEqual(imp["translated"], 1)
        self.assertEqual(w.impact_of(doc, {c["id"]: "stale"})["translated"], 0)   # 낡은 번역은 세지 않는다

    def test_ecfr_amendment_after_as_of_is_drift(self):
        f = self.baseline_fetchers()
        f["ecfr"] = lambda part: [{"identifier": "211.22", "amendment_date": "2099-01-01", "date": "2099-01-01"}]
        rep = w.build_report(date(2026, 12, 21), REGISTRY, DOCS, META, f, {})
        self.assertIn("cfr21/211", [r["doc"] for r in rep["results"] if r["state"] == "drift"])

    def test_mfds_seq_change_flags_every_mfds_doc_but_reads_page_once(self):
        f = self.baseline_fetchers()
        calls = []
        f["mfds"] = lambda url: (calls.append(url), "999")[1]
        rep = w.build_report(date(2026, 12, 21), REGISTRY, DOCS, META, f, {})
        n = sum(1 for k in DOCS if k.startswith("mfds_gmp/"))
        self.assertEqual(sum(1 for r in rep["results"] if r["state"] == "drift" and r["doc"].startswith("mfds_gmp/")), n)
        self.assertEqual(len(calls), 1)

    def test_fetch_failure_is_manual_check_not_silent(self):
        f = self.baseline_fetchers()
        f["mfds"] = fake()["mfds"]
        rep = w.build_report(date(2026, 12, 21), REGISTRY, DOCS, META, f, {}, sleep=lambda s: None)
        manual = [r for r in rep["results"] if r["state"] == "manual"]
        self.assertTrue(manual and all("수동 확인" in r["detail"] for r in manual))
        self.assertGreater(rep["alerts"], 0)
        self.assertIn("수동 확인 필요", rep["body"])


class RateLimitRetryTest(unittest.TestCase):
    """공식 사이트 간헐 429 — 1차에 실패한 문서만 휴지 뒤 2차로 다시 확인한다. 끝내 실패하면 그대로 수동 확인."""
    URL = DOCS["eu_gmp/annex19"]["url"]

    def fetchers(self, fail_times):
        base = DriftTest.baseline_fetchers(DriftTest())
        good = base["pdf"]
        calls = {"n": 0}

        def pdf(u):
            if u == self.URL:
                calls["n"] += 1
                if calls["n"] <= fail_times:
                    raise w.FetchError("RuntimeError: HTTP 429", retry_after=90)
            return good(u)
        base["pdf"] = pdf
        return base, calls

    def run_report(self, fail_times):
        f, calls = self.fetchers(fail_times)
        sleeps: list[float] = []
        rep = w.build_report(date(2026, 12, 21), REGISTRY, DOCS, META, f, {}, sleep=sleeps.append)
        return rep, calls, sleeps

    def test_429_then_success_is_ok_and_no_alert(self):
        rep, calls, sleeps = self.run_report(1)
        res = {r["doc"]: r for r in rep["results"]}["eu_gmp/annex19"]
        self.assertEqual(res["state"], "ok")
        self.assertEqual(calls["n"], 2)
        self.assertEqual(rep["counts"]["manual"], 0)
        self.assertEqual(rep["alerts"], 0)
        self.assertEqual(sleeps, [90])   # Retry-After 를 지켰다(실제로 기다리지 않음)

    def test_fails_both_passes_stays_manual_check(self):
        rep, calls, sleeps = self.run_report(2)
        res = {r["doc"]: r for r in rep["results"]}["eu_gmp/annex19"]
        self.assertEqual(res["state"], "manual")
        self.assertEqual(calls["n"], 2)
        self.assertGreater(rep["alerts"], 0)
        self.assertIn("수동 확인 필요", rep["body"])

    def test_healthy_run_never_sleeps(self):
        _rep, _calls, sleeps = self.run_report(0)
        self.assertEqual(sleeps, [])


class LibraryImpactTest(unittest.TestCase):
    def test_current_items_raise_nothing(self):
        self.assertEqual(w.library_impacts(REGISTRY, DOCS, META), [])

    def test_superseded_backing_item_names_clause_doc(self):
        meta = copy.deepcopy(META)
        meta["eu_gmp:eu-gmp-annex19-2026"]["status"] = "superseded"
        imp = w.library_impacts(REGISTRY, DOCS, meta)
        self.assertEqual([i["doc"] for i in imp], ["eu_gmp/annex19"])
        text = "\n".join(w.format_library_impacts(imp))
        self.assertIn("/clauses/eu-gmp/annex19/", text)
        self.assertIn("대체된 판", text)

    def test_currency_finding_on_backing_item_is_called_out(self):
        imp = w.library_impacts(REGISTRY, DOCS, META, flagged={"ich:ich-aeb86aaa5b68": "공식 현행판 Q9(R2) ≠ 카탈로그 Q9(R1)"})
        self.assertEqual([i["doc"] for i in imp], ["ich/q9"])
        self.assertIn("Q9(R2)", imp[0]["reason"])


class KoreanSourceTextRepair(unittest.TestCase):
    """식약처 원문의 띄어쓰기·문단만 고쳐도(sha 변화) '개정' 신호나 번역 대기가 생기지 않는다(2026-12-23)."""

    def test_text_change_is_not_a_revision_signal(self):
        docs = w.load_clause_docs()
        entries = {k: e for k, e in w.load_registry()["docs"].items() if e["watch"]["kind"] == "mfds_admrul"}
        self.assertTrue(entries)
        for key, e in entries.items():
            doc = dict(docs[key], clauses=[dict(c, sha="0" * 16) for c in docs[key]["clauses"]])
            same = {"mfds": lambda url, b=str(e["watch"]["baseline"]): b}
            self.assertEqual(w.check_doc(key, e, doc, same)["state"], "ok", key)
            self.assertEqual(w.check_doc(key, e, doc, {"mfds": lambda url: "1"})["state"], "drift", key)
            self.assertEqual(w.impact_of(docs[key], {})["translated"], 0, key)

    def test_korean_source_is_not_queued_for_translation(self):
        q = w.load_json(w.CLAUSES_DIR / "translation_queue.json")
        self.assertEqual([i["id"] for i in q["items"] if i["id"].startswith("mfds_gmp/")], [])


if __name__ == "__main__":
    unittest.main()
