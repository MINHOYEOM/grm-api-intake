"""findings 상세 칸 좁은 고침(이름만 가리기·비우기) — 거부해야 할 경우와 되돌릴 옛 값. 이름·원문은 모두 지어낸 것."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import findings_detail_edit as ed  # noqa: E402

NAME = "Zed Q. Placeholder"
EN = (f"Specifically, lot 24-117 was released on 3/14/2024 per 21 CFR 211.84(d). TO: {NAME}, Plant Manager "
      "FIRM NAME Example Works.")
KO = f"구체적으로, 로트 24-117 은 3/14/2024 에 출하되었다. 수신: {NAME}, 공장 관리자"
FORM = f"DISTRICT ADDRESS AND PHONE NUMBER TO: {NAME}, Owner FIRM NAME Example Works CITY, STATE"
HEAD = "Heading."


def _span(text, piece):
    a = text.index(piece)
    return [a, a + len(piece)]


def _mask_item(en=EN, ko=KO, spans=None, spans_ko=None, **over):
    spans = [_span(en, NAME)] if spans is None else spans
    spans_ko = [_span(ko, NAME)] if spans_ko is None else spans_ko
    it = {"op": "mask_names", "finding_id": "finding-1", "finding_text_md5": ed.md5_text(HEAD),
          "old_detail_md5": ed.md5_text(en), "old_detail_ko_md5": ed.md5_text(ko),
          "new_detail_md5": ed.md5_text(ed.mask(en, spans, "[name omitted]")),
          "new_detail_ko_md5": ed.md5_text(ed.mask(ko, spans_ko, "[이름 생략]")), "spans": spans, "spans_ko": spans_ko}
    return {**it, **over}


def _clear_item(en=FORM, ko="수신: 양식", **over):
    return {"op": "clear_detail", "finding_id": "finding-1", "finding_text_md5": ed.md5_text(HEAD),
            "old_detail_md5": ed.md5_text(en), "old_detail_ko_md5": ed.md5_text(ko), **over}


class _Db:
    """findings 한 행과 백업 표. log 는 요청 순서."""

    def __init__(self, en=EN, ko=KO, head=HEAD, backup_err="", drop_backup=False, patch_errs=(), save_on_error=False):
        self.row = {"finding_text": head, "detail_text": en, "detail_text_ko": ko}
        self.backup, self.log = [], []
        self.backup_err, self.drop_backup = backup_err, drop_backup
        self.patch_errs, self.save_on_error = list(patch_errs), save_on_error

    def send(self, verb, base, key, *, params=None, json_body=None, **_):
        self.log.append(verb)
        if verb == "get":
            return 200, [dict(self.row)], ""
        err = self.patch_errs.pop(0) if self.patch_errs else ""
        if not err or self.save_on_error:
            self.row.update(json_body)
        return (0, None, err) if err else (200, [dict(self.row)], "")

    def send_backup(self, verb, base, key, *, params=None, json_body=None, **_):
        self.log.append(f"backup_{verb}")
        if verb == "get":
            return 200, [dict(r) for r in self.backup], ""
        if self.backup_err:
            return 0, None, self.backup_err
        if not self.drop_backup:
            self.backup.extend(json_body)
        return 201, [], ""


class _Case(unittest.TestCase):
    def go(self, item, db=None, approved=("finding-1",), dry=False):
        db = db or _Db()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ed.time, "sleep"):
            p = Path(d, "a.json")
            p.write_text(json.dumps(item if isinstance(item, list) else [item], ensure_ascii=False), encoding="utf-8")
            return ed.run([p], "https://x", "k", set(approved), dry_run=dry, send=db.send,
                          send_backup=db.send_backup), db

    def assert_not_written(self, rep, db, outcome, why=""):
        self.assertEqual(rep[outcome], 1, rep)
        self.assertEqual(rep["succeeded"], 0)
        self.assertNotIn("patch", db.log)
        self.assertTrue(ed.failed(rep))
        self.assertIn(why, " ".join(rep["errors"]))
        self.assertNotIn(NAME, json.dumps(rep, ensure_ascii=False))


class MaskTest(_Case):
    def test_only_names_change_and_old_values_are_kept_first(self):
        rep, db = self.go(_mask_item())
        self.assertEqual((rep["succeeded"], rep["errors"]), (1, []))
        self.assertEqual(db.row["detail_text"], EN.replace(NAME, "[name omitted]"))
        self.assertEqual(db.row["detail_text_ko"], KO.replace(NAME, "[이름 생략]"))
        self.assertEqual({(b["column_name"], b["old_value"]) for b in db.backup},
                         {("detail_text", EN), ("detail_text_ko", KO)})
        self.assertEqual({(b["table_name"], b["row_key"], b["reason"]) for b in db.backup},
                         {("findings", "finding-1", "483 detail mask_names")})
        self.assertLess(db.log.index("backup_post"), db.log.index("patch"))
        self.assertFalse(ed.failed(rep))

    def test_second_run_only_reads(self):
        _rep, db = self.go(_mask_item())
        db.log.clear()
        rep, _ = self.go(_mask_item(), db)
        self.assertEqual((rep["unchanged"], db.log), (1, ["get"]))

    def test_old_batch_reapplied_is_masked_again_without_a_second_backup(self):
        _rep, db = self.go(_mask_item())
        db.row.update(detail_text=EN, detail_text_ko=KO)
        rep, _ = self.go(_mask_item(), db)
        self.assertEqual((rep["succeeded"], len(db.backup)), (1, 2))

    def test_untouched_korean_is_not_sent(self):
        ko = "구체적으로, 로트 24-117 은 출하되었다."
        rep, db = self.go(_mask_item(ko=ko, spans_ko=[]), _Db(ko=ko))
        self.assertEqual(rep["succeeded"], 1)
        self.assertEqual([b["column_name"] for b in db.backup], ["detail_text"])

    def test_changed_live_text_is_refused(self):
        for kw in ({"en": EN + " "}, {"ko": KO + "."}):
            with self.subTest(kw=list(kw)):
                rep, db = self.go(_mask_item(), _Db(**kw))
                self.assert_not_written(rep, db, "changed")
        rep, db = self.go(_mask_item(), _Db(head="Other."))
        self.assert_not_written(rep, db, "matched_zero")

    def test_result_must_match_the_approved_result(self):
        """위치가 한 글자만 밀려도, 다른 글자가 함께 바뀐 글의 지문이어도 거부."""
        a, b = _span(EN, NAME)
        good = _mask_item()
        rep, db = self.go({**good, "spans": [[a, b - 1]]})
        self.assert_not_written(rep, db, "refused", "new_md5_mismatch")
        other = EN.replace(NAME, "[name omitted]").replace("Plant", "plant")
        rep, db = self.go({**good, "new_detail_md5": ed.md5_text(other)})
        self.assert_not_written(rep, db, "refused", "new_md5_mismatch")

    def test_protected_text_inside_a_span_is_refused(self):
        for piece in ("3/14/2024", "24-117", "LOT24B", "25mg", "21 CFR 211.84(d)", "CFR", "Section 501", "[redacted]", "(b)(4)",
                      "March 3", "was released on time", "not reviewed", "of potency", "operators touched vials", "2024년", "제5조", "출하되었다."):
            with self.subTest(piece=piece):
                en = f"Zed Placeholder {piece} Works."
                rep, db = self.go(_mask_item(en=en, spans=[_span(en, piece)]), _Db(en=en))
                self.assert_not_written(rep, db, "refused", "detail_text: ")

    def test_protected_text_in_korean_span_is_refused(self):
        ko = "귀사는 시험하지 않았다. 수신"
        rep, db = self.go(_mask_item(ko=ko, spans_ko=[_span(ko, "시험하지 않았다.")]), _Db(ko=ko))
        self.assert_not_written(rep, db, "refused", "detail_text_ko: looks_like_prose")

    def test_names_broken_into_fragments_by_ocr_are_accepted(self):
        for piece in ("Zed Plac ehol der", "Z~d.plac:e Hol", "Mr s. Ze d Pla", "Wa11ace Zed"):
            self.assertEqual(ed.removed_problem(piece), "", piece)

    def test_bad_spans_are_refused_before_any_request(self):
        good = _mask_item()
        for spans, why in (([[0, 41]], "span_too_long"), ([[5, 9], [8, 12]], "overlap"), ([[9, 9]], "order"),
                           ([[-1, 4]], "order"), ([[0, True]], "integers"), ([[i * 3, i * 3 + 1] for i in range(9)], "many"),
                           ("x", "list")):
            with self.subTest(why=why):
                rep, db = self.go({**good, "spans": spans})
                self.assert_not_written(rep, db, "invalid", why)
                self.assertEqual(db.log, [])
        rep, db = self.go({**good, "spans": [], "spans_ko": []})
        self.assert_not_written(rep, db, "invalid", "no_spans")
        rep, db = self.go({**good, "spans": [[len(EN) - 3, len(EN) + 3]]})
        self.assert_not_written(rep, db, "refused", "out_of_range")

    def test_item_cannot_carry_text_or_miss_a_fingerprint(self):
        good = _mask_item()
        bad = [{**good, "detail_text": "x"}, {k: v for k, v in good.items() if k != "old_detail_ko_md5"},
               {**good, "old_detail_md5": "x"}, {**good, "op": "replace"}, {**good, "finding_id": "a,b"}]
        for it in bad:
            rep, db = self.go(it)
            self.assert_not_written(rep, db, "invalid")
        rep, _ = self.go([good, good])
        self.assertEqual((rep["succeeded"], rep["invalid"]), (1, 1))

    def test_no_write_without_a_confirmed_backup(self):
        for kw, why in (({"backup_err": "http_500"}, "backup POST"), ({"drop_backup": True}, "backup_not_saved"),
                        ({"backup_err": "timeout"}, "backup_not_saved")):
            with self.subTest(why=why, kw=kw):
                rep, db = self.go(_mask_item(), _Db(**kw))
                self.assert_not_written(rep, db, "errored", why)
                self.assertEqual(db.row["detail_text"], EN)

    def test_timeout_is_checked_by_reading_again(self):
        rep, db = self.go(_mask_item(), _Db(patch_errs=["timeout"], save_on_error=True))
        self.assertEqual((rep["succeeded"], db.log.count("patch")), (1, 1))
        rep, db = self.go(_mask_item(), _Db(patch_errs=["timeout"]))
        self.assertEqual((rep["succeeded"], db.log.count("patch")), (1, 2))
        rep, db = self.go(_mask_item(), _Db(patch_errs=["timeout", "timeout"]))
        self.assertEqual((rep["errored"], db.log.count("patch")), (1, 2))

    def test_saved_value_must_be_the_planned_one(self):
        db = _Db()
        real = db.send

        def odd(verb, *a, **kw):
            code, rows, err = real(verb, *a, **kw)
            return (code, [{**rows[0], "detail_text": "다른 값"}], err) if verb == "patch" else (code, rows, err)
        db.send = odd
        rep, _ = self.go(_mask_item(), db)
        self.assertEqual(rep["errored"], 1)

    def test_dry_run_plans_without_writing(self):
        rep, db = self.go(_mask_item(), dry=True)
        self.assertEqual((rep["planned"], db.log, db.backup), (1, ["get"], []))


class DiffTest(unittest.TestCase):
    def test_diff_finds_exactly_the_masked_places(self):
        m = "[name omitted]"
        self.assertEqual(ed.diff_spans(EN, EN.replace(NAME, m), m), [_span(EN, NAME)])
        self.assertEqual(ed.diff_spans(EN, EN, m), [])
        two = f"A {NAME} B {NAME}"
        spans = ed.diff_spans(two, two.replace(NAME, m), m)
        self.assertEqual(ed.mask(two, spans, m), two.replace(NAME, m))

    def test_any_other_difference_is_none(self):
        m = "[name omitted]"
        new = EN.replace(NAME, m)
        for bad in (new.replace("3/14/2024", "3/15/2024"), new + ".", "x" + new, EN.replace("lot", "Lot"),
                    EN + m):
            self.assertIsNone(ed.diff_spans(EN, bad, m), bad)
        self.assertIsNone(ed.diff_spans(new, new, m))


class ClearTest(_Case):
    def test_both_cells_are_cleared_and_kept_in_backup(self):
        rep, db = self.go(_clear_item(), _Db(FORM, "수신: 양식"))
        self.assertEqual(rep["succeeded"], 1, rep)
        self.assertEqual((db.row["detail_text"], db.row["detail_text_ko"], db.row["finding_text"]), (None, None, HEAD))
        self.assertEqual({b["old_value"] for b in db.backup}, {FORM, "수신: 양식"})
        rep, _ = self.go(_clear_item(), db)
        self.assertEqual(rep["unchanged"], 1)

    def test_not_on_the_approved_list_is_refused(self):
        rep, db = self.go(_clear_item(), _Db(FORM, "수신: 양식"), approved=("finding-2",))
        self.assert_not_written(rep, db, "invalid", "not_in_approved_list")
        self.assertEqual(db.log, [])

    def test_changed_live_text_is_refused(self):
        for db in (_Db(FORM + "x", "수신: 양식"), _Db(FORM, "그 사이 고친 글")):
            rep, db = self.go(_clear_item(), db)
            self.assert_not_written(rep, db, "changed")

    def test_text_with_a_finding_in_it_is_refused(self):
        for en in ("Your firm did not disinfect carts before moving them.",
                   FORM + " Your firm failed to clean the filling line and did not record who opened the door before use.",
                   "NAME AND TITLE 0123456789 " * 25 + "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda omicron sigma",
                   "X " * 500):
            with self.subTest(en=en[:30]):
                rep, db = self.go(_clear_item(en=en), _Db(en, "수신: 양식"))
                self.assert_not_written(rep, db, "refused", "has_finding_body")


class ClearExceptionTest(_Case):
    """짧아서 낱말 비율로 본문처럼 보이는 글은 두 칸 지문이 모두 맞을 때만 비운다."""

    EN = "[name omitted]"
    KO = "[이름 생략]"

    def _go(self, pinned_en, pinned_ko):
        db = _Db(self.EN, self.KO)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "a.json")
            p.write_text(json.dumps([_clear_item(en=self.EN, ko=self.KO)], ensure_ascii=False), encoding="utf-8")
            pins = {"finding-1": (ed.md5_text(pinned_en), ed.md5_text(pinned_ko))}
            return ed.run([p], "https://x", "k", {"finding-1"}, exceptions=pins, send=db.send,
                          send_backup=db.send_backup), db

    def test_refused_without_an_exception(self):
        rep, db = self.go(_clear_item(en=self.EN, ko=self.KO), _Db(self.EN, self.KO))
        self.assert_not_written(rep, db, "refused", "has_finding_body")

    def test_cleared_when_both_fingerprints_match(self):
        rep, db = self._go(self.EN, self.KO)
        self.assertEqual(rep["succeeded"], 1, rep)
        self.assertEqual((db.row["detail_text"], db.row["detail_text_ko"]), (None, None))

    def test_refused_when_either_fingerprint_differs(self):
        for pinned in ((self.EN + "x", self.KO), (self.EN, self.KO + "x")):
            with self.subTest(pinned=pinned):
                rep, db = self._go(*pinned)
                self.assert_not_written(rep, db, "refused", "has_finding_body")

    def test_committed_exceptions_carry_no_text_or_names(self):
        pins = ed.load_exceptions(str(ROOT / ed.EXCEPTIONS_PATH))
        rows = json.loads((ROOT / ed.EXCEPTIONS_PATH).read_text(encoding="utf-8"))
        self.assertEqual(len(pins), len(rows))
        for x in rows:
            self.assertNotRegex(x["reason"], "[A-Za-z]")
        items, _ = ed.load_items(sorted((ROOT / ed.DEFAULT_DIR).glob("*.json")))
        cleared = {i["finding_id"]: (i.get("old_detail_md5"), i.get("old_detail_ko_md5")) for i in items
                   if i["op"] == "clear_detail"}
        self.assertEqual({k: cleared.get(k) for k in pins}, pins)


class ClearMovedTest(_Case):
    """상세가 통째로 다른 글의 본문일 때는 그 글들이 공개돼 있고 낱말이 다 들어 있을 때만 비운다."""

    EN = "38. Your firm failed to clean the filling line and did not record who opened the door before use."
    KO = "38. 충전 라인을 세척하지 않았다."
    MOVED = {"finding_id": "finding-2", "finding_text": "Your firm failed to clean the filling line",
             "detail_text": "and did not record who opened the door before use.",
             "scope_status": "ok", "review_status": "unreviewed"}

    def _go(self, rows, pins=None, ids=("finding-2",), body=None):
        en = body or self.EN
        db = _Db(en, self.KO)
        own = db.send

        def send(verb, *a, params=None, **kw):
            if verb == "get" and params["finding_id"].startswith("in."):
                return 200, rows, ""
            return own(verb, *a, params=params, **kw)

        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "a.json")
            p.write_text(json.dumps([_clear_item(en=en, ko=self.KO)], ensure_ascii=False), encoding="utf-8")
            pins = {"finding-1": (ed.md5_text(en), ed.md5_text(self.KO))} if pins is None else pins
            return ed.run([p], "https://x", "k", {"finding-1"}, exceptions=pins, moved_to={"finding-1": list(ids)},
                          send=send, send_backup=db.send_backup), db

    def test_cleared_when_the_body_lives_in_public_findings(self):
        rep, db = self._go([self.MOVED])
        self.assertEqual(rep["succeeded"], 1, rep)
        self.assertEqual((db.row["detail_text"], db.row["detail_text_ko"]), (None, None))
        self.assertEqual({b["old_value"] for b in db.backup}, {self.EN, self.KO})

    def test_each_broken_condition_is_refused(self):
        cases = (([], "moved_to_missing"), ([{**self.MOVED, "scope_status": "fragment"}], "moved_to_not_public"),
                 ([{**self.MOVED, "review_status": "rejected"}], "moved_to_not_public"),
                 ([{**self.MOVED, "finding_text": "", "detail_text": None}], "moved_to_empty"),
                 ([{**self.MOVED, "detail_text": None}], "body_not_found_in_moved_to"))
        for rows, why in cases:
            with self.subTest(why=why):
                rep, db = self._go(rows)
                self.assert_not_written(rep, db, "refused", why)

    def test_pins_are_required_even_for_a_short_body(self):
        rep, db = self._go([self.MOVED], pins={}, body="TO: Owner")
        self.assert_not_written(rep, db, "refused", "moved_pins_differ")

    def test_moved_to_shape(self):
        row = {"finding_id": "finding-1", "detail_text_md5": "0" * 32, "detail_text_ko_md5": "0" * 32, "reason": "옮김"}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "e.json")
            p.write_text(json.dumps([{**row, "moved_to": ["finding-2"]}]), encoding="utf-8")
            self.assertEqual(ed.load_moved(str(p)), {"finding-1": ["finding-2"]})
            self.assertEqual(len(ed.load_exceptions(str(p))), 1)
            for bad in ([], "finding-2", ["finding-1"], ["finding-2", "finding-2"]):
                p.write_text(json.dumps([{**row, "moved_to": bad}]), encoding="utf-8")
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    ed.load_moved(str(p))


class RepoTest(unittest.TestCase):
    def test_superseded_items_are_named(self):
        old = {"finding_id": "finding-1", "detail_text": EN, "detail_text_ko": KO}
        self.assertEqual(ed.superseded([_mask_item()], [old]), [])
        self.assertEqual(ed.superseded([_mask_item()], [old, {**old, "detail_text_ko": "새 번역"}]), ["finding-1"])
        self.assertEqual(ed.superseded([_mask_item()], []), [])

    def test_committed_items_are_valid_and_not_superseded(self):
        items, errors = ed.load_items(sorted((ROOT / ed.DEFAULT_DIR).glob("*.json")))
        approved = ed.load_approved(str(ROOT / ed.APPROVED_PATH))
        self.assertEqual(errors, [])
        self.assertEqual({i["finding_id"]: w for i in items if (w := ed.validate_item(i, approved))}, {})
        self.assertEqual(len({i["finding_id"] for i in items}), len(items))
        if items:
            outbox, _ = ed.load_items(sorted((ROOT / ed.OUTBOX_DIR).glob("*.json")))
            self.assertEqual(ed.superseded(items, outbox), [], "새 번역이 들어온 글의 항목은 detail_edit 에서 지운다")

    def test_title_changes_are_followed_by_the_edit_items(self):
        # 표제를 바꾸는 배치가 들어오면 그 글의 항목은 옛 표제 지문에 남아 heading_changed_or_missing 으로 실패한다.
        items, _ = ed.load_items(sorted((ROOT / ed.DEFAULT_DIR).glob("*.json")))
        titles, _ = ed.load_items(sorted((ROOT / "translations" / "outbox").glob("*.json")))
        changes: dict[str, list[dict]] = {}
        for x in titles:
            if x.get("finding_text_old_md5"):
                changes.setdefault(x["finding_id"], []).append(x)
        stale = [i["finding_id"] for i in items if (seen := changes.get(i["finding_id"]))
                 and i["finding_text_md5"] in {x["finding_text_old_md5"] for x in seen}
                 and i["finding_text_md5"] != ed.md5_text(str(seen[-1]["finding_text"]))]
        self.assertEqual(stale, [], "표제를 바꾼 글은 detail_edit 의 finding_text_md5 를 새 표제로 고친다")

    def test_workflow_runs_edits_after_the_batches(self):
        wf = (ROOT / ".github" / "workflows" / "grm-findings-detail-apply.yml").read_text(encoding="utf-8")
        self.assertIn("- 'translations/detail_edit/**'", wf)
        self.assertLess(wf.rindex("python findings_detail_apply.py"), wf.index("python findings_detail_edit.py"))
        self.assertIn("if: ${{ !cancelled() }}", wf)


if __name__ == "__main__":
    unittest.main()
