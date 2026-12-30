"""[2026-12-28] 통합 검색 — 사람이 라이브에서 하나씩 쳐 본 회사 이름 165개·품질 낱말 50개를 그대로 시험한다.

- 다른 회사가 나오는 경우 0. 맞게 나오던 회사는 그대로.
- 옛 이름·영문 이름·줄임말은 근거 주소가 있는 것만(web/data/firm_aliases.json).
- 한 글자 다른 짧은 이름은 그 회사의 글로 잇지 않고 이름만 후보로 둔다.
"""
from __future__ import annotations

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

import render  # noqa: E402

WORD_JS = ROOT / "web" / "assets" / "word-match.js"   # 두 검색이 함께 쓰는 말 맞추기
CHECK = json.loads((ROOT / "tests/fixtures/search_check_2026_12_28.json").read_text(encoding="utf-8"))
WORDS = json.loads((ROOT / "web/data/search_synonyms.json").read_text(encoding="utf-8"))


def node(body: str, data: dict) -> object:
    s = WORD_JS.read_text(encoding="utf-8").replace("    compact: compact,", "    compact: compact, firmIndex: firmIndex,", 1)
    code = ("const D=" + json.dumps(data) + ",window={};new Function('window'," + json.dumps(s) + ")(window);const X=window.GRM_WORDS;" + body)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t.js"
        p.write_text(code, encoding="utf-8")
        r = subprocess.run(["node", str(p)], capture_output=True, encoding="utf-8", timeout=120)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
class FirmCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        names = {**CHECK["names"], "alias": render._load_firm_aliases(),
                 "ko": [{"k": r["ko"], "q": r["q"]} for r in render._load_firm_names_ko()]}
        cls.names = names
        cls.got = node("""const ix=X.firmIndex(D.names),lk={terms:[]};
const L=r=>r?r.list.map(x=>x.n):null;
process.stdout.write(JSON.stringify(D.q.map(q=>{const r=X.readNames(ix,lk,D.names,q),n=r?null:X.nearFirms(ix,lk,D.names,q);
return {read:L(r),near:n&&{sure:n.sure,list:[].concat(...n.names.map(y=>L(X.readNames(ix,lk,D.names,y))||[]))}}})))""",
                       {"names": names, "q": [x["q"] for x in CHECK["firms"]]})

    def test_all_165_names_lead_to_the_right_firm(self) -> None:
        self.assertEqual(len(CHECK["firms"]), 165)
        self.assertEqual(sum(x["was"] == "맞음" for x in CHECK["firms"]), 124)
        for x, g in zip(CHECK["firms"], self.got):
            with self.subTest(q=x["q"], want=x["want"]):
                if x["how"] == "firm":
                    self.assertIn(x["top"], g["read"] or [])
                elif x["how"] in ("sure", "near"):
                    self.assertIsNone(g["read"])
                    self.assertEqual(g["near"]["sure"], x["how"] == "sure")
                    self.assertIn(x["top"], g["near"]["list"])
                else:   # 적합판정 목록에서 찾거나 자료가 없는 이름 — 다른 업체를 끌어오지 않는다
                    self.assertFalse(g["read"])
                    self.assertIsNone(g["near"])

    def test_one_letter_apart_firms_stay_apart(self) -> None:
        """이름표에서 그 업체를 빼고 쳐도 한 글자 다른 업체의 글로 가지 않는다."""
        got = node("""process.stdout.write(JSON.stringify(D.q.map(([q,off])=>{const f={...D.names,alias:[],pairs:[],firms:D.names.firms.filter(x=>!x[0].toLowerCase().includes(off))};
const n=X.nearFirms(X.firmIndex(f),{terms:[]},f,q);return !!(n&&n.sure)})))""",
                   {"names": self.names, "q": [["동구제약", "동구"], ["동국제약", "동국"], ["대원제약", "대원"], ["대웅제약", "대웅"],
                                               ["Daewon", "daewon"], ["Daewoo", "daewoo"], ["Covalent", "covalent"], ["Pantheon", "pantheon"]]})
        self.assertEqual(got[:6] + got[7:], [False] * 7)

    def test_same_firm_same_list_whatever_the_spelling(self) -> None:
        sets = [["GSK", "글락소스미스클라인", "지에스케이", "GlaxoSmithKline", "글락소"], ["MSD", "엠에스디"], ["SunPharma", "Sun Pharma", "선 파마", "썬파마"]]
        got = node("""const ix=X.firmIndex(D.names);process.stdout.write(JSON.stringify(D.q.map(g=>g.map(q=>
X.readNames(ix,{terms:[]},D.names,q).list.map(f=>f.n).sort()))))""", {"names": self.names, "q": sets})
        for names, lists in zip(sets, got):
            for q, x in zip(names, lists):
                self.assertEqual(x, lists[0], q)
        self.assertFalse([n for n in got[1][0] if "Nantong" in n], "독일 머크의 공장은 MSD 가 아니다")

    def test_every_alias_has_a_public_source(self) -> None:
        d = json.loads(render.FIRM_ALIASES_FILE.read_text(encoding="utf-8"))
        for r in d["names"]:
            self.assertRegex(r["source"], r"^https://", r["k"])
            self.assertIn(r["kind"], ("former", "merged", "english", "short"))
        keys = [k.lower() for r in d["names"] for k in r["k"]]
        self.assertEqual(len(keys), len(set(keys)))


class WordCheckTests(unittest.TestCase):
    def test_term_cards_exist_in_glossary(self) -> None:
        self.assertEqual(len(CHECK["terms"]), 50)
        text = (ROOT / "web/data/glossary.json").read_text(encoding="utf-8")
        for k, name in WORDS["card"].items():
            self.assertEqual(k, re.sub(r"\s", "", k).lower())
            self.assertIn(f'"{name}"', text)

    def test_field_words_are_known(self) -> None:
        """현장에서 쓰는 말(위수탁·감사증적·정온)을 사전의 말로 알아듣는다. '~' 말은 다른 말을 칠 때 찾지 않는다."""
        by = {f.strip("~"): g.lstrip("=").split("|") for g in WORDS["groups"] for f in g.lstrip("=").split("|")}
        for word, same in (("위수탁", "위탁"), ("감사증적", "감사추적"), ("정온", "콜드체인"), ("정온유지", "콜드체인")):
            self.assertIn(same, by[word])
        self.assertIn("~정온", by["콜드체인"])
        for q in ("낙하균", "침강균", "부유균", "표면균"):
            self.assertEqual(WORDS["card"][q], "생균 환경모니터링")

    @unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
    def test_former_name_beats_a_similar_one(self) -> None:
        """'한올제약'은 한솔제약의 오타가 아니라 한올바이오파마의 옛 이름이다."""
        names = {"schema": "grm-firm-names/v1", "common": [], "pairs": [], "ko": [], "alias": render._load_firm_aliases(),
                 "firms": [["한솔제약(주)", ["한솔제약(주)"], 6], ["한올바이오파마(주)", ["한올바이오파마(주)"], 10]]}
        got = node("""process.stdout.write(JSON.stringify(X.readNames(X.firmIndex(D.names),{terms:[]},D.names,"한올제약").list.map(f=>f.n)))""", {"names": names})
        self.assertEqual(got, ["한올바이오파마(주)"])
