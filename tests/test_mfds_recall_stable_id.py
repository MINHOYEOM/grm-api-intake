"""식약처가 회수 사유 문구를 고쳐 올려도 같은 고시가 새 행(고아·중복)을 만들지 않는지."""
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

import collect_mfds_recall as recall
import mfds_recall_existing_ids as existing

RAW = {"PRDUCT": "가나다정", "ENTRPS": "예시제약", "BIZRNO": "1234567890", "ITEM_SEQ": "200000001",
       "STD_CD": "8800000000011", "RECALL_COMMAND_DATE": "20261210", "RTRVL_RESN": "함량 시험 부적합"}


def _item(raw):
    return SimpleNamespace(document_id=recall._document_id(raw), raw_payload=dict(raw))


class StableKeyTest(unittest.TestCase):
    def test_edited_reason_changes_legacy_id_but_not_stable_key(self):
        edited = {**RAW, "RTRVL_RESN": "함량 시험 부적합 (사유 보완)"}
        self.assertNotEqual(recall._document_id(RAW), recall._document_id(edited))
        self.assertEqual(recall.stable_key(RAW), recall.stable_key(edited))

    def test_different_product_or_date_is_a_different_key(self):
        for change in ({"ITEM_SEQ": "200000002"}, {"STD_CD": "8800000000028"},
                       {"RECALL_COMMAND_DATE": "20261211"}, {"BIZRNO": "9999999999"}):
            with self.subTest(change=change):
                self.assertNotEqual(recall.stable_key(RAW), recall.stable_key({**RAW, **change}))

    def test_no_key_without_product_or_date(self):
        self.assertEqual(recall.stable_key({**RAW, "ITEM_SEQ": "", "PRDUCT": ""}), "")
        self.assertEqual(recall.stable_key({**RAW, "RECALL_COMMAND_DATE": ""}), "")

    def test_new_row_document_id_is_unchanged_legacy_hash(self):
        self.assertRegex(recall._document_id(RAW), r"^recall-[0-9a-f]{12}$")


class ApplyStableIdsTest(unittest.TestCase):
    def test_edited_notice_reuses_existing_row_id(self):
        old_id = recall._document_id(RAW)
        edited = _item({**RAW, "RTRVL_RESN": "사유 수정"})
        self.assertNotEqual(edited.document_id, old_id)
        out = recall.apply_stable_ids([edited], {recall.stable_key(RAW): old_id})
        self.assertEqual([i.document_id for i in out], [old_id])

    def test_unknown_notice_keeps_its_own_id(self):
        item = _item(RAW)
        out = recall.apply_stable_ids([item], {"recallkey-other": "recall-x"})
        self.assertEqual(out[0].document_id, recall._document_id(RAW))

    def test_same_run_same_key_twins_are_distinct_notices(self):
        # [2026-12-23] 옛 기대(같은 키 둘 = 하나로 합침)를 뒤집었다. 원천 957행 실측: 같은 날 한 업체가 품목기준코드
        # 하나로 제품마다 따로 올린 고시가 4묶음 9건이고 모두 살아 있다(사유에 제품명이 다르다). 합치면 고시가 사라진다.
        a = _item({**RAW, "RTRVL_RESN": "품질부적합 우려(가치약)"})
        b = _item({**RAW, "RTRVL_RESN": "품질부적합 우려(나치약)"})
        health = {"collected": 2, "duplicate_count": 0, "excluded_count": 0, "window_count": 2}
        out = recall.apply_stable_ids([a, b], {recall.stable_key(RAW): [recall._document_id(RAW)]}, health)
        self.assertEqual([i.document_id for i in out], [a.document_id, b.document_id])   # 기존 행 id 로 바꾸지도 않는다
        self.assertEqual((health["collected"], health["duplicate_count"], health["stable_key_held"]), (2, 0, 2))
        self.assertEqual(health["window_count"],
                         health["excluded_count"] + health["duplicate_count"] + health["collected"])

    def test_same_document_twice_is_merged_and_health_identity_holds(self):
        a, b = _item(RAW), _item(RAW)
        health = {"collected": 2, "duplicate_count": 0, "excluded_count": 0, "window_count": 2}
        out = recall.apply_stable_ids([a, b], {}, health)
        self.assertEqual(len(out), 1)
        self.assertEqual((health["collected"], health["duplicate_count"]), (1, 1))

    def test_new_version_already_in_db_is_not_redirected_onto_old_row(self):
        # 드림아이알지피(12-20): 새 판(6a69)이 이미 있는데 먼저 적재된 옛 행(5e53) id 로 바뀌어 raw_update 가 옛 행을 덮었다.
        old_id = recall._document_id(RAW)
        new = _item({**RAW, "RTRVL_RESN": "사유 수정"})
        health: dict = {}
        out = recall.apply_stable_ids([new], {recall.stable_key(RAW): [old_id, new.document_id]}, health)
        self.assertEqual([i.document_id for i in out], [new.document_id])
        self.assertEqual(health["old_version_candidates"], [{"keep": new.document_id, "old": [old_id]}])
        self.assertEqual(health["old_version_candidate_count"], 1)

    def test_ambiguous_key_with_two_db_rows_keeps_own_id(self):
        new = _item({**RAW, "RTRVL_RESN": "세 번째 사유"})
        health: dict = {}
        out = recall.apply_stable_ids([new], {recall.stable_key(RAW): ["recall-a", "recall-b"]}, health)
        self.assertEqual(out[0].document_id, new.document_id)
        self.assertEqual(health["stable_key_held"], 1)

    def test_distinct_live_twins_in_db_are_not_old_versions(self):
        a = _item({**RAW, "RTRVL_RESN": "가"})
        b = _item({**RAW, "RTRVL_RESN": "나"})
        health: dict = {}
        recall.apply_stable_ids([a, b], {recall.stable_key(RAW): [a.document_id, b.document_id]}, health)
        self.assertEqual((health["old_version_candidates"], health["stable_key_held"]), ([], 0))


