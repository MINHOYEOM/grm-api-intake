"""[2026-12-23] 업체 화면 '규제 이력' — 202 firm_event_timeline 으로 사건 순·같은 실사 묶음·수입경보.

실제 web/assets/firm.js 를 node 에서 작은 가짜 DOM 위에 돌려 확인한다:
순서(최근 먼저·연도 머리), 같은 실사의 483 묶음, 수입경보 줄, RPC 실패 때 종전 목록,
국·영 문구, 분류 필터가 걸렸을 때, 사건에 없는 화면 문서가 빠지지 않는 것.
설명 문단(단위·인과·범위)이 화면에 없는 것도 본다(대표 지시 "설명은 빼라").
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
FIRM_JS = WEB / "assets" / "firm.js"
EN_JSON = WEB / "data" / "i18n" / "en.json"
MIGRATION = WEB / "migrations" / "202_firm_event_timeline.sql"
TEMPLATE = WEB / "templates" / "firm.html"

HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const [src, scenarioPath] = process.argv.slice(1);
const sc = JSON.parse(fs.readFileSync(scenarioPath, 'utf8'));
class E {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.className = '';
    this._text = ''; this.attrs = {}; this.hidden = false; this.style = {}; this.listeners = {}; this.parentNode = null; }
  get classList() { const s = this; const list = () => s.className.split(/\s+/).filter(Boolean);
    return { add(c) { if (!list().includes(c)) s.className = list().concat([c]).join(' '); },
             remove(c) { s.className = list().filter(x => x !== c).join(' '); },
             contains(c) { return list().includes(c); },
             toggle(c) { const h = list().includes(c); h ? this.remove(c) : this.add(c); return !h; } }; }
  appendChild(c) { if (c.tagName === '#FRAG') { c.children.slice().forEach(x => this.appendChild(x)); c.children = []; return c; }
    c.parentNode = this; this.children.push(c); return c; }
  insertBefore(c, ref) { const i = this.children.indexOf(ref); c.parentNode = this;
    if (i < 0) this.children.push(c); else this.children.splice(i, 0, c); return c; }
  removeChild(c) { this.children = this.children.filter(x => x !== c); return c; }
  get firstChild() { return this.children[0] || null; }
  set textContent(v) { this.children = []; this._text = String(v); }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { this.children = []; this._text = ''; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  querySelector() { return null; } querySelectorAll() { return []; }
  focus() {} scrollIntoView() {}
}
const ids = {};
const cfg = new E('div'); cfg.attrs = { 'data-url': 'https://db.example', 'data-key': 'anon', 'data-root': '/', 'data-asset-root': '/' };
ids['grm-firm-cfg'] = cfg;
ids['fp-lookup'] = null;
const document = {
  documentElement: { lang: sc.lang },
  head: new E('head'), body: new E('body'),
  getElementById(id) { if (!(id in ids)) { ids[id] = new E('div'); ids[id].id = id; } return ids[id]; },
  createElement(t) { return new E(t); },
  createTextNode(t) { const n = new E('#text'); n._text = String(t); return n; },
  createDocumentFragment() { return new E('#frag'); },
  querySelector() { return null; }, querySelectorAll() { return []; },
  addEventListener() {},
};
function resp(status, body) { return Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) }); }
function fetch(u) {
  u = String(u);
  if (u.endsWith('/rpc/findings_firm_profile')) return resp(200, sc.profile);
  if (u.endsWith('/rpc/fda_inspection_firm')) return resp(200, sc.insp);
  if (u.endsWith('/rpc/firm_event_timeline')) return sc.events ? resp(200, sc.events) : resp(404, { message: 'not found' });
  return resp(404, {});
}
const window = { GRM_I18N: sc.i18n || undefined };
const ctx = { window, document, fetch, location: { search: '?key=' + encodeURIComponent(sc.key), pathname: '/findings/firm/' },
  URLSearchParams, setTimeout, clearTimeout, console, localStorage: { getItem() { return null; }, setItem() {} } };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(src, 'utf8'), ctx);
function dump(n, depth) {
  if (n.tagName === '#TEXT') return n._text ? [{ d: depth, cls: '#text', text: n._text }] : [];
  let out = [{ d: depth, tag: n.tagName, cls: n.className, own: n._text }];
  n.children.forEach(c => { out = out.concat(dump(c, depth + 1)); });
  return out;
}
setTimeout(() => {
  if (sc.clickCat) {
    const cat = ids['fp-cat'];
    const btn = (function find(n) { if (n.tagName === 'BUTTON' && n.className === 'fp-cat-row') return n;
      for (const c of n.children) { const f = find(c); if (f) return f; } return null; })(cat);
    if (btn) btn.listeners.click.forEach(f => f());
  }
  const docs = ids['fp-docs'];
  process.stdout.write(JSON.stringify({ cls: docs.className, text: docs.textContent, tree: dump(docs, 0),
    sub: ids['fp-insp-sub'].textContent, note: ids['fp-insp-note'].textContent, clicked: !!sc.clickCat }));
}, 50);
"""

