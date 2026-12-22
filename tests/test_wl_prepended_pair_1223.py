"""앞에 문장이 붙은 지적 — 같은 지적으로 짝짓고, 새로 필요한 앞부분만 번역한다 (2026-12-23).

표본(`tests/fixtures/wl_prepended_1223/samples.json`)은 실제 서한이다: 공개 중인 영문·국문과, 본문 첫 문장을
되찾은 뒤 새로 뽑힌 영문. 공개 저장소라 사람 이름만 가짜로 바꿨다.
"""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import findings_translate as ft  # noqa: E402
import raw_body_followup as rbf  # noqa: E402
import raw_update  # noqa: E402
import wl_pair_restore  # noqa: E402

with open(os.path.join(_ROOT, "tests", "fixtures", "wl_prepended_1223", "samples.json"), encoding="utf-8") as _f:
    MID, CLEAN, UNSAFE = json.load(_f)["samples"]


def _row(s, **over):
    row = {"finding_id": "f-live", "raw_signal_id": "r1", "published_date": "2025-09-16", "finding_text": s["live_en"],
           "finding_text_ko": s["live_ko"], "review_status": "accepted", "scope_status": "ok"}
    row.update(over)
    return row


def _plan(live, new_texts):
    # 옛 판을 다시 뽑아도 finding_id 가 라이브와 맞지 않는 실제 상황(더 옛 본문에서 뽑힌 행).
    return rbf.plan_findings({"v": "old"}, {"v": "new"}, live, extract=lambda sig: (
        [{"finding_id": "f-other", "finding_text": "1 As described below …"}] if sig["v"] == "old"
        else [{"finding_id": f"f-new-{i}", "finding_text": t} for i, t in enumerate(new_texts)]))


class PairTest(unittest.TestCase):
    def test_same_finding_is_kept_not_inserted_and_not_stale(self):
        for s in (MID, CLEAN, UNSAFE):
            with self.subTest(doc=s["document_id"]):
                p = _plan([_row(s)], [s["new_en"]])
                self.assertEqual((p["insert"], p["stale"]), ([], []))
                self.assertEqual(p["restore"][0]["finding_id"], "f-live")
                self.assertEqual(p["restore"][0]["pairing"], "prepended")
                self.assertEqual(p["restore"][0]["finding_text"], s["new_en"])
                self.assertEqual(p["counts"]["prepended"], 1)

    def test_hidden_or_rejected_rows_never_swallow_the_new_text(self):
        for over in ({"scope_status": "superseded"}, {"scope_status": "not_finding"}, {"review_status": "rejected"}):
            with self.subTest(over=over):
                p = _plan([_row(MID, **over)], [MID["new_en"]])
                self.assertEqual(p["restore"], [])
                self.assertEqual(len(p["insert"]), 1)

    def test_ambiguous_or_different_text_is_not_paired(self):
        two_rows = _plan([_row(MID), _row(MID, finding_id="f-2", finding_text=MID["live_en"][300:])], [MID["new_en"]])
        self.assertEqual(two_rows["restore"], [])
        two_news = _plan([_row(MID)], [MID["new_en"], "Other opening. " + MID["live_en"]])
        self.assertEqual(two_news["restore"], [])
        changed = _plan([_row(MID)], [MID["new_en"] + " x"])
        self.assertEqual(changed["restore"], [])
        short = _plan([_row(MID, finding_text=MID["live_en"][-150:])], [MID["new_en"]])
        self.assertEqual(short["restore"], [])

    def test_source_only_tool_refuses_prepended_items(self):
        p = _plan([_row(MID)], [MID["new_en"]])
        doc = {"schema_version": wl_pair_restore.PLAN_SCHEMA, "report": {"origin": "raw_body_followup"},
               "items": p["restore"]}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "plan.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            with self.assertRaisesRegex(ValueError, "prepended"):
                wl_pair_restore.load_changes(path)


class SplitTest(unittest.TestCase):
    def test_mid_sentence_start_translates_two_sentences_and_keeps_the_rest(self):
        head, keep = ft.split_prepended_ko(MID["live_en"], MID["live_ko"], MID["new_en"])
        self.assertTrue(head.startswith("This letter is to advise you"))
        self.assertTrue(head.endswith("in violation of section 301(a) of the FDCA [21 U.S.C. § 331(a)]."), head[-90:])
        self.assertTrue(keep.startswith("FDCA 제502(a)조"), keep[:40])
        self.assertTrue(MID["live_ko"].endswith(keep))
        self.assertLess(len(head), 800)

    def test_clean_start_keeps_all_korean(self):
        head, keep = ft.split_prepended_ko(CLEAN["live_en"], CLEAN["live_ko"], CLEAN["new_en"])
        self.assertEqual(keep, CLEAN["live_ko"])
        self.assertEqual(f"{head} {CLEAN['live_en']}", CLEAN["new_en"])

    def test_unsafe_alignment_falls_back_to_full_translation(self):
        self.assertIsNone(ft.split_prepended_ko(UNSAFE["live_en"], UNSAFE["live_ko"], UNSAFE["new_en"]))
        # 첫 문장의 조항이 국문과 다르면 같은 문장이라고 보지 않는다.
        wrong = MID["live_ko"].replace("301", "303", 1)
        self.assertIsNone(ft.split_prepended_ko(MID["live_en"], wrong, MID["new_en"]))
        merged = MID["live_ko"].replace("위반입니다. ", "위반이며, ", 1)              # 국문이 두 문장을 하나로 합친 경우
        self.assertIsNone(ft.split_prepended_ko(MID["live_en"], merged, MID["new_en"]))


    def test_damaged_korean_is_never_reused(self):
        # d5d637c8955b · f01425643500 실물: 번역 실행기의 출력 잘림 흔적이 공개 국문에 남아 있다.
        ko = MID["live_ko"]
        marked = ko[:900] + "…9468 tokens truncated…" + ko[1200:]
        self.assertIsNone(ft.split_prepended_ko(MID["live_en"], marked, MID["new_en"]))
        self.assertIsNone(ft.split_prepended_ko(MID["live_en"], ko[:600], MID["new_en"]))
        clean_marked = CLEAN["live_ko"] + " …12 tokens truncated…"
        self.assertIsNone(ft.split_prepended_ko(CLEAN["live_en"], clean_marked, CLEAN["new_en"]))


