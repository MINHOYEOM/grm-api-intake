"""import_alerts_refresh.py — 공개 스냅샷(화이트리스트·정렬·게이트) 단위 테스트(네트워크 없음)."""
import itertools
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import collect_fda_import_alert as ia  # noqa: E402
import import_alerts_refresh as r  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "import_alerts" / "import_alerts_small.json"


def _row(**kw):
    base = {"alert_no": "66-40", "firm_key": "66-40|KOREA THE REPUBLIC OF|ALPHAPHARMA",
            "firm_name": "Alpha Pharma Co., Ltd.", "name_norm": "ALPHA PHARMA",
            "country": "KOREA (THE REPUBLIC OF)", "city": "Cheonan",
            "firm_published": "2024-04-10", "product_codes": ["66VBY07", "53LD99"],
            "active": True, "first_seen": "2026-11-09",
            # 원장에 있는 비공개 열 — 스냅샷에 실리면 안 된다.
            "address": "123 Secret-ro, Cheonan", "addresses": ["123 Secret-ro"],
            "products": [{"code": "53LD99", "description": "x"}], "delisted_on": None}
    base.update(kw)
    return base


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class _Http:
    def __init__(self, pages, status=200):
        self.pages, self.status, self.calls = list(pages), status, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        return _Resp(self.status, self.pages.pop(0) if self.pages else [])


class BuildSnapshotTest(unittest.TestCase):
    def test_whitelist_only_no_address(self):
        snap = r.build_snapshot([_row()], measured_on="2026-11-10")
        row = snap["listings"][0]
        self.assertEqual(set(row), set(r.FIELDS))
        text = r.serialize(snap)
        for leaked in ("Secret-ro", "address", "description", "delisted_on"):
            self.assertNotIn(leaked, text)

    def test_sort_totals_and_codes(self):
        rows = [_row(alert_no="66-41", firm_key="66-41|INDIA|Z", country="INDIA"),
                _row(),
                _row(firm_key="66-40|JAPAN|B", country="JAPAN", active=False)]
        snap = r.build_snapshot(rows, measured_on="2026-11-10")
        self.assertEqual([x["firm_key"] for x in snap["listings"]],
                         ["66-40|JAPAN|B", "66-40|KOREA THE REPUBLIC OF|ALPHAPHARMA",
                          "66-41|INDIA|Z"])
        self.assertEqual(snap["totals"]["active"], 2)
        self.assertEqual(snap["totals"]["active_korea"], 1)
        self.assertEqual(snap["listings"][1]["product_codes"], ["53LD99", "66VBY07"])

    def test_rejects_empty_and_bad_rows(self):
        with self.assertRaises(r.SnapshotError):
            r.build_snapshot([], measured_on="2026-11-10")
        for bad in (_row(alert_no="6640"), _row(firm_name=""), _row(active="yes"),
                    _row(first_seen="unknown"), _row(firm_published="10/01/2024")):
            with self.assertRaises(r.SnapshotError):
                r.build_snapshot([bad], measured_on="2026-11-10")

    def test_serialize_roundtrip_one_row_per_line(self):
        snap = r.build_snapshot([_row(), _row(firm_key="66-40|X|Y")], measured_on="2026-11-10")
        text = r.serialize(snap)
        self.assertEqual(json.loads(text), snap)
        self.assertEqual(len(text.splitlines()), 2 + len(snap["listings"]))

    def test_committed_fixture_matches_schema(self):
        obj = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(obj["schema_version"], r.SCHEMA_VERSION)
        for row in obj["listings"]:
            self.assertEqual(set(row), set(r.FIELDS))
        self.assertEqual(r.build_snapshot(obj["listings"], measured_on=obj["measured_on"]), obj)


