"""관리 화면 '방문 · 유입 경로' — 자동 접속으로 뺀 날이 조용히 사라지지 않는다(2026-12-26).

실제 loadRum·renderRum 을 node 로 돌린다. 숫자는 실제와 같은 모양의 가상 값이다(공개 저장소라 운영 방문 수를 적지 않는다).
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "web" / "assets" / "admin.js").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "templates" / "admin.html").read_text(encoding="utf-8")

# 날짜: (방문, 페이지뷰, 직접, 네이버) — _clean 보기가 주는 값 그대로. 12-22·24·25 는 행이 없다.
CLEAN = {
    "2026-12-16": (100, 150, 60, 40), "2026-12-17": (110, 160, 60, 50), "2026-12-18": (120, 170, 80, 40),
    "2026-12-19": (90, 120, 70, 20), "2026-12-20": (50, 80, 130, 20), "2026-12-21": (200, 300, 150, 50),
    "2026-12-23": (150, 220, 350, 50),
}
# 뺀 날의 원본(rum_daily·rum_referrer_daily)
RAW = {"2026-12-22": (1200, 1300, 1150, 50), "2026-12-24": (3000, 3100, 2980, 20), "2026-12-25": (1500, 1600, 1490, 10)}
ANOMALIES = {
    "excluded_days": [{"date": "2026-12-22", "visits": 1200}, {"date": "2026-12-24", "visits": 3000},
                      {"date": "2026-12-25", "visits": 1500}],
    "capped_paths": [{"date": "2026-12-20", "excess": 100}, {"date": "2026-12-23", "excess": 250}],
    "capped_countries": [{"date": "2026-12-20", "excess": 30}, {"date": "2026-12-20", "excess": 400},
                         {"date": "2026-12-23", "excess": 100}, {"date": "2026-12-23", "excess": 500}],
}


@unittest.skipUnless(shutil.which("node"), "node 없음")
class ExcludedDaysOnAdminTest(unittest.TestCase):
    def _load(self, clean=CLEAN, anomalies=ANOMALIES, rpc_error=None, raw_error=None):
        daily = lambda src: [{"snap_date": d, "metric": m, "value": v[i], "sample_interval": 1}  # noqa: E731
                             for d, v in src.items() for i, m in enumerate(("visits", "page_views"))]
        refs = lambda src: [{"snap_date": d, "referer_host": h, "visits": v[i], "sample_interval": 1}  # noqa: E731
                            for d, v in src.items() for i, h in ((2, "(direct)"), (3, "search.naver.com"))]
        tables = {
            "rum_daily_clean": daily(clean), "rum_referrer_daily_clean": refs(clean),
            "rum_daily": daily(RAW), "rum_referrer_daily": refs(RAW),
            "rum_path_daily_clean": [{"snap_date": d, "request_path": "/", "visits": 10, "sample_interval": 1}
                                     for d in clean],
        }
        block = JS[JS.index("  var RUM_REFERRER_GROUPS"):JS.index("  // 성장·유입 패널")]
        script = "const TABLES=%s, ANOM=%s, RPC_ERROR=%s, RAW_ERROR=%s;\n" % tuple(
            json.dumps(x, ensure_ascii=False) for x in (tables, anomalies, rpc_error, raw_error)) + """
const els = {}; const byId = (id) => (els[id] = els[id] || { innerHTML: "", textContent: "" });
const txt = (id, v) => { byId(id).textContent = v; };
const esc = (v) => String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/</g, "&lt;");
const number = (v) => Number(v).toLocaleString("en-US");
const errText = (e) => e && e.message;
const emptyRow = (n, t) => "<tr><td>" + t + "</td></tr>";
const badge = (t, k) => '<span class="admin-pill ' + k + '">' + t + "</span>";
const GROWTH_SNAPSHOT_DAYS = 15, rpcCalls = [];
const rumDayBefore = (n) => "D-" + n;
const query = (rows) => { const q = { select: () => q, order: () => q, limit: () => Promise.resolve({ data: rows }),
  in: (_, days) => Promise.resolve(RAW_ERROR ? { error: RAW_ERROR } : { data: rows.filter((r) => days.includes(r.snap_date)) }) }; return q; };
const state = { client: { from: (t) => query(TABLES[t]),
  rpc: (name, args) => { rpcCalls.push([name, args]); return Promise.resolve(RPC_ERROR ? { error: RPC_ERROR } : { data: ANOM }); } } };
