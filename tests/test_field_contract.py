"""수집 완전성 N2 — 소스별 "완전한 행" 계약(field_contract.py).

합격 조건(설계서 N2): 필수 칸이 비고 근거도 없는 행만 결손으로 센다. 결손은 조용히 빠지지 않고
번호와 함께 집계에 남는다. 범위 밖·블로그·무관 판정은 계약 밖이라 세지 않는다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import textwrap
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import field_contract as fc
from grm_common import (SOURCE_ECA, SOURCE_EMA, SOURCE_EU_GMP_NCR, SOURCE_FDA_483, SOURCE_FDA_WL,
                        SOURCE_MFDS, SOURCE_MHRA, SOURCE_WHO)

PHARMA = "Finished Pharmaceutical Manufacturer"


def row(source, doc, raw, *, kind="", url="", meta=None, rid=None):
    return {"source": source, "document_id": doc, "raw_signal_id": rid or f"rs-{doc}", "source_kind": kind,
            "official_url": url, "raw_json": json.dumps(raw), "row_json": json.dumps(meta or {})}


def r483(doc, *, body="FULL", inspectors=("A. Kim",), obs=True, status=None, est=PHARMA):
    raw = {"establishment_type": est}
    if body:
        raw["fda483_body_full"] = body
    if inspectors:
        raw["fda483_inspectors"] = list(inspectors)
    if obs:
        raw["fda_483_observations"] = [{"number": "1", "deficiency": "Procedures not followed", "detail": "x"}]
    if status:
        raw["fda483_text_status"] = status
    return row(SOURCE_FDA_483, doc, raw, kind="483")


IN_SCOPE = {"in_scope": True, "count": 3, "inspectors": False}


class Fda483Test(unittest.TestCase):
    def test_complete(self):
        self.assertEqual(fc.judge("fda483", r483("a"), IN_SCOPE)[0], fc.COMPLETE)

    def test_body_missing_is_incomplete(self):
        status, missing, _ = fc.judge("fda483", r483("a", body=""), IN_SCOPE)
        self.assertEqual((status, missing), (fc.INCOMPLETE, ["fda483_body_full"]))

    def test_inspectors_from_findings_count(self):
        verdict = fc.judge("fda483", r483("a", inspectors=()), {**IN_SCOPE, "inspectors": True})
        self.assertEqual(verdict[0], fc.COMPLETE)
        self.assertEqual(fc.judge("fda483", r483("a", inspectors=()), IN_SCOPE)[1], ["inspectors"])

    def test_404_is_reasoned(self):
        status, _m, reason = fc.judge("fda483", r483("a", body="", status="fetch-fail:HTTP GET (404 Client Error)"),
                                      IN_SCOPE)
        self.assertEqual((status, reason), (fc.REASONED, "원문 접근 불가(404)"))

    def test_human_body_check_is_reasoned_but_auto_is_not(self):
        r = r483("a", body="")
        raw = json.loads(r["raw_json"])
        for check, want in (({"result": "unreadable", "method": "human-pdf-image"}, fc.REASONED),
                            ({"result": "not-a-483", "method": "human-pdf-image"}, fc.REASONED),
                            ({"result": "no-observations", "method": "auto"}, fc.INCOMPLETE),
                            ({"result": "unreadable", "method": "auto"}, fc.INCOMPLETE),
                            ({"result": "etc", "method": "human-pdf-image"}, fc.INCOMPLETE)):
            row_ = {**r, "raw_json": json.dumps({**raw, "fda483_body_check": check})}
            self.assertEqual(fc.judge("fda483", row_, IN_SCOPE)[0], want, check)

    def test_redacted_inspector_reason_covers_only_inspectors(self):
        def with_mark(r):
            return {**r, "raw_json": json.dumps({**json.loads(r["raw_json"]),
                                                 "fda483_inspectors_status": "absent-in-source"})}
        self.assertEqual(fc.judge("fda483", with_mark(r483("a", inspectors=())), IN_SCOPE)[0], fc.REASONED)
        status, missing, _ = fc.judge("fda483", with_mark(r483("a", body="", inspectors=())), IN_SCOPE)
        self.assertEqual((status, missing), (fc.INCOMPLETE, ["fda483_body_full"]))

    def test_scan_no_text_is_not_a_reason(self):
        self.assertEqual(fc.judge("fda483", r483("a", body="", status="scan-no-text"), IN_SCOPE)[0], fc.INCOMPLETE)

    def test_out_of_scope_not_counted(self):
        self.assertIsNone(fc.judge("fda483", r483("a", body=""), {"in_scope": False, "count": 2}))
        self.assertIsNone(fc.judge("fda483", r483("a", body="", status="out-of-scope"), IN_SCOPE))

    def test_no_findings_uses_facility_scope(self):
        egg = r483("egg", body="", obs=False, inspectors=(), est="Shell Egg Producer")
        self.assertIsNone(fc.judge("fda483", egg, None))
        drug = r483("drug", body="", obs=False, inspectors=())
        status, missing, _ = fc.judge("fda483", drug, None)
        self.assertEqual(status, fc.INCOMPLETE)
        self.assertIn("observations", missing)

    def test_eir_not_counted(self):
        self.assertIsNone(fc.judge("fda483", row(SOURCE_FDA_483, "e", {}, kind="EIR"), IN_SCOPE))


class OtherSourcesTest(unittest.TestCase):
    def test_wl(self):
        self.assertEqual(fc.judge("fda_wl", row(SOURCE_FDA_WL, "w", {"wl_body_full": ""}))[0], fc.INCOMPLETE)
        unmarked = row(SOURCE_FDA_WL, "w", {"wl_body_full": "Dear Sir, " * 50})
        self.assertEqual(fc.judge("fda_wl", unmarked)[1], ["wl_violations"])
        filled = row(SOURCE_FDA_WL, "w", {"wl_body_full": "body", "wl_violations": [{"cfr": "211.22"}]})
        self.assertEqual(fc.judge("fda_wl", filled)[0], fc.COMPLETE)

    def test_mfds_gmp(self):
        ok = {"attachment_text": "t", "attachment_deficiency_assessment": "none",
              "gmp_deficiency_table_status": "empty"}
        self.assertEqual(fc.judge("mfds_gmp", row(SOURCE_MFDS, "g", ok, kind="gmp-inspection"))[0], fc.COMPLETE)
        bad = {"attachment_parse_status": "download-fail", "attachment_deficiency_assessment": "unknown"}
        status, missing, _ = fc.judge("mfds_gmp", row(SOURCE_MFDS, "g", bad, kind="gmp-inspection"))
        self.assertEqual(status, fc.INCOMPLETE)
        self.assertEqual(missing, ["attachment_text", "attachment_deficiency_assessment",
                                   "gmp_deficiency_table_status"])
        self.assertIsNone(fc.judge("mfds_gmp", row(SOURCE_MFDS, "r", ok, kind="recall-quality")))

    def _gmp(self, doc, text, **extra):
        return fc.judge("mfds_gmp", {**row(SOURCE_MFDS, "g", {
            "attachment_text": text, "attachment_deficiency_assessment": "unknown",
            "gmp_deficiency_table_status": "unreadable", **extra}, kind="gmp-inspection"), "document_id": doc})

    def test_mfds_gmp_redacted_table_is_reasoned(self):
        """식약처가 지적 표를 가린 문서는 다시 받아도 같다 — 결손이 아니라 사유로 센다(12-24 실측 26건)."""
        head = "3 실태조사 결과 수입업체 제품명 비고 ㈜한국얀센 옵서미트정 ○의약품 제조 및 품질관리 기준(GMP) 실시상황 평가결과 : "
        table = " - 지적사항 분류 : 000000000 분야 구분 근거법령 지적사항 요약 0000 0000 0000 0000000009000000 의 약 품 관 리 과"
        for text in (head + "보완적합" + table, head + "00000000" + table,
                     head + "------- - 지적사항 분류 : ------ 분야 구분 근거법령 지적사항 요약 제조 ----- ※ ----------",
                     head + "----- ※ ---------------"):
            with self.subTest(text=text[-40:]):
                self.assertEqual(self._gmp("gmpinspect-x", text),
                                 (fc.REASONED, ["attachment_deficiency_assessment"], fc.MFDS_REDACTED))

    def test_mfds_gmp_unread_table_stays_incomplete(self):
        head = "평가 결과: - 지적(보완)사항 분류 : 분야 구분 근거 법령 지적(보완)사항 요약 "
        one_open = head + "0000 0000 00000000 제조 기타 [별표 1] 제조지시서에 작업 시간을 기록하지 않음 한약정책과"
        for text in (head + "한약정책과", one_open, "0000 0000 표 제목이 없는 글"):
            with self.subTest(text=text):
                self.assertEqual(self._gmp("gmpinspect-new", text)[0], fc.INCOMPLETE)
        # 글자가 하나도 없는 문서는 원본을 열어 본 번호만 사유로 센다. 다른 칸이 비면 그래도 결손이다.
        self.assertEqual(self._gmp("gmpinspect-1PatAAz_kpL", head + "한약정책과")[2], fc.MFDS_REDACTED)
        self.assertEqual(self._gmp("gmpinspect-1PatAAz_kpL", "")[0], fc.INCOMPLETE)

    def test_mfds_admin_recall(self):
        self.assertEqual(fc.judge("mfds_admin", row(SOURCE_MFDS, "a", {"ADM_DISPS_NAME": "업무정지"},
                                                    kind="admin-action"))[1], ["EXPOSE_CONT"])
        self.assertEqual(fc.judge("mfds_recall", row(SOURCE_MFDS, "r", {"RTRVL_RESN": "함량 부적합"},
                                                     kind="recall-quality"))[0], fc.COMPLETE)

    def test_ema(self):
        blank = row(SOURCE_EMA, "e", {"title": "t"}, meta={"qa_relevance": "Pending"})
        self.assertEqual(fc.judge("ema", blank)[0], fc.INCOMPLETE)
        self.assertIsNone(fc.judge("ema", row(SOURCE_EMA, "e", {}, meta={"qa_relevance": "Unrelated"})))
        failed = row(SOURCE_EMA, "e", {"ema_document": {"status": "http-404"}})
        self.assertEqual(fc.judge("ema", failed)[:3:2], (fc.REASONED, "http-404"))

    def test_mhra_blog_not_counted(self):
        blog = row(SOURCE_MHRA, "b", {}, url="https://mhrainspectorate.blog.gov.uk/2026/11/01/x/")
        self.assertIsNone(fc.judge("mhra_alert", blog))
        alert = row(SOURCE_MHRA, "m", {}, url="https://www.gov.uk/drug-device-alerts/class-2-x")
        self.assertEqual(fc.judge("mhra_alert", alert)[0], fc.INCOMPLETE)

    def test_eca_who_ncr(self):
        self.assertEqual(fc.judge("eca", row(SOURCE_ECA, "c", {}))[0], fc.INCOMPLETE)
        self.assertIsNone(fc.judge("who_pir", row(SOURCE_WHO, "n", {"channel": "news"})))
        self.assertEqual(fc.judge("who_pir", row(SOURCE_WHO, "who-whopir-1", {"whopir_report": {"x": 1}}))[0],
                         fc.COMPLETE)
        self.assertEqual(fc.judge("eu_ncr", row(SOURCE_EU_GMP_NCR, "n", {"ncr_nature": ""}))[1], ["ncr_nature"])


class MeasureTest(unittest.TestCase):
    def test_injected_blank_is_counted_with_id(self):
        """빠짐 주입: 완전한 행들 사이에 본문 빈 483 하나를 넣으면 결손 1·번호가 실린다."""
        rows = [r483(f"fda483-{i}") for i in range(5)] + [r483("fda483-99", body="")]
        findings = fc.summarize_findings(
            [{"raw_signal_id": r["raw_signal_id"], "scope_status": "ok", "inspector_names": []} for r in rows])
        got = fc.measure(rows, findings)["fda483"]
        self.assertEqual((got["rows"], got[fc.COMPLETE], got[fc.INCOMPLETE]), (6, 5, 1))
        self.assertEqual(got["incomplete_ids"], ["fda483-99"])
        self.assertEqual(got["by_field"], {"fda483_body_full": 1})

    def test_mfds_row_split_by_kind(self):
        rows = [row(SOURCE_MFDS, "a", {"ADM_DISPS_NAME": "x", "EXPOSE_CONT": "y"}, kind="admin-action"),
                row(SOURCE_MFDS, "r", {}, kind="recall-quality")]
        got = fc.measure(rows, {})
        self.assertEqual(got["mfds_admin"]["rows"], 1)
        self.assertEqual(got["mfds_recall"][fc.INCOMPLETE], 1)
        self.assertEqual(got["mfds_gmp"]["rows"], 0)

    def test_regression_1126_baseline_shape(self):
        """11-26 전 기간 결산의 산식: 범위 = findings 에 ok 한 건, 실사관 = raw 또는 findings 이름."""
        rows = [r483("in-ok", inspectors=()), r483("in-nobody", body=""), r483("oos", body="")]
        findings = fc.summarize_findings([
            {"raw_signal_id": "rs-in-ok", "scope_status": "ok", "inspector_names": ["B. Lee"]},
            {"raw_signal_id": "rs-in-nobody", "scope_status": "ok", "inspector_names": None},
            {"raw_signal_id": "rs-in-nobody", "scope_status": "non_pharma", "inspector_names": []},
            {"raw_signal_id": "rs-oos", "scope_status": "non_pharma", "inspector_names": []},
        ])
        got = fc.measure(rows, findings)["fda483"]
        self.assertEqual(got["rows"], 2)
        self.assertEqual(got[fc.INCOMPLETE], 1)
        self.assertEqual(got["by_field"], {"fda483_body_full": 1})

    def test_ema_pending_kept_out_of_incomplete(self):
        rows = [row(SOURCE_EMA, "e", {"article_excerpt": "x"}, meta={"qa_relevance": "Pending"})]
        payload = fc.build_payload(rows, [], now=datetime(2026, 11, 26, 23, 0, tzinfo=fc.KST))
        self.assertEqual(payload["ema_pending_review"], 1)
        self.assertEqual(payload["total_incomplete"], 0)
        self.assertIn("결손 합계 0", fc.render_markdown(payload))


class MissingPerDocTest(unittest.TestCase):
    def test_every_doc_is_listed_with_its_blank_fields_but_not_in_the_ledger(self):
        """표시용 목록은 200건에서 끊긴다 — 그 뒤 문서가 재수집 차례를 못 받던 원인."""
        rows = [r483(f"n{i:03d}", body="") for i in range(250)]
        payload = fc.build_payload(rows, [], now=datetime(2026, 12, 23, 9, 0, tzinfo=fc.KST))
        got = payload["sources"]["fda483"]
        self.assertEqual((len(got["incomplete_ids"]), len(got["missing"])), (200, got[fc.INCOMPLETE]))
        self.assertEqual(len(got["missing"]), 250)
        self.assertIn("fda483_body_full", next(iter(got["missing"].values())))
        slim = fc.for_ledger(payload)["sources"]["fda483"]
        self.assertNotIn("missing", slim)
        self.assertEqual(slim["all_ids"], got["all_ids"])


class SaveTest(unittest.TestCase):
    def _resp(self, body):
        r = Mock()
        r.raise_for_status = Mock()
        r.json = Mock(return_value=body)
        return r

    def test_patch_existing_row(self):
        http = Mock()
        http.patch.return_value = self._resp([{"day": "2026-11-26"}])
        self.assertEqual(fc.save("https://x.supabase.co", "k", "2026-11-26", {"a": 1}, session=http), "updated")
        http.post.assert_not_called()
        self.assertEqual(http.patch.call_args.kwargs["json"], {"incomplete": {"a": 1}})

    def test_insert_placeholder_when_ledger_absent(self):
        http = Mock()
        http.patch.return_value = self._resp([])
        http.post.return_value = self._resp(None)
        self.assertEqual(fc.save("https://x.supabase.co", "k", "2026-11-26", {"a": 1}, session=http), "inserted")
        body = http.post.call_args.kwargs["json"]
        self.assertEqual(body["mfds_admin"], {"measurement_status": "not_measured"})
        self.assertEqual(body["incomplete"], {"a": 1})


@unittest.skipUnless(shutil.which("node"), "node 없음")
class CrashIssueTest(unittest.TestCase):
    """칸 대조가 혼자 실패해도 알린다 — 워크플로에 적힌 스크립트를 그대로 돌려 본다."""
    CONTENT = "[content-completeness] 내용 완전성 감시 자체가 실패했습니다"
    FIELD = "[content-completeness] 칸 대조 감시 자체가 실패했습니다"

    def run_step(self, content, field, open_titles=()):
        wf = (Path(__file__).resolve().parent.parent / ".github/workflows/grm-source-reconcile.yml").read_text(encoding="utf-8")
        job = wf.split("\n  content:\n")[1].split("\n  source_run:\n")[0]
        step = job.split("      - name: Monitor crash issue\n")[1]
        self.assertTrue(step.startswith("        if: always()\n"))
        env = {}
        for key, sid in re.findall(r"^          (\w+): \$\{\{ steps\.(\w+)\.outcome \}\}$", step, re.M):
            self.assertIn(f"\n        id: {sid}\n", job)
            env[key] = {"content": content, "field_contract": field}[sid]
        self.assertEqual(len(env), 2)
        script = textwrap.dedent(re.match(r"(?:            .*\n|\n)+", step.split("          script: |\n")[1]).group(0))
        js = """