class SiteCitiesTest(unittest.TestCase):
    """한 업체의 공장이 여러 곳일 때 — FDA 문서의 블록 순서와 무관하게 도시를 모두 싣는다(2026-12-23)."""
    PUNE = ("9 Alpha Road , Pune, Maharashtra INDIA", "2020-01-02")
    GOA = ("1 Beta Street , Goa, INDIA", "2021-03-04")
    MUMBAI = ("5 Gamma Lane , Mumbai, Maharashtra INDIA", "2020-01-02")

    def ledger(self, *sites):
        blocks = [ia.FirmBlock("INDIA", "Acme Ltd.", a, ia.city_of(a), d, [ia.Product("53LD99", "x", d)])
                  for a, d in sites]
        rows, _ = ia.consolidate("66-40", blocks)
        self.assertEqual(len(rows), 1)
        return next(iter(rows.values()))

    def screen(self, row, **kw):
        return r.build_snapshot([{**row, "active": True, "first_seen": "2026-11-09", **kw}],
                                measured_on="2026-12-23")

    def test_block_order_changes_nothing(self):
        want = self.ledger(self.PUNE, self.GOA, self.MUMBAI)
        self.assertEqual(len(want["addresses"]), 3)                      # 주소를 하나도 버리지 않는다
        for order in itertools.permutations((self.PUNE, self.GOA, self.MUMBAI)):
            self.assertEqual(self.ledger(*order), want)
        self.assertEqual(want["firm_published"], "2020-01-02")

    def test_all_cities_shown_without_addresses(self):
        snap = self.screen(self.ledger(self.PUNE, self.GOA, self.MUMBAI, self.PUNE))
        self.assertEqual(snap["listings"][0]["city"], "Goa, Mumbai, Pune")
        for leaked in ("Alpha Road", "Beta Street", "Gamma Lane"):
            self.assertNotIn(leaked, r.serialize(snap))

    def test_old_ledger_rows_give_the_same_cities(self):
        """원장에 옛 순서로 남은 주소 목록도 같은 결과다 — 배포 직후 헛갱신이 두 번 나지 않는다."""
        row = self.ledger(self.PUNE, self.GOA)
        texts = [a["address"] for a in row["addresses"]]
        old, flipped = ({**row, "addresses": t, "city": "Goa"} for t in (texts, texts[::-1]))
        self.assertEqual(self.screen(old), self.screen(flipped))
        self.assertEqual(self.screen(old)["listings"][0]["city"], self.screen(row)["listings"][0]["city"])
        self.assertEqual({s["published"] for s in self.screen(old)["listings"][0]["sites"]}, {""})  # 모르는 날은 비운다

    def test_second_site_in_the_same_city_keeps_its_own_date(self):
        """휴온스(2026-12-22) — 같은 도시의 둘째 공장이 첫 공장 등재일에 묻히지 않는다."""
        goa2 = ("77 Delta Street , Goa, INDIA", "2026-12-22")
        first, both = self.ledger(self.GOA), self.ledger(self.GOA, goa2)
        self.assertNotIn("sites", self.screen(first)["listings"][0])
        self.assertEqual(self.screen(both)["listings"][0]["sites"],
                         [{"city": "Goa", "published": "2026-12-22"}, {"city": "Goa", "published": "2021-03-04"}])
        for addresses in (first["addresses"], [self.GOA[0]]):            # 새 모양 · 옛 원장 모양
            prev = {first["firm_key"]: {**first, "addresses": addresses, "active": True}}
            ev = ia.compute_diff("66-40", {both["firm_key"]: both}, prev, seeded=True, run_date="2026-12-23")
            self.assertEqual([(e["event"], e["firm_published"]) for e in ev], [("listed", "2026-12-22")])
            self.assertEqual(ev[0]["detail"]["new_sites"], [{"address": goa2[0], "published": goa2[1]}])

    def test_rewritten_address_is_not_a_new_site(self):
        before = self.ledger(self.PUNE, self.GOA)
        for sites in ((self.PUNE, ("1, Beta Street, Goa,  INDIA", self.GOA[1])),
                      (self.PUNE, ("Plot 4 Beta Estate , Goa, INDIA", self.GOA[1]))):
            after = self.ledger(*sites)
            prev = {before["firm_key"]: {**before, "active": True}}
            self.assertEqual(ia.compute_diff("66-40", {after["firm_key"]: after}, prev, seeded=True,
                                             run_date="2026-12-23"), [])

    def test_same_place_under_another_name_is_not_shown_as_delisted(self):
        """Antaria(2026-11-26) — 같은 주소·등재일이 다른 이름으로 등재 중이면 해제 행을 싣지 않는다."""
        gone = _row(firm_key="66-40|INDIA|OLD", firm_name="Old Name Ltd.", country="INDIA", active=False,
                    addresses=[self.GOA[0]], firm_published=self.GOA[1])
        now = {**self.ledger(self.GOA), "active": True, "first_seen": "2026-11-26"}
        keys = lambda *rows: {x["firm_key"] for x in r.build_snapshot(list(rows), measured_on="2026-12-23")["listings"]}
        self.assertNotIn(gone["firm_key"], keys(gone, now))
        # 하나라도 다르거나 그 다른 이름도 빠졌으면 해제 그대로 보인다.
        for other in ({"alert_no": "66-41"}, {"country": "NEPAL"}, {"active": False},
                      {"addresses": [{"address": self.GOA[0], "published": "2024-01-01"}]},
                      {"addresses": [{"address": self.PUNE[0], "published": self.GOA[1]}]}):
            self.assertIn(gone["firm_key"], keys(gone, {**now, **other}), other)
        two = {**gone, "addresses": [{"address": a, "published": d} for a, d in (self.GOA, self.PUNE)]}
        self.assertIn(gone["firm_key"], keys(two, now))                  # 공장 하나는 정말 빠졌다

    def test_partial_delisting_keeps_firm_listed_and_drops_only_that_city(self):
        before, after = self.ledger(self.PUNE, self.GOA), self.ledger(self.GOA)
        prev = {before["firm_key"]: {**before, "active": True}}
        events = ia.compute_diff("66-40", {after["firm_key"]: after}, prev, seeded=True, run_date="2026-12-23")
        self.assertNotIn("delisted", [e["event"] for e in events])
        self.assertEqual(self.screen(after)["listings"][0]["city"], "Goa")
        gone = ia.compute_diff("66-40", {}, prev, seeded=True, run_date="2026-12-23")
        self.assertEqual([e["event"] for e in gone], ["delisted"])       # 모두 빠졌을 때만 해제


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.old = r.build_snapshot([_row(firm_key=f"66-40|K|{i}") for i in range(10)],
                                    measured_on="2026-11-01")

    def test_unchanged(self):
        new = r.build_snapshot([_row(firm_key=f"66-40|K|{i}") for i in range(10)],
                               measured_on="2026-11-10")
        self.assertEqual(r.guard(self.old, new), "unchanged")

    def test_drop_blocks(self):
        new = r.build_snapshot([_row(firm_key=f"66-40|K|{i}") for i in range(7)],
                               measured_on="2026-11-10")
        self.assertIsNotNone(r.guard(self.old, new))
        small = r.build_snapshot([_row(firm_key=f"66-40|K|{i}") for i in range(9)],
                                 measured_on="2026-11-10")
        self.assertIsNone(r.guard(self.old, small))

    def test_first_run(self):
        self.assertIsNone(r.guard(None, self.old))


