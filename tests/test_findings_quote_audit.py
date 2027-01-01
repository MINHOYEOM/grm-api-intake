"""findings_quote_audit.py — 새 정본에 어긋난 인용을 화면·몇 번째·지적·새 문장까지 적는지, 진짜 검사와 같은 판정인지.

뮤테이션: 커밋된 정본에서 인용이 기대는 지적 문장을 바꿔(국문 용어 통일처럼) 각 화면의 진짜 검사가 실패하게 만든 뒤,
진단도 같은 자리를 짚고 새 문장을 찾아내는지 본다. 진짜 검사가 통과하는 정본에서는 진단도 0건이어야 한다.
"""
from __future__ import annotations

import copy
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import findings_quote_audit as fqa  # noqa: E402
import inspection_notes_page as inp  # noqa: E402
import reply_page  # noqa: E402
import response_cases_page as rcp  # noqa: E402

DOCS = json.loads(fqa.DOCS_FILE.read_text(encoding="utf-8"))
CASES = rcp.load()
CHECKLIST = json.loads(reply_page.DATA_FILE.read_text(encoding="utf-8"))
NOTES = inp.load_notes()


def _finding(docs, fid):
    return next(f for d in docs["documents"] for f in d.get("findings") or [] if f.get("finding_id") == fid)


def _reword(docs, fid, field, quote):
    """지적 본문 안의 인용 구간에서 낱말 하나를 바꾼다 → (바뀐 정본, 새 구간)."""
    docs = copy.deepcopy(docs)
    f = _finding(docs, fid)
    words = quote.split(" ")
    i = max(range(len(words)), key=lambda k: len(words[k]))   # 가장 긴 낱말을 바꾼다
    words[i] = words[i] + "XX"
    new = " ".join(words)
    assert quote in f[field], "커밋된 정본이 이미 어긋나 있다"
    f[field] = f[field].replace(quote, new)
    return docs, new


class CommittedDataTest(unittest.TestCase):
    def test_committed_data_has_no_mismatch(self):
        misses, other = fqa.run(DOCS)
        self.assertEqual(misses, [])
        self.assertEqual(other, [])

    def test_audit_actually_looks_at_every_screen(self):
        """대조 대상이 0이면 가드가 아무것도 안 본 것이다 — 세 화면 모두 인용이 있어야 한다."""
        self.assertTrue(CASES and CASES["cases"])
        self.assertTrue(any(g["items"] for g in CHECKLIST["groups"]))
        self.assertTrue(any(q["source"] == "FDA Warning Letter" for n in NOTES for p in n["patterns"] for q in p["quotes"]))


