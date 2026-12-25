"""[2026-12-25] 옛 지적 숨김 — 예약은 후보만, 숨김은 명단을 준 수동 실행만, 빠짐이 있으면 숨기지 않음."""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import findings_supersede_notice as notice  # noqa: E402
import raw_body_followup as rbf  # noqa: E402

OLD, N1, N2 = ("finding-" + c * 24 for c in "abc")
A = "Your firm failed to test each batch of drug product before release."
B = "Your firm also failed to clean the filling line between batches."
WF = ROOT / ".github" / "workflows" / "grm-fda483-ocr-recovery.yml"


def _row(fid, text, **over):
    return {"finding_id": fid, "raw_signal_id": "r1", "document_id": "doc1", "finding_text": text, "scope_status": "ok",
            "review_status": "accepted", "finding_text_ko": "번역", "finding_language": "EN",
            "published_date": "2026-12-01"} | over


def _sig(texts):
    return {"raw_signal_id": "r1", "document_id": "doc1", "source": "FDA 483", "row_json": "{}",
            "raw_json": json.dumps({"fda483_body_full": "|".join(texts)})}


def _extract(sig):
    return [{"finding_id": f"x{i}", "finding_text": t}
            for i, t in enumerate(json.loads(sig["raw_json"])["fda483_body_full"].split("|"))]


class Db:
    """findings·연결 표 대역. 숨김 호출은 세기만 한다."""

    def __init__(self, rows, clause=(), product=(), fail=""):
        self.rows, self.fail, self.hidden = rows, fail, []
        self.edges = {"finding_clause": list(clause), "finding_product": list(product)}

    def get_rows(self, _base, _key, table, _select, key, ids):
        if table == self.fail:
            return None
        return [r for r in (self.rows if table == "findings" else self.edges[table]) if r.get(key) in ids]

    def supersede(self, _base, _key, items, _by):
        self.hidden += [i["finding_id"] for i in items]
        return {"superseded": len(items), "skipped": []}

    def followup(self, ids=()):
        new = [r["finding_text"] for r in self.rows if r["finding_id"] != OLD]
        return rbf.followup("https://x", "k", [(_sig([self.rows[0]["finding_text"]]), _sig(new))], dry_run=False,
                            get_rows=self.get_rows, append_fn=lambda *a: (0, 0, False, []), extract=_extract,
                            supersede=True, supersede_ids=ids, supersede_fn=self.supersede)[0]