const o=JSON.parse(require('fs').readFileSync(0,'utf8')),log=[];Object.assign(process.env,o.env);
const issues={listForRepo:async()=>({data:o.open.map((title,i)=>({title,number:i+1}))}),
 create:async a=>{log.push(['create',a.title,a.labels])},createComment:async a=>{log.push(['comment',a.issue_number])},
 update:async a=>{log.push([a.state,a.issue_number])}};
new (Object.getPrototypeOf(async function(){}).constructor)('github','context','core',o.script)
 ({rest:{issues}},{repo:{owner:'o',repo:'r'},runId:7},{}).then(()=>process.stdout.write(JSON.stringify(log)));"""
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30,
                             input=json.dumps({"env": env, "open": list(open_titles), "script": script}))
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_field_contract_alone_opens_its_own_issue(self):
        self.assertEqual(self.run_step("success", "failure"),
                         [["create", self.FIELD, ["content-completeness", "reconcile-monitor"]]])

    def test_each_watch_opens_repeats_and_closes_by_itself(self):
        self.assertEqual([x[1] for x in self.run_step("failure", "failure")], [self.CONTENT, self.FIELD])
        self.assertEqual(self.run_step("success", "failure", [self.CONTENT, self.FIELD]),
                         [["comment", 1], ["closed", 1], ["comment", 2]])
        self.assertEqual(self.run_step("success", "success", [self.FIELD]), [["comment", 1], ["closed", 1]])

    def test_quiet_when_fine_or_not_run(self):
        self.assertEqual(self.run_step("success", "success"), [])
        self.assertEqual(self.run_step("skipped", "cancelled", [self.CONTENT, self.FIELD]), [])


if __name__ == "__main__":
    unittest.main()
