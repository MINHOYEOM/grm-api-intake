"""[2026-12-28] 같은 업체의 두 화면(정적 업체 페이지 · 조회 화면 ?key=)이 같은 수입경보를 말하는지.

정적 페이지의 매칭 결과로 만든 assets/firm-alerts.json 을 실제 firm.js 에 넣어 node 에서 그려 본다.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "web")]
import import_alerts_page as iap  # noqa: E402
import render  # noqa: E402
from tests.test_firm_history_1223 import DOC_483, DOC_WL, EVENTS, FIRM_JS, HARNESS, INSP, _profile  # noqa: E402

JS = HARNESS.replace("  return resp(404, {});",
                     "  if (u.endsWith('/assets/firm-alerts.json') && sc.alerts) return resp(200, sc.alerts);\n"
                     "  return resp(404, {});")
KEY = "66-40|KR|HUONS"


def _listing(key=KEY, name="Huons Co., Ltd.", sites=(("Jecheon", "2026-04-03"), ("Jecheon", "2026-12-22")), **kw):
    row = {"alert_no": "66-40", "firm_key": key, "firm_name": name, "name_norm": "HUONS",
           "country": "KOREA (THE REPUBLIC OF)", "city": "Jecheon", "firm_published": sites[0][1],
           "product_codes": [], "active": True, "sites": [{"city": c, "published": d} for c, d in sites]}
    return {**row, **kw}


def _asset(listings, names=("Huons Co., Ltd.",), aliases=None):
    snap = {"measured_on": "2026-12-28", "listings": listings}
    index = render.build_import_alert_index(snap)
    rows = render.firm_import_alerts(names, index)
    return rows, iap.firm_alerts_asset(snap, {"huons": rows}, aliases or {})


class FirmAlertsAssetTest(unittest.TestCase):
    def test_latest_date_equals_the_static_page(self):
        snap = render.load_import_alerts(render.IMPORT_ALERTS_FILE)
        for r in snap["listings"]:
            dates = [d for d, _ in iap.site_dates(r)]
            self.assertEqual(dates[0] if dates else "", iap.site_view(r)["firm_published"], r["firm_key"])
            self.assertEqual(len(dates), len(set(dates)))

    def test_shape_and_alias(self):
        rows, a = _asset([_listing()], aliases={"huons old": "huons", "other": "none"})
        ref = "66-40|" + KEY
        self.assertEqual(rows[0]["firm_published"], "2026-12-22")
        self.assertEqual(a["sites"], {ref: [["2026-12-22", "Jecheon"], ["2026-04-03", "Jecheon"]]})
        self.assertEqual(a["by_key"]["huons"], a["by_key"]["huons old"])
        self.assertNotIn("other", a["by_key"])

    def test_single_date_and_delisted_rows_stay_out_of_sites(self):
        _, a = _asset([_listing(sites=(("Jecheon", "2026-04-03"),)), _listing(key="66-40|KR|X", active=False)])
        self.assertEqual(a["sites"], {})
        self.assertEqual(a["by_key"]["huons"][0]["sites"], [["2026-04-03", "Jecheon"]])


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class FirmTwoScreensRenderTest(unittest.TestCase):
    def draw(self, alerts, events=EVENTS, key="huons"):
        sc = {"lang": "ko", "key": key, "profile": _profile([DOC_WL, DOC_483]), "insp": INSP,
              "events": events, "alerts": alerts}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sc.json"
            p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
            return json.loads(subprocess.check_output(["node", "-e", JS, str(FIRM_JS), str(p)],
                                                      encoding="utf-8", timeout=60))["text"]

    def events(self, ref="66-40|" + KEY, keep=True):
        ev = copy.deepcopy(EVENTS)
        for e in ev["events"]:
            if e["kind"] == "fda_import_alert":
                e["source_ref"] = ref
        if not keep:
            ev["events"] = [e for e in ev["events"] if e["kind"] != "fda_import_alert"]
        return ev

    def test_each_listing_date_is_one_row(self):
        _, a = _asset([_listing()])
        text = self.draw(a, self.events())
        self.assertEqual(text.count("FDA 수입경보 66-40"), 2)
        self.assertLess(text.index("2026-12-22"), text.index("2026-04-03"))

    def test_rows_are_not_doubled_when_the_event_table_already_splits_dates(self):
        _, a = _asset([_listing()])
        ev = self.events()
        extra = copy.deepcopy(next(e for e in ev["events"] if e["kind"] == "fda_import_alert"))
        ev["events"].insert(0, {**extra, "event_id": extra["event_id"] + "|2026-12-22", "at": "2026-12-22"})
        self.assertEqual(self.draw(a, ev).count("FDA 수입경보 66-40"), 2)

    def test_alert_missing_from_events_is_added_with_the_checked_date(self):
        _, a = _asset([_listing(sites=(("Jecheon", "2026-04-03"),))])
        text = self.draw(a, self.events(keep=False))
        self.assertEqual(text.count("FDA 수입경보 66-40"), 1)
        self.assertIn("2026-12-28 기준 등재", text)

    def test_other_firm_and_missing_asset_change_nothing(self):
        _, a = _asset([_listing()])
        self.assertNotIn("수입경보", self.draw(a, self.events(keep=False), key="huons global"))
        self.assertEqual(self.draw(None, self.events()).count("FDA 수입경보 66-40"), 1)
        self.assertEqual(len(re.findall("수입경보", self.draw(None, self.events(keep=False)))), 0)


if __name__ == "__main__":
    unittest.main()