class HideGateTest(unittest.TestCase):

    def _blocked(self, db, **want):
        summary = db.followup([OLD])
        self.assertEqual(db.hidden, [])
        self.assertEqual(summary["supersede_refused"], [OLD])
        target = summary["supersede_review"][0]
        for k, v in want.items():
            self.assertEqual(target[k], v)

    def test_split_into_several_rows_is_hidden_when_listed(self):
        db = Db([_row(OLD, f"1. {A} 2. {B}", fei="1", inspector_names=["P", "Q"]),
                 _row(N1, A, fei="1", inspector_names=["P"]), _row(N2, B, fei="1", inspector_names=["Q"])],
                clause=[{"finding_id": OLD, "citation_key": "c1"}, {"finding_id": OLD, "citation_key": "c2"},
                        {"finding_id": N1, "citation_key": "c1"}, {"finding_id": N2, "citation_key": "c2"}])
        self.assertEqual(db.followup([OLD])["supersede_refused"], [])
        self.assertEqual(db.hidden, [OLD])

    def test_text_held_only_by_a_hidden_new_row_is_missing(self):
        for hidden in ({"review_status": "rejected"}, {"scope_status": "non_pharma"}):
            self._blocked(Db([_row(OLD, f"{A} {B}"), _row(N1, A), _row(N2, B, **hidden)]),
                          missing_sentences=1, missing_text=[B])

    def test_short_sentence_is_missing(self):
        self._blocked(Db([_row(OLD, f"{A} Lot 1234 failed."), _row(N1, A)]), missing_text=["Lot 1234 failed."])
        self._blocked(Db([_row(OLD, f"{A} Lot 12"), _row(N1, f"{A} Lot 123 passed.")]), missing_text=["Lot 12"])

    def test_missing_cells_and_edges(self):
        for cell in ({"fei": "1"}, {"inspector_names": ["P"]}, {"detail_text": "Detail."}, {"detail_text_ko": "상세"}):
            self._blocked(Db([_row(OLD, A[:-1], **cell), _row(N1, A)]), missing_fields=list(cell))
        for table, col in (("finding_clause", "citation_key"), ("finding_product", "value")):
            kw = {table.split("_")[1]: [{"finding_id": OLD, col: "c1"}, {"finding_id": N1, col: "c2"}]}
            self._blocked(Db([_row(OLD, A[:-1]), _row(N1, A)], **kw), missing_fields=[f"{table}(1)"])

    def test_failed_lookup_is_not_a_pass(self):
        for table in ("finding_clause", "finding_product"):
            db = Db([_row(OLD, A[:-1]), _row(N1, A)], fail=table)
            self._blocked(db, missing_fields=["조회 실패"])
            self.assertIn("supersede_check_failed", rbf.unresolved(db.followup()))

    def test_lost_category_is_noted_but_does_not_block(self):
        db = Db([_row(OLD, A[:-1], category_code="data_integrity"), _row(N1, A, category_code="lab")])
        self.assertEqual(db.followup([OLD])["supersede_review"][0]["category_note"], "data_integrity")
        self.assertEqual(db.hidden, [OLD])

    def test_item_numbers_are_not_content(self):
        self.assertEqual(rbf.missing_sentences(f"1. {A} 2. {B} 3.", [A, B]), [])

    def test_drug_section_titles_are_not_content(self):
        """[2026-12-26] 추출기가 떼는 절 제목이 옛 글에 붙어 있어도 내용이 다 있으면 덮인 것이다."""
        c = "“Balm” is a “drug” as defined by section 201(g)(1)(B) of the FD&C Act."
        d = "Balm is misbranded under section 502(ee) of the FD&C Act."
        old = f"{A[:-1]} Unapproved New Drug and Misbranding Violations {c} Misbranded Drug Violations {d}"
        self.assertEqual(rbf.missing_sentences(old, [A, c, d]), [])
        self.assertTrue(rbf.stale_covered(old, [A, c, d]))
        self.assertEqual(rbf.missing_sentences(old, [A, c]), [d])      # 제목 뒤의 내용은 여전히 센다
        self.assertFalse(rbf.stale_covered(old, [A, c]))
        self.assertEqual(rbf.missing_sentences(old, [c, d]), [A[:-1]])
        self.assertEqual(rbf.missing_sentences(f"{A} CGMP Violations", [A]), [])
        lower = f"{A} These misbranding violations continue."           # 본문 속 소문자는 제목이 아니다
        self.assertEqual(rbf.missing_sentences(lower, [A]), ["These misbranding violations continue."])


class ScheduledPathTest(unittest.TestCase):
    """예약 실행 스크립트를 그대로 돌려 인자를 얻고, 그 인자로 main 을 돌려 숨김 호출이 0번인지 본다."""

    @classmethod
    def setUpClass(cls):
        text = WF.read_text(encoding="utf-8")
        cls.step = text.split("- name: Body-change followup", 1)[1].split("\n      - name:", 1)[0].split("\n      # 숨기지", 1)[0]
        cls.script = re.sub(r"^ {10}", "", cls.step.split("run: |\n", 1)[1], flags=re.M)

    def _args(self, **env):
        bash = shutil.which("bash")
        if not bash or "system32" in bash.lower():
            bash = r"C:\Program Files\Git\bin\bash.exe"
        if not os.path.exists(bash):
            self.skipTest("bash 없음")
        out = subprocess.run([bash, "-c", 'python() { printf "%s\\n" "$@"; }\n' + self.script], capture_output=True,
                             text=True, encoding="utf-8", check=True,
                             env=os.environ | {"IN_APPLY": "", "IN_CHANGED_BY": "", "IN_SUPERSEDE_IDS": ""} | env).stdout
        args = out.split()
        self.assertEqual(args[0], "raw_body_followup.py")
        return args[1:]

    def _main(self, args):
        db = Db([_row(OLD, f"{A} {B}"), _row(N1, A), _row(N2, B)])
        posts = []
        seen = {}

        def pairs(*_a, **kw):
            seen.update(kw)
            return [(_sig([f"{A} {B}"]), _sig([A, B]))]
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}), \
                mock.patch.object(rbf, "fetch_changed_pairs", pairs), \
                mock.patch.object(rbf, "_default_get_rows", db.get_rows), \
                mock.patch.object(rbf, "_default_supersede", db.supersede), \
                mock.patch.object(rbf.fe, "findings_from_raw_signal", _extract), \
                mock.patch("requests.post", lambda *a, **k: posts.append(a)), \
                contextlib.redirect_stdout(io.StringIO()):
            report = Path(d, "r.json")
            rc = rbf.main([*args, "--report-path", str(report), "--plan-path", str(Path(d, "p.json"))])
            return rc, db.hidden, posts, json.loads(report.read_text(encoding="utf-8")), seen

    def test_schedule_never_hides_and_reports_the_candidate(self):
        args = self._args(IN_APPLY="true")
        self.assertIn("--apply", args)
        self.assertNotIn("--supersede-ids", args)
        rc, hidden, posts, report, _ = self._main(args)
        self.assertEqual((rc, hidden, posts), (0, [], []))
        self.assertEqual([t["finding_id"] for t in report["supersede_review"]], [OLD])
        self.assertEqual(report["superseded"], 0)

    def test_list_reaches_the_script_only_on_manual_runs(self):
        self.assertIn("IN_SUPERSEDE_IDS: ${{ github.event_name == 'workflow_dispatch' && inputs.wl_supersede_ids || '' }}",
                      self.step)

    def test_manual_list_hides_only_with_apply(self):
        for apply, want in (("true", [OLD]), ("false", [])):
            rc, hidden, _, _, seen = self._main(self._args(IN_APPLY=apply, IN_SUPERSEDE_IDS=OLD))
            self.assertEqual((rc, hidden), (0, want))
            self.assertEqual(seen["raw_ids"], ["r1"])      # 명단의 문서만 본다

    def test_manual_changed_by_run_does_not_hide(self):
        self.assertEqual(self._main(self._args(IN_APPLY="true", IN_CHANGED_BY="backfill%"))[1], [])

    def test_bad_id_is_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self._main_rc(["--supersede-ids", "finding-x"]), 2)

    def _main_rc(self, args):
        with mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}):
            return rbf.main(args)


