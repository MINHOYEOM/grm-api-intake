#!/usr/bin/env python3
"""문서·집계·월간 묶음 갱신(grm-findings-refresh-bundle.yml) — 원본 세 워크플로의 안전장치가 그대로인지, 하나가 실패하거나
문지기에 걸리면 아무것도 자동으로 나가지 않는지 고정한다. 오프라인(자동 검사 환경에 pyyaml 이 없어 글자로 읽는다)."""
from __future__ import annotations

import io
import itertools
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import findings_refresh_bundle as frb  # noqa: E402

WF = ROOT / ".github" / "workflows"
BUNDLE = (WF / "grm-findings-refresh-bundle.yml").read_text(encoding="utf-8")
SOURCES = {tag: (WF / name).read_text(encoding="utf-8") for tag, name in (
    ("문서", "grm-findings-docs.yml"), ("집계", "grm-findings-facets.yml"), ("월간", "grm-monthly-topics.yml"))}

# 원본의 이 단계들은 묶음에서 한 번만 한다. 여기 없는 원본 단계는 모두 묶음에 같은 내용으로 있어야 한다.
ONCE = {"Freeze renderer-produced goldens", "Commit and open candidate PR", "Mark review-required candidate",
        "Dispatch CI gate", "Merge only after green CI", "Create isolated candidate branch", "Create candidate branch", "Summary"}
# 묶음 이름 -> 원본 이름(집계는 문서와 같은 이름을 쓰고, 월간·집계는 DATA_PATH 도 같다).
IDS = {"문서": {}, "월간": {},
       "집계": {f"facets_{i}": i for i in ("before", "refresh", "changes", "gate")}}
STEP_ENV = {"문서": {}, "월간": {"DATA_PATH": "MONTHLY_PATH"},
            "집계": {"DATA_PATH": "FACETS_PATH", "DATA_PATH_EN": "FACETS_PATH_EN",
                   "MIN_FINDINGS": "FACETS_MIN_FINDINGS", "SHRINK_PCT": "FACETS_SHRINK_PCT"}}
CLOSE_EXTRA = " && steps.decide.outcome == 'success'"


def steps(text: str) -> list[dict]:
    """스텝마다 name · id · if · env · body(run/uses/with 전체)."""
    out = []
    for block in re.split(r"\n      - ", text[text.index("\n    steps:\n") + 11:])[1:]:
        lines = [l for l in ("        " + block).split("\n") if l.strip() and not re.match(r" {6}#", l)]
        step, body, i = {"name": "", "id": "", "if": "", "env": {}}, [], 0
        while i < len(lines):
            m = re.match(r" {8}(name|id|if): (.+)$", lines[i])
            if m:
                step[m[1]] = m[2].strip().strip('"')
            elif lines[i] == "        env:":
                while i + 1 < len(lines) and lines[i + 1].startswith(" " * 10):
                    i += 1
                    key, value = lines[i].strip().split(": ", 1)
                    step["env"][key] = value
            else:
                body.append(lines[i])
            i += 1
        step["body"] = "\n".join(body)
        out.append(step)
    return out


def job_env(text: str) -> dict:
    block = text[text.index("\n    env:\n"):text.index("\n    steps:\n")]
    return dict(re.findall(r"(?m)^ {6}(\w+): (.+?)\s*$", block))


def input_defaults(text: str) -> dict:
    block = text[text.index("  workflow_dispatch:\n"):text.index("\npermissions:")]
    return dict(re.findall(r"(?m)^ {6}(\w+):\n(?: {8}.*\n)*? {8}default: '(.*)'$", block))


B = steps(BUNDLE)
BY_NAME = {s["name"]: s for s in B if s["name"]}


def run(fail: str = "", outputs: dict | None = None) -> list[str]:
    """GitHub 의 조건 규칙대로 어떤 단계가 도는지 흉내 낸다. fail = 실패시킬 단계의 id 또는 이름."""
    outputs = outputs or {}
    outcome, ran, ok = {}, [], True

    def value(m):
        sid, kind = m[1], m[2]
        return repr(outcome.get(sid, "") if kind == "outcome" else outputs.get(f"{sid}.{kind.split('.')[1]}", ""))

    for s in B:
        cond = s["if"] or "success()"
        if not re.search(r"\b(success|failure|always)\(\)", cond):
            cond = f"success() && ({cond})"
        expr = re.sub(r"steps\.(\w+)\.(outcome|outputs\.\w+)", value, cond)
        expr = expr.replace("env.START_REF", "'main'").replace("&&", " and ").replace("||", " or ")
        if not eval(expr, {"success": lambda: ok, "failure": lambda: not ok, "always": lambda: True}):  # noqa: S307
            outcome[s["id"]] = "skipped"
            continue
        ran.append(s["name"])
        bad = bool(fail) and fail in (s["id"], s["name"])
        outcome[s["id"]] = "failure" if bad else "success"
        ok = ok and not bad
    return ran


