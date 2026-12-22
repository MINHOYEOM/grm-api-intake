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

    def test_same_run_edited_twin_is_merged_and_health_identity_holds(self):
        a, b = _item(RAW), _item({**RAW, "RTRVL_RESN": "사유 수정"})
        health = {"collected": 2, "duplicate_count": 0, "excluded_count": 0, "window_count": 2}
        out = recall.apply_stable_ids([a, b], {}, health)
        self.assertEqual(len(out), 1)
        self.assertEqual(health["collected"], 1)
        self.assertEqual(health["duplicate_count"], 1)
        self.assertEqual(health["window_count"],
                         health["excluded_count"] + health["duplicate_count"] + health["collected"])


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
        self.assertIn("mfds_recall_existing_ids.fetch_existing_stable_ids(", text)
        self.assertIn('recall_health["collected_ids"]', text)
        self.assertIn("collected_ids=[i.document_id for i in mfds_admin_items]", text)


if __name__ == "__main__":
    unittest.main()