class FetchExistingTest(unittest.TestCase):
    ENV = {"SUPABASE_URL": "https://db.example", "SUPABASE_SERVICE_ROLE_KEY": "k"}

    def test_without_db_env_returns_empty(self):
        with patch.dict(existing.os.environ, {}, clear=True):
            self.assertEqual(existing.fetch_existing_stable_ids(date(2026, 12, 1), date(2026, 12, 20)), {})

    def test_oldest_row_wins_and_no_write_is_attempted(self):
        import json
        rows = [
            {"document_id": "recall-new", "raw_json": json.dumps({**RAW, "RTRVL_RESN": "수정"}),
             "ingested_at": "2026-12-12T00:00:00Z"},
            {"document_id": "recall-old", "raw_json": json.dumps(RAW), "ingested_at": "2026-12-10T00:00:00Z"},
            {"document_id": "recall-bad", "raw_json": "not json", "ingested_at": "2026-12-01T00:00:00Z"},
        ]
        import requests
        with patch.dict(existing.os.environ, self.ENV, clear=True), \
                patch.object(requests, "get", return_value=Mock(json=lambda: rows)) as get, \
                patch.object(requests, "post") as post, patch.object(requests, "patch") as patch_, \
                patch.object(requests, "delete") as delete:
            found = existing.fetch_existing_stable_ids(date(2026, 12, 1), date(2026, 12, 20))
        self.assertEqual(found, {recall.stable_key(RAW): "recall-old"})
        for writer in (post, patch_, delete):
            writer.assert_not_called()
        self.assertEqual(get.call_args.kwargs["params"]["official_url"], f"eq.{recall.DATASET_URL}")

    def test_index_keeps_every_row_per_key_oldest_first(self):
        import json
        import requests
        rows = [
            {"document_id": "recall-new", "raw_json": json.dumps({**RAW, "RTRVL_RESN": "수정"}),
             "ingested_at": "2026-12-12T00:00:00Z"},
            {"document_id": "recall-old", "raw_json": json.dumps(RAW), "ingested_at": "2026-12-10T00:00:00Z"},
        ]
        with patch.dict(existing.os.environ, self.ENV, clear=True), \
                patch.object(requests, "get", return_value=Mock(json=lambda: rows)):
            idx = existing.fetch_existing_recall_index(date(2026, 12, 1), date(2026, 12, 20))
        self.assertEqual(idx, {recall.stable_key(RAW): ["recall-old", "recall-new"]})

    def test_lookup_failure_falls_back_to_legacy_behaviour(self):
        import requests
        with patch.dict(existing.os.environ, self.ENV, clear=True), \
                patch.object(requests, "get", side_effect=requests.ConnectionError()), \
                patch.object(recall, "log"):
            self.assertEqual(existing.fetch_existing_stable_ids(date(2026, 12, 1), date(2026, 12, 20)), {})


class WiringTest(unittest.TestCase):
    def test_intake_publishes_collected_ids_and_resolves_recall_ids(self):
        # _run_collection 전체를 돌리는 시험은 무겁다 — 배선 줄이 빠지면 일일 대조가 건수 비교로 후퇴한다.
        from pathlib import Path
        text = (Path(__file__).resolve().parents[1] / "collect_intake.py").read_text(encoding="utf-8")
        self.assertIn("mfds_recall.apply_stable_ids(", text)
        self.assertIn("mfds_recall_existing_ids.fetch_existing_recall_index(", text)
        self.assertIn('recall_health["collected_ids"]', text)
        self.assertIn("collected_ids=[i.document_id for i in mfds_admin_items]", text)


if __name__ == "__main__":
    unittest.main()
