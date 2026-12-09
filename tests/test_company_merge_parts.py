# -*- coding: utf-8 -*-
"""기자 샤드 합치기 — 계획과 한 장이라도 어긋나면 멈추는지."""
import importlib.util
import json
import os
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    "merge_parts", os.path.join(ROOT, "company", "editorial", "merge_parts.py"))
mp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mp)

PLAN = {"delta": {"A": ["c1", "c2"], "B": ["c3"]}, "deep": {"A": ["fda483-1"], "B": []}}


EN = {"en": {"title_issue": "t", "summary": "s", "implication": "i", "key_facts": ["k"], "checks": ["c"]}}


def _write(folder, name, obj):
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


class MergePartsTest(unittest.TestCase):
    def _folder(self, **over):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        d = temp_dir.name
        files = {
            "desk.json": {"status": "완료", "shards": PLAN},
            "delta.A.json": {"status": "완료", "cards": {"c1": EN, "c2": EN}},
            "delta.B.json": {"status": "완료", "cards": {"c3": EN}, "tldr": ["a"], "tldr_en": ["a"]},
            "deep.A.json": {"status": "완료", "items": {"fda483-1": {"deep_analysis": {}, "observations_ko": [{"number": "1"}]}}},
        }
        files.update(over)
        for k, v in files.items():
            if v is not None:
                _write(d, k, v)
        return d

    def test_ok(self):
        delta, deep, problems = mp.merge(self._folder())
        self.assertEqual(problems, [])
        self.assertEqual(sorted(delta["cards"]), ["c1", "c2", "c3"])
        self.assertEqual(list(deep), ["fda483-1"])

    def test_notion_handoff_issue_is_byte_identical_to_before(self):
        d = self._folder(**{"desk.json": {"status": "완료", "shards": PLAN, "rows": [
            {"source": "FR", "document_id": "x", "action": "defer"}]}})
        delta, _, problems = mp.merge(d)
        self.assertEqual(problems, [])
        self.assertEqual(sorted(delta), ["cards", "tldr", "tldr_en"])      # 새 키 없음

    def test_git_handoff_issue_carries_ref_and_deferred(self):
        ref = {"date": "2026-11-23", "sha256": "a" * 64, "rows": 3, "extra": "버린다"}
        d = self._folder(**{"desk.json": {"status": "완료", "shards": PLAN, "handoff_ref": ref, "rows": [
            {"source": "FR", "document_id": "b", "action": "defer"},
            {"source": "FR", "document_id": "a", "action": "defer"},
            {"source": "FR", "document_id": "c", "action": "render"},
            {"source": "", "document_id": "nokey", "action": "defer"}]}})
        delta, _, problems = mp.merge(d)
        self.assertEqual(problems, [])
        self.assertEqual(delta["handoff_ref"], {"date": "2026-11-23", "sha256": "a" * 64, "rows": 3})
        self.assertEqual(delta["deferred"], ["FR::a", "FR::b"])

    def test_git_handoff_issue_without_defer_says_so(self):
        d = self._folder(**{"desk.json": {"status": "완료", "shards": PLAN,
                                          "handoff_ref": {"date": "2026-11-23", "sha256": "b" * 64}}})
        delta, _, _ = mp.merge(d)
        self.assertEqual(delta["deferred"], [])

    def test_missing_card_blocks(self):
        d = self._folder(**{"delta.A.json": {"status": "완료", "cards": {"c1": EN}}})
        self.assertTrue(mp.merge(d)[2])

    def test_unfinished_shard_blocks(self):
        d = self._folder(**{"delta.A.json": {"status": "보류", "cards": {}}})
        self.assertTrue(mp.merge(d)[2])

    def test_missing_shard_file_blocks(self):
        self.assertTrue(mp.merge(self._folder(**{"deep.A.json": None}))[2])

    def test_empty_deep_shard_file_optional(self):
        self.assertEqual(mp.merge(self._folder())[2], [])  # deep.B 계획 0건 → 파일 없어도 통과

    def test_483_without_observations_ko_blocks(self):
        d = self._folder(**{"deep.A.json": {"status": "완료", "items": {"fda483-1": {"deep_analysis": {}}}}})
        self.assertTrue(any("observations_ko" in p for p in mp.merge(d)[2]))

    def test_card_without_en_blocks(self):
        d = self._folder(**{"delta.A.json": {"status": "완료", "cards": {"c1": EN, "c2": {}}}})
        self.assertTrue(any("영문 슬롯" in p and "c2" in p for p in mp.merge(d)[2]))

    def test_partial_en_blocks(self):
        # 한국어 checks 는 채웠는데 영문만 비었다 = 반쪽 영어(한국어도 비면 2026-11-10 부터 정상).
        part = {"checks": ["확인?", "확인 둘?"], "en": dict(EN["en"], checks=[])}
        d = self._folder(**{"delta.A.json": {"status": "완료", "cards": {"c1": EN, "c2": part}}})
        self.assertTrue(any("checks" in p for p in mp.merge(d)[2]))

    def test_en_fields_match_renderer(self):
        import sys
        sys.path.insert(0, os.path.join(ROOT, "web"))
        import render
        self.assertEqual(tuple(mp.EN_FIELDS), tuple(render.CARD_NARRATIVE_FIELDS))

    def test_tldr_required(self):
        d = self._folder(**{"delta.B.json": {"status": "완료", "cards": {"c3": EN}}})
        self.assertTrue(mp.merge(d)[2])


