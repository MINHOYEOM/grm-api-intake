"""FDA 자료의 '확인을 마친 시각'(record_fda_checks.py, migration 250). 오프라인."""
import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import collect_fda_483 as f483  # noqa: E402
import collect_intake as ci  # noqa: E402
import record_fda_checks as rc  # noqa: E402
from grm_health import _source_health_rows  # noqa: E402

LAST = {"at": "2026-12-30T00:00:00+00:00"}


def health(**stat):
    """수집기가 실제로 쓰는 함수로 만든다 — 칸 이름이 바뀌면 여기서 잡힌다."""
    s = ci.CollectionStats()
    s.collection_caps = {label: {"source_total": 3, "fetched": 3, "cap_hit": False, "window": ["2026-12-24", "2026-12-31"]}
                         for _, label in rc.SOURCES.values()}
    for k, v in stat.items():
        setattr(s, k, v)
    return {"schema_version": "grm-health/v1", "dry_run": False, "generated_at_kst": "2026-12-31T07:00:00+09:00",
            "ran_sources": ["fda483", "recall", "wl"], "sources": _source_health_rows(s),
            "collection_caps": s.collection_caps, "listing_partial": ci._listing_partial(s)}


def why(h, last=LAST):
    return {job: rc.decide(h, job, last)[1] for job in rc.SOURCES}


class Decide(unittest.TestCase):
    def test_zero_new_documents_still_counts_as_checked(self):
        new, _ = rc.decide(health(), "fda_483", LAST)
        self.assertEqual(new, {"at": "2026-12-30T22:00:00+00:00", "since": "2026-12-24"})
        self.assertEqual(set(why(health()).values()), {"ok"})
        self.assertEqual(set(why(health(), None).values()), {"ok"})

    def test_each_source_is_judged_alone(self):
        for stat, job in (({"wl_error": True}, "fda_warning_letter"), ({"wl_listing_truncated": True}, "fda_warning_letter"),
                          ({"wl_insert_failed": 1}, "fda_warning_letter"), ({"fda483_error": True}, "fda_483"),
                          ({"fda483_source_degraded": 1}, "fda_483"), ({"fda483_insert_failed": 2}, "fda_483"),
                          ({"recall_error": True}, "fda_recall"), ({"recall_truncated": True}, "fda_recall")):
            got = why(health(**stat))
            self.assertEqual([k for k, v in got.items() if v != "ok"], [job], stat)

    def test_recall_list_cut_short_is_partial(self):
        for total, fetched, ok in ((0, 0, True), (5, 5, True), (5, 4, False), (None, 4, False)):
            h = health()
            h["collection_caps"]["OpenFDA 회수"].update(source_total=total, fetched=fetched)
            s = ci.CollectionStats()
            s.collection_caps = h["collection_caps"]
            h["listing_partial"] = ci._listing_partial(s)
            self.assertEqual(why(h)["fda_recall"] == "ok", ok, (total, fetched))

    def test_not_run_preview_or_no_record(self):
        self.assertEqual(set(why(dict(health(), ran_sources=[])).values()), {"읽지 않음"})
        self.assertEqual(set(why(dict(health(), dry_run=True)).values()), {"미리보기"})
        self.assertEqual(set(why(None).values()), {"수집 기록 없음"})
        h = health()
        del h["listing_partial"]
        self.assertEqual(set(why(h).values()), {"목록을 일부만 읽음"})

    def test_gap_since_last_check_and_older_run(self):
        self.assertEqual(set(why(health(), {"at": "2026-12-20T00:00:00+00:00"}).values()), {"지난 확인일과 사이가 빔"})
        # 12-23 20:00 UTC 는 한국 12-24
        self.assertEqual(set(why(health(), {"at": "2026-12-23T20:00:00+00:00"}).values()), {"ok"})
        self.assertEqual(set(why(health(), {"at": "2026-12-31T01:00:00+00:00"}).values()), {"더 새로운 확인이 있음"})

    def test_run_writes_only_what_was_checked(self):
        store = mock.Mock()
        store.get_state.return_value = {"last_ok": LAST, "note": 1}
        rc.run(health(wl_error=True), store, apply=False)
        store.set_state.assert_not_called()
        rc.run(health(wl_error=True), store, apply=True)
        self.assertEqual([c.args[0] for c in store.set_state.call_args_list], ["fda_483", "fda_recall"])
        self.assertEqual(store.set_state.call_args.args[1]["note"], 1)

    def test_payload_carries_the_partial_flags(self):
        src = (ROOT / "collect_intake.py").read_text(encoding="utf-8")
        self.assertIn('"listing_partial": _listing_partial(stats)', src)
        for _, label in rc.SOURCES.values():
            self.assertIn(f'_record_cap(stats, "{label}"', src)

    def test_483_page_cap_before_window_start_is_partial(self):
        row = {"publish_date": "12/30/2026", "media_id": "1"}
        page = {"data": [[]] * 2, "recordsFiltered": 9}
        with mock.patch.object(f483, "FDA_483_HTML_MAX_PAGES", 2), mock.patch.object(f483, "FDA_483_HTML_PAGE_LENGTH", 2), \
                mock.patch.object(f483, "http_get_html", return_value=""), mock.patch.object(f483, "_html_norm_rows", return_value=([], 0)), \
                mock.patch.object(f483, "_datatable_ajax_config", return_value={"x": 1}), \
                mock.patch.object(f483, "_fetch_datatable_page", side_effect=lambda *a, **k: copy.deepcopy(page)), \
                mock.patch.object(f483, "_datatable_norm_rows", return_value=[row]):
            self.assertTrue(f483._fetch_html_rows(ci.date(2026, 12, 1))[2])
            self.assertFalse(f483._fetch_html_rows(ci.date(2026, 12, 31))[2])


if __name__ == "__main__":
    unittest.main()
