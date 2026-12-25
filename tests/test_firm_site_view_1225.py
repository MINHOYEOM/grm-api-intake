"""[2026-12-25 대표 승인] 업체 화면 '제조소별 기록' — FEI 로 나눠 보기.

실제 web/assets/firm.js 를 node 의 작은 가짜 DOM(test_firm_history_1223 의 하네스)에서 돌려 확인한다:
- 제조소 = FEI. 이름이 같아도 FEI 가 다르면 다른 줄, 이름 표기가 달라도 FEI 가 같으면 한 줄(표기는 모두 보인다).
- FEI 없는 기록은 빼지 않고 '제조소 확인 안 됨' 한 줄 — 제조소 줄 건수 합 + 확인 안 됨 = 전체.
- 최근 5곳 + '제조소 더 보기 · N곳'(접힌 줄도 DOM 에 있다), '확인 안 됨'은 늘 마지막.
- 하나를 고르면 '전체 제조소 보기'와 고른 줄 둘만 남고 기록이 그 제조소로 좁혀진다.
- 제조소가 1곳이면 목록이 없고 종전 화면 그대로. 머리줄의 '사업장 N곳'은 없다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import test_firm_history_1223 as base

FIRM_JS = base.FIRM_JS
EN_JSON = base.EN_JSON
TEMPLATE = base.TEMPLATE

# 클릭 단계를 넣는다: sc.clickSites = 누를 버튼 글자(앞부분 일치)들을 차례로.
HARNESS = base.HARNESS.replace(
    "  const docs = ids['fp-docs'];\n  process.stdout.write(",
    "  const docs0 = ids['fp-docs'];\n"
    "  (sc.clickSites || []).forEach(function (label) {\n"
    "    const b = (function find(n) { if (n.tagName === 'BUTTON' && /^fh-site/.test(n.className)\n"
    "        && n.textContent.indexOf(label) === 0) return n;\n"
    "      for (const c of n.children) { const f = find(c); if (f) return f; } return null; })(docs0);\n"
    "    if (!b) throw new Error('no button ' + label);\n"
    "    b.listeners.click.forEach(f => f());\n"
    "  });\n"
    "  const docs = ids['fp-docs'];\n  process.stdout.write(",
)
assert HARNESS != base.HARNESS


def _site(name, city, state="", country="United States"):
    return {"name": name, "city": city, "state": state, "country": country}


def _insp(n, fei, at, site, verdict="VAI"):
    return {"event_id": f"fdainsp|{n}", "kind": "fda_inspection", "at": at, "occurred_on": at, "published_on": at,
            "fei": fei, "verdict": verdict, "same_inspection_as": None, "source_ref": str(n),
            "alert_no": None, "active": None, "site": site}


# 7 제조소(FEI) — F1·F2 는 이름이 같은데 FEI 가 다르다, F3 는 이름 표기가 둘. FEI 없는 기록 2건(경고서한·수입경보).
EVENTS = {"firm_key": "acme", "sites": 7, "events": [
    _insp(1, "1000000001", "2026-05-01", _site("Acme Pharma", "Ripley", "MS")),
    _insp(2, "1000000001", "2021-03-01", _site("Acme Pharma", "Ripley", "MS")),
    _insp(3, "1000000002", "2025-09-01", _site("Acme Pharma", "Dorval", "QC", "Canada")),
    _insp(4, "1000000003", "2025-01-10", _site("Acme Pharma Inc", "Dayton", "OH")),
    _insp(5, "1000000003", "2020-01-10", _site("ACME PHARMA, INC.", "Dayton", "OH")),
    _insp(6, "1000000004", "2024-06-01", _site("Acme Pharma", "Austin", "TX")),
    _insp(7, "1000000005", "2023-06-01", _site("Acme Pharma", "Reno", "NV")),
    _insp(8, "1000000006", "2022-06-01", _site("Acme Pharma", "Tulsa", "OK")),
    _insp(9, "1000000007", "2019-06-01", _site("Acme Pharma", "Boise", "ID")),
    {"event_id": "fdawl|rawsig-wl", "kind": "fda_warning_letter", "at": "2026-06-23", "occurred_on": None,
     "published_on": "2026-06-23", "fei": None, "verdict": None, "same_inspection_as": None,
     "source_ref": "rawsig-wl", "alert_no": None, "active": None, "site": None},
    {"event_id": "ia|66-40|US|ACME", "kind": "fda_import_alert", "at": "2024-04-03", "occurred_on": None,
     "published_on": "2024-04-03", "fei": None, "verdict": None, "same_inspection_as": None,
     "source_ref": "66-40|US|ACME", "alert_no": "66-40", "active": True,
     "listed_as_of": "2026-12-23", "site": None},
]}
INSP = {"firm_key": "acme", "scope": {"fiscal_year_min": 2009, "fiscal_year_max": 2026},
        "totals": {"inspections": 9, "nai": 0, "vai": 9, "oai": 0, "sites": 7,
                   "first_inspection_end_date": "2019-06-01", "last_inspection_end_date": "2026-05-01"},
        "inspections": []}
DOCS = (base.DOC_WL,)


def _btns(res):
    return [n for n in res["tree"] if n.get("tag") == "BUTTON" and (n.get("cls") or "").startswith("fh-site")]


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class FirmSiteViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="firm_site_"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.en = json.loads(EN_JSON.read_text(encoding="utf-8"))

    def run_case(self, *, lang="ko", events=EVENTS, docs=DOCS, insp=INSP, clicks=()):
        sc = {"lang": lang, "key": "acme", "profile": base._profile(list(docs)), "insp": insp,
              "events": events, "clickCat": False, "clickSites": list(clicks),
              "i18n": self.en if lang == "en" else None}
        p = self.tmp / f"sc_{lang}_{len(clicks)}_{abs(hash(tuple(clicks)))}.json"
        p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        out = subprocess.check_output(["node", "-e", HARNESS, str(FIRM_JS), str(p)], encoding="utf-8", timeout=60)
        return json.loads(out)

    def site_rows(self, res):
        """제조소 목록의 줄: (이름, 보조, 건수 글자, 접힘 여부)."""
        rows, hidden = [], set()
        tree = res["tree"]
        for i, n in enumerate(tree):
            if n.get("cls") == "fh-site-fold":
                d = n["d"]
                for m in tree[i + 1:]:
                    if m["d"] <= d:
                        break
                    hidden.add(id(m))
        for i, n in enumerate(tree):
            if n.get("tag") != "BUTTON" or not (n.get("cls") or "").startswith("fh-site "[:7]):
                continue
            if n["cls"] == "fh-site-more":
                continue
            kids = []
            for m in tree[i + 1:]:
                if m["d"] <= n["d"]:
                    break
                kids.append(m)
            get = lambda c: next((m.get("own") or "" for m in kids if m.get("cls") == c), "")
            rows.append((get("fh-site-n"), get("fh-site-s"), get("fh-site-c"), id(n) in hidden, "on" in n["cls"].split()))
        return rows

    def test_rows_split_by_fei_and_counts_add_up(self):
        res = self.run_case()
        text = res["text"]
        self.assertIn("제조소별 기록", text)
        rows = self.site_rows(res)
        names = [r[0] for r in rows]
        self.assertEqual(names[0], "전체")
        self.assertEqual(names[-1], "제조소 확인 안 됨")
        # FEI 7곳 = 7줄(이름이 같아도 FEI 가 다르면 다른 줄).
        sites = rows[1:-1]
        self.assertEqual(len(sites), 7)
        self.assertEqual(len({r[1] for r in sites}), 7)
        self.assertTrue(any(r[0] == "Ripley, MS, United States" for r in sites))
        self.assertTrue(any(r[0] == "Dorval, QC, Canada" for r in sites))
        # 같은 FEI 의 이름 표기 둘은 한 줄에 모두.
        dayton = next(r for r in sites if r[0].startswith("Dayton"))
        self.assertEqual(dayton[1], "Acme Pharma Inc / ACME PHARMA, INC. · FEI 1000000003")
        # 합: 제조소 줄 + 확인 안 됨 = 전체.
        n = lambda r: int(re.match(r"(\d+)건", r[2]).group(1))
        self.assertEqual(sum(n(r) for r in sites) + n(rows[-1]), n(rows[0]))
        self.assertEqual(n(rows[-1]), 2)
        # 최근 기록 순: 맨 위는 2026-05-01 의 Ripley.
        self.assertTrue(sites[0][0].startswith("Ripley") and sites[0][2].endswith("2026-05-01"))

    def test_first_five_then_more_and_unknown_last(self):
        res = self.run_case()
        rows = self.site_rows(res)
        sites = rows[1:-1]
        self.assertEqual([r[3] for r in sites], [False] * 5 + [True] * 2)
        self.assertFalse(rows[-1][3])   # '확인 안 됨'은 접지 않는다
        more = [n for n in res["tree"] if n.get("cls") == "fh-site-more"]
        self.assertEqual(len(more), 1)
        self.assertEqual(more[0]["own"], "제조소 더 보기 · 2곳")

    def test_pick_site_collapses_to_two_rows_and_filters(self):
        res = self.run_case(clicks=["Dayton"])
        rows = self.site_rows(res)
        self.assertEqual([r[0] for r in rows], ["전체 제조소 보기", "Dayton, OH, United States"])
        self.assertTrue(rows[1][4])
        self.assertFalse([n for n in res["tree"] if n.get("cls") == "fh-site-more"])
        items = [n for n in res["tree"] if n.get("cls") == "fh-item"]
        self.assertEqual(len(items), 2)
        # 고른 제조소의 줄마다 제조소 이름을 되풀이하지 않는다.
        self.assertFalse([n for n in res["tree"] if n.get("cls") == "fp-insp-site"])
        # 다시 '전체 제조소 보기' → 전체로.
        back = self.run_case(clicks=["Dayton", "전체 제조소 보기"])
        self.assertEqual(len(self.site_rows(back)), 9)
        self.assertEqual(len([n for n in back["tree"] if n.get("cls") == "fh-item"]), 11)

    def test_pick_unknown_keeps_records(self):
        res = self.run_case(clicks=["제조소 확인 안 됨"])
        rows = self.site_rows(res)
        self.assertEqual([r[0] for r in rows], ["전체 제조소 보기", "제조소 확인 안 됨"])
        items = [n for n in res["tree"] if n.get("cls") == "fh-item"]
        self.assertEqual(len(items), 2)
        text = res["text"]
        self.assertIn("FDA 경고서한", text)
        self.assertIn("FDA 수입경보 66-40", text)
        # 고른 목록 안에서는 줄마다 '확인 안 됨'을 되풀이하지 않는다(목록 줄 하나만).
        self.assertEqual(text.count("제조소 확인 안 됨"), 1)

    def test_single_site_unchanged(self):
        res = self.run_case(events=base.EVENTS, docs=(base.DOC_WL, base.DOC_483), insp=base.INSP)
        self.assertFalse(_btns(res))
        self.assertNotIn("제조소별 기록", res["text"])
        self.assertFalse([n for n in res["tree"] if n.get("cls") == "fh-list"])

    def test_header_has_no_site_count(self):
        res = self.run_case()
        self.assertNotIn("사업장", res["sub"])
        self.assertIn("실사 9건", res["sub"])

    def test_english(self):
        res = self.run_case(lang="en")
        text = res["text"]
        for s in ("Records by site", "All", "2 more sites", "Site not identified", "FEI 1000000003"):
            self.assertIn(s, text)
        self.assertIsNone(re.search(r"[가-힣]", text + res["sub"]), text)
        picked = self.run_case(lang="en", clicks=["Dayton"])
        self.assertIn("All sites", picked["text"])
        self.assertIsNone(re.search(r"[가-힣]", picked["text"]), picked["text"])


class FirmCountFontTest(unittest.TestCase):
    def test_korean_counts_are_not_mono(self):
        """'14건'·'문서 7건'은 한글이 섞인 글자 — 고정폭 글꼴에 두면 윈도우에서 굴림체로 떨어진다. 기타 줄은 빈 막대도 없다."""
        css = TEMPLATE.read_text(encoding="utf-8")
        for cls in (".fp-cat-count{", ".fp-rep-docs{"):
            rule = css[css.index(cls):]
            self.assertNotIn("var(--mono)", rule[:rule.index("}")], cls)
        self.assertIn(".fp-cat-track.none{background:transparent}", css)
        self.assertIn('"fp-cat-track" + (rest ? " none" : "")', FIRM_JS.read_text(encoding="utf-8"))


class FirmSiteViewContractTest(unittest.TestCase):
    def test_no_explainer_and_no_pill(self):
        src = FIRM_JS.read_text(encoding="utf-8")
        block = src[src.index("var SITE_SHOW"):src.index("  function renderHistory() {")]
        # 화면 문구는 짧은 이름뿐 — 문장 끝(다/요)으로 끝나는 화면 문구가 없다.
        for k in re.findall(r'_t\("((?:[^"\\]|\\.)*)"', block):
            self.assertNotRegex(k, r"(다|요)\.?$", k)
        css = TEMPLATE.read_text(encoding="utf-8")
        rules = "\n".join(l for l in css.splitlines() if ".fh-site" in l or ".fh-sites" in l)
        self.assertNotIn("border-radius", rules)