if __name__ == "__main__":
    unittest.main()


class FindHandoffRehearsalFolderTest(unittest.TestCase):
    """2026-11-17: 리허설 폴더(rehearsal-1118)는 이름이 날짜가 아니다 — desk.json 의 handoff_ref 날짜로 찾는다."""

    def test_rehearsal_folder_uses_desk_handoff_ref_date(self):
        with tempfile.TemporaryDirectory() as root:
            run = os.path.join(root, "company", "run", "rehearsal-1118")
            os.makedirs(run)
            os.makedirs(os.path.join(root, "_handoff"))
            hp = os.path.join(root, "_handoff", "handoff_2026-11-16.json")
            with open(hp, "w", encoding="utf-8") as f:
                json.dump({}, f)
            with open(os.path.join(run, "desk.json"), "w", encoding="utf-8") as f:
                json.dump({"status": "완료", "run_date_kst": "2026-11-16",
                           "handoff_ref": {"date": "2026-11-16", "sha256": "x", "rows": 1}}, f)
            cwd = os.getcwd()
            try:
                os.chdir(root)
                self.assertEqual(os.path.normpath(mp.find_handoff(run)), os.path.normpath(os.path.join(root, "_handoff", "handoff_2026-11-16.json")))
            finally:
                os.chdir(cwd)

    def test_no_desk_no_date_returns_none(self):
        with tempfile.TemporaryDirectory() as root:
            run = os.path.join(root, "rehearsal-1118")
            os.makedirs(run)
            self.assertIsNone(mp.find_handoff(run))

    def test_handoff_ref_date_beats_run_date_kst(self):
        """2026-11-24 리허설 1124a: 실행일(11-24) ≠ 재료(11-23). 합치기가 run_date_kst 를 넘겨도 handoff_ref.date 로 찾는다."""
        with tempfile.TemporaryDirectory() as root:
            run = os.path.join(root, "company", "run", "rehearsal-1124a")
            os.makedirs(run)
            os.makedirs(os.path.join(root, "_handoff"))
            row = {"web_card_id": "n1", "card_scaffold": "### [소식 · FDA] 제목\n"}
            with open(os.path.join(root, "_handoff", "handoff_2026-11-23.json"), "w", encoding="utf-8") as f:
                json.dump({"rows": [row]}, f)
            with open(os.path.join(run, "desk.json"), "w", encoding="utf-8") as f:
                json.dump({"status": "완료", "run_date_kst": "2026-11-24",
                           "handoff_ref": {"date": "2026-11-23", "sha256": "x", "rows": 1}}, f)
            cwd = os.getcwd()
            try:
                os.chdir(root)
                self.assertEqual(mp.handoff_date(run, "2026-11-24"), "2026-11-23")
                self.assertTrue(mp.find_handoff(run, "2026-11-24").endswith("handoff_2026-11-23.json"))
                self.assertEqual(mp.run_card_types(run, "2026-11-24"), {"n1": "소식"})
            finally:
                os.chdir(cwd)

    def test_monday_folder_name_without_desk(self):
        with tempfile.TemporaryDirectory() as root:
            run = os.path.join(root, "2026-11-30")
            os.makedirs(run)
            self.assertEqual(mp.handoff_date(run), "2026-11-30")