class _Resp:
    status_code, headers = 200, {}

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class ExportApplyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sql, self.outbox = (os.path.join(tmp.name, n) for n in ("x.sql", "o.json"))
        self.live = [{k: _row(MID)[k] for k in ("finding_id", "finding_text", "finding_text_ko")}]
        plan = {"schema_version": ft.RESTORE_PLAN_SCHEMA_VERSION, "items": _plan([_row(MID)], [MID["new_en"]])["restore"]}
        with mock.patch("findings_translate.requests.post", return_value=_Resp(self.live)):
            self.queue = ft.build_restore_queue_supabase(plan, "https://example.supabase.co", "k")
        self.item = self.queue["items"][0]

    def _apply(self, item, live=None):
        plan = {"schema_version": ft.TRANSLATION_PLAN_SCHEMA_VERSION, "items": [item]}
        with mock.patch("findings_translate.requests.post", return_value=_Resp(live or self.live)):
            return ft.apply_translations_supabase(plan, "https://example.supabase.co", "k",
                                                  sql_output=self.sql, outbox_output=self.outbox)

    def _filled(self, **over):
        head = ("본 서한은 FDA가 2025년 8월 귀사 웹사이트를 검토하였음을 알리기 위한 것입니다. 1 아래와 같이 귀사의 주장은 "
                "제502(a)조 및 제502(bb)조[21 U.S.C. §§ 352(a) 및 352(bb)]에 따라 거짓이며, 이는 "
                "제301(a)조[21 U.S.C. § 331(a)] 위반입니다.")
        return {**copy.deepcopy(self.item), "finding_text_ko_head": head, "translation_method": "llm_assisted", **over}

    def test_only_the_head_is_queued_and_korean_is_joined_on_apply(self):
        self.assertEqual(self.queue["restore_head_only"], 1)
        self.assertEqual(self.item["finding_text_ko"], "")
        self.assertLess(len(self.item["translate_text"]), len(MID["new_en"]) / 3)
        res = self._apply(self._filled())
        self.assertTrue(res["ready"], res["errors"])
        with open(self.outbox, encoding="utf-8") as f:
            out = json.load(f)[0]
        self.assertEqual(sorted(out), ["finding_id", "finding_text", "finding_text_ko", "finding_text_old_md5",
                                       "kind", "translation_method"])
        self.assertEqual(out["finding_text"], MID["new_en"])
        self.assertEqual(out["finding_text_ko"], self._filled()["finding_text_ko_head"] + " " + self.item["finding_text_ko_keep"])
        self.assertEqual(out["finding_text_ko"].count("FDCA 제502(a)조[21 U.S.C. § 352(a)]에 따라"), 1)

    def test_incomplete_or_altered_items_block_the_batch(self):
        cases = {
            "빈 앞부분": self._filled(finding_text_ko_head=""),
            "조항 누락": self._filled(finding_text_ko_head="본 서한은 귀사에 알리기 위한 것입니다."),
            "둔 국문 변조": self._filled(finding_text_ko_keep="다른 국문"),
            "번역할 영문 변조": self._filled(translate_text="other"),
            "두 칸을 함께 채움": self._filled(finding_text_ko="전체 국문"),
        }
        for name, item in cases.items():
            with self.subTest(name=name):
                self.assertFalse(self._apply(item)["ready"])
                self.assertFalse(os.path.exists(self.outbox))

    def test_live_korean_changed_after_export_blocks(self):
        live = [dict(self.live[0], finding_text_ko=self.live[0]["finding_text_ko"] + " 사람이 고친 문장입니다.")]
        self.assertFalse(self._apply(self._filled(), live)["ready"])


class PairUniquenessTest(unittest.TestCase):
    def test_a_row_dropped_for_two_candidates_still_counts_against_the_other_row(self) -> None:
        """A 는 X·Y 둘의 끝, B 는 X 만의 끝 — X 의 후보는 둘이므로 아무것도 맺지 않는다."""
        a = "Your firm failed to clean equipment. " * 7
        b = "Lots were released. " + a
        x, y = "First finding. " + b, "Another finding. " + a
        rows = [{"finding_id": k, "raw_signal_id": "r", "finding_text": v, "scope_status": "ok",
                 "review_status": "accepted"} for k, v in (("A", a), ("B", b))]
        news = [{"finding_text": x}, {"finding_text": y}]
        self.assertEqual(raw_update.pair_prepended(rows, news, set(), set()), [])
        # 후보가 정말 하나뿐이면 맺는다.
        self.assertEqual([p["finding_id"] for p in raw_update.pair_prepended(rows[1:], news[:1], set(), set())], ["B"])


if __name__ == "__main__":
    unittest.main()