""" + block + """
loadRum().then(() => console.log(JSON.stringify({ rpcCalls, daily: byId("grm-rum-daily").innerHTML,
  kpi: byId("grm-oc-kpi-visits").textContent, note: byId("grm-oc-kpi-visits-note").textContent,
  window: byId("grm-rum-paths-window").textContent, paths: byId("grm-rum-paths").innerHTML })));
"""
        r = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        out = json.loads(r.stdout)
        out["rows"] = {}
        for tr in re.findall(r"<tr>(.*?)</tr>", out["daily"]):
            cells = [re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr)]
            out["rows"][cells[0]] = cells[1:]
        return out

    def test_every_calendar_day_has_a_row_newest_first(self):
        rows = self._load()["rows"]
        self.assertEqual(list(rows), ["2026-12-%02d" % d for d in range(25, 15, -1)])

    def test_excluded_day_shows_original_numbers_in_the_same_cells(self):
        got = self._load()
        self.assertEqual(got["rows"]["2026-12-22"], ["1,200", "1,300", "0", "50", "0", "1,150"])
        self.assertEqual(got["rows"]["2026-12-24"], ["3,000", "3,100", "0", "20", "0", "2,980"])
        self.assertEqual(got["rows"]["2026-12-25"], ["1,500", "1,600", "0", "10", "0", "1,490"])
        self.assertNotIn("제외", got["daily"])

    def test_failed_original_read_is_reported_not_hidden(self):
        self.assertIn("원본 읽기 실패", self._load(raw_error={"message": "원본 읽기 실패"})["daily"])

    def test_same_bots_are_subtracted_once_so_direct_fits_in_visits(self):
        rows = self._load()["rows"]
        self.assertEqual([rows["2026-12-23"][i] for i in (0, 1, 5)], ["400", "470", "350"])  # 1000 − 600
        self.assertEqual([rows["2026-12-20"][i] for i in (0, 1, 5)], ["150", "180", "130"])  # 580 − 430
        self.assertEqual([rows["2026-12-21"][i] for i in (0, 1, 5)], ["200", "300", "150"], "겹치지 않은 날은 그대로")
        for day, cells in rows.items():
            if len(cells) == 6:
                num = [int(c.replace(",", "")) for c in cells]
                self.assertLessEqual(sum(num[2:]), num[0], day)

    def test_path_only_spike_also_lowers_direct(self):
        got = self._load({"2026-12-23": (150, 220, 350, 50)},
                         {"capped_paths": [{"date": "2026-12-23", "excess": 250}]})["rows"]["2026-12-23"]
        self.assertEqual([got[i] for i in (0, 5)], ["150", "100"])

    def test_no_second_correction_once_db_merges(self):
        got = self._load({"2026-12-23": (400, 470, 350, 50)}, dict(ANOMALIES, excess_merge="max"))
        self.assertEqual([got["rows"]["2026-12-23"][i] for i in (0, 5)], ["400", "350"])

    def test_week_total_is_seven_calendar_days_and_says_how_many_are_out(self):
        got = self._load()
        self.assertEqual(got["kpi"], "840")          # 90 + 150 + 200 + 400, 12-18 이전으로 채우지 않는다
        self.assertEqual(got["note"], "최근 7일 중 3일 제외")
        self.assertEqual(got["window"], "최근 7일 합계 · 3일 제외")
        self.assertIn("<b>40</b>", got["paths"])
        self.assertEqual(self._load(anomalies={})["note"], "최근 7일 합")

    def test_a_day_that_was_never_collected_is_not_called_excluded(self):
        rows = self._load(anomalies=dict(ANOMALIES, excluded_days=ANOMALIES["excluded_days"][1:]))["rows"]
        self.assertEqual(rows["2026-12-22"], ["집계 없음"])

    def test_failed_verdict_read_is_reported_not_hidden(self):
        got = self._load(rpc_error={"message": "판정 읽기 실패"})
        self.assertIn("판정 읽기 실패", got["daily"])
        self.assertEqual(got["rpcCalls"][0][0], "rum_anomaly_summary")

    def test_template_has_the_note_slots(self):
        for ident in ("grm-oc-kpi-visits-note", "grm-rum-paths-window"):
            self.assertEqual(HTML.count(f'id="{ident}"'), 1)


if __name__ == "__main__":
    unittest.main()
