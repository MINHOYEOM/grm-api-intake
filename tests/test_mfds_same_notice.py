"""같은 식약처 고시 묶기(mfds_same_notice) — 확실한 것만 묶고, 지난 호 고시는 다시 올리지 않는다."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import grm_handoff as gh  # noqa: E402
import grm_queue as gq  # noqa: E402
import mfds_same_notice as sn  # noqa: E402
from test_grm_queue import FakeStore, _record  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "mfds_same_notice" / "rows_2026-06-24_12-24.tsv"
RUN = date(2026, 12, 28)
GEN = datetime(2026, 12, 28, 3, 40, tzinfo=gq.KST)

# 6개월 38행에서 나온 묶음 전부 — 2026-12-24 에 한 묶음씩 제목을 읽어 확인했다.
EXPECTED_GROUPS = {
    frozenset(g.split()) for g in (
        "data0005-14981 data0008-15180",
        "admrul-2100000288220 data0008-15206",
        "admrul-2100000289390 data0008-15211",
        "admrul-2100000289426 data0005-14995 data0008-15213",
        "admrul-2100000289708 data0005-14997 data0008-15216",
        "admrul-2100000289860 data0008-15221",
        "admrul-2100000289918 data0005-14999 data0008-15220",
        "admrul-2100000290218 data0008-15222",
        "admrul-2100000290170 data0005-15000 data0008-15223",
    )
}


def _load() -> dict[str, tuple[dict, dict]]:
    out = {}
    for line in FIXTURE.read_text(encoding="utf-8").splitlines():
        doc, day, title, number, kind, revision = line.split("|")
        raw = ({"발령번호": number, "행정규칙종류": kind, "제개정구분명": revision}
               if doc.startswith("admrul") else
               {"공포번호": number, "법령구분명": kind, "제개정구분명": revision}
               if doc.startswith("law") else {"title": title, "description": ""})
        out[doc] = ({"source": "MFDS", "document_id": doc, "date": day, "headline": title}, raw)
    return out


ROWS = _load()


def _groups(rows) -> tuple[set, list]:
    notices = [n for n in (sn.notice_of(r, raw) for r, raw in rows) if n]
    groups, unsure = sn.group_notices(notices)
    return {frozenset(n.key.split("::")[1] for n in g) for g in groups}, unsure


def _board(doc: str, day: str, title: str) -> tuple[dict, dict]:
    return {"source": "MFDS", "document_id": doc, "date": day, "headline": title}, {"title": title}


def _api(doc: str, day: str, name: str, number: str, kind="식품의약품안전처고시", rev="일부개정"):
    return ({"source": "MFDS", "document_id": doc, "date": day, "headline": name},
            {"발령번호": number, "행정규칙종류": kind, "제개정구분명": rev})


class SixMonthsTest(unittest.TestCase):
    def test_exact_groups(self):
        groups, unsure = _groups(ROWS.values())
        self.assertEqual(groups, EXPECTED_GROUPS)
        self.assertEqual(unsure, [])

    def test_every_row_is_read(self):
        self.assertEqual([d for d, (r, raw) in ROWS.items() if sn.notice_of(r, raw) is None], [])


class KeepApartTest(unittest.TestCase):
    """묶으면 소식이 사라지는 경우 — 모두 따로 남아야 한다."""

    def assertApart(self, *rows):
        self.assertEqual(_groups(rows)[0], set())

    def test_different_number(self):
        self.assertApart(_board("data0008-1", "2026-12-15", "「의약품 표준제조기준」 일부개정고시(제2026-87호)"),
                         _api("admrul-1", "2026-12-15", "의약품 표준제조기준", "2026-88"))

    def test_same_number_other_regulation(self):
        self.assertApart(_board("data0008-1", "2026-12-15", "「의약품 표준제조기준」 일부개정고시(제2026-87호)"),
                         _api("admrul-1", "2026-12-15", "의약외품 표준제조기준", "2026-87"))

    def test_without_number_needs_same_day(self):
        self.assertApart(_board("data0008-1", "2026-10-30", "「의약품의 품목허가·신고·심사 규정」 일부개정 고시 알림"),
                         _api("admrul-1", "2026-10-31", "의약품의 품목허가·신고·심사 규정", "2026-74"))

    def test_same_board_twice(self):
        t = "「의약품의 품목허가·신고·심사 규정」 일부개정 고시 알림"
        self.assertApart(_board("data0008-1", "2026-10-30", t), _board("data0008-2", "2026-10-30", t))

    def test_two_posts_of_one_board_leave_all_apart(self):
        t = "「의약품 표준제조기준」 일부개정고시(제2026-87호)"
        groups, unsure = _groups([_board("data0008-1", "2026-12-15", t), _board("data0008-2", "2026-12-16", t),
                                  _api("admrul-1", "2026-12-15", "의약품 표준제조기준", "2026-87")])
        self.assertEqual(groups, set())
        self.assertEqual(len(unsure), 1)

    def test_unnumbered_between_two_numbers(self):
        groups, unsure = _groups([
            _board("data0008-1", "2026-12-15", "「의약품 표준제조기준」 일부개정고시"),
            _board("data0005-1", "2026-12-15", "「의약품 표준제조기준」 고시 전문(제2026-86호)"),
            _api("admrul-1", "2026-12-15", "의약품 표준제조기준", "2026-87")])
        self.assertEqual(groups, set())
        self.assertEqual(len(unsure), 1)

    def test_revision_and_kind_conflict(self):
        self.assertApart(_board("data0008-1", "2026-12-15", "「의약품 표준제조기준」 제정고시"),
                         _api("admrul-1", "2026-12-15", "의약품 표준제조기준", "2026-87"))
        self.assertApart(_board("data0008-1", "2026-12-15", "「의약품 표준제조기준」(예규)"),
                         _api("admrul-1", "2026-12-15", "의약품 표준제조기준", "2026-87"))

    def test_enforcement_rule_is_not_the_parent(self):
        self.assertApart(_api("law-1", "2026-12-15", "의약품 부작용 피해구제에 관한 규정", "36944", "대통령령"),
                         _board("data0008-1", "2026-12-15", "「의약품 부작용 피해구제에 관한 규정」 시행규칙 일부개정"))

    def test_titles_that_are_not_one_final_notice(self):
        for title in ("「의약품 표준제조기준」 일부개정고시(안) 행정예고 알림",
                      "「의약품 표준제조기준」 일부개정고시안",
                      "「희귀의약품 지정에 관한 규정」 일부개정고시(안)(공고 제2026-522호, 2026.10.29.)",
                      "「의약품 표준제조기준」 일부개정고시 정정",
                      "「의약품 표준제조기준」 및 「의약외품 표준제조기준」 일부개정고시",
                      "「의약품 표준제조기준」 등 3개 고시 일부개정고시",
                      "「의약품 표준제조기준」 외 2건 고시", "의약품 표준제조기준", ""):
            self.assertIsNone(sn.parse_board_title(title), title)

    def test_other_boards_and_sources_are_ignored(self):
        t = "「의약품 표준제조기준」 일부개정고시"
        for doc in ("data0009-1", "data0010-1", "data0011-1", "recall-1", "admin-1"):
            self.assertIsNone(sn.notice_of(*_board(doc, "2026-12-15", t)))
        self.assertIsNone(sn.notice_of({"source": "FDA 483", "document_id": "data0008-1",
                                        "date": "2026-12-15", "headline": t}, {}))

    def test_unreadable_date(self):
        self.assertIsNone(sn.notice_of(*_board("data0008-1", "", "「의약품 표준제조기준」 일부개정고시")))


class HandoffTest(unittest.TestCase):
    def _rows(self, *docs, **over):
        out = []
        for doc in docs:
            r, raw = ROWS[doc]
            kind = "regulation-final" if doc.startswith(("data0008", "law")) else "notice-final"
            out.append(dict(r, type_or_class=kind, signal_tier=over.get(doc, "Tier 2"), language="KO",
                            official_url=f"https://example.org/{doc}", raw=raw, raw_fetch_ok=True))
        return out

    TRIO = ("admrul-2100000290170", "data0005-15000", "data0008-15223")

    def test_one_card_and_members_follow(self):
        rows = self._rows(*self.TRIO)
        payload = gh.build_routine_handoff_payload_v2(rows, RUN, 7, GEN)
        by_doc = {r["document_id"]: r for r in payload["rows"]}
        rep = by_doc["data0008-15223"]
        self.assertNotIn("merged_into", rep)
        self.assertEqual(rep["prose_input"]["same_notice_links"],
                         ["https://example.org/data0005-15000", "https://example.org/admrul-2100000290170"])
        for doc in self.TRIO[:2]:
            self.assertEqual(by_doc[doc]["merged_into"], "MFDS::data0008-15223")
            self.assertNotIn("card_scaffold", by_doc[doc])
        brief = gh.build_web_brief_payload_v2(rows, RUN, 7)
        self.assertEqual([c["id"] for c in brief["cards"]], ["data0008-15223"])

    def test_higher_tier_is_not_buried(self):
        rows = self._rows(*self.TRIO, **{"admrul-2100000290170": "Tier 3"})
        cards = gh.build_cards(rows)
        self.assertEqual([c.card_id for c in cards if not c.merged_into], ["MFDS::admrul-2100000290170"])

    def test_different_notices_are_untouched(self):
        cards = gh.build_cards(self._rows("data0008-15220", "data0008-15221", "data0008-15222"))
        self.assertEqual([c.merged_into for c in cards], ["", "", ""])
        self.assertTrue(all("same_notice_links" not in c.prose_input for c in cards))


class PublishedAgainTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()

    def _add(self, doc, run_date, state="new", reason="", published=None):
        r, raw = ROWS[doc]
        self.store.add_raw(_record("MFDS", doc, raw=raw, date=r["date"], headline=r["headline"],
                                   type_or_class="notice-final"))
        self.store.enqueue([{"source": "MFDS", "document_id": doc, "first_seen_run_date": run_date,
                             "first_seen_at": f"{run_date}T03:30:00+09:00"}])
        self.store.queue[f"MFDS::{doc}"].update(state=state, state_reason=reason,
                                                brief_publish_date=published)

    def _load(self, **kw):
        rows, raws, stats = gq.load_candidates(self.store, RUN, 30, gh._HANDOFF_V2_ROW_KEEP, **kw)
        return {r["document_id"] for r in rows}, raws, stats

    def _last_issue(self, reason="published"):
        for doc in ("data0005-14999", "data0008-15220", "data0008-15222"):
            self._add(doc, "2026-12-19", "processed", reason, "2026-12-21")
        for doc in ("admrul-2100000289918", "admrul-2100000290218", "admrul-2100000290170"):
            self._add(doc, "2026-12-24")

    def test_last_issue_notices_are_closed_with_the_reason(self):
        self._last_issue()
        docs, raws, stats = self._load()
        self.assertEqual(docs, {"admrul-2100000290170"})
        self.assertEqual(set(raws), {"MFDS::admrul-2100000290170"})
        self.assertEqual(stats["same_notice_published"], 2)
        q = self.store.queue
        self.assertEqual((q["MFDS::admrul-2100000290218"]["state"], q["MFDS::admrul-2100000290218"]["state_reason"]),
                         ("skipped", "same_notice_published:data0008-15222"))
        self.assertEqual(q["MFDS::admrul-2100000289918"]["state_reason"], "same_notice_published:data0005-14999")

    def test_dry_run_writes_nothing(self):
        self._last_issue()
        before = json.dumps(self.store.queue, sort_keys=True, default=str)
        self.assertEqual(self._load(apply=False)[0], {"admrul-2100000290170"})
        self.assertEqual(json.dumps(self.store.queue, sort_keys=True, default=str), before)

    def test_not_yet_published_does_not_close(self):
        self._last_issue(reason="carded_pending_publish")
        self.assertEqual(len(self._load()[0]), 3)

    def test_lookup_failure_keeps_candidates(self):
        self._last_issue()

        def boom(*_a):
            raise gq.QueueStoreError("intake_queue GET: http_500")
        self.store.published_since = boom
        self.assertEqual(len(self._load()[0]), 3)

    def test_real_store_asks_only_for_published_rows(self):
        seen = {}

        class Resp:
            status_code = 200

            def json(self):
                return []

        class Http:
            def request(self, method, url, **kw):
                seen.update(method=method, url=url, params=kw["params"])
                return Resp()
        gq.QueueStore("https://x.supabase.co", "k", session=Http()).published_since("MFDS", "2026-10-29")
        self.assertEqual(seen["method"], "GET")
        self.assertEqual(seen["params"]["state"], "eq.processed")
        self.assertEqual(seen["params"]["state_reason"], "in.(published,merged:published)")
        self.assertEqual(seen["params"]["brief_publish_date"], "gte.2026-10-29")


if __name__ == "__main__":
    unittest.main()