DOC_WL = {"raw_signal_id": "rawsig-wl", "published_date": "2026-06-23", "source": "FDA Warning Letter",
          "obs_cnt": 4, "public_obs_cnt": 4, "categories": ["data_integrity"]}
DOC_483 = {"raw_signal_id": "rawsig-483", "published_date": "2026-11-12", "source": "FDA 483",
           "obs_cnt": 7, "public_obs_cnt": 7, "categories": ["data_integrity"]}
DOC_MFDS = {"raw_signal_id": "rawsig-mfds", "published_date": "2024-03-02", "source": "MFDS",
            "obs_cnt": 2, "public_obs_cnt": 2, "categories": ["qc_lab_controls"]}
SITE = {"name": "Huons Co., Ltd.", "city": "Jecheon", "state": "", "country": "Korea (the Republic of)"}
EVENTS = {"firm_key": "huons", "sites": 1, "events": [
    {"event_id": "fdawl|rawsig-wl", "kind": "fda_warning_letter", "at": "2026-06-23", "occurred_on": None,
     "published_on": "2026-06-23", "fei": None, "verdict": None, "same_inspection_as": None,
     "source_ref": "rawsig-wl", "alert_no": None, "active": None, "site": None},
    {"event_id": "ia|66-40|KR|HUONS", "kind": "fda_import_alert", "at": "2026-04-03", "occurred_on": None,
     "published_on": "2026-04-03", "fei": None, "verdict": None, "same_inspection_as": None,
     "source_ref": "66-40|KR|HUONS", "alert_no": "66-40", "active": True,
     "listed_as_of": "2026-12-23", "site": None},
    {"event_id": "fda483|rawsig-483", "kind": "fda_483", "at": "2025-11-21", "occurred_on": "2025-11-21",
     "published_on": "2026-11-12", "fei": "3007163376", "verdict": "OAI", "same_inspection_as": "fdainsp|1292464",
     "source_ref": "rawsig-483", "alert_no": None, "active": None, "site": SITE},
    {"event_id": "fdainsp|1292464", "kind": "fda_inspection", "at": "2025-11-21", "occurred_on": "2025-11-21",
     "published_on": "2025-11-21", "fei": "3007163376", "verdict": "OAI", "same_inspection_as": None,
     "source_ref": "1292464", "alert_no": None, "active": None, "site": SITE},
    {"event_id": "fdainsp|1106932", "kind": "fda_inspection", "at": "2019-10-18", "occurred_on": "2019-10-18",
     "published_on": "2019-10-18", "fei": "3007163376", "verdict": "VAI", "same_inspection_as": None,
     "source_ref": "1106932", "alert_no": None, "active": None, "site": SITE},
]}
INSP = {"firm_key": "huons", "scope": {"fiscal_year_min": 2009, "fiscal_year_max": 2026},
        "totals": {"inspections": 2, "nai": 0, "vai": 1, "oai": 1, "sites": 1,
                   "first_inspection_end_date": "2019-10-18", "last_inspection_end_date": "2025-11-21"},
        "inspections": [
            {"inspection_end_date": "2025-11-21", "classification_code": "OAI", "legal_name": "Huons Co., Ltd.",
             "city": "Jecheon", "state": "", "country_name": "Korea (the Republic of)", "citations_posted": True},
            {"inspection_end_date": "2019-10-18", "classification_code": "VAI", "legal_name": "Huons Co., Ltd.",
             "city": "Jecheon", "state": "", "country_name": "Korea (the Republic of)", "citations_posted": False}]}