GOOD = {"changes.changed": "true", "gate.allowed": "true", "facets_changes.changed": "true", "facets_gate.allowed": "true",
        "snap.changed": "true", "decide.changed": "true", "decide.auto": "true"}
PUBLISH = {"Freeze renderer-produced goldens", "Commit and open candidate PR", "Dispatch CI gate", "Merge only after green CI"}


class SameAsSourcesTest(unittest.TestCase):
    """원본 단계가 하나도 빠지지 않고 같은 내용으로 있다 — 원본만 고치면 여기서 걸린다."""

    def test_every_source_step_is_mirrored_with_the_same_body_condition_and_env(self):
        for tag, text in SOURCES.items():
            src = [s for s in steps(text) if s["name"] and s["name"] not in ONCE]
            self.assertEqual([s["name"] for s in B if s["name"].startswith(f"[{tag}] ")],
                             [f"[{tag}] {s['name']}" for s in src], tag)
            job = job_env(BUNDLE)
            for s in src:
                with self.subTest(f"{tag}: {s['name']}"):
                    got = dict(BY_NAME[f"[{tag}] {s['name']}"])
                    for new, old in IDS[tag].items():
                        got["if"] = got["if"].replace(f"steps.{new}.", f"steps.{old}.")
                        got["body"] = got["body"].replace(f"steps.{new}.", f"steps.{old}.")
                        got["id"] = old if got["id"] == new else got["id"]
                    extra = {k: v for k, v in got["env"].items() if k not in s["env"]}
                    self.assertEqual({k: v for k, v in got["env"].items() if k in s["env"]}, s["env"])
                    for k, v in extra.items():
                        self.assertEqual(v, "${{ env.%s }}" % STEP_ENV[tag][k])
                    # 원본이 읽는데 이름이 바뀐 값은 반드시 그 단계 env 로 넘긴다(안 넘기면 문서 값으로 돈다).
                    for k in STEP_ENV[tag]:
                        if re.search(rf"\${{?{k}\b", got["body"]):
                            self.assertIn(k, extra)
                    if s["name"].startswith("Close "):
                        self.assertTrue(got["if"].endswith(CLOSE_EXTRA))
                        got["if"] = got["if"][:-len(CLOSE_EXTRA)]
                    self.assertEqual((got["id"], got["if"], got["body"]), (s["id"], s["if"], s["body"]))
            # 잡 env 의 경로·기준값도 원본과 같다(기준값은 입력 이름만 다르다).
            for k, v in job_env(text).items():
                if k in ("BRANCH",):
                    continue
                name = STEP_ENV[tag].get(k, k)
                if tag == "집계":
                    v = v.replace("inputs.", "inputs.facets_")
                self.assertEqual(job[name], v, f"{tag} {k}")

    def test_checkout_python_and_install_are_the_same(self):
        for tag, text in SOURCES.items():
            self.assertEqual([s["body"] for s in steps(text) if not s["name"]], [s["body"] for s in B if not s["name"]], tag)

    def test_input_defaults_match(self):
        want = {}
        for tag, text in SOURCES.items():
            want.update({("facets_" + k if tag == "집계" else k): v for k, v in input_defaults(text).items()})
        self.assertEqual(input_defaults(BUNDLE), want)
        self.assertEqual(len(want), 6)

    def test_freeze_ci_and_merge_commands_match_and_happen_once(self):
        docs = {s["name"]: s for s in steps(SOURCES["문서"])}
        for name in ("Freeze renderer-produced goldens", "Dispatch CI gate", "Merge only after green CI", "Mark review-required candidate"):
            self.assertEqual(BY_NAME[name]["body"], docs[name]["body"])
        for once in ("test_render.py --freeze", "ci_gate.py --branch", "gh pr create", "gh pr merge"):
            self.assertEqual(BUNDLE.count(once), 1, once)

    def test_sources_keep_schedule_and_manual_run(self):
        for text in SOURCES.values():
            self.assertRegex(text, r"\n  schedule:\n    - cron: '")
            self.assertIn("\n  workflow_dispatch:\n", text)
        self.assertNotIn("\n  schedule:\n", BUNDLE)

    def test_commit_adds_every_data_file_of_the_sources(self):
        add = re.search(r"git add -- ((?:.*\\\n)*.*)", BY_NAME["Commit and open candidate PR"]["body"])[1]
        got = {job_env(BUNDLE)[v] for v in re.findall(r'"\$(\w+)"', add)}
        want = set()
        for text in SOURCES.values():
            src_add = re.search(r"git add -- (.+)", text)[1]
            want |= {job_env(text)[v] for v in re.findall(r'"\$(\w+)"', src_add)}
            self.assertIn("web/tests/golden", src_add)
        self.assertEqual(got, want)
        self.assertEqual(len(got), 13)
        self.assertIn("web/tests/golden", add)