class ResponseCaseMutationTest(unittest.TestCase):
    def setUp(self):
        self.case = CASES["cases"][0]
        name, q = next(rcp.quotes(self.case))
        self.name, self.quote = name, q["ko"]
        self.docs, self.new = _reword(DOCS, self.case["finding_id"], "text_ko", self.quote)

    def test_real_check_fails_and_audit_points_at_the_same_quote(self):
        real = rcp.problems(CASES, self.docs)
        self.assertIn(f"{self.case['id']}: {self.name}.ko 인용문이 저장된 원문에 없음", real)
        misses, _ = fqa.run(self.docs)
        hit = [m for m in misses if m["where"] == f"{self.name}.ko" and self.case["id"] in m["screen"]]
        self.assertEqual(len(hit), 1, misses)
        m = hit[0]
        self.assertEqual(m["finding_id"], self.case["finding_id"])
        self.assertIn(f"21 CFR {self.case['clause']}", m["screen"])
        self.assertIn("1번째", m["screen"])
        self.assertIn(self.new, m["closest"])           # 새 원문의 바뀐 문장을 찾아 준다
        self.assertIn("XX", m["diff"])
        self.assertRegex(m["diff"], r"\[-.+-\] \{\+.+XX\+\}")

    def test_later_screens_are_reported_too(self):
        """빌드는 회신 사례에서 멈췄다 — 진단은 같은 지적에 기대는 회신 점검 질문까지 함께 적는다."""
        by_id = {c["id"]: c for c in CASES["cases"]}
        cid, n = next((r["case"], r["request"]) for g in CHECKLIST["groups"] for q in g["items"]
                      for r in q.get("requests") or [] if "case" in r)
        c = by_id[cid]
        docs, _ = _reword(DOCS, c["finding_id"], "text_ko", c["requests"][n]["ko"])
        with self.assertRaises(ValueError):          # 빌드는 여기서 멈춘다(회신 점검은 보지 못한다)
            rcp.load_checked(docs)
        misses, _ = fqa.run(docs)
        screens = {m["screen"] for m in misses}
        self.assertIn("/" + reply_page.ROUTE, screens)
        self.assertTrue(any(cid in s for s in screens))

    def test_main_exits_1_and_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            dp, rp, jp = Path(tmp) / "d.json", Path(tmp) / "r.md", Path(tmp) / "r.json"
            dp.write_text(json.dumps(self.docs, ensure_ascii=False), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = fqa.main(["--docs", str(dp), "--report", str(rp), "--json", str(jp)])
            self.assertEqual(code, 1)
            md = rp.read_text(encoding="utf-8")
            self.assertIn(self.case["finding_id"], md)
            self.assertIn("새 원문의 가장 가까운 문장", md)
            self.assertTrue(json.loads(jp.read_text(encoding="utf-8"))["misses"])

    def test_missing_finding_is_reported_not_skipped(self):
        docs = copy.deepcopy(self.docs)
        for d in docs["documents"]:
            d["findings"] = [f for f in d.get("findings") or [] if f.get("finding_id") != self.case["finding_id"]]
        self.assertIn(f"{self.case['id']}: 지적이 문서 정본에 없음", rcp.problems(CASES, docs))
        misses, _ = fqa.run(docs)
        self.assertTrue(any("지적이 새 문서 정본에 없음" in m["reason"] and self.case["id"] in m["screen"] for m in misses))


class InspectionNoteMutationTest(unittest.TestCase):
    def test_pattern_quote(self):
        n, pi, qi, q = next((n, pi, qi, q) for n in NOTES for pi, p in enumerate(n["patterns"])
                            for qi, q in enumerate(p["quotes"])
                            if q["source"] == "FDA Warning Letter"
                            and any(f.get("finding_id") == q["finding_id"] for d in DOCS["documents"]
                                    if d["document_id"] == q["document_id"] for f in d["findings"]))
        docs, new = _reword(DOCS, q["finding_id"], "text_ko", q["quote_ko"])
        # 진짜 검사(시험)의 대조: 문서의 지적 국문을 이어 붙인 것에 인용이 있어야 한다.
        doc = next(d for d in docs["documents"] if d["document_id"] == q["document_id"])
        self.assertNotIn(q["quote_ko"], "\n".join(f.get("text_ko") or "" for f in doc["findings"]))
        misses, _ = fqa.run(docs)
        k = sum(len(p["quotes"]) for p in n["patterns"][:pi]) + qi + 1
        hit = [m for m in misses if m["screen"] == "/" + inp.note_route(n["id"])
               and m["where"] == f"{k}번째 인용 (patterns[{pi}].quotes[{qi}]).quote_ko"]
        self.assertEqual(len(hit), 1, misses)
        self.assertIn(new, hit[0]["closest"])

    def test_clause_quote(self):
        fmap = fqa._findings(DOCS)
        n, ci, c = next((n, ci, c) for n in NOTES for ci, c in enumerate(n.get("clauses") or [])
                        if "quote_ko" in c and c.get("finding_id") in fmap
                        and fmap[c["finding_id"]][0]["source"] == "FDA Warning Letter")
        docs, new = _reword(DOCS, c["finding_id"], "text_ko", c["quote_ko"])
        misses, _ = fqa.run(docs)
        hit = [m for m in misses if m["where"].startswith(f"조항 칸 {ci + 1}번째") and m["lang"] == "ko"
               and m["screen"] == "/" + inp.note_route(n["id"])]
        self.assertEqual(len(hit), 1, misses)
        self.assertIn(new, hit[0]["closest"])


class ReplyChecklistMutationTest(unittest.TestCase):
    def test_direct_request_or_case_request(self):
        """회신 점검 질문의 요구 자료(국문) — reply_page.problems 와 같은 판정."""
        by_id = {c["id"]: c for c in CASES["cases"]}
        pub = reply_page.published(DOCS)
        found = None
        for g in CHECKLIST["groups"]:
            for q in g["items"]:
                for ri, r in enumerate(q.get("requests") or []):
                    req = reply_page.request_of(r, by_id)
                    if req and req["finding_id"] in pub and req["ko"] in (pub[req["finding_id"]][1].get("text_ko") or ""):
                        found = (q, ri, req)
                        break
                if found:
                    break
            if found:
                break
        self.assertIsNotNone(found)
        q, ri, req = found
        docs, new = _reword(DOCS, req["finding_id"], "text_ko", req["ko"])
        self.assertIn(f"{q['id']}: 요구 자료 {ri}.ko 이 저장된 원문에 없음", reply_page.problems(CHECKLIST, docs, CASES))
        misses, _ = fqa.run(docs)
        hit = [m for m in misses if m["screen"] == "/" + reply_page.ROUTE
               and m["where"].startswith(f"질문 {q['id']} ") and f"requests[{ri}].ko" in m["where"]]
        self.assertEqual(len(hit), 1, misses)
        self.assertIn(new, hit[0]["closest"])


class HelperTest(unittest.TestCase):
    def test_closest_picks_the_reworded_sentence_span(self):
        text = "첫 문장이다. 귀사는 일탈을 조사하지 않았다. 셋째 문장이다."
        self.assertEqual(fqa.closest("귀사는 이탈을 조사하지 않았다.", text), "귀사는 일탈을 조사하지 않았다.")
        two = fqa.closest("귀사는 이탈을 조사하지 않았다. 셋째 문장.", text)
        self.assertEqual(two, "귀사는 일탈을 조사하지 않았다. 셋째 문장이다.")

    def test_word_diff(self):
        self.assertEqual(fqa.word_diff("귀사는 이탈을 조사", "귀사는 일탈을 조사"), "귀사는 [-이탈을-] {+일탈을+} 조사")

    def test_report_groups_by_screen_and_keeps_other_messages(self):
        m = fqa._miss("S1", "1번째", "f1", "d1", "ko", "옛 문장이다.", "새 문장이다.")
        md = fqa.report([m], ["[브리프 회신 칸] x"])
        self.assertIn("### S1", md)
        self.assertIn("기타 검사 실패", md)
        self.assertIn("[브리프 회신 칸] x", md)
        self.assertEqual(fqa.report([], []), "인용문 대조: 어긋난 곳 없음\n")


class WorkflowWiringTest(unittest.TestCase):
    WF = (ROOT / ".github" / "workflows" / "grm-findings-docs.yml").read_text(encoding="utf-8")

    def test_audit_runs_before_freeze_and_opens_an_issue(self):
        wf = self.WF
        self.assertLess(wf.index("findings_quote_audit.py"), wf.index("name: Freeze renderer-produced goldens"))
        self.assertIn("steps.quotes.outcome == 'failure'", wf)
        self.assertIn("quote-audit.md", wf)

    @staticmethod
    def _steps(wf):
        """워크플로를 글자로 읽어 스텝 블록(이름 -> 본문)으로 나눈다(자동 검사 환경에 pyyaml 이 없다)."""
        body = wf[wf.index("\n    steps:\n"):]
        blocks = re.split(r"\n      - (?=name: |uses: )", body)[1:]
        out = []
        for b in blocks:
            m = re.match(r"name: (.+)", b)
            out.append((m.group(1).strip() if m else "", b))
        return out

    def test_start_ref_input_defaults_to_main_and_goes_through_env_only(self):
        wf = self.WF
        inputs = wf[wf.index("  workflow_dispatch:\n"):wf.index("\njobs:")]
        start_input = inputs[inputs.index("      start_ref:\n"):]
        self.assertRegex(start_input, r"\A      start_ref:\n(?:        .*\n)*?        default: '?main'?\n")
        # 입력값은 job env 한 곳에서만 읽고, 어떤 run·with 에도 바로 끼우지 않는다.
        self.assertEqual(wf.count("inputs.start_ref"), 1)
        self.assertIn("\n      START_REF: ${{ inputs.start_ref || 'main' }}\n", wf)
        env_at = wf.index("START_REF: ${{ inputs.start_ref")
        steps = self._steps(wf)
        self.assertLess(env_at, wf.index("\n    steps:\n"))
        # 예약 실행(입력 없음)은 main 에서 시작한다: 체크아웃은 main, 시작 가지 스텝은 START_REF 가 main 이 아닐 때만.
        first = steps[0][1]
        self.assertIn("actions/checkout@", first)
        self.assertRegex(first, r"\n        with:\n(?:          .*\n)*?          ref: main\n")
        start = dict(steps)["Check out start branch"]
        self.assertIn("\n        if: env.START_REF != 'main'\n", start)
        self.assertIn("merge-base --is-ancestor origin/main HEAD", start)
        names = [n for n, _ in steps]
        self.assertEqual(names.index("Check out start branch"), 1, "체크아웃 바로 다음에 시작 가지로 옮긴다")

    def test_freeze_stays_the_serial_test_render_freeze(self):
        # 세 벌 동시 동결은 CI 에서 동결이 3분 남짓이라 아낄 시간이 적고, 바이트 동일성을 끝까지
        # 재지 못해 넣지 않았다. 동결은 test_render.py --freeze 하나로 둔다.
        self.assertIn("run: python web/tests/test_render.py --freeze", self.WF)
        self.assertNotIn("freeze_parallel", self.WF)


class ClausePicksReportTest(unittest.TestCase):
    """[2026-12-25] 조항 화면의 고른 사례 — 본문이 바뀌면 목록에 남기고, 갱신은 멈추지 않는다(종료 코드 무관)."""

    def test_committed_data_reports_nothing(self):
        self.assertEqual(fqa.clause_picks_report(DOCS), "조항 사례 대조: 본문이 바뀐 고른 사례 없음\n")

    def test_changed_body_is_listed_and_exit_code_unaffected(self):
        import clause_text_page as ctp
        cid, p = next((c, p) for c, rows in sorted(ctp.load_picks().items()) for p in rows
                      if p.get("quote_ko") and len(_finding(DOCS, p["finding_id"]).get("text_ko") or "") > ctp.TOPIC_BODY_MAX)
        docs = copy.deepcopy(DOCS)
        f = _finding(docs, p["finding_id"])
        f["text_ko"] = f["text_ko"].replace(p["quote_ko"], p["quote_ko"][:-3] + "XYZ")
        md = fqa.clause_picks_report(docs)
        self.assertIn(cid, md)
        self.assertIn(p["finding_id"], md)
        self.assertRegex(md, r"화면에서 빠짐 [1-9][0-9]*건")   # 같은 지적을 여러 조항이 고를 수 있다
        with tempfile.TemporaryDirectory() as td:
            dp, rp, cp = Path(td, "d.json"), Path(td, "r.md"), Path(td, "c.md")
            dp.write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = fqa.main(["--docs", str(dp), "--report", str(rp), "--clause-report", str(cp)])
            self.assertEqual(code, 1 if fqa.run(docs)[0] or fqa.run(docs)[1] else 0)
            self.assertIn(cid, cp.read_text(encoding="utf-8"))

    def test_quote_gone_from_a_short_body_is_listed(self):
        import clause_text_page as ctp
        cid, p = next((c, p) for c, rows in sorted(ctp.load_picks().items()) for p in rows
                      if p["quote"] in (_finding(DOCS, p["finding_id"]).get("text_orig") or "")
                      and len(_finding(DOCS, p["finding_id"])["text_orig"]) <= ctp.TOPIC_BODY_MAX)
        docs = copy.deepcopy(DOCS)
        _finding(docs, p["finding_id"]).update(text_orig="Short new body.", text_ko="짧은 새 글.")
        md = fqa.clause_picks_report(docs)
        self.assertIn("근거 구절이 새 본문에 없는 사례", md)
        self.assertIn(p["quote"], md)
        self.assertNotIn("--restamp-picks", md)

    def test_workflow_puts_the_list_in_summary_and_pr_body(self):
        wf = (ROOT / ".github" / "workflows" / "grm-findings-docs.yml").read_text(encoding="utf-8")
        self.assertIn('--clause-report "$RUNNER_TEMP/clause-picks.md" --restamp-picks', wf)
        self.assertIn("CASE_PICKS_PATH: web/data/clause_case_picks.json", wf)
        self.assertEqual(wf.count('"$CASE_PICKS_PATH"'), 2)
        self.assertLess(wf.index("--restamp-picks"), wf.index("name: Freeze renderer-produced goldens"))
        self.assertIn('cat "$RUNNER_TEMP/clause-picks.md" >> "$GITHUB_STEP_SUMMARY"', wf)
        self.assertIn('$(cat "$RUNNER_TEMP/clause-picks.md"', wf)


if __name__ == "__main__":
    unittest.main()