class FetchAndMainTest(unittest.TestCase):
    def test_fetch_selects_whitelist_and_paginates(self):
        http = _Http([[_row()] * 2, [_row()]])
        rows = r.fetch_rows("https://x.supabase.co", "k", http=http, page_size=2)
        self.assertEqual(len(rows), 3)
        url, params = http.calls[0]
        self.assertTrue(url.endswith("/rest/v1/import_alert_listing"))
        self.assertEqual(params["select"].split(","), list(r.FIELDS + r.LEDGER_ONLY_FIELDS))
        # 주소 글은 도시를 뽑는 데만 읽는다 — 파일에 실리지 않는 것은 아래 SiteCitiesTest 가 본다.
        self.assertNotIn("address", params["select"].split(","))
        self.assertEqual(http.calls[1][1]["offset"], "2")

    def test_fetch_http_error(self):
        with self.assertRaises(RuntimeError):
            r.fetch_rows("https://x", "k", http=_Http([], status=401))

    def test_main_writes_then_unchanged_then_gate(self):
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "import_alerts.json"
            args = ["--supabase-url", "https://x.supabase.co", "--service-role-key", "k",
                    "--out", str(out), "--measured-on", "2026-11-10"]
            rows = [_row(firm_key=f"66-40|K|{i}") for i in range(10)]
            self.assertEqual(r.main(args, fetch=lambda u, k: rows), 0)
            self.assertNotIn("Secret-ro", out.read_text(encoding="utf-8"))
            self.assertEqual(r.main(args, fetch=lambda u, k: rows), r.EXIT_NO_CHANGE)
            before = out.read_text(encoding="utf-8")
            self.assertEqual(r.main(args, fetch=lambda u, k: rows[:5]), 2)
            self.assertEqual(r.main(args, fetch=lambda u, k: []), 2)
            self.assertEqual(out.read_text(encoding="utf-8"), before)   # 실패는 파일 무변경

    def test_measured_on_is_ledger_confirmation_day(self):
        """기준일은 실행한 날이 아니라 원장이 마지막으로 확인된 날이고, 확인용 열은 파일에 실리지 않는다."""
        rows = [_row(last_seen="2026-12-23"), _row(firm_key="66-40|X|Y", last_seen="2026-12-20"),
                _row(alert_no="66-41", firm_key="66-41|X|Y", last_seen="2026-12-22")]
        self.assertEqual(r.ledger_confirmed_on(rows), "2026-12-22")
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "a.json"
            args = ["--supabase-url", "https://x.supabase.co", "--service-role-key", "k", "--out", str(out)]
            self.assertEqual(r.main(args, fetch=lambda u, k: rows), 0)
            text = out.read_text(encoding="utf-8")
            self.assertEqual(json.loads(text)["measured_on"], "2026-12-22")
            self.assertNotIn("last_seen", text)
            self.assertEqual(r.main(args, fetch=lambda u, k: [_row()]), 2)   # 확인일을 모르면 쓰지 않는다

    def test_main_requires_credentials(self):
        import os
        saved = {k: os.environ.pop(k, None) for k in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")}
        try:
            self.assertEqual(r.main([], fetch=lambda u, k: [_row()]), 2)
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