class OneOutcomeTest(unittest.TestCase):
    """하나라도 실패하면 아무것도 나가지 않는다 · 문지기에 하나라도 걸리면 PR 만 열고 멈춘다."""

    def test_all_good_reaches_merge_and_reads_in_order(self):
        ran = run(outputs=GOOD)
        self.assertEqual([n for n in ran if n in PUBLISH], ["Freeze renderer-produced goldens", "Commit and open candidate PR",
                                                            "Dispatch CI gate", "Merge only after green CI"])
        self.assertNotIn("Mark review-required candidate", ran)
        ids = [s["id"] for s in B]
        order = [ids.index(i) for i in ("refresh", "quotes", "facets_refresh", "snap", "decide", "pr")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(sum(n.split("] ")[-1].startswith("Close ") for n in ran), 4)

    def test_any_failure_before_the_decision_publishes_nothing_and_closes_nothing(self):
        ids = [s["id"] or s["name"] for s in B]
        before = [i for i in ids[:ids.index("decide") + 1] if i and i != "[문서] Check out start branch"]
        self.assertGreater(len(before), 13)
        for step in before:
            with self.subTest(step):
                ran = run(fail=step, outputs=GOOD)
                self.assertFalse(PUBLISH & set(ran))
                self.assertFalse([n for n in ran if "] Close " in n])

    def test_failure_opens_only_its_own_issue_and_stops_later_reads(self):
        issue = {"refresh": "[문서] Open or update docs-refresh issue", "quotes": "[문서] Open or update quote-mismatch issue",
                 "facets_refresh": "[집계] Open or update facets-refresh issue", "snap": "[월간] Open or update refresh-failure issue"}
        for step, name in issue.items():
            ran = run(fail=step, outputs=GOOD)
            self.assertEqual([n for n in ran if "] Open " in n], [name])
            self.assertIn("Summary", ran)
        self.assertNotIn("[집계] Refresh facet data (findings_search RPC, anon)", run(fail="quotes", outputs=GOOD))

    def test_warnings_open_issues_even_when_something_else_fails(self):
        out = dict(GOOD, **{"aftermath.warn": "true", "reply_eval.warn": "true"})
        for fail in ("", "facets_refresh"):
            ran = run(fail=fail, outputs=out)
            self.assertIn("[문서] Open or update after-inspection warning issue", ran)
            self.assertIn("[문서] Open or update reply-assessment issue", ran)

    def test_gate_hit_opens_a_labelled_pr_without_ci_or_merge(self):
        ran = run(outputs=dict(GOOD, **{"decide.auto": "false"}))
        self.assertIn("Commit and open candidate PR", ran)
        self.assertIn("Mark review-required candidate", ran)
        self.assertNotIn("Merge only after green CI", ran)
        self.assertNotIn("Dispatch CI gate", ran)

    def test_red_ci_never_merges(self):
        self.assertNotIn("Merge only after green CI", run(fail="Dispatch CI gate", outputs=GOOD))

    def test_nothing_changed_opens_no_pr(self):
        self.assertFalse(PUBLISH & set(run(outputs=dict(GOOD, **{"decide.changed": "false", "decide.auto": "false"}))))

    def test_no_step_hides_its_failure(self):
        self.assertNotIn("continue-on-error", BUNDLE)

    def test_decision_reads_every_source(self):
        self.assertEqual(BY_NAME["Decide one outcome for the bundle"]["env"], {
            "DOCS_CHANGED": "${{ steps.changes.outputs.changed }}", "DOCS_ALLOWED": "${{ steps.gate.outputs.allowed }}",
            "AFTERMATH_REVIEW": "${{ steps.aftermath.outputs.review }}",
            "FACETS_CHANGED": "${{ steps.facets_changes.outputs.changed }}",
            "FACETS_ALLOWED": "${{ steps.facets_gate.outputs.allowed }}", "MONTHLY_CHANGED": "${{ steps.snap.outputs.changed }}"})


class DecideTest(unittest.TestCase):
    def test_every_combination_is_at_least_as_strict_as_the_sources(self):
        tf = ("true", "false")
        for dc, da, rv, fc, fa, mc in itertools.product(tf, (*tf, ""), ("true", ""), tf, (*tf, ""), tf):
            changed, reasons = frb.decide({"DOCS_CHANGED": dc, "DOCS_ALLOWED": da, "AFTERMATH_REVIEW": rv,
                                           "FACETS_CHANGED": fc, "FACETS_ALLOWED": fa, "MONTHLY_CHANGED": mc})
            self.assertEqual(changed, "true" in (dc, fc, mc))
            held = (dc == "true" and (da != "true" or rv == "true")) or (fc == "true" and fa != "true")
            self.assertEqual(bool(reasons), held, (dc, da, rv, fc, fa, mc))

    def test_unknown_change_value_stops(self):
        good = {"DOCS_CHANGED": "true", "DOCS_ALLOWED": "true", "FACETS_CHANGED": "false", "MONTHLY_CHANGED": "false"}
        for key in ("DOCS_CHANGED", "FACETS_CHANGED", "MONTHLY_CHANGED"):
            for bad in ("", "True", "skipped"):
                with self.assertRaises(ValueError):
                    frb.decide(dict(good, **{key: bad}))

    def _main(self, **env):
        with tempfile.TemporaryDirectory() as td:
            out, body, picks = (Path(td, n) for n in ("out", "body.md", "picks.md"))
            picks.write_text("조항 사례 대조: 표본 줄\n", encoding="utf-8")
            base = {"GITHUB_OUTPUT": str(out), "START_REF": "main", "MIN_FINDINGS": "3", "SHRINK_PCT": "10",
                    "FACETS_MIN_FINDINGS": "20", "FACETS_SHRINK_PCT": "20", "MAX_DROP_PCT": "20"}
            with mock.patch.dict(os.environ, {**base, **env}), mock.patch.object(frb, "DATA", ROOT / "web" / "data"), \
                    redirect_stdout(io.StringIO()):
                code = frb.main(["--body", str(body), "--clause-report", str(picks)])
            read = lambda p: p.read_text(encoding="utf-8") if p.exists() else ""  # noqa: E731
            return code, read(out), read(body)

    def test_outputs_and_body_on_real_data(self):
        ok = {"DOCS_CHANGED": "true", "DOCS_ALLOWED": "true", "AFTERMATH_REVIEW": "", "FACETS_CHANGED": "true",
              "FACETS_ALLOWED": "true", "MONTHLY_CHANGED": "false"}
        code, out, body = self._main(**ok)
        self.assertEqual((code, out), (0, "changed=true\nauto=true\n"))
        self.assertIn("조항 사례 대조: 표본 줄", body)
        self.assertIn("## 월간 주제 모음 (변경 없음)", body)
        self.assertNotIn("사람 검토 필요", body)
        self.assertLess(len(body), 60000)
        code, out, body = self._main(**dict(ok, FACETS_ALLOWED="false", START_REF="claude/fix"))
        self.assertEqual((code, out), (0, "changed=true\nauto=false\n"))
        self.assertIn("- 모음 페이지 수 감소 문지기", body)
        self.assertIn("시작 가지 `claude/fix`", body)
        code, out, body = self._main(DOCS_CHANGED="false", FACETS_CHANGED="false", MONTHLY_CHANGED="false")
        self.assertEqual((code, out, body), (0, "changed=false\nauto=false\n", ""))
        self.assertEqual(self._main(DOCS_CHANGED="", FACETS_CHANGED="false", MONTHLY_CHANGED="false")[:2], (1, ""))


if __name__ == "__main__":
    unittest.main()