class NoticeTest(unittest.TestCase):

    def _report(self):
        db = Db([_row(OLD, f"{A} {B}"), _row(N1, A)])
        return db.followup()

    def _main(self, report, previous, rows):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}):
            rp, prev, out = Path(d, "r.json"), Path(d, "p.md"), Path(d, "o.md")
            rp.write_text(json.dumps(report), encoding="utf-8")
            prev.write_text(previous, encoding="utf-8")
            rc = notice.main(["--report", str(rp), "--previous", str(prev), "--out", str(out)], get_rows=lambda *a: rows)
            return rc, out.read_text(encoding="utf-8") if out.exists() else None

    def test_blocked_row_is_listed_with_its_size_and_not_offered(self):
        _, body = self._main(self._report(), "", [])
        self.assertIn(f"| doc1 | {OLD} | 1문장 {len(B)}자 |", body)
        self.assertNotIn("gh workflow run", body)
        self.assertEqual(notice.ids_in(body), {OLD})

    def test_ready_row_comes_with_a_preview_command(self):
        _, body = self._main(Db([_row(OLD, f"{A} {B}"), _row(N1, A), _row(N2, B)]).followup(), "", [])
        self.assertIn(f'-f apply=false -f wl_supersede_ids="{OLD}"', body)

    def test_row_that_left_the_window_stays_until_it_is_hidden(self):
        prev = f"<!-- supersede-ids: {OLD} -->"
        empty = {"supersede_review": [], "per_row": []}
        rc, body = self._main(empty, prev, [_row(OLD, A)])
        self.assertEqual((rc, notice.ids_in(body)), (0, {OLD}))
        self.assertEqual(self._main(empty, prev, [_row(OLD, A, scope_status="superseded")]), (0, ""))
        judged = {"supersede_review": [], "per_row": [{"raw_signal_id": "r1"}]}
        self.assertEqual(self._main(judged, prev, [_row(OLD, A)]), (0, ""))
        waiting = {"supersede_review": [], "per_row": [{"raw_signal_id": "r1", "supersede_waiting": "new_untranslated"}]}
        self.assertEqual(notice.ids_in(self._main(waiting, prev, [_row(OLD, A)])[1]), {OLD})

    def test_failed_lookup_leaves_the_issue_alone(self):
        self.assertEqual(self._main({"per_row": []}, f"<!-- supersede-ids: {OLD} -->", None), (2, None))
        self.assertEqual(self._main({"lookup_failed": 1}, "", []), (2, None))

    def test_schedule_runs_the_notice(self):
        text = WF.read_text(encoding="utf-8")
        step = text.split("- name: 숨김 후보 알림", 1)[1].split("\n      - name:", 1)[0]
        self.assertIn("github.event_name == 'schedule'", step)
        self.assertIn("findings_supersede_notice.py --report wl_body_followup_report.json", step)


if __name__ == "__main__":
    unittest.main()