def _profile(docs):
    return {"display_name": "Huons Co., Ltd.", "totals": {"documents": len(docs), "findings": 13},
            "by_category": [{"category_code": "data_integrity", "cnt": 11}, {"category_code": "qc_lab_controls", "cnt": 2}],
            "repeats": [], "by_year": [], "documents": docs}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class FirmHistoryRenderTest(unittest.TestCase):
    tmp: Path

    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.tmp = Path(tempfile.mkdtemp(prefix="firm_hist_"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.en = json.loads(EN_JSON.read_text(encoding="utf-8"))

    def run_case(self, *, lang="ko", events=EVENTS, docs=(DOC_WL, DOC_483), click_cat=False, insp=INSP):
        sc = {"lang": lang, "key": "huons", "profile": _profile(list(docs)), "insp": insp,
              "events": events, "clickCat": click_cat, "i18n": self.en if lang == "en" else None}
        p = self.tmp / f"sc_{lang}_{bool(events)}_{click_cat}_{len(docs)}.json"
        p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        out = subprocess.check_output(["node", "-e", HARNESS, str(FIRM_JS), str(p)], encoding="utf-8", timeout=60)
        return json.loads(out)

    @staticmethod
    def items(res):
        """연도 머리와 맨 위 줄들을 순서대로 — (종류, 첫 글자들)."""
        out = []
        for n in res["tree"]:
            if n.get("d") != 1:
                continue
            out.append((n.get("cls") or "", n.get("own") or ""))
        return out

    def test_order_years_and_grouping(self):
        res = self.run_case()
        self.assertIn("fh", res["cls"].split())
        top = self.items(res)
        years = [own for cls, own in top if cls == "fh-year"]
        self.assertEqual(years, ["2026", "2025", "2019"])
        kinds = [cls for cls, _ in top if cls != "fh-year"]
        # WL(06-23) → 수입경보(04-03) → 2025 실사(483 묶음) → 2019 실사. 483 은 따로 줄이 아니다.
        self.assertEqual(kinds, ["fh-item"] * 4)
        text = res["text"]
        self.assertLess(text.index("FDA 경고서한"), text.index("FDA 수입경보 66-40"))
        self.assertLess(text.index("FDA 수입경보 66-40"), text.index("2025-11-21"))
        self.assertLess(text.index("2025-11-21"), text.index("2019-10-18"))
        # 같은 실사의 483 은 2025 실사 줄 안, 2019 줄보다 앞에 한 번만.
        self.assertEqual(text.count("483 · 2026-11-12 공개"), 1)
        self.assertLess(text.index("483 · 2026-11-12 공개"), text.index("2019-10-18"))
        self.assertIn("OAI 중대", text)
        # '현재'라고 단정하지 않고 원장 확인 날짜로.
        self.assertIn("2026-12-23 기준 등재", text)
        self.assertNotIn("현재", text)
        for when in ("실사 종료", "공개", "등재"):
            self.assertIn(when, text)
        # 기간은 이력 전체(첫 줄 2019-10-18 ~ 마지막 줄 2026-06-23 경고서한) — 실사 기간이 아니다.
        self.assertEqual(res["sub"], "실사 2건 · 중대 지적(OAI) 1건 · 2019-10-18 ~ 2026-06-23")

    def test_import_alert_without_as_of_date_gets_no_status(self):
        ev = json.loads(json.dumps(EVENTS))
        for e in ev["events"]:
            if e["kind"] == "fda_import_alert":
                e["listed_as_of"] = None
        res = self.run_case(events=ev)
        self.assertIn("FDA 수입경보 66-40", res["text"])
        self.assertNotIn("기준 등재", res["text"])

    def test_no_explainer_text(self):
        res = self.run_case()
        for banned in ("원인", "단위가 다릅니다", "실사 범위", "기록이 없습니다", "이름·국가로 연결", "공장 번호"):
            self.assertNotIn(banned, res["text"] + res["sub"] + res["note"])
        tpl = TEMPLATE.read_text(encoding="utf-8")
        self.assertNotIn('class="fp-tl-read"', tpl)
        self.assertNotIn("원인·결과", re.sub(r"\{#.*?#\}", "", tpl, flags=re.S))

    def test_rpc_failure_falls_back_to_previous_list(self):
        res = self.run_case(events=None)
        self.assertNotIn("fh", res["cls"].split())
        cls = [c for c, _ in self.items(res)]
        self.assertEqual(sorted(cls), sorted(["fp-doc-row", "fp-doc-row", "fp-insp-row", "fp-insp-row"]))
        self.assertNotIn("수입경보", res["text"])
        self.assertEqual(res["sub"], "실사 2건 · 중대 지적(OAI) 1건 · 2019-10-18 ~ 2025-11-21")

    def test_summary_leaves_out_zero_counts(self):
        """0건 항목은 요약에 적지 않는다(2026-12-23 지시) — 'OAI 0건' 같은 줄이 서지 않게."""
        ev = json.loads(json.dumps(EVENTS))
        for e in ev["events"]:
            if e.get("verdict") == "OAI":
                e["verdict"] = "VAI"
        insp = json.loads(json.dumps(INSP))
        for r in insp.get("inspections", []):
            if r.get("classification_code") == "OAI":
                r["classification_code"] = "VAI"
        res = self.run_case(events=ev, insp=insp)
        self.assertTrue(res["sub"].startswith("실사 "), res["sub"])
        self.assertNotIn("중대 지적", res["sub"])

    def test_documents_without_event_are_kept(self):
        res = self.run_case(docs=(DOC_WL, DOC_483, DOC_MFDS))
        top = self.items(res)
        self.assertIn("fp-doc-row", [c for c, _ in top])
        self.assertIn("2024", [o for c, o in top if c == "fh-year"])
        self.assertIn("MFDS", res["text"])

    def test_standalone_483_and_unknown_site(self):
        ev = json.loads(json.dumps(EVENTS))
        ev["sites"] = 2
        for e in ev["events"]:
            if e["kind"] == "fda_483":
                e["same_inspection_as"] = None
        res = self.run_case(events=ev)
        text = res["text"]
        # [2026-12-23] 실사 기록 없는 483 묶음은 표지·제목이 483 — 판정 없음 문구는 두지 않는다.
        self.assertIn("FDA 483", text)
        self.assertNotIn("판정 자료 없음", text)
        # 공장 번호가 없는 줄(경고서한·수입경보) 둘만, 공장이 여럿일 때만.
        self.assertEqual(text.count("제조소 확인 안 됨"), 2)
        res1 = self.run_case()
        self.assertNotIn("제조소 확인 안 됨", res1["text"])

    def test_category_filter_shows_documents_only(self):
        res = self.run_case(click_cat=True)
        self.assertTrue(res["clicked"])
        self.assertNotIn("fh", res["cls"].split())
        cls = [c for c, _ in self.items(res)]
        self.assertTrue(cls and all(c == "fp-doc-row" for c in cls), cls)

    def test_english(self):
        res = self.run_case(lang="en")
        text = res["text"]
        for s in ("FDA Warning Letter", "FDA import alert 66-40", "Listed as of 2026-12-23", "Inspection ended",
                  "Published", "Listed", "Form 483 · published 2026-11-12", "FDA inspection"):
            self.assertIn(s, text)
        self.assertIsNone(re.search(r"[가-힣]", text + res["sub"]), text)
        # 분류 꼬리표는 단수(통계의 'Documents' 와 다르다).
        self.assertIn("Document", text)
        self.assertNotIn("Documents", text)


class FirmHistoryContractTest(unittest.TestCase):
    def test_new_js_keys_in_catalog(self):
        en = json.loads(EN_JSON.read_text(encoding="utf-8"))
        src = FIRM_JS.read_text(encoding="utf-8")
        for k in re.findall(r'_t\("((?:[^"\\]|\\.)*)"', src):
            self.assertIn(k, en, k)

    def test_migration_is_additive_and_scoped(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        code = re.sub(r"--[^\n]*", "", sql).lower()
        self.assertIn("security definer", code)
        self.assertIn("set search_path = public", code)
        # public 만 revoke 하면 anon EXECUTE 가 남는다 — 셋을 명시하고, 보조 함수는 아무에게도 주지 않는다.
        self.assertIn("revoke all on function public.firm_event_timeline(text) from public, anon, authenticated;", code)
        self.assertIn("revoke all on function public.grm_ia_strict_key(text) from public, anon, authenticated;", code)
        self.assertIn("grant execute on function public.firm_event_timeline(text) to anon, authenticated;", code)
        self.assertNotIn("grant execute on function public.grm_ia_strict_key", code)
        self.assertLess(code.index("revoke all on function public.firm_event_timeline"),
                        code.index("grant execute on function public.firm_event_timeline"))
        # 키 길이 상한·빈 키는 빈 결과.
        self.assertIn("between 1 and 200", code)
        # 수입경보: 현재 등재만, 라이브 규칙(엄격 키·여러 나라 제외)을 색인으로.
        self.assertIn("(e.detail ->> 'active') = 'true'", code)
        self.assertIn("public.grm_ia_strict_key(m.firm_name) = e.sk", code)
        self.assertIn("create index if not exists firm_event_ia_strict_key_idx", code)
        # 공개 여부 값은 findings_public_read 정책과 같은 조건.
        self.assertIn("g.review_status <> 'rejected'", code)
        # 이력의 닻이 되는 화면 문서도 방문자가 읽을 수 있는 행만(정의자 권한이라 정책을 안 거친다).
        page_rows = code[code.index("page_rows as ("):code.index("page_docs as (")]
        self.assertIn("f.scope_status = 'ok' and f.review_status <> 'rejected'", page_rows)
        self.assertIn("(f.finding_text_ko <> '' or f.finding_language = 'ko')", page_rows)
        # 가산만: 표 권한·삭제·변경 없음.
        for bad in ("grant select", "drop ", "alter table", "delete from", "update public", "insert into", "truncate"):
            self.assertNotIn(bad, code)
        self.assertNotRegex(code, r"grant [^;]* on (table )?public\.firm_event\b")
        # 실사·483 은 FEI 만, 수입경보는 키·국가·다른 공장 제외.
        self.assertIn("e.event_kind in ('fda_inspection', 'fda_483')\n       and e.match_basis = 'fei' and e.fei in (select fei from feis)\n       and e.firm_key in (select firm_key from ekeys)", sql)
        self.assertIn("and o.fei not in (select fei from feis)", sql)


if __name__ == "__main__":
    unittest.main()
