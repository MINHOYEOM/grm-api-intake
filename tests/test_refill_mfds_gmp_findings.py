"""[2026-12-28] 식약처 실사 다시 채우기 — 옛 지적의 번호·국문·상태가 그대로인가. 네트워크·DB 없음."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import findings_extractors as fe  # noqa: E402
import grm_findings as gf  # noqa: E402
import raw_update  # noqa: E402
import recollect_mfds_gmp_attachment as recollect  # noqa: E402
import refill_mfds_gmp_findings as tool  # noqa: E402

DAY = date(2026, 12, 28)
DOC = "gmpinspect-TEST"


def line(n, summary="", area="제조", sev="기타"):
    return {"area": area, "severity": sev, "legal_basis": f"[별표 1] 제{n}.1호",
            "summary": summary or f"{n}번째 기록서 작성 절차를 마련할 것", "followup": "보완완료"}


def hidden(n):
    """요약 칸이 가린 표시뿐이고 조항 글이 길어, 이미 지적으로 공개된 모양의 줄."""
    return {**line(n, "****", area="시험실"), "legal_basis": f"의약품 제조소 작업장 공기조화장치 운영 세부지침 제{n}항"}


def payload(rows, excerpt="", text="결과서 본문"):
    raw = {"download_url": "https://nedrug.mfds.go.kr/x", "attachment_text": text,
           "attachment_deficiency_assessment": "present", "attachment_deficiency_excerpt": excerpt}
    return {**raw, "gmp_deficiencies": rows} if rows else raw


def stored(rows, excerpt="", day="2026-03-02"):
    raw = payload(rows, excerpt)
    return {"schema_version": gf.RAW_SIGNAL_SCHEMA_VERSION, "raw_signal_id": "rawsig-1", "source": "MFDS",
            "source_kind": "gmp-inspection", "document_id": DOC, "published_date": day, "title": "실사 결과",
            "raw_json": json.dumps(raw, ensure_ascii=False), "raw_sha256": "a" * 64, "row_json": "{}", "extraction_status": "ok"}


def live_of(row):
    """그 원문으로 이미 저장된 지적. 국문은 번역 세션이 채운 것처럼 둔다. 지금 추출기는 가린 줄을 내지 않지만
    운영에는 예전에 실린 그런 지적이 남아 있으므로 여기서도 있는 것으로 친다."""
    rows = json.loads(row["raw_json"]).get("gmp_deficiencies") or []
    made = {f["finding_id"]: f for f in fe.findings_from_raw_signal(row)}
    masked = [gf.finding_from_raw_signal(row, finding_text=fe._gmp_table_text(x), ordinal=fe.gmp_row_ordinal(x, n), evidence_level="A")
              for n, x in enumerate(rows, 1) if tool.masked_only(x) and len(x["legal_basis"]) > 20]
    order = {fe._gmp_table_text(x): n for n, x in enumerate(rows)}
    every = sorted([*made.values(), *(f for f in masked if f["finding_id"] not in made)], key=lambda f: order.get(f["finding_text"], 0))
    return [{**f, "scope_status": "ok", "review_status": "accepted", "finding_text_ko": f"국문 {i}"} for i, f in enumerate(every)]


def plan(old, new, live=None, *, day="2026-03-02", excerpt="", **kw):
    row = stored(old, excerpt, day)
    return tool.plan_document(row, payload(new, excerpt), live_of(row) if live is None else live, today=DAY, **kw)


def ids(findings):
    return [f["finding_id"] for f in findings]


class PlanTest(unittest.TestCase):
    def after(self, row, p):
        return ids(fe.findings_from_raw_signal({**row, "raw_json": json.dumps(p["raw"], ensure_ascii=False)}))

    def test_rows_found_in_front_do_not_move_the_old_numbers(self):
        old, new = [line(5), line(6)], [line(1), line(2), line(5), line(6)]
        row = stored(old)
        by_place = ids(fe.findings_from_raw_signal({**row, "raw_json": json.dumps(payload(new))}))
        self.assertFalse(set(ids(live_of(row))) & set(by_place))          # 자리대로 매기면 옛 번호가 모두 바뀐다
        p = plan(old, new)
        self.assertEqual((p["why"], p["kept"], len(p["insert"])), ([], 2, 2))
        self.assertEqual([r["ordinal"] for r in p["raw"]["gmp_deficiencies"]], [3, 4, 1, 2])
        self.assertEqual([r["summary"] for r in p["raw"]["gmp_deficiencies"]], [r["summary"] for r in new])
        self.assertEqual(set(self.after(row, p)), set(ids(live_of(row)) + ids(p["insert"])))

    def test_rows_added_at_the_end_need_no_mark(self):
        p = plan([line(1)], [line(1), line(2)])
        self.assertEqual((p["why"], len(p["insert"])), ([], 1))
        self.assertEqual(p["raw"]["gmp_deficiencies"], [line(1), line(2)])

    def test_second_run_adds_nothing(self):
        old, new = [line(5)], [line(1), {**line(3), "summary": ""}, line(5)]
        row = stored(old)
        p = plan(old, new)
        live = live_of(row) + [{**f, "scope_status": "ok"} for f in p["insert"]]
        again = {**row, "raw_json": json.dumps(p["raw"], ensure_ascii=False)}
        for fresh in (p["raw"], payload(new)):
            q = tool.plan_document(again, fresh, live, today=DAY)
            self.assertEqual((q["todo"], q["raw"]), (False, p["raw"]))

    def test_split_finding_keeps_its_number(self):
        head, whole = line(2, "원자재 시험성적서를"), line(2, "원자재 시험성적서를 확인한 기록을 남길 것")
        kept = plan([line(1), head], [line(1), whole, line(3)])
        self.assertEqual((kept["why"], kept["grown"], len(kept["insert"]), kept["kept"]), ([], [], 1, 2))
        p = plan([line(1), head], [line(1), whole, line(3)], fill=True)
        self.assertEqual((p["why"], len(p["insert"]), p["kept"]), ([], 1, 1))
        item, old = p["grown"][0], live_of(stored([line(1), head]))[1]
        self.assertEqual((item["finding_id"], item["finding_text_old_md5"]), (old["finding_id"], tool.split.md5(old["finding_text"])))
        self.assertEqual(item["finding_text"], fe._gmp_table_text(whole))
        moved = plan([line(1), head], [line(8), line(1), whole], fill=True)             # 앞에 새 줄이 끼어도 순번은 2 그대로
        self.assertEqual([r["ordinal"] for r in moved["raw"]["gmp_deficiencies"]], [3, 1, 2])
        # 글을 바꾼 뒤 다시 돌려도 그 지적을 새로 넣지 않는다
        row = {**stored([line(1), head]), "raw_json": json.dumps(p["raw"], ensure_ascii=False)}
        live = [live_of(stored([line(1), head]))[0], {**old, "finding_text": item["finding_text"]},
                *({**f, "scope_status": "ok"} for f in p["insert"])]
        self.assertFalse(tool.plan_document(row, p["raw"], live, today=DAY)["todo"])

    def test_hidden_or_rejected_old_row_is_not_brought_back(self):
        old = [line(1), line(2)]
        live = live_of(stored(old))
        live[0]["scope_status"], live[1]["review_status"] = "not_finding", "rejected"
        p = plan(old, [line(1), line(2), line(3)], live)
        self.assertEqual((p["why"], [f["finding_text"] for f in p["insert"]]), ([], [fe._gmp_table_text(line(3))]))

    def test_old_row_that_is_no_longer_read_stays(self):
        gone, masked = line(1, "작업소 출입 통제 기준이 없음"), hidden(2)
        old, new = [gone, masked, line(3)], [line(3), line(4, "세척 밸리데이션 결과를 보완할 것", area="시설장비", sev="중요")]
        row = stored(old)
        p = plan(old, new)
        live = live_of(row)
        self.assertEqual((p["why"], p["hide"], p["kept"], len(p["insert"])), ([], [], 3, 1))
        self.assertEqual(p["absent"], ids(live[:2]))
        self.assertEqual(p["raw"]["gmp_deficiencies"][2:], [{**gone, "ordinal": 1}, {**masked, "ordinal": 2}])
        self.assertEqual(set(self.after(row, p)), set(ids([live[0], live[2]]) + ids(p["insert"])))      # 가린 줄은 추출기가 내지 않는다
        again = tool.plan_document({**row, "raw_json": json.dumps(p["raw"])}, payload(new),
                                   live + [{**f, "scope_status": "ok"} for f in p["insert"]], today=DAY)
        self.assertEqual((again["todo"], again["raw"], again["absent"]), (False, p["raw"], p["absent"]))

    def test_table_that_comes_back_empty_keeps_everything(self):
        old = [line(1), line(2)]
        p = plan(old, [])
        self.assertEqual((p["todo"], p["absent"]), (False, ids(live_of(stored(old)))))
        self.assertEqual([r["summary"] for r in p["raw"]["gmp_deficiencies"]], [r["summary"] for r in old])

    def test_old_row_read_differently_is_not_doubled(self):
        p = plan([line(1, "원자재 시험성적서를 확인한 기록을 남길 것")], [line(1, "원자재 시험 성적서 확인한 기록을 남길 것임")])
        self.assertIn("닮은 새 줄 1개", p["why"][0])

    def test_blank_area_or_severity_filled_later_keeps_the_number(self):
        old = [line(1), line(2, area="", sev=""), line(3, area="")]
        new = [line(1), line(2, area="제조", sev="중요"), line(3, area="시험실")]
        live = live_of(stored(old))
        # 기본은 저장된 글을 둔다 — 원문의 줄도 옛 줄이라 다시 뽑아도 같은 번호만 나온다
        kept = plan(old, [line(9)] + new)
        self.assertEqual((kept["why"], kept["grown"], len(kept["insert"]), kept["text_kept"]), ([], [], 1, ids(live)[1:]))
        self.assertEqual(kept["raw"]["gmp_deficiencies"][1:], [{**r, "ordinal": n} for n, r in enumerate(old, 1)])
        self.assertLessEqual(set(ids(live)), set(self.after(stored(old), kept)))
        p = plan(old, new, fill=True)
        self.assertEqual((p["why"], p["insert"], p["absent"]), ([], [], []))
        self.assertEqual([(g["finding_id"], g["finding_text"]) for g in p["grown"]],
                         [(live[i]["finding_id"], fe._gmp_table_text(new[i])) for i in (1, 2)])
        other = {**new[1], "area": "포장표시"}                       # 줄 없이 글만 아는 지적은 분야가 달라도 문장으로 찾는다
        self.assertEqual(fe.carry_gmp_ordinals([(7, fe._gmp_table_text(new[1]), {})], [line(9), other])[0][1]["ordinal"], 7)
        # 앞에 새 줄이 끼는 일과 겹쳐도 순번은 그대로다. 줄 없이 글만 아는 옛 지적도 마찬가지다
        self.assertEqual([r["ordinal"] for r in plan(old, [line(9)] + new)["raw"]["gmp_deficiencies"]], [4, 1, 2, 3])
        self.assertEqual([r["ordinal"] for r in plan(old, [line(9)] + new, fill=True)["raw"]["gmp_deficiencies"]], [4, 1, 2, 3])
        text = fe._gmp_table_text(old[1])
        self.assertEqual(fe.carry_gmp_ordinals([(7, text, {})], [line(9), new[1]])[0][1]["ordinal"], 7)

    def test_joined_words_keep_the_number(self):
        old, new = [line(1, "세척 밸 리데이션 결과를 검 토할 것"), line(2)], [line(9), line(1, "세척 밸리데이션 결과를 검토할 것"), line(2)]
        p = plan(old, new)
        first = live_of(stored(old))[0]
        self.assertEqual((p["why"], len(p["insert"]), p["absent"]), ([], 1, []))
        self.assertEqual((p["grown"], p["kept"]), ([], 2))
        self.assertEqual(p["raw"]["gmp_deficiencies"][1], {**old[0], "ordinal": 1})
        self.assertIn(first["finding_id"], self.after(stored(old), p))
        # 원문에 줄이 없고 글만 저장된 지적도 저장된 글 그대로다
        only_text = plan([], new, live_of(stored(old)))
        self.assertEqual((only_text["why"], only_text["grown"], len(only_text["insert"])), ([], [], 1))
        self.assertEqual(only_text["raw"]["gmp_deficiencies"][1]["summary"], old[0]["summary"])
        # 빈 분야가 함께 채워지면 분야만 바꾸고 문장의 표기는 저장된 그대로 둔다
        q = plan([{**old[0], "area": ""}, line(2)], new, fill=True)
        self.assertEqual([g["finding_text"] for g in q["grown"]], [fe._gmp_table_text(old[0])])
        self.assertEqual([r["ordinal"] for r in p["raw"]["gmp_deficiencies"]], [3, 1, 2])
        self.assertEqual(fe.carry_gmp_ordinals([(7, first["finding_text"], {})], new)[0][1]["ordinal"], 7)

    def test_broken_symbols_keep_the_number(self):
        old, new = [line(1, "제조 기록 1차 점검을 할 것")], [line(9), line(1, "제조 기록(1차) 점검을 할 것")]
        p = plan(old, new)
        self.assertEqual((p["why"], len(p["insert"]), p["absent"], p["kept"]), ([], 1, [], 1))
        self.assertEqual(p["raw"]["gmp_deficiencies"][1], {**old[0], "ordinal": 1})

    def test_document_with_findings_but_no_rows_is_seeded(self):
        old = [line(1, "제조 기록 1차 점검을 할 것", area=""), line(2)]
        live, new = live_of(stored(old)), [line(1, "제조 기록(1차) 점검을 할 것"), line(2)]
        empty = stored([])
        self.assertEqual(len(set(self.after(empty, {"raw": payload(new)})) - set(ids(live))), 1)     # 그냥 다시 뽑으면 새 번호가 생긴다
        p = plan([], new, live)
        self.assertEqual((p["why"], p["insert"], p["seed"], p["todo"]), ([], [], True, True))
        self.assertEqual(self.after(empty, p), ids(live))
        store = FakeStore(empty, live)
        rep = RunTest().go(store, new)
        self.assertEqual((rep["written"], rep["new_rows"], store.shown()), (1, 0, set(ids(live))))
        self.assertEqual(json.loads(store.row["raw_json"])["gmp_deficiencies"], p["raw"]["gmp_deficiencies"])
        # 공개된 글을 줄로 되살리지 못하면 쓰지 않는다
        with mock.patch.object(tool, "_cells", return_value={}):
            self.assertIn("저장된 글을 줄로 되살리지 못함", plan([], new, live)["why"])

    def test_row_stored_one_cell_off_is_the_same_finding(self):
        good = line(1, "세척 기록을 남기지 않음")
        shifted = {"area": good["severity"], "severity": good["legal_basis"], "legal_basis": good["summary"], "summary": "보완 완료"}
        p = plan([shifted, line(2)], [good, line(2), line(3)])
        self.assertEqual((p["why"], len(p["insert"]), p["absent"], p["kept"]), ([], 1, [], 2))
        self.assertEqual({k: v for k, v in p["raw"]["gmp_deficiencies"][0].items() if k != "ordinal"}, shifted)

    def test_last_check_stops_a_finding_that_is_already_shown(self):
        old = [line(1, "세척 기록을 남기지 않음"), line(2)]
        live = live_of(stored(old))
        with mock.patch.object(tool, "_alike", return_value=False):          # 앞의 확인이 놓쳐도
            for said in ("세척 기록을 남기지 않음", "세척기록을 남기지 않음."):
                # 짝이 둘이라 물려주지 못하는 줄: 같은 글을 다른 조항으로 읽었다
                other = {**line(1, said), "legal_basis": "다른 조항 제9.9호"}
                got = tool.repeats([{"finding_id": "n", "finding_text": fe._gmp_table_text(other)}],
                                   {fe._gmp_table_text(other): other}, live)
                self.assertEqual(got, [("n", live[0]["finding_id"])])
            long = {**line(1), "summary": live[0]["finding_text"] + " 그리고 더"}
            self.assertTrue(tool.repeats([{"finding_id": "n", "finding_text": fe._gmp_table_text(long)}], {}, live))
            with mock.patch.object(tool, "repeats", return_value=[("a", "b")]):
                self.assertTrue(any("겹치는 새 줄" in w for w in plan(old, old + [line(3)])["why"]))
        self.assertEqual(plan(old, old + [line(3)])["why"], [])

    def test_old_row_that_was_never_a_finding_is_not_revived(self):
        old = [line(1), line(2)]
        p = plan(old, [line(2), line(3)], live_of(stored(old))[1:])
        self.assertEqual((p["why"], [f["finding_text"] for f in p["insert"]]), ([], [fe._gmp_table_text(line(3))]))

    def test_hidden_row_keeps_its_old_words(self):
        old, new = [line(1, "원자재 입고 검 토 기록을 남길 것"), line(2)], [line(9), line(1, "원자재 입고 검토 기록을 남길 것", sev="중요"), line(2), line(3)]
        live = live_of(stored(old))
        live[0]["review_status"] = "rejected"
        p = plan(old, new, live, fill=True)
        self.assertEqual((p["why"], p["grown"], len(p["insert"])), ([], [], 2))
        self.assertEqual(p["raw"]["gmp_deficiencies"][1], {**old[0], "ordinal": 1})
        self.assertIn(live[0]["finding_id"], self.after(stored(old), p))
        again = tool.plan_document({**stored(old), "raw_json": json.dumps(p["raw"])}, payload(new),
                                   live + [{**f, "scope_status": "ok"} for f in p["insert"]], today=DAY)
        self.assertEqual((again["todo"], again["raw"]), (False, p["raw"]))

    def test_stored_finding_the_extractor_now_drops_stays(self):
        # 짧은 진짜 지적을 추출기가 서식으로 보고 버려도, 저장된 지적은 숨기지도 글을 바꾸지도 않는다
        old = [line(1), line(2, "차압 관리 미흡")]
        row = stored(old)
        live = live_of(row)
        self.assertEqual(len(live), 2)
        with mock.patch.object(fe, "_gmp_row_is_boilerplate", side_effect=lambda t, _s: "차압" in t):
            self.assertEqual(len(live_of(row)), 1)
            p = plan(old, [line(9)] + old, live)
        self.assertEqual((p["why"], p["hide"], p["absent"], p["grown"], p["kept"], len(p["insert"])), ([], [], [], [], 2, 1))
        self.assertEqual(p["raw"]["gmp_deficiencies"][2], {**old[1], "ordinal": 2})
        self.assertIn(live[1]["finding_id"], self.after(row, p))      # 추출기가 고쳐지면 같은 번호로 다시 나온다

    def test_same_sentence_is_split_by_basis_then_order(self):
        said = "기록서 작성 절차를 마련할 것"
        old = [line(1, said, area=""), line(2, said, area="")]
        new = [line(2, said, area="시험실"), line(1, said), line(2, said, area="원자재")]
        p = plan(old, new)
        self.assertEqual([r["ordinal"] for r in p["raw"]["gmp_deficiencies"]], [2, 1, 3])
        self.assertEqual((len(p["insert"]), p["same_sentence"]), (1, 3))

    def test_masked_rows_never_trade_places(self):
        old, new = [hidden(1), hidden(2)], [hidden(2), hidden(3)]
        self.assertEqual(len(live_of(stored(old))), 2)
        p = plan(old, new)
        self.assertEqual((p["grown"], p["insert"], p["absent"]), ([], [], ids(live_of(stored(old))[:1])))

    def test_same_text_twice_is_one_finding(self):
        p = plan([line(1)], [line(1), line(2), line(2)])
        self.assertEqual((p["why"], len(p["insert"])), ([], 1))

    def test_masked_rows_are_not_inserted_and_short_ones_are(self):
        p = plan([line(1)], [line(1), line(2, "**** ****"), {**line(3, "- - -"), "legal_basis": "의약품 제조 및 품질관리에 관한 규정"}, line(4, "차압 관리 미흡", area="")])
        self.assertEqual([f["finding_text"][-8:] for f in p["insert"]], ["차압 관리 미흡"])
        self.assertEqual(p["masked"], 2)

    def test_mail_window_and_documents_of_other_tables_stop(self):
        self.assertIn("알림 창", plan([line(1)], [line(1), line(2)], day="2026-12-20")["why"][0])
        self.assertIn("표가 맡은 문서", plan([line(1)], [line(1), line(2)], spec_ids={DOC})["why"][0])
        self.assertIn("gmpinspect-1PlUwpGnmZ6", tool.spec_documents())

    def test_unreadable_signal_is_not_taken_as_nothing_to_do(self):
        row = {**stored([line(1)]), "raw_sha256": ""}
        self.assertTrue(tool.plan_document(row, payload([line(1), line(2)]), [], today=DAY)["why"])


BLOB = ("평가 결과: 지적(보완)사항(Deficiencies) 있음 분야1) 구분2) 근거 법령 지적(보완)사항 요약3) 비고 제조 기타 [별표 1] 제1.1호 "
        "1번째 기록서 작성 절차를 - 2 - 마련할 것 보완완료 1) GMP 감시 분야(6개): 품질경영, 시설장비, 제조, 시험실, 원자재, 포장표시 "
        "2) PIC/S 정의에 따라 중대, 중요, 기타로 작성 기타 [별표 1] 제2.1호 2번째 기록서 작성 절차를 마련할 것 보완완료 의약품안전관리과")


class BlobTest(unittest.TestCase):
    def test_blob_is_hidden_when_every_word_is_in_the_new_rows(self):
        p = plan([], [line(1), line(2)], excerpt=BLOB)
        self.assertEqual((p["why"], len(p["insert"]), len(p["hide"]), p["kept"]), ([], 2, 1, 0))

    def test_blob_with_a_row_the_table_missed_stops(self):
        p = plan([], [line(1), line(2)], excerpt=BLOB + " 시험실 기타 [별표 1] 제7.1호 시험 기록의 점검 주기를 정할 것")
        self.assertIn("뭉친 글에만 있는 내용", p["why"][0])
        self.assertIn("뭉친 글에만 있는 내용", plan([], [line(1)], excerpt=BLOB)["why"][0])

    def test_blob_hidden_by_a_person_stops(self):
        live = [{**live_of(stored([], BLOB))[0], "scope_status": "not_finding"}]
        self.assertIn("사람이 숨긴", plan([], [line(1), line(2)], live, excerpt=BLOB)["why"][0])

    def test_nothing_new_never_hides_the_blob(self):
        self.assertFalse(plan([], [line(1, "****")], excerpt=BLOB)["todo"])


class FakeStore:
    def __init__(self, row, live, broken=False):
        self.row, self.table, self.broken, self.log = row, {f["finding_id"]: f for f in live}, broken, []
        self.has_watcher = True

    def rows(self, doc_ids):
        return {"TEST": self.row}

    def watched(self, row):
        self.log.append("watched")
        return self.has_watcher

    def findings(self, rid):
        return [dict(f) for f in self.table.values()]

    def by_id(self, wanted):
        return {i: dict(self.table[i]) for i in wanted if i in self.table}

    def replace_raw(self, row, raw):
        self.log.append("raw")
        self.row = {**row, "raw_json": json.dumps(raw, ensure_ascii=False)}

    def insert(self, rows):
        self.log.append("insert")
        for i, f in enumerate(rows):
            self.table[f["finding_id"]] = {**f, "scope_status": "excluded" if self.broken and i == 0 else "ok"}

    def supersede(self, items):
        self.log.append("supersede")
        for it in items:
            self.table[it["finding_id"]]["scope_status"] = "superseded"

    def unsupersede(self, wanted):
        for i in wanted:
            self.table[i]["scope_status"] = "ok"

    def exclude(self, items):
        for it in items:
            self.table[it["finding_id"]]["scope_status"] = "not_finding"
            self.why = {**getattr(self, "why", {}), it["finding_id"]: it["reason"]}

    def unexclude(self, wanted):
        self.log.append("unexclude")
        for i in wanted:
            self.table[i]["scope_status"] = "ok"

    def excluded_by(self, rid, reason):
        return {i for i, why in getattr(self, "why", {}).items() if why == reason}

    def shown(self):
        return {i for i, f in self.table.items() if tool.split.is_public(f)}


class RunTest(unittest.TestCase):
    def go(self, store, new, mode="apply", **kw):
        attachment = SimpleNamespace(text="결과서 본문", covered_words=0, deficiency="present", status="ok")
        with mock.patch.object(recollect.g, "attachment_payload_fields", return_value={
                k: v for k, v in payload(new, BLOB).items() if k != "download_url"}), \
                mock.patch.object(recollect.g, "attachment_manual_review", return_value=False):
            return tool.run(["TEST"], store, lambda _doc: attachment, mode=mode, today=DAY, **kw)

    def test_preview_writes_nothing(self):
        row = stored([line(5)], BLOB)
        store = FakeStore(row, live_of(row))
        rep = self.go(store, [line(1), line(5)], "preview")
        self.assertEqual((rep["new_rows"], rep["items"][0]["outcome"], store.log), (1, "넣을 예정", []))

    def test_apply_keeps_old_rows_then_rollback(self):
        row = stored([line(5)], BLOB)
        store = FakeStore(row, live_of(row))
        before = {i: dict(f) for i, f in store.table.items()}
        rep = self.go(store, [line(1), line(5)])
        self.assertEqual((rep["written"], rep["failed"], len(store.shown())), (1, 0, 2))
        self.assertEqual({i: store.table[i] for i in before}, before)
        self.assertEqual(self.go(store, [line(1), line(5)])["items"][0]["outcome"], "그대로")
        tool.rollback(rep, store)
        self.assertEqual(store.shown(), set(before))

    def test_rollback_reads_only_the_bundle(self):
        row = stored([], BLOB)
        store = FakeStore(row, live_of(row))
        blob = store.shown()
        new = [line(1), line(2)]
        p = plan([], new, excerpt=BLOB)
        bundle = {"TEST": {"insert": ids(p["insert"]), "hide": p["hide"]}}
        self.assertEqual(self.go(store, new, expect=bundle)["written"], 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "b.json"
            path.write_text(json.dumps(bundle), encoding="utf-8")
            args = ["--mode", "rollback", "--supabase-url", "https://x.supabase.co", "--service-role-key", "k", "--expect-path", str(path)]
            with mock.patch.object(tool, "Store", return_value=store):
                self.assertEqual(tool.main(args), 2)                                   # 문서를 대야 한다
                self.assertEqual(tool.main([*args, "--ids", "OTHERDOC001"]), 2)        # 묶음에 없는 문서
                self.assertNotEqual(store.shown(), blob)
                self.assertEqual(tool.main([*args, "--ids", "TEST"]), 0)
        self.assertEqual(store.shown(), blob)
        # 되돌린 뒤 다시 넣으면 같은 번호가 다시 보인다. 미리보기는 쓰지 않는다
        self.assertEqual((self.go(store, new, "preview", expect=bundle)["items"][0]["outcome"], store.shown()), ("다시 보일 예정", blob))
        self.assertEqual(self.go(store, new, expect=bundle)["items"][0]["outcome"], "다시 보임")
        self.assertEqual(store.shown(), set(bundle["TEST"]["insert"]))
        self.assertEqual(self.go(store, new, expect=bundle)["items"][0]["outcome"], "그대로")
        # 사람이 숨긴 줄은 다시 보이지 않는다
        store.exclude([{"finding_id": i, "reason": "사람"} for i in bundle["TEST"]["insert"]])
        self.go(store, new, expect=bundle)
        self.assertEqual(store.shown(), set())

    def test_only_the_approved_bundle_is_written(self):
        row = stored([line(5)], BLOB)
        store = FakeStore(row, live_of(row))
        new, seen = [line(1), line(5)], store.shown()
        want = {"TEST": {"insert": ids(plan([line(5)], new)["insert"]), "hide": []}}
        for bad in ({}, {"TEST": {"insert": [], "hide": []}}, {"TEST": {**want["TEST"], "hide": ["x"]}}):
            rep = self.go(store, new, expect=bad)
            self.assertEqual((rep["written"], rep["items"][0]["why"], store.shown()), (0, ["승인받은 묶음과 다름"], seen))
        self.assertEqual(self.go(store, new, expect=want)["written"], 1)

    def test_blob_swap_and_rollback(self):
        row = stored([], BLOB)
        store = FakeStore(row, live_of(row))
        blob = store.shown()
        rep = self.go(store, [line(1), line(2)])
        self.assertEqual((rep["written"], len(store.shown()), store.shown() & blob), (1, 2, set()))
        self.assertEqual(self.go(store, [line(1), line(2)])["items"][0]["outcome"], "그대로")
        self.assertEqual(tool.rollback(rep, store), {"mode": "rollback", "documents": 1, "restored": 1, "hidden": 2})
        self.assertEqual(store.shown(), blob)

    def test_blob_stays_when_a_new_row_is_not_public(self):
        row = stored([], BLOB)
        store = FakeStore(row, live_of(row), broken=True)
        blob = store.shown()
        rep = self.go(store, [line(1), line(2)])
        self.assertEqual((rep["failed"], store.shown()), (1, blob))


class ChosenTextTest(unittest.TestCase):
    """끊긴 문장 바로잡기: 묶음에 적힌 지적만 번호를 지키며 글을 바꿀 목록에 올린다."""
    OLD = [line(1), line(2, "원자재 시험성적서를"), line(3, "보관소 온도분포")]
    NEW = [line(8), line(1), line(2, "원자재 시험성적서를 확인한 기록을 남길 것"), line(3, "보관소 온도분포 시험을 다시 할 것")]

    def setUp(self):
        self.row = stored(self.OLD)
        self.live = live_of(self.row)
        self.fid, self.text = self.live[1]["finding_id"], fe._gmp_table_text(self.NEW[2])
        self.swapped = [{**f, "finding_text": self.text} if f["finding_id"] == self.fid else f for f in self.live]

    def test_only_the_chosen_finding_changes(self):
        p = plan(self.OLD, self.NEW, fill={self.fid})
        self.assertEqual((p["why"], ids(p["grown"]), p["text_kept"], len(p["insert"])), ([], [self.fid], [self.live[2]["finding_id"]], 1))

    def test_running_again_before_or_after_the_text_is_swapped(self):
        p = plan(self.OLD, self.NEW, fill={self.fid})
        row = {**self.row, "raw_json": json.dumps(p["raw"], ensure_ascii=False)}
        added = [{**f, "scope_status": "ok"} for f in p["insert"]]
        for live, waiting in ((self.live, [self.fid]), (self.swapped, [])):
            q = tool.plan_document(row, payload(self.NEW), live + added, today=DAY, fill={self.fid})
            self.assertEqual((q["todo"], q["insert"], q["absent"], q["text_waiting"], q["raw"]), (False, [], [], waiting, p["raw"]))
            self.assertEqual([(g["finding_id"], g["finding_text"]) for g in q["grown"]], [(i, self.text) for i in waiting])

        q = tool.plan_document(row, payload(self.NEW), self.live, today=DAY, fill={self.fid})      # 새 줄까지 아직 안 들어간 때
        self.assertEqual((q["why"], ids(q["insert"]), ids(q["grown"])), ([], ids(p["insert"]), [self.fid]))
        self.live[1]["scope_status"] = "not_finding"                                               # 그사이 사람이 숨겼으면 글을 바꾸지 않는다
        self.assertEqual(tool.plan_document(row, payload(self.NEW), self.live, today=DAY, fill={self.fid})["grown"], [])

    def test_text_swapped_first(self):
        p, q = plan(self.OLD, self.NEW, fill={self.fid}), plan(self.OLD, self.NEW, self.swapped, fill={self.fid})
        self.assertEqual((q["why"], q["grown"], ids(q["insert"]), q["raw"]), ([], [], ids(p["insert"]), p["raw"]))

    def test_hidden_finding_is_not_reworded(self):
        self.live[1]["scope_status"] = "not_finding"
        self.assertEqual(plan(self.OLD, self.NEW, self.live, fill={self.fid})["grown"], [])

    def test_bundle_decides(self):
        first = ids(plan(self.OLD, self.NEW, fill={self.fid})["insert"])
        good = {"insert": first, "hide": [], "text": {self.fid: tool.split.md5(self.text)}}
        go = RunTest.go.__get__(self)
        for want, live, outcome, wrote in (
                (good, self.live, "넣음", 1), (good, self.swapped, "넣음", 0),
                ({**good, "text": {}}, self.live, "넣음", 0), ({**good, "text": {self.fid: "0" * 32}}, self.live, "막음", 0)):
            store = FakeStore(self.row, live)
            rep = go(store, self.NEW, expect={"TEST": want})
            self.assertEqual((rep["items"][0]["outcome"], len(rep["restore_items"])), (outcome, wrote))
            if wrote:       # 원문만 바뀐 상태에서 다시 돌려도 쓰지 않고, 남은 글을 다시 알려 준다
                store.log.clear()
                rep = go(store, self.NEW, expect={"TEST": want})
                self.assertEqual((rep["items"][0]["outcome"], len(rep["restore_items"]), store.log), ("글 바꾸기 남음", 1, []))

    def test_mail_window_stops_only_when_someone_watches_the_firm(self):
        recent = date.fromisoformat(str(self.row["published_date"])[:10]) + timedelta(days=5)
        for has, outcome in ((True, "막음"), (False, "넣을 예정")):
            store = FakeStore(self.row, self.live)
            store.has_watcher = has
            with mock.patch.object(tool.recollect, "plan_recollect", return_value={"kind": "update", "raw_json": payload(self.NEW)}):
                rep = tool.run(["TEST"], store, lambda d: None, mode="preview", today=recent)
            self.assertEqual((rep["items"][0]["outcome"], store.log), (outcome, ["watched"]))

    def test_watcher_lookup_matches_the_mail_service_and_fails_closed(self):
        store = tool.Store("https://x", "k")
        ok = {"people": ([{"user_id": "u", "firm_key": "별칭"}], ""), "alias": ({"별칭": "정본"}, "")}
        for change, keys, want in (({}, ["정본"], True), ({}, ["다른 업체"], False), ({}, [], True), ({"people": ([], "timeout")}, ["다른 업체"], True),
                                   ({"alias": ({}, "empty")}, ["다른 업체"], True)):
            got = {**ok, **change}
            with mock.patch.object(tool.watchlist, "fetch_all_watchlist", return_value=got["people"]), \
                    mock.patch.object(tool.watchlist, "fetch_firm_aliases", return_value=got["alias"]), \
                    mock.patch.object(store, "findings", return_value=[{"firm_key": k} for k in keys]):
                self.assertIs(store.watched({"raw_signal_id": "r"}), want)

    def test_prepared_texts_match_the_bundle(self):
        folder = Path(tool.__file__).parent / "docs" / "specs"
        bundle = json.loads((folder / "mfds_gmp_refill_1228.json").read_text(encoding="utf-8"))
        texts = json.loads((folder / "mfds_gmp_refill_text_1228.json").read_text(encoding="utf-8"))
        self.assertEqual({t["finding_id"]: tool.split.md5(t["finding_text"]) for t in texts},
                         {i: m for d in bundle.values() for i, m in (d.get("text") or {}).items()})
        self.assertEqual({(t["kind"], len(t["finding_text_old_md5"]), len(t["expected_ko_md5"])) for t in texts}, {("restore", 32, 32)})


class RepeatedReadTest(unittest.TestCase):
    """매일 수집과 재수집 도구가 순번을 지우거나 새 줄을 앞질러 넣지 않는가."""

    def test_recollect_carries_the_marks(self):
        first = recollect.g.attachment_payload_fields
        with mock.patch.object(recollect.g, "attachment_payload_fields",
                               return_value={"attachment_text": "결과서 본문", "gmp_deficiencies": [line(1), line(5)]}), \
                mock.patch.object(recollect.g, "attachment_manual_review", return_value=False):
            got = recollect.plan_recollect(stored([line(5)]), SimpleNamespace(text="결과서 본문", covered_words=0, deficiency="present"))
        self.assertIs(recollect.g.attachment_payload_fields, first)
        self.assertEqual([r["ordinal"] for r in got["raw_json"]["gmp_deficiencies"]], [2, 1])

    def test_daily_update_leaves_a_reread_table_alone(self):
        old = payload([{**line(1), "ordinal": 2}, {**line(5), "ordinal": 1}])
        d = raw_update.decide("MFDS", old, payload([line(1), line(5), line(6)]))
        self.assertEqual((d["kind"], d["observations_held"]), ("same", {"observations": [2, 3], "reason": "same_body"}))
        # 기관이 결과서를 고쳤으면(글이 다르면) 글만 새로 저장하고 표와 순번은 둔다
        d = raw_update.decide("MFDS", old, payload([line(1), line(5), line(6)], text="고친 결과서 본문"))
        self.assertEqual((d["kind"], d["merged"]["gmp_deficiencies"]), ("update", old["gmp_deficiencies"]))


class FileParserTest(unittest.TestCase):
    def test_reads_saved_file_without_asking_the_agency(self):
        g = recollect.g
        fetch = g._get_bytes
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "TEST.bin").write_bytes(b"not a document")
            parse = tool.file_parser(Path(folder))
            self.assertEqual(parse("TEST").bytes_downloaded, 14)
            self.assertEqual(parse("NONE").status, "download-fail")
        self.assertIs(g._get_bytes, fetch)


if __name__ == "__main__":
    unittest.main()
