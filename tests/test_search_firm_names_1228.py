"""[2026-12-28] 통합 검색 — 업체 이름은 이름으로 읽는다(web/assets/search.js readFirms · render.build_firm_names).

- 여러 업체에 걸리는 말은 나란히, 그 이름을 그대로 치면 그 업체가 맨 위.
- 국문·영문·글자 이름(LG↔엘지)·띄어쓰기·회사 꼴이 달라도 같은 업체. 이름이 비슷하기만 한 업체는 따로.
- 그 업체들의 글만 업체 키로 읽는다 — '동아' 가 '일동아드리아…' 문장에 걸리지 않는다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "web")]

from tests.test_search_cert_firms_1224 import H  # noqa: E402

SEARCH_JS = ROOT / "web" / "assets" / "search.js"
WORD_JS = ROOT / "web" / "assets" / "word-match.js"   # 두 검색이 함께 쓰는 말 맞추기
FIRMS = [["동아제약(주)", ["동아제약(주)"], 2], ["동아에스티(주)", ["동아에스티(주)"], 6],
         ["일동제약(주)", ["일동제약(주)"], 23], ["(주)엘지화학", ["(주)엘지화학"], 15],
         ["(주)대웅제약", ["(주)대웅제약"], 15], ["대웅바이오(주)", ["대웅바이오(주)"], 8],
         ["Daewoong Pharmaceutical Co. Ltd.", ["daewoong pharmaceutical"], 10],
         ["(주)휴온스", ["(주)휴온스"], 9], ["(주)휴온스메디텍", ["(주)휴온스메디텍"], 4], ["Huons Co., Ltd.", ["huons"], 10],
         ["제이더블유중외제약(주)", ["제이더블유중외제약(주)"], 6], ["한미약품(주)", ["한미약품(주)"], 12],
         ["(주)유한양행", ["(주)유한양행"], 1], ["대한뉴팜(주)", ["대한뉴팜(주)"], 3],
         ["Pfizer Inc.", ["pfizer"], 6], ["Hospira Inc. A Pfizer Company", ["hospira a pfizer"], 32],
         ["Sun Pharmaceutical Industries Limited", ["sun pharmaceutical industries"], 126],
         ["Zhejiang Hisun Pharmaceuticals", ["zhejiang hisun pharmaceuticals"], 7],
         ["Colgate-Palmolive/Tom&#039;s of Maine, Inc.", ["colgate-palmolive/tom's of maine"], 3],
         ["The Compounding Pharmacy", ["compounding pharmacy"], 2], ["Par Sterile Products LLC", ["par sterile products"], 3]]
NAMES = {"schema": "grm-firm-names/v1", "firms": FIRMS,
         "common": ["compounding", "pharmacy", "sterile", "products", "대한"],
         "ko": [{"k": ["화이자"], "q": ["pfizer"]}, {"k": ["콜게이트파몰리브"], "q": ["colgate"]}],
         "pairs": [{"ko": "휴온스", "en": "Huons Co., Ltd.", "k": ["(주)휴온스", "huons"], "s": True}],
         "alias": [{"k": ["엘지생명"], "q": ["엘지화학"], "o": 1}]}
LOOKUP = {"schema": "grm-lookup/v1", "lang": "ko", "clauses": [], "firms": [
    {"slug": "donga-st", "n": "동아에스티(주)", "d": 2, "f": 6, "a": ["MFDS"], "l": "2026-06-25", "m": "동아에스티(주) | 동아에스티(주)"}],
    "terms": [{"id": "minimal", "n": "최소 조작", "s": "", "m": "minimal manipulation", "e": "", "q": "minimal manipulation", "c": 25, "r": [], "g": []}]}


@unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
class ReadFirmsTests(unittest.TestCase):
    def read(self, *queries: str) -> list[list[str]]:
        """[그대로 친 이름이 있나, 그 이름…, '|', 나란히 보일 이름…]"""
        s = WORD_JS.read_text(encoding="utf-8").replace("    compact: compact,", "    compact: compact, firmIndex: firmIndex, readFirms: readFirms,", 1)
        code = ("const window={};new Function('window'," + json.dumps(s) + ")(window);const R=window.GRM_WORDS;"
                "const fn=" + json.dumps(NAMES) + ",lk=" + json.dumps(LOOKUP) + ",ix=R.firmIndex(fn);"
                "process.stdout.write(JSON.stringify(" + json.dumps(list(queries)) + ".map(q=>{const r=R.readFirms(ix,lk,fn,q);"
                "return r?r.list.filter(x=>x.rank===0).map(x=>x.n).concat('|',r.list.filter(x=>x.rank).map(x=>x.n)):null})))")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t.js"
            p.write_text(code, encoding="utf-8")
            r = subprocess.run(["node", str(p)], capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_shared_head_shows_every_firm(self) -> None:
        donga, daewoong = self.read("동아", "대웅")
        self.assertEqual(donga, ["|", "동아에스티(주)", "동아제약(주)"])
        self.assertEqual(daewoong[:3], ["|", "(주)대웅제약", "대웅바이오(주)"])

    def test_same_firm_other_spellings(self) -> None:
        for q in ("동아에스티", "동아ST", "동아 에스티", "Dong-A ST", "동아에스티(주)", "(주)동아에스티"):
            self.assertEqual(self.read(q)[0], ["동아에스티(주)", "|"], q)
        got = self.read("LG화학", "LG Chem", "유한 양행", "Hanmi", "JW중외")
        self.assertEqual(got[:3], [["(주)엘지화학", "|"], ["(주)엘지화학", "|"], ["(주)유한양행", "|"]])
        self.assertEqual(got[3:], [["|", "한미약품(주)"], ["|", "제이더블유중외제약(주)"]])

    def test_confirmed_pair_together_affiliate_apart(self) -> None:
        ko, en = self.read("휴온스", "Huons")
        self.assertEqual(ko, ["(주)휴온스", "Huons Co., Ltd.", "|", "(주)휴온스메디텍"])
        self.assertEqual(sorted(en[:2]), ["(주)휴온스", "Huons Co., Ltd."])

    def test_foreign_names(self) -> None:
        pf, sun, colgate = self.read("화이자", "Sun Pharma", "colgate palmolive toms")
        self.assertEqual(pf, ["Pfizer Inc.", "|", "Hospira Inc. A Pfizer Company"])
        self.assertEqual(sun, ["|", "Sun Pharmaceutical Industries Limited"], "Hisun 은 Sun 이 아니다")
        self.assertEqual(colgate, ["|", "Colgate-Palmolive/Tom&#039;s of Maine, Inc."])
        self.assertEqual(self.read("콜게이트")[0], colgate)

    def test_ordinary_words_are_not_firms(self) -> None:
        self.assertEqual(self.read("대한", "sterile products", "pharmacy", "minimal manipulation", "ㄷㅇ"), [None] * 5)


@unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
class ScreenTests(unittest.TestCase):
    def go(self, q: str, lang: str = "ko", down: bool = False, words: "dict | None" = None, **extra) -> dict:
        rows = [{"finding_id": f"f{i}", "source": "MFDS", "document_type": t, "agency": "MFDS", "published_date": d, "firm_key": k}
                for i, (t, d, k) in enumerate([("gmp-inspection", "2026-06-25", "동아제약(주)"), ("admin-action", "2026-05-01", "동아에스티(주)"),
                                               ("recall-quality", "2026-04-15", "동아제약(주)")])]
        h = H.replace("  return resp(404, {});\n}", """
  if (u.endsWith('firm-names.json')) return resp(200, sc.names);
  if (u.endsWith('search-words.json') && sc.words) return resp(200, sc.words);
  if (u.endsWith('/rpc/firm_mfds_timeline')) return resp(200, { certs: [{}, {}], events: [] });
  if (u.includes('/rest/v1/findings?') && sc.restDown) return resp(503, {});
  if (u.includes('/rest/v1/findings?')) { const q = decodeURIComponent(u); if (q.includes('imatch')) return resp(200, [], sc.restMs);
    return resp(200, q.includes('finding_text') ? sc.rows.map(r => ({ finding_id: r.finding_id, finding_text: '문장 ' + r.finding_id, finding_text_ko: '', evidence_url: 'https://e.example/' + r.finding_id, document_id: r.finding_id }))
      : sc.rows.filter(r => q.includes('"' + r.firm_key + '"'))); }
  return resp(404, {});
}""", 1)
        i18n = json.loads((ROOT / "web/data/i18n/en.json").read_text(encoding="utf-8")) if lang == "en" else None
        sc = {"q": q, "lang": lang, "lookup": LOOKUP, "names": NAMES, "rows": rows, "i18n": i18n,
              "findings": {"documents": [], "totals": {"findings": 0}, "facets": {}}, "certMs": 200, "restDown": down, "words": words, **extra}
        h = h.replace("hits: $('sr-hits')", "kids: $('sr-hits').children.length, hits: $('sr-hits')", 1)
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "sc.json"
            sp.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(["node", "-e", h, str(SEARCH_JS), str(sp)], capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return json.loads(r.stdout)

    def test_counts_on_card_add_up_to_list(self) -> None:
        r = self.go("동아")["end"]
        self.assertIn("동아제약(주)지적 2건 · 적합판정 2건 · 식약처 · 최근 공개 2026-06-25", r["best"])
        self.assertIn("동아에스티(주)지적 1건", r["best"])
        self.assertEqual((r["hits"], r["head"]), (3, "지적 문장 3건"))
        self.assertIn("findings/firm/donga-st/", " ".join(x["href"] for x in r["bestLinks"]))

    def test_firm_text_never_uses_sentence_search(self) -> None:
        self.assertNotIn("findings_search", self.go("동아")["calls"])

    def test_failure_is_not_reported_as_nothing(self) -> None:
        r = self.go("동아", down=True)
        self.assertNotIn("findings_search", r["calls"])
        self.assertIn("불러오지 못했습니다", r["end"]["note"])
        self.assertIn("동아에스티(주)", r["end"]["best"])

    def test_similar_name_is_not_shown_as_the_firm(self) -> None:
        words = {"schema": "grm-search-synonyms/v1", "groups": [], "soft": []}
        r = self.go("동아재약", words=words)["end"]   # 앞이름이 그대로고 뒷말만 틀렸다 — 글까지 보이되 무엇으로 찾았는지 적는다
        self.assertTrue(r["best"].startswith("비슷한 이름의 업체"), r["best"])
        self.assertIn("‘동아제약’(으)로 찾았습니다", r["fix"])
        self.assertEqual(r["hits"], 2)
        r = self.go("동마제약", words=words)["end"]   # 앞이름이 틀렸어도 비슷한 업체가 하나뿐이면 글까지
        self.assertIn("‘동마제약’ 결과가 없어 ‘동아제약’(으)로 찾았습니다", r["fix"])
        self.assertEqual((r["hits"], r["note"]), (2, ""))

    def test_corrected_name_is_said_right_under_the_search_box(self) -> None:
        """고쳐 찾았다는 말은 검색창 바로 아래, 업체 칸 위. 고치지 않았으면 비어 있다."""
        words = {"schema": "grm-search-synonyms/v1", "groups": [], "soft": []}
        page = (ROOT / "web/templates/search.html").read_text(encoding="utf-8")
        at = [page.index(x) for x in ('class="sr-form"', 'id="sr-fix"', 'id="sr-best"', 'id="sr-hits"', 'id="sr-note"')]
        self.assertEqual(at, sorted(at))
        self.assertIn('id="sr-hits-sec"', page)   # 비슷한 이름만 있을 때 숨기는 빈 제목 줄
        self.assertIn('.sr-sec[hidden]{display:none}', page)
        en = self.go("동마제약", "en", words=words)["end"]
        self.assertEqual((en["fix"], en["note"]), ("No results for ‘동마제약’ — showing results for ‘동아제약’.", ""))
        self.assertEqual(self.go("동아")["end"]["fix"], "")

    def test_two_similar_names_leave_no_loading_bars(self) -> None:
        """비슷한 업체가 둘이면 고르게 두고, 기다리는 동안 그린 회색 막대는 남기지 않는다."""
        words = {"schema": "grm-search-synonyms/v1", "groups": [], "soft": []}
        names = {**NAMES, "firms": NAMES["firms"] + [["삼아제약(주)", ["삼아제약(주)"], 3], ["삼의제약(주)", ["삼의제약(주)"], 2]]}
        r = self.go("삼오제약", words=words, names=names, restMs=900)["end"]
        self.assertTrue(r["best"].startswith("비슷한 이름의 업체"), r["best"])
        self.assertIn("삼아제약", r["best"])
        self.assertIn("삼의제약", r["best"])
        self.assertEqual((r["fix"], r["note"]), ("‘삼오제약’ 결과가 없습니다.", ""))
        self.assertEqual(len(r["bestLinks"]), 2)   # 이름을 바로 누를 수 있다
        en = self.go("삼오제약", "en", words=words, names=names)["end"]
        self.assertEqual((en["fix"], en["note"]), ("No results for ‘삼오제약’.", ""))
        self.assertEqual((r["hits"], r["kids"]), (0, 0))

    def test_certificate_only_firm_is_not_taken_for_a_typo(self) -> None:
        """지적은 없고 적합판정만 있는 진짜 업체 이름은 비슷한 다른 업체로 바꾸지 않는다."""
        words = {"schema": "grm-search-synonyms/v1", "groups": [], "soft": []}
        r = self.go("동마제약", words=words, cert={"items": [{"certs": 1, "firm_key": "동마제약(주)", "firm_name": "동마제약(주)"}]})["end"]
        self.assertIn("동마제약(주)", r["best"])
        self.assertNotIn("동아제약", r["best"] + r["fix"] + r["note"])
        # 적합판정 목록을 묻지 못했으면 진짜 업체일 수 있다 — 이름만 후보로 두고 글로 잇지 않는다.
        for bad in ({"certStatus": 500}, {"cert": {"message": "x"}}):
            r = self.go("동마제약", words=words, **bad)["end"]
            self.assertEqual((r["hits"], r["kids"]), (0, 0), bad)
            self.assertEqual((r["fix"], r["note"]), ("‘동마제약’ 결과가 없습니다.", ""))

    def test_former_name_opens_the_current_firm(self) -> None:
        r = self.go("엘지생명")["end"]
        self.assertTrue(r["best"].startswith("업체"), r["best"])
        self.assertIn("(주)엘지화학", r["best"])
        self.assertIn("옛 이름 엘지생명", r["best"])

    def test_english_screen_shows_firm_not_zero(self) -> None:
        r = self.go("동아ST", "en")["end"]
        self.assertIn("1 finding", r["best"])
        self.assertEqual(r["hits"], 1)


class NameTableTests(unittest.TestCase):
    def test_every_public_firm_and_common_words(self) -> None:
        import render
        docs = [{"document_id": f"d{i}", "firm_key": f"firm{i}", "firm_name": f"Firm{i} Inc.", "findings": [{"text_ko": "", "text_orig": "oral product"}]}
                for i in range(render.FIRM_COMMON_WORD_DOCS)]
        recs = [{"document_id": "r1", "firm_key": "oral science", "firm_name": "Oral Science Inc.", "n_findings": 2, "gist": "aurobindo"},
                {"document_id": "r2", "firm_key": "(주)하나", "firm_name": "(주)하나", "n_findings": 1, "gist": ""}]
        out = render.build_firm_names(docs, recs, [{"ko": ["화이자"], "q": ["pfizer"]}], [])
        self.assertEqual(len(out["firms"]), len(docs) + 2)
        self.assertIn(["Oral Science Inc.", ["oral science"], 2], out["firms"])
        self.assertIn("oral", out["common"])
        self.assertNotIn("science", out["common"])

    def test_pairs_only_address_evidence_is_same_firm(self) -> None:
        import render
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.json"
            self.assertEqual(render._load_firm_pairs(p), [])
            p.write_text(json.dumps({"firms": [
                {"ko": "가", "en": "A", "ko_keys": ["가"], "en_keys": ["a"], "evidence": "address"},
                {"ko": "나", "en": "B", "ko_keys": ["나"], "en_keys": ["b"], "evidence": "city"}]}), encoding="utf-8")
            self.assertEqual([(x["k"], x["s"]) for x in render._load_firm_pairs(p)], [(["가", "a"], True), (["나", "b"], False)])


if __name__ == "__main__":
    unittest.main()
