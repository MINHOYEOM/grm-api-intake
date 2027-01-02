"""[2026-12-28] 통합 검색 — 용어·낱말 검색(web/assets/search.js buildPlan·termRows · web/data/search_synonyms.json).

- 국문 원문(식약처)·국문 번역·영문을 함께 찾는다. 같은 말은 어떻게 쳐도 같은 건수.
- 띄어 쓴 두 낱말은 같은 글에 함께 있는 것. 없으면 낱말을 빼서라도 보이고, 무엇으로 찾았는지 적는다.
- 못 받은 것을 0건으로 적지 않는다.
서버의 정규식 조건은 시험이 같은 식으로 흉내 낸다(imatch = 대소문자 없는 정규식).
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

from tests.test_search_cert_firms_1224 import H  # noqa: E402

SEARCH_JS = ROOT / "web" / "assets" / "search.js"
WORDS = json.loads((ROOT / "web" / "data" / "search_synonyms.json").read_text(encoding="utf-8"))
LOOKUP = {"schema": "grm-lookup/v1", "lang": "ko", "firms": [], "agencies": [{"v": "MFDS", "n": "식약처", "p": "x/", "m": "식약처 | mfds"}],
          "clauses": [{"slug": "211-192", "n": "21 CFR 211.192", "t": "Production record review.", "d": 1, "f": 1, "m": "21 cfr 211.192 | 211.192", "r": []}],
          "terms": [{"id": i, "n": n, "s": "", "m": m, "e": "", "q": q, "c": 5, "r": [], "g": []} for i, n, m, q in (
              ("stability", "안정성시험", "stability testing | stability study", "Stability Testing"),
              ("smoke", "기류가시화 연구·스모크 스터디", "airflow visualization study (smoke study) | smoke test", "smoke study"),
              ("oos", "규격이탈 결과", "out-of-specification (oos) result | 기준일탈", "Out-of-Specification"))]}
ROWS = [
    # id, 기관, 날짜, 국문, 원문, 조항
    ("kr-stab", "MFDS", "2026-12-16", "안정성시험 중 기준을 초과했다.", "안정성시험 중 기준을 초과했다.", []),
    ("us-stab", "FDA", "2026-12-15", "안정성 시험 프로그램이 없다.", "There is no written stability testing program.", []),
    ("us-smoke", "FDA", "2026-11-13", "연기 시험을 하지 않았다.", "Smoke studies were not performed.", []),
    ("kr-air", "MFDS", "2026-02-25", "기류패턴 시험 주기가 없다.", "기류패턴 시험 주기가 없다.", []),
    ("kr-only", "MFDS", "2026-02-01", "규정을 벗어난 결과를 조사할 것.", "기준일탈 결과를 조사할 것.", []),
    ("glove", "FDA", "2026-06-23", "작업자의 장갑이 찢어져 있었다.", "Operator gloves were torn.", []),
    ("glove2", "FDA", "2026-12-01", "장갑을 소독하지 않았다.", "Gloves were not sanitized.", []),
    ("loose", "FDA", "2026-12-20", "나사가 풀려 있었다.", "Loose screws; choose the lot.", []),
    ("c192", "FDA", "2026-10-13", "불일치를 조사하지 않았다.", "Discrepancies were not investigated.", ["21 CFR 211.192"]),
]
REST = r"""
  if (u.endsWith('/rpc/findings_search_ranked') && sc.near) {
    const b = JSON.parse(o.body); calls.push('이어 찾음 ' + b.p_groups.length + ' ' + b.p_q);
    if (sc.near === 'down') return resp(500, {});
    return resp(200, { totals: {}, documents: sc.near.map(r => ({ document_id: 'd-' + r[0], source: 'FDA 483', firm_name: '업체 ' + r[0], published_date: '2026-01-01', evidence_url: 'https://e.example/' + r[0],
      findings: [{ finding_id: r[0], finding_text_ko: r[1], finding_text: 'x' }] })) });
  }
  if (u.endsWith('search-words.json')) return sc.words === 'html' ? Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse('<!doctype html>') })
    : sc.words ? resp(200, sc.words) : resp(404, {});
  if (u.endsWith('/rpc/search_term_rows')) {
    const b = JSON.parse(o.body);
    if (!sc.rpc) return resp(404, {});
    if (sc.down) return resp(500, {});
    const F = r => ({ finding_id: r[0], source: r[1] === 'MFDS' ? 'MFDS' : 'FDA 483', document_type: r[1] === 'MFDS' ? 'gmp-inspection' : 'fda-483', agency: r[1], published_date: r[2],
      firm_name: '업체 ' + r[0], firm_key: r[0], finding_text_ko: r[3], finding_text: r[4], document_id: r[0], evidence_url: 'https://e.example/' + r[0] });
    const m = (x, t) => x && new RegExp(x, 'i').test(t);
    const out = sc.rows.filter(r => b.p_groups.every(g => m(g.ko, r[3]) || m(g.en, r[4]) || (r[1] === 'MFDS' && m(g.ko, r[4])) || (g.k || []).some(k => r[5].includes(k) || (r[6] || []).includes(k))))
      .map(F).sort((a, b) => a.published_date < b.published_date ? 1 : -1);
    return resp(200, { n: sc.rpc === 'wide' ? 5000 : out.length, first: out.slice(0, 60), list: out.map(x => [x.finding_id, x.source, x.document_type, x.agency, x.published_date, x.firm_name, x.firm_key]) });
  }
  if (u.includes('/rest/v1/findings?')) {
    if (sc.down) return resp(503, {});
    const p = new URL(u).searchParams, all = sc.rows.map(r => ({ finding_id: r[0], source: r[1] === 'MFDS' ? 'MFDS' : 'FDA 483', document_type: r[1] === 'MFDS' ? 'gmp-inspection' : 'fda-483',
      agency: r[1], published_date: r[2], firm_name: '업체 ' + r[0], firm_key: r[0], finding_text_ko: r[3], finding_text: r[4], cfr_refs: r[5], document_id: r[0], evidence_url: 'https://e.example/' + r[0] }));
    let out = all;
    if (p.get('finding_id')) out = out.filter(r => p.get('finding_id').includes('"' + r.finding_id + '"'));
    if (p.get('agency')) out = out.filter(r => p.get('agency') === 'eq.' + r.agency);
    if (p.get('and')) p.get('and').split(/,(?=or\()/).forEach(g => { out = out.filter(r => {
      const kr = /and\(agency\.eq\.MFDS,finding_text\.imatch\."([^"]*)"\)/.exec(g), rest = g.replace(kr ? kr[0] : '\0', '');
      return (kr && r.agency === 'MFDS' && new RegExp(kr[1], 'i').test(r.finding_text))
        || [...rest.matchAll(/(finding_text(?:_ko)?)\.imatch\."([^"]*)"/g)].some(m => new RegExp(m[2], 'i').test(r[m[1]]))
        || [...rest.matchAll(/cfr_refs\.cs\."\[\\"([^\\]*)\\"\]"/g)].some(m => r.cfr_refs.includes(m[1])); }); });
    out.sort((a, b) => a.published_date < b.published_date ? 1 : -1);
    const cols = p.get('select').split(',');
    return resp(200, out.slice(+p.get('offset') || 0).slice(0, +p.get('limit') || 1000).map(r => Object.fromEntries(cols.map(c => [c, r[c]]))));
  }
  return resp(404, {});
}"""


@unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
class TermSearchTests(unittest.TestCase):
    RPC = None   # 231 search_term_rows 가 없을 때(404) — 종전 방식

    def go(self, q: str, pick=(), **extra) -> dict:
        h = H.replace("  return resp(404, {});\n}", REST, 1)
        h = h.replace("fetch(u, o) {", "fetch(u, o) {\n  if (/rpc.findings_search/.test(u)) calls.push('그때 보인 글 ' + snap().hits);", 1)
        h = h.replace("hits: $('sr-hits')", "texts: $('sr-hits').children.filter(c => c.className === 'sr-hit').map(c => c.textContent), hits: $('sr-hits')", 1)
        h = h.replace("const calls = [];", "const calls = [], area = new E('div'); ids['sr-more'] = new E('div'); area.appendChild(ids['sr-more']);", 1)
        h = h.replace("return { best:", "return { near: area.children.filter(c => c !== ids['sr-more']).map(c => c.children.map(x => x.children.map(y => y.textContent))), best:", 1)
        for old, new in pick:
            self.assertIn(old, h)
            h = h.replace(old, new, 1)
        lang = extra.pop("lang", "ko")
        i18n = json.loads((ROOT / "web/data/i18n/en.json").read_text(encoding="utf-8")) if lang == "en" else None
        sc = {"q": q, "lang": lang, "lookup": LOOKUP, "words": WORDS, "rows": ROWS, "i18n": i18n, "certMs": 50,
              "rpc": self.RPC, "findings": {"documents": [], "totals": {"findings": 0}, "facets": {}}, **extra}
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "sc.json"
            sp.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(["node", "-e", h, str(SEARCH_JS), str(sp)], capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return json.loads(r.stdout)

    def head(self, q: str, **extra) -> str:
        return self.go(q, **extra)["end"]["head"]

    def test_korean_agency_and_english_text_together(self) -> None:
        r = self.go("안정성시험")
        self.assertEqual(r["end"]["head"], "지적 문장 2건")
        self.assertNotIn("findings_search", r["calls"])

    def test_same_meaning_same_count(self) -> None:
        self.assertEqual({q: self.head(q) for q in ("smoke study", "스모크", "스모크 테스트", "기류패턴", "연기 시험")},
                         dict.fromkeys(("smoke study", "스모크", "스모크 테스트", "기류패턴", "연기 시험"), "지적 문장 2건"))
        # 국문 원문에만 있는 말도 찾고, OOS 가 loose·choose 에 걸리지 않는다
        self.assertEqual([self.head(q) for q in ("OOS", "기준일탈")], ["지적 문장 1건"] * 2)

    def test_two_words_in_one_finding(self) -> None:
        r = self.go("장갑 손상")["end"]
        self.assertEqual((r["head"], r["hits"]), ("지적 문장 1건", 1))

    def test_never_ends_at_zero_when_a_word_is_known(self) -> None:
        r = self.go("장갑 냉장고")["end"]
        self.assertEqual(r["head"], "지적 문장 2건")
        self.assertIn("‘장갑 냉장고’ 결과가 없어 ‘장갑’(으)로 찾았습니다.", r["fix"])

    def test_rare_term_beats_a_very_wide_one(self) -> None:
        """함께 있는 글이 없을 때, 남는 말이 너무 넓으면(200건 초과) 한두 건뿐인 드문 용어 쪽을 보인다."""
        term = {"s": "", "e": "", "q": "", "r": [], "g": []}
        look = {**LOOKUP, "terms": [*LOOKUP["terms"], {"id": "pupsit", "n": "PUPSIT", "m": "pupsit", "c": 1, **term},
                                    {"id": "risk", "n": "위험성 평가", "m": "risk assessment", "c": 588, **term}]}
        def rows(n):
            return [("pup", "FDA", "2026-01-01", "-", "PUPSIT was not performed.", [])] + [
                (f"r{i}", "FDA", "2026-02-01", "-", "The risk assessment was late.", []) for i in range(n)]
        wide = self.go("pupsit risk assessment", lookup=look, rows=rows(201))["end"]
        self.assertEqual((wide["head"], "PUPSIT" in wide["best"]), ("지적 문장 1건", True))
        self.assertIn("‘pupsit’(으)로 찾았습니다.", wide["fix"])
        self.assertEqual(self.go("pupsit risk assessment", lookup=look, rows=rows(200))["end"]["head"], "지적 문장 200건")   # 넓지 않으면 종전대로
        self.assertEqual(self.go("gloves risk assessment", lookup=look, rows=rows(201))["end"]["head"], "지적 문장 201건")     # 용어가 아닌 말로는 바꾸지 않는다

    # ── 비슷한 지적: 찾은 글이 적을 때 목록 아래에 이어 보인다 ──
    NEAR = [["glove", "작업자의 장갑이 찢어져 있었다."], ["far", "벽을 청소했다."], ["tape", "설비가 손상되어 교체했다."], ["swap", "장갑을 교체하지 않았다."]]

    def test_few_results_are_followed_by_near_findings(self) -> None:
        r = self.go("장갑 손상 교체", near=self.NEAR)
        self.assertEqual([c for c in r["calls"] if c.startswith("이어 찾음")], ["이어 찾음 3 장갑 손상 교체"])   # 한 번만
        (head,), rows = r["end"]["near"][0]
        self.assertEqual(head, "비슷한 지적")
        self.assertEqual([x.split(".")[0] for x in rows], ["장갑을 교체하지 않았다", "설비가 손상되어 교체했다"])   # 위에 나온 글·무관한 글은 빠지고, 장갑이 있는 글이 먼저
        self.assertIn("업체 swap · 2026-01-01", rows[0])
        alone = self.go("장갑 손상 교체", near=[])["end"]
        self.assertEqual((alone["head"], alone["hits"], alone["fix"]), (r["end"]["head"], r["end"]["hits"], r["end"]["fix"]))   # 위 목록은 그대로

    def test_near_findings_stay_out_when_not_needed(self) -> None:
        many = [("g%02d" % i, "FDA", "2026-01-%02d" % (i + 1), "찢어진 장갑을 교체하지 않았다.", "Torn gloves.", []) for i in range(12)]
        for q, kw in (("장갑", {}), ("장갑 손상 교체", {"rows": many}), ("식약처 장갑 손상 교체", {})):
            r = self.go(q, near=self.NEAR, **kw)
            self.assertEqual((r["end"]["near"], [c for c in r["calls"] if c.startswith("이어")]), ([], []), q)

    def test_near_findings_failing_or_empty_leave_no_box(self) -> None:
        for near in ("down", [["far", "벽을 청소했다."]]):
            r = self.go("장갑 손상 교체", near=near)
            self.assertEqual(r["end"]["near"], [])
            self.assertGreater(r["end"]["hits"], 0)
            self.assertNotIn("불러오지", r["end"]["note"])

    def test_near_findings_hide_under_a_filter(self) -> None:
        r = self.go("장갑 손상 교체", near=self.NEAR, pick=[("location: { search: '?q=' + encodeURIComponent(sc.q)", "location: { search: '?agency=FDA&q=' + encodeURIComponent(sc.q)")])
        self.assertEqual(r["end"]["near"], [])
        self.assertGreater(r["end"]["hits"], 0)

    def test_agency_word_and_clause(self) -> None:
        self.assertEqual(self.head("식약처 안정성시험"), "지적 문장 1건")
        self.assertEqual(self.head("211.192"), "지적 문장 1건")

    def test_clause_spellings_are_one(self) -> None:
        for q in ("21 CFR 211.192", "21CFR211.192", "CFR 211.192"):
            self.assertEqual(self.head(q), "지적 문장 1건", q)
        r = self.go("21 CFR 211.192(a)")["end"]   # 항이 없는 조 — 조 번호로 찾고 그렇게 적는다
        self.assertEqual(r["head"], "지적 문장 1건")
        self.assertIn("‘211.192’(으)로 찾았습니다.", r["fix"])
        # 별표 1 은 별표 1의2·별표 12 가 아니다. 붙여 써도 같다.
        rows = [["a%d" % i, "MFDS", "2026-01-0%d" % i, t, t, []] for i, t in enumerate(
            ("[별표 1] 6.4 세척", "(별표 1 제2.1호)", "[별표1] 7.1 시험", "[별표 1의2] 8.1", "[별표 12] 3"), 1)]
        self.assertEqual([self.head(q, rows=rows) for q in ("별표 1", "별표1", "별표 1의2")],
                         ["지적 문장 3건", "지적 문장 3건", "지적 문장 1건"])

    def test_not_narrowed_to_a_country_name(self) -> None:
        """'Kolmar Korea' 가 'Korea' 로 좁아지면 엉뚱한 글이 첫 줄에 온다 — 없으면 없다고 한다."""
        rows = ROWS + [("kr-x", "FDA", "2026-01-01", "한국 공장", "The plant in Korea.", [])]
        self.assertNotIn("1", self.head("Kolmar Korea", rows=rows))

    def test_short_word_is_not_found_inside_other_words(self) -> None:
        """'UDI' 가 audit 에 걸리지 않는다. 복수형과 한글이 붙은 꼴은 찾는다."""
        rows = [("aud", "FDA", "2026-01-03", "감사추적이 없다.", "No audit trail.", []),
                ("capas", "FDA", "2026-01-02", "시정조치가 늦었다.", "CAPAs were late.", []),
                ("oosko", "MFDS", "2026-01-01", "OOS결과를 조사할 것.", "OOS결과를 조사할 것.", [])]
        r = self.go("UDI", rows=rows)
        self.assertEqual(r["end"]["hits"], 0)
        self.assertNotIn("findings_search", r["calls"])
        self.assertEqual([self.head(q, rows=rows) for q in ("CAPA", "OOS")], ["지적 문장 1건"] * 2)

    def test_other_name_of_a_glossary_term_shows_its_card(self) -> None:
        lk = {**LOOKUP, "terms": LOOKUP["terms"] + [{"id": "qrm", "n": "품질위험관리", "s": "", "m": "quality risk management (qrm)",
                                                     "e": "", "q": "", "c": 1, "r": [], "g": []}]}
        self.assertIn("품질위험관리", self.go("품질 리스크 관리", lookup=lk)["end"]["best"])

    def test_names_that_differ_by_one_letter_stay_apart(self) -> None:
        """'폴리에틸렌글리콜' 은 에틸렌글리콜이 아니다."""
        rows = [("peg", "FDA", "2026-01-02", "폴리에틸렌글리콜을 썼다.", "PEG was used.", []),
                ("eg", "FDA", "2026-01-01", "에틸렌글리콜 시험을 하지 않았다.", "No test for ethylene glycol.", [])]
        out = self.go("에틸렌글리콜", rows=rows)["end"]
        self.assertEqual(out["head"], "지적 문장 1건")

    def test_failure_is_not_zero(self) -> None:
        r = self.go("안정성시험", down=True)
        self.assertIn("불러오지 못했습니다", r["end"]["note"])
        self.assertNotIn("0건", r["end"]["head"])

    def test_word_list_missing_right_after_deploy(self) -> None:
        """배포 직후 낱말 자료가 아직 없거나(404) 깨졌으면 종전 검색으로 넘어간다."""
        found = {"documents": [{"document_id": "d1", "agency": "FDA", "published_date": "2026-12-01", "findings": [
            {"finding_id": "f1", "document_id": "d1", "source": "FDA 483", "document_type": "fda-483", "agency": "FDA", "firm_name": "업체",
             "firm_key": "x", "published_date": "2026-12-01", "finding_text_ko": "장갑이 찢어졌다.", "finding_text": "Torn gloves.", "cfr_refs": []}]}],
                 "totals": {"findings": 7, "documents": 1}, "facets": {}}
        for words in (None, "html", {"schema": "other"}):
            r = self.go("장갑 손상", words=words, findings=found)
            self.assertTrue(any(c.startswith("findings_search") for c in r["calls"]), (words, r["calls"]))
            self.assertGreater(r["end"]["hits"], 0, words)
            self.assertNotIn("불러오지 못했습니다", r["end"]["note"], words)

    def test_older_word_list_still_works(self) -> None:
        """새 search.js 가 칸이 적은 옛 낱말 자료를 받아도 찾는다."""
        old = {k: WORDS[k] for k in ("schema", "groups", "soft")}
        self.assertEqual(self.head("장갑 손상", words=old), "지적 문장 1건")

    def test_long_to_do_list_comes_after_a_plain_finding(self) -> None:
        listing = "생산 전 재평가할 사항: - 청정실 차압 알람의 연속 모니터링; - 청정실의 연기 시험; - 충전라인의 세척밸리데이션; - 여과 시스템"
        rows = [("list", "FDA", "2026-12-20", listing, "x", []),
                ("kr", "MFDS", "2024-12-04", "청정도 변경구역의 차압 관리를 적절하게 할 것", "청정도 변경구역의 차압 관리를 적절하게 할 것", []),
                ("kr2", "MFDS", "2024-09-23", "작업실 간 차압이 적절히 관리될 수 있도록 조치할 것", "작업실 간 차압이 적절히 관리될 수 있도록 조치할 것", []),
                ("room", "HC", "2024-09-01", "작업실이 식별 표시되지 않았다. 차압 기록이 없다.", "x", [])]
        r = self.go("청정실 차압", rows=rows)["end"]
        self.assertEqual(r["head"], "지적 문장 3건")   # '작업실' 만으로는 청정실로 보지 않는다
        self.assertIn("재평가할 사항", r["texts"][-1])


    def test_words_with_another_meaning_do_not_leak(self) -> None:
        rows = [("paste", "MFDS", "2026-03-01", "치약(침강탄산칼슘) pH 부적합", "치약(침강탄산칼슘) pH 부적합", []),
                ("plate", "FDA", "2026-02-01", "침강판을 두지 않았다.", "Settle plates were not used.", []),
                ("di", "FDA", "2026-01-05", "데이터 완전성이 부족하다.", "Lack of data integrity.", []),
                ("filt", "FDA", "2026-01-04", "필터의 무결성을 시험하지 않았다.", "No filter integrity test was done.", []),
                ("day", "FDA", "2026-01-03", "2021년 3월 15일 실사했다.", "x", [])]
        for q in ("낙하균", "완전성 시험", "integrity test"):
            self.assertEqual(self.head(q, rows=rows), "지적 문장 1건", q)
        self.assertEqual(self.head("침강", rows=rows), "지적 문장 2건")   # 친 말 그대로는 찾는다
        self.assertNotIn("1건", self.head("지연", rows=rows))

    def test_english_words_with_two_meanings(self) -> None:
        # worn(입은)·tears(눈물)·fabricate(만들다)·account(고려)·yield(내다)·not enabled(권한이 없는)
        rows = [("wear", "FDA", "2026-01-01", "보호 장갑을 필요한 대로 착용하지 않았다.", "Protective gloves are not worn as necessary.", []),
                ("out", "FDA", "2026-01-02", "작업 장갑이 닳아 있었다.", "Gloves were stained, worn out, and in use.", []),
                ("eye", "FDA", "2026-01-03", "설비가 점안제에 쓰였다.", "Equipment used to produce artificial tears.", []),
                ("dent", "FDA", "2026-01-03", "설비가 긁혀 있었다.", "Equipment had visible damage.", []),
                ("make", "FDA", "2026-01-04", "기록에 제조소가 없다.", "Records of sites used to fabricate, package or test drugs.", []),
                ("fake", "FDA", "2026-01-04", "기록을 꾸며 냈다.", "Logbook records were falsified.", []),
                ("acct", "FDA", "2026-01-05", "공유한 자료를 고려하지 않았다.", "Shared data were not taken into account.", []),
                ("id", "FDA", "2026-01-05", "분석자가 같은 이름으로 들어갔다.", "Analysts shared user accounts.", []),
                ("give", "FDA", "2026-01-06", "기록상 균일한 의약품을 만들지 못한다.", "Records do not show the process will consistently yield drugs.", []),
                ("pct", "FDA", "2026-01-06", "기록에 생산량이 없다.", "Records lack the actual yield.", [])]
        for q in ("장갑 손상", "glove damage", "설비 손상", "기록 조작", "계정 공유", "기록 수율"):
            self.assertEqual(self.head(q, rows=rows), "지적 문장 1건", q)
        self.assertEqual(self.head("worn gloves", rows=rows), "지적 문장 2건")   # 친 말 그대로는 찾는다


@unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
class OneCallTests(TermSearchTests):
    """위 시험을 search_term_rows 가 있는 서버에서 그대로 돌린다 — 어느 쪽이든 답이 같아야 한다."""
    RPC = True

    def asked(self, q: str, **extra) -> tuple[bool, bool]:
        calls = self.go(q, **extra)["calls"]
        return "search_term_rows" in calls, any("/rest/v1/findings?" in c for c in calls)

    def test_one_call_and_nothing_else(self) -> None:
        self.assertEqual(self.asked("안정성시험"), (True, False))
        self.assertEqual(self.asked("장갑 손상"), (True, False))
        self.assertEqual(self.asked("안정성시험", rpc=None), (True, True))   # 아직 없으면 종전대로

    def test_agency_stays_as_before(self) -> None:
        self.assertEqual(self.asked("식약처 안정성시험"), (False, True))

    def test_canada_and_annex_use_the_link_table_too(self) -> None:
        """글에 번호가 없어도 이어진 글이 나온다 — 조항 카드의 건수와 같은 연결표를 본다(12-30)."""
        rule = "의약품 등의 안전에 관한 규칙 별표"
        rows = [("ca", "HC", "2026-10-02", "품질부서의 권한이 부족했다.", "The quality control department lacked authority.", [], ["Canada C.02.015"]),
                ("kr", "MFDS", "2026-10-01", "", "확인시험을 할 것", [], [rule + "1 제7.1호"]),
                ("un", "MFDS", "2026-09-30", "", "용기별로 시험할 것", [], ["[규칙 미상] 별표1 제7.1호"]),
                ("tx", "MFDS", "2026-09-29", "", "[별표 1] 7.1 시험을 할 것", [], []),
                ("no", "MFDS", "2026-09-28", "", "[별표 1의2] 7.1 · [별표 17] 1 · [별표 1] 7.11 · [별표 1] 17.1", [], []),
                ("b2", "MFDS", "2026-09-27", "", "청소할 것", [], [rule + "1의2 제11.1호"])]
        for q, n in (("C.02.015", 1), ("canada c.02.015", 1), ("별표 1 7.1", 3), ("별표1 제7.1호", 3), ("별표 1의2 제11.1호", 1)):
            self.assertEqual(self.asked(q, rows=rows), (True, False), q)
            self.assertEqual(self.head(q, rows=rows), f"지적 문장 {n}건", q)

    def test_clause_uses_the_link_table(self) -> None:
        rows = ROWS + [("linked", "FDA", "2026-10-01", "원인을 찾지 않았다.", "The root cause was not found.", [], ["21 CFR 211.192"])]
        r = self.go("211.192", rows=rows)["end"]
        self.assertEqual(r["head"], "지적 문장 2건")   # 글에 번호가 없어도 이어진 글이 나온다
        self.assertEqual(self.head("211.192", rows=rows, rpc=None), "지적 문장 1건")

    def test_too_wide_goes_to_the_server_count(self) -> None:
        self.assertTrue(any(c.startswith("findings_search") for c in self.go("안정성시험", rpc="wide")["calls"]))

    def test_too_wide_shows_the_first_page_while_counting(self) -> None:
        """건수를 묻는 동안 이미 받은 글을 보이고, 그 글을 지웠다 다시 그리지 않는다."""
        rows = [(f"w{i}", "FDA", f"2026-10-0{i}", "안정성시험을 하지 않았다.", "No stability testing.", [], []) for i in range(1, 6)]
        at = lambda r: [c for c in r["calls"] if c.startswith("그때 보인 글 ")][:1]   # 건수를 처음 물을 때
        self.assertEqual(at(self.go("안정성시험", rows=rows, rpc="wide")), ["그때 보인 글 5"])
        self.assertEqual(at(self.go("안정성시험", rows=rows[:2], rpc="wide")), ["그때 보인 글 0"])   # 한 화면이 안 되면 기다린다


class SynonymFileTests(unittest.TestCase):
    def test_shape(self) -> None:
        self.assertEqual(WORDS["schema"], "grm-search-synonyms/v1")
        for g in WORDS["groups"] + WORDS["soft"]:
            forms = g.lstrip("=").split("|")
            self.assertGreaterEqual(len(forms), 2, g)
            self.assertEqual(len(forms), len(set(forms)), g)
            self.assertTrue(all(f == f.strip() and f and not re.search(r'["\\]', f) for f in forms), g)


class WordEdgeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node 가 있어야 돈다")
    def test_name_does_not_match_across_two_words(self) -> None:
        """'more than minimally' 속 'hanmi' 처럼 낱말 둘에 걸친 것은 맞은 것이 아니다."""
        src = (ROOT / "web" / "assets" / "word-match.js").read_text(encoding="utf-8")
        i = src.index("  function insideWord(")
        fn = src[i:src.index("\n  }", i) + 4]
        js = ("function compact(s){return String(s).toLowerCase().replace(/[^a-z0-9가-힣]/g,'');}" + fn +
              "console.log(JSON.stringify([['more than minimally manipulated','Hanmi'],['Hanmi Pharm','Hanmi'],"
              "['data integrity','dataintegrity'],['nonsterility','sterility'],['Donga','Dong-A ST']].map(x=>insideWord(x[0],x[1]))))")
        r = subprocess.run(["node", "-e", js], capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.stdout.strip(), "[true,false,false,false,false]", r.stderr)


if __name__ == "__main__":
    unittest.main()
