"""회신 칸의 경고서한 본문 — 지적이 1~2건뿐인 서한도 쓰고, 못 찾은 서한을 '회신 없음'으로 읽지 않는다."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "web", ROOT / "company" / "editorial"):
    sys.path.insert(0, str(_p))

import reply_candidates as rc  # noqa: E402
import reply_cards  # noqa: E402
import reply_letters as rl  # noqa: E402
import reply_stage as rs  # noqa: E402

D = "2026-12-28"
URL = "https://www.fda.gov/warning-letters/"
SAID = "Your firm failed to test each batch. In your response, you state that you will test. Your response is inadequate."
PLAIN = "Your firm failed to test each batch."
BRIEF = {"cards": [
    {"id": "w1", "card_type": "Warning Letter", "headline_target": "한건", "sources": {"official_url": URL + "one-1"}},
    {"id": "w2", "card_type": "Warning Letter", "headline_target": "무회신", "sources": {"official_url": URL + "plain-2/"}},
    {"id": "w3", "card_type": "Warning Letter", "headline_target": "없는서한", "sources": {"official_url": URL + "gone-3"}},
    {"id": "fda483-1", "card_type": "FDA 483", "headline_target": "이어짐", "sources": {}},
    {"id": "fda483-2", "card_type": "FDA 483", "headline_target": "이어졌지만없음", "sources": {}},
    {"id": "w9", "card_type": "Warning Letter", "headline_target": "줄", "card_weight": "row", "sources": {"official_url": URL + "row-9"}}]}
AFTER = {"cards": {"fda483-1": {"letters": [{"url": URL + "own-4"}]}, "fda483-2": {"letters": [{"url": URL + "gone-5"}]}}}


def _row(doc, n, tail, text):
    return {"finding_id": f"{doc}-{n}", "document_id": doc, "firm_name": doc, "source": rl.SOURCE,
            "evidence_url": URL + tail, "finding_text": text, "cfr_refs": ["21 CFR 211.165"]}


ROWS = [_row("w1", 1, "one-1", SAID), _row("w2", 1, "plain-2", PLAIN), _row("d4", 1, "own-4", SAID), _row("d4", 2, "own-4", PLAIN)]


def _get(column, values):
    return [r for r in ROWS if r[column] in values]


LETTERS = rl.collect(rl.wanted(BRIEF, AFTER), _get)
M = {"docs": reply_cards.merge_letters({"documents": []}, LETTERS), "base": {"documents": []}, "letters": LETTERS,
     "pool": {}, "after": AFTER, "edges": {}}


def _todo(m=M, data=None):
    return {r[0]: r[2] for r in rs.todo(BRIEF, data or {}, m, D)}


class LettersTest(unittest.TestCase):
    def test_only_this_issues_letters_are_read_and_missing_ones_are_named(self):
        self.assertEqual({d["document_id"] for d in LETTERS["documents"]}, {"w1", "w2", "d4"})
        self.assertEqual(LETTERS["missing"], [URL + "gone-3", URL + "gone-5"])
        self.assertNotIn(URL + "row-9", rl.wanted(BRIEF, AFTER))

    def test_reads_public_rows_without_raw_json(self):
        self.assertNotIn("raw", rl.FIELDS)
        self.assertNotIn("SERVICE_ROLE", (ROOT / "reply_letters.py").read_text(encoding="utf-8"))

    def test_every_case_reads_until_the_last_page(self):
        got = rl.every_case(lambda last, n: [r for r in sorted(ROWS, key=lambda r: r["finding_id"]) if r["finding_id"] > last][:n], 2)
        self.assertEqual(sum(len(d["findings"]) for d in got["documents"]), len(ROWS))
        self.assertEqual({p["id"] for p in rc.wl_pool(got["documents"])}, {"w1-1", "d4-1"})


class _Resp:
    def __init__(self, rows, total=None, fail=False):
        self.rows, self.fail = rows, fail
        self.headers = {"Content-Range": f"0-{len(rows)}/{len(rows) if total is None else total}"}

    def raise_for_status(self):
        if self.fail:
            raise rl.requests.HTTPError("504")

    def json(self):
        return self.rows


class ReadFailureTest(unittest.TestCase):
    """DB 를 못 읽은 것을 '서한 0통'으로 넘기지 않는다."""

    def _run(self, answers):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        brief, after, out = tmp / "b.json", tmp / "a.json", tmp / "o.json"
        brief.write_text(json.dumps(BRIEF), encoding="utf-8")
        after.write_text(json.dumps(AFTER), encoding="utf-8")
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_ANON_KEY": "k"}
        with mock.patch.dict("os.environ", env), mock.patch.object(rl.time, "sleep"), \
                mock.patch.object(rl.requests, "get", side_effect=answers) as get:
            rc_ = rl.main(["--brief", str(brief), "--after", str(after), "--out", str(out)])
        return rc_, out.is_file(), get.call_count

    def test_three_timeouts_stop_without_a_file(self):
        self.assertEqual(self._run([rl.requests.Timeout()] * 9), (1, False, 3))
        self.assertEqual(self._run([_Resp([], fail=True)] * 9), (1, False, 3))

    def test_partial_answer_is_a_failure(self):
        self.assertEqual(self._run([_Resp(ROWS[:1], total=4)] * 9), (1, False, 3))

    def test_no_letter_at_all_is_a_failure(self):
        self.assertEqual(self._run([_Resp([])] * 9), (1, False, 2))

    def test_recovers_on_retry(self):
        self.assertEqual(self._run([rl.requests.Timeout(), _Resp(ROWS), _Resp(ROWS)]), (0, True, 3))


class TodoTest(unittest.TestCase):
    def test_letters_with_one_or_two_findings_are_candidates(self):
        t = _todo()
        self.assertEqual((t["w1"], t["fda483-1"]), ("회사 회신·FDA 판단 쓰기", "이 회사 회신·FDA 판단 쓰기"))
        self.assertIn("w1", [r[0] for r in rc.candidates(BRIEF, M["docs"]["documents"], {}, {})])
        d = rc.draft(BRIEF, M["docs"]["documents"], {}, AFTER, D)
        self.assertEqual(([e["card_id"] for e in d["wl"]], [e["card_id"] for e in d["own"]]), (["w1"], ["fda483-1"]))

    def test_not_found_and_no_response_are_different(self):
        t = _todo()
        for cid in ("w3", "fda483-2"):
            self.assertTrue(t[cid].startswith(rc.NOT_FOUND), cid)
        self.assertIn("회신이 안 보임", t["w2"])
        self.assertNotIn("w9", t)

    def test_no_letter_file_means_not_found_never_silence(self):
        m = {**M, "docs": {"documents": []}, "letters": None}
        self.assertEqual({c for c, w in _todo(m).items() if w.startswith(rc.NOT_FOUND)}, {"w1", "w2", "w3", "fda483-1", "fda483-2"})
        res = rs.settle(None, None, BRIEF, {}, m, D)
        self.assertIn("DB 에서 읽지 못함", res["blank"][0]["reason"])

    def test_not_found_leads_the_unfilled_list(self):
        first = [b["card_id"] for b in rs.settle(None, None, BRIEF, {}, M, D)["blank"][:2]]
        self.assertEqual(set(first), {"w3", "fda483-2"})
        self.assertTrue(rs.lines(rs.settle(None, None, BRIEF, {}, M, D)).splitlines()[1].startswith("- 못 채움 · 없는서한"))


class LandTest(unittest.TestCase):
    ROW = {"no": "1", "finding_id": "w1-1", "clause": "", "label_ko": "시험", "response_en": "In your response, you state that you will test.",
           "judgment_en": "Your response is inadequate.", "response_ko": "시험하겠다고 했다", "judgment_ko": "부족하다"}

    def _files(self, draft, cards):
        raw = json.dumps({"issue": D, "by": "기자", **draft}, ensure_ascii=False).encode()
        return raw, {"issue": D, "by": "교열", "reply_sha256": hashlib.sha256(raw).hexdigest(), "cards": cards}

    def test_none_on_a_missing_letter_needs_the_official_letter(self):
        for against, n in ((None, 1), ("저장된 본문", 1), ("FDA 공식 서한", 0)):
            raw, chk = self._files({"none": [{"card_id": "w3", "reason": "회신 없음"}]},
                                   [{"kind": "none", "card_id": "w3", "result": "pass", "against": against}])
            left = [b for b in rs.settle(raw, chk, BRIEF, {}, M, D)["blank"] if b["card_id"] == "w3"]
            self.assertEqual(len(left), n, against)

    def test_landed_quote_is_still_checked_without_the_letter_file(self):
        """발행 뒤 배포 때는 findings_docs.json 만 있다. 거기 없는 서한의 인용도 계속 검사한다."""
        raw, chk = self._files({"wl": [{"card_id": "w1", "rows": [self.ROW], "drop": {"ko": "", "en": ""}}]},
                               [{"kind": "wl", "card_id": "w1", "result": "pass", "against": "FDA 공식 서한"}])
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data, brief, letters = tmp / "d.json", tmp / "b.json", tmp / "l.json"
        data.write_text("{}", encoding="utf-8")
        brief.write_text(json.dumps(BRIEF), encoding="utf-8")
        letters.write_text(json.dumps(LETTERS), encoding="utf-8")
        files = {"reply.json": raw, "reply_check.json": json.dumps(chk).encode()}
        with mock.patch.object(reply_cards, "DATA_FILE", data), \
                mock.patch.object(reply_cards, "_live", return_value=({"documents": []}, {}, AFTER)), \
                mock.patch.object(rs, "_show", side_effect=lambda _b, p: files.get(p.rsplit("/", 1)[-1])):
            rs.publish(D, brief, "origin/x", tmp / "lines.md", letters)
        got = json.loads(data.read_text(encoding="utf-8"))
        self.assertEqual(([e["card_id"] for e in got["wl"]], list(got["letters"])), (["w1"], ["w1-1"]))
        self.assertEqual(reply_cards.problems(got, {"documents": []}, {}, AFTER), [])
        bad = copy.deepcopy(got)
        bad["wl"][0]["rows"][0]["judgment_en"] = "Your response is adequate."
        self.assertTrue(reply_cards.problems(bad, {"documents": []}, {}, AFTER))
        del got["letters"]
        self.assertIn("검사할 수 없음", " ".join(reply_cards.problems(got, {"documents": []}, {}, AFTER)))


class WorkflowTest(unittest.TestCase):
    def test_both_workflows_read_letters_with_the_public_key(self):
        for name in ("grm-reply-prep.yml", "grm-web-publish.yml"):
            wf = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
            self.assertIn("python reply_letters.py --brief", wf)
            self.assertIn("SUPABASE_ANON_KEY: ${{ vars.SUPABASE_ANON_KEY }}", wf)

    def test_prep_run_turns_red_when_letters_were_not_read(self):
        wf = (ROOT / ".github/workflows/grm-reply-prep.yml").read_text(encoding="utf-8")
        step = wf.split("LRC=0;", 1)[1]
        self.assertIn('if [ "$LRC" -ne 0 ]; then echo "::error::', step)
        self.assertEqual(step.count("exit 0"), 1)          # done_ 밖으로 조용히 끝나는 길이 없다
        self.assertTrue(step.rstrip().endswith("done_"))

    def test_rehearsal_makes_no_branch_pr_or_issue(self):
        wf = (ROOT / ".github/workflows/grm-web-publish.yml").read_text(encoding="utf-8")
        self.assertEqual(wf.count("git push"), 1)
        self.assertIn('if [ -z "$REHEARSAL" ]; then git push -u origin "$BR" --force; fi', wf)
        step = wf.split("name: 커밋 + PR", 1)[1]
        for word in ("gh pr edit", "gh pr reopen", "gh pr create"):
            self.assertLess(step.index('if [ -n "$REHEARSAL" ]; then'), step.index(word))
        self.assertIn("steps.reply.outputs.blank == 'true' && github.event.inputs.rehearsal_branch == ''", wf)
        self.assertIn("default: ''", wf.split("rehearsal_branch:", 1)[1].split("push:", 1)[0])


if __name__ == "__main__":
    unittest.main()
