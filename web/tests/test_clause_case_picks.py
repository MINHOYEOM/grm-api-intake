"""[조항별 사례 고르기 2026-12-25] 사람이 고른 조항 사례(clause_case_picks.json)·다른 기관 대응 조항(clause_counterparts.json).

지키는 것:
  · 고른 사례마다 근거 구절(quote)이 그 지적 본문에 글자 그대로 있다 — 화면은 그 구절이 든 문장을 보인다.
  · 검토한 조항은 고른 것만 보이고, 0건이면 블록을 비운다(같은 절 분류로 다시 채우지 않는다).
  · 대응 조항은 양쪽 원문에 근거 구절이 있고, 이 언어 트리에 있는 조항만 링크한다(영문 트리에 식약처 고시 없음).
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
ROOT = WEB.parent
for p in (str(WEB), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import clause_text_page as ct  # noqa: E402

DATA = WEB / "data"


def _clauses() -> dict[str, dict]:
    out = {}
    for f in (DATA / "clauses").glob("*.json"):
        obj = json.loads(f.read_text(encoding="utf-8"))
        if obj.get("schema") != ct.SCHEMA:
            continue
        for c in obj["clauses"]:
            out[c["id"]] = c
    return out


class PicksFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import render
        cls.render = render
        cls.picks_raw = json.loads(ct.PICKS_FILE.read_text(encoding="utf-8"))
        cls.clauses = _clauses()
        docs = json.loads((DATA / "findings_docs.json").read_text(encoding="utf-8"))["documents"]
        cls.findings = {f["finding_id"]: (d, f) for d in docs for f in d.get("findings") or []}

    def test_schema_and_keys(self):
        self.assertEqual(self.picks_raw["schema"], "grm-clause-case-picks/v1")
        self.assertGreater(len(self.picks_raw["clauses"]), 300)
        for cid in self.picks_raw["clauses"]:
            self.assertIn(cid, self.clauses, cid)

    def test_every_quote_is_verbatim_in_the_finding(self):
        # 본문이 고른 때 그대로인 사례(지문 같음)는 근거 구절이 글자 그대로 있어야 한다. 본문이 바뀐 사례는 매일 갱신되는
        # 정본(findings_docs.json)의 일이라 여기서 막지 않는다 — PicksDriftTest 가 화면 안전과 상한을 본다.
        n = 0
        for cid, v in self.picks_raw["clauses"].items():
            picks = v.get("picks") or []
            self.assertLessEqual(len(picks), ct.TOPIC_CASES_N, cid)
            firms = [self.findings[p["finding_id"]][0].get("firm_name") for p in picks if p["finding_id"] in self.findings]
            self.assertEqual(len(firms), len(set(firms)), f"{cid}: 같은 업체 두 번")
            for p in picks:
                self.assertTrue(p.get("why"), cid)
                self.assertRegex(p.get("fp") or "", r"^[0-9a-f]{12}$", cid)
                self.assertRegex(p.get("fp_ko") or "", r"^[0-9a-f]{12}$", cid)
                if p["finding_id"] not in self.findings:
                    continue
                d, f = self.findings[p["finding_id"]]
                en_same = ct.pick_fingerprint(f, "en") == p["fp"]
                ko_same = ct.pick_fingerprint(f, "ko") == p["fp_ko"]
                en = self.render.finding_body(f, "en")
                ko = self.render.finding_body(f, "ko")
                if en_same and ko_same:
                    self.assertTrue(p["quote"] in en or p["quote"] in ko, f"{cid} {p['finding_id']}")
                if p.get("quote_ko") and ko_same:
                    self.assertIn(p["quote_ko"], ko, f"{cid} {p['finding_id']} quote_ko")
                n += 1
        self.assertGreater(n, 0)


class PicksDriftTest(unittest.TestCase):
    """[2026-12-25] 정본이 매일 바뀌어도(국문 고침·지적 숨김) 화면이 안전하고, 어긋남이 한꺼번에 많으면 막는다."""

    # 상한 근거: 고른 사례 494건 가운데 12-25 국문 일괄 교체(1,718행)와 겹친 것이 72건이었고, 그중 화면에서 빠질
    # 것은 5건이었다(미리 고쳐 0건). 하루 갱신으로 빠지는 사례가 고른 사례의 5%(25건)를 넘으면 고칠 사람이 따라가지
    # 못하는 규모라 갱신 PR 을 멈춰 사람이 본다. 그 아래는 갱신 보고(findings_quote_audit.py)에 목록으로 남는다.
    DRIFT_LOST_MAX = 25

    def _docs(self, body):
        return [{"agency": "FDA", "firm_name": "A", "slug": "d1", "document_id": "d1", "published_date": "2026-01-01",
                 "findings": [{"finding_id": "f1", "text_orig": body, "text_ko": ""}]}]

    def _view(self):
        return {"sources": [{"docs": [{"source_key": "eu_gmp", "key": "annex1", "clauses": [
            {"id": "eu_gmp/annex1/9-30", "number": "9.30", "href": "clauses/eu-gmp/annex1/9-30/"}]}]}]}

    def test_changed_or_hidden_body_is_safe(self):
        q = "Growth was recovered in grade A and no investigation was performed."
        old = "Filler. " * 120 + q + " Tail. " * 40
        pick = {"finding_id": "f1", "quote": q}
        pick.update(fp=ct.pick_fingerprint({"text_orig": old}, "en"), fp_ko=ct.pick_fingerprint({"text_orig": old}, "ko"))
        picks = {"eu_gmp/annex1/9-30": [pick]}
        body = lambda f: f["text_orig"]
        h = "clauses/eu-gmp/annex1/9-30/"
        # 그대로 — 그 문장을 보인다, 어긋남 없음
        self.assertEqual(ct.topic_cases_by_href(self._docs(old), self._view(), body, picks=picks)[h][0]["excerpt"]["hit"], q)
        self.assertEqual(ct.picks_drift(self._docs(old), picks), [])
        # 긴 본문이 바뀌어 구절이 없다 — 다른 문장을 대신 보이지 않고 뺀다, 목록에 '빠짐'으로 남는다
        changed = "Filler. " * 120 + "Growth was found in grade A without investigation." + " Tail. " * 40
        self.assertEqual(ct.topic_cases_by_href(self._docs(changed), self._view(), body, picks=picks), {})
        self.assertEqual([(d["reason"], d["shown"]) for d in ct.picks_drift(self._docs(changed), picks)],
                         [("changed", False), ("changed", False)])
        # 숨겨진 지적(스냅샷에 없음) — 블록도 링크도 없다
        self.assertEqual(ct.topic_cases_by_href([], self._view(), body, picks=picks), {})
        self.assertEqual([d["reason"] for d in ct.picks_drift([], picks)], ["missing"])
        # 짧은 본문으로 바뀜 — 그 지적 전체를 보인다(발췌 없음)
        rows = ct.topic_cases_by_href(self._docs("Short new body."), self._view(), body, picks=picks)[h]
        self.assertIsNone(rows[0]["excerpt"])
        self.assertTrue(all(d["shown"] for d in ct.picks_drift(self._docs("Short new body."), picks)))

    def test_restamp_only_where_the_quote_is_still_there(self):
        import tempfile
        q, qk = "No investigation was performed.", "조사를 하지 않았다"
        old = {"text_orig": "Old. " + q, "text_ko": "앞 글. " + qk + "."}
        def after(orig, ko, **extra):
            pick = {"finding_id": "f1", "quote": q, "quote_ko": qk, "why": "w", **extra}
            pick.update(fp=ct.pick_fingerprint(old, "en"), fp_ko=ct.pick_fingerprint(old, "ko"))
            docs = [{"findings": [{"finding_id": "f1", "text_orig": orig, "text_ko": ko}]}] if orig else []
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "p.json"
                path.write_text(json.dumps({"schema": "x", "clauses": {"c": {"picks": [pick]}}}), encoding="utf-8")
                before = path.read_bytes()
                n = ct.restamp_picks(docs, path)
                self.assertEqual(path.read_bytes() == before, n == 0)
                return n, [d["kept"] for d in ct.picks_drift(docs, ct.load_picks(path))]
        self.assertEqual(after("New. " + q, "새 글. " + qk + "."), (1, []))
        self.assertEqual(after(old["text_orig"], old["text_ko"]), (0, []))
        # 짧은 글이라 화면에는 통째로 보여도, 구절이 사라졌으면 지문을 고치지 않고 목록에 남긴다
        self.assertEqual(after("New. " + q, "새 글. 조사할 것."), (0, [False, False]))
        self.assertEqual(after("New text.", "새 글. " + qk + "."), (0, [False, False]))
        self.assertEqual(after("", ""), (0, [False]))                 # 숨겨진 지적
        # 국문 구절이 따로 없는데 국문이 길다 — 화면에서 빠지므로 남긴다
        self.assertEqual(after("New. " + q, "긴 글. " * 300, quote_ko=""), (0, [True, True]))

    def test_next_quote_keeps_the_case_on_screen_across_a_body_change(self):
        # 곧 바뀔 본문의 구절(quote_ko_next)을 미리 적어 둔 사례 — 바뀌기 전·뒤 모두 그 문장을 보이고, 지문을 고칠 때 옮긴다
        import tempfile
        q, now, nxt = "No investigation was performed.", "조사를 하지 않았다.", "조사가 이루어지지 않았다."
        fill = "다른 내용이다. " * 120
        mk = lambda ko: [{**self._docs(q)[0], "findings": [{"finding_id": "f1", "text_orig": q, "text_ko": fill + ko}]}]
        old, new, other = mk(now), mk(nxt), mk("전혀 다른 문장.")
        pick = {"finding_id": "f1", "quote": q, "why": "w", "quote_ko": now, "quote_ko_next": nxt}
        f = old[0]["findings"][0]
        pick.update(fp=ct.pick_fingerprint(f, "en"), fp_ko=ct.pick_fingerprint(f, "ko"))
        cid, h = "eu_gmp/annex1/9-30", "clauses/eu-gmp/annex1/9-30/"
        show = lambda docs, p: ct.topic_cases_by_href(docs, self._view(), lambda x: x["text_ko"], picks={cid: [p]})
        self.assertEqual(show(old, pick)[h][0]["excerpt"]["hit"], now)
        self.assertEqual(show(new, pick)[h][0]["excerpt"]["hit"], nxt)
        self.assertEqual(show(other, pick), {})                      # 둘 다 없으면 여전히 빠지고
        self.assertEqual([(d["shown"], d["kept"], d["quote"]) for d in ct.picks_drift(other, {cid: [pick]})],
                         [(False, False, now)])                      # 목록에 남는다
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.json"
            save = lambda: path.write_text(json.dumps({"schema": "x", "clauses": {cid: {"picks": [pick]}}}), encoding="utf-8")
            save()
            self.assertEqual([ct.restamp_picks(d, path) for d in (old, other)], [0, 0])
            self.assertEqual(ct.load_picks(path)[cid], [pick])
            self.assertEqual(ct.restamp_picks(new, path), 1)
            got = ct.load_picks(path)[cid][0]
            self.assertEqual((got["quote_ko"], "quote_ko_next" in got), (nxt, False))
            self.assertEqual(ct.picks_drift(new, {cid: [got]}), [])

    def test_drift_is_bounded(self):
        docs = json.loads((DATA / "findings_docs.json").read_text(encoding="utf-8"))["documents"]
        lost = [d for d in ct.picks_drift(docs) if not d["shown"]]
        self.assertLessEqual(len(lost), self.DRIFT_LOST_MAX,
                             "고른 사례가 한꺼번에 많이 빠진다 — findings_quote_audit.py 보고의 목록으로 근거 구절을 고칠 것: "
                             + ", ".join(f"{d['clause']} {d['finding_id']}" for d in lost[:10]))


class PicksNotResponseTest(unittest.TestCase):
    """근거 구절은 기관이 지적한 문장이다 — 회신을 평가하는 문장(인정·회신 내용)은 근거가 아니다."""
    RESP = __import__("re").compile(
        r"(?i)\b(we acknowledge|in your response|your response (states|indicates|includes))\b|인정한다|회신에서")

    def test_no_response_evaluation_quotes(self):
        raw = json.loads(ct.PICKS_FILE.read_text(encoding="utf-8"))
        bad = [(cid, p["finding_id"]) for cid, v in raw["clauses"].items() for p in v.get("picks") or []
               if self.RESP.search(p["quote"]) or self.RESP.search(p.get("quote_ko") or "")
               or self.RESP.search(p.get("quote_ko_next") or "")]
        self.assertEqual(bad, [])


class KoNoteTest(unittest.TestCase):
    """[2026-12-25] 국문 참고 번역 고지 — 대조 보기에서 원문은 넓은 화면에선 오른쪽, 좁은 화면에선 번역 아래·고지 위에
    선다. 자리를 가리키는 말('아래')은 어느 배치에서도 맞지 않아 쓰지 않는다."""

    def test_no_position_words(self):
        for key, note in ct.KO_NOTE.items():
            self.assertNotIn("아래", note, key)
            self.assertIn("영어 원문", note, key)


class PicksViewTest(unittest.TestCase):
    """topic_cases_by_href 가 고른 표를 먼저 본다(작은 가짜 입력 — 순수 함수)."""

    def _view(self):
        return {"sources": [{"docs": [{"source_key": "eu_gmp", "key": "annex1", "clauses": [
            {"id": "eu_gmp/annex1/9-30", "number": "9.30", "href": "clauses/eu-gmp/annex1/9-30/"},
            {"id": "eu_gmp/annex1/9-31", "number": "9.31", "href": "clauses/eu-gmp/annex1/9-31/"},
            {"id": "eu_gmp/annex1/9-29", "number": "9.29", "href": "clauses/eu-gmp/annex1/9-29/"}]}]}]}

    def _docs(self):
        long = ("Item one about pest control was found. " * 30
                + "Growth was recovered in grade A and no investigation was performed. " + "Tail. " * 60)
        mk = lambda i, firm, text: {"agency": "FDA", "firm_name": firm, "slug": f"d{i}", "document_id": f"d{i}",
                                    "published_date": "2026-01-0%d" % i,
                                    "findings": [{"finding_id": f"f{i}", "text": text, "category_label_ko": "환경모니터링"}]}
        return [mk(1, "A", long), mk(2, "B", "Short body about EM."), mk(3, "C", "x " * 400),
                mk(4, "D", "Another EM finding."), mk(5, "E", "Third EM finding.")]

    def test_picked_clause_shows_only_its_picks(self):
        picks = {"eu_gmp/annex1/9-30": [{"finding_id": "f1", "quote": "Growth was recovered in grade A and no investigation was performed."},
                                         {"finding_id": "f2", "quote": "Short body about EM."}],
                 "eu_gmp/annex1/9-31": [],
                 "eu_gmp/annex1/9-29": [{"finding_id": "f3", "quote": "not in the body"}]}
        out = ct.topic_cases_by_href(self._docs(), self._view(), lambda f: f["text"], picks=picks)
        rows = out["clauses/eu-gmp/annex1/9-30/"]
        self.assertEqual([r["finding_id"] for r in rows], ["f1", "f2"])
        self.assertTrue(all(r["picked"] for r in rows))
        self.assertEqual(rows[0]["excerpt"]["hit"], "Growth was recovered in grade A and no investigation was performed.")
        self.assertIsNone(rows[1]["excerpt"])                       # 짧은 본문은 그대로
        self.assertNotIn("clauses/eu-gmp/annex1/9-31/", out)         # 검토했고 0건 → 비운다
        self.assertNotIn("clauses/eu-gmp/annex1/9-29/", out)         # 긴 본문에 구절이 없으면 싣지 않는다

    def test_ellipsis_only_where_cut_and_no_full_mark(self):
        text = "First sentence here. Growth was recovered in grade A and no investigation was performed. Tail sentence."
        ex = ct._tidy_picked_excerpt(text, ct.quote_excerpt(text, "Growth was recovered in grade A and no investigation was performed."))
        self.assertEqual((ex["pre"], ex["post"]), ("", ""))   # 문장 경계에서 시작·멈춤 — 자른 곳이 아니다
        self.assertFalse(ex["mark"])                          # 구절 = 보이는 글 전체 → 칠하지 않는다
        ex = ct._tidy_picked_excerpt(text, ct.quote_excerpt(text, "no investigation was performed"))
        self.assertTrue(ex["mark"])
        self.assertEqual(ex["pre"] + ex["before"] + ex["hit"] + ex["after"] + ex["post"],
                         "Growth was recovered in grade A and no investigation was performed.")

    def test_unpicked_eu_clause_has_no_block(self):
        # 사람이 고르는 출처(EU GMP)는 고른 표에 없는 조항도 분류 표로 채우지 않는다 — 블록이 없다.
        self.assertTrue(ct.topic_cases_by_href(self._docs(), self._view(), lambda f: f["text"]))   # 종전 규칙이면 찬다
        self.assertEqual(ct.topic_cases_by_href(self._docs(), self._view(), lambda f: f["text"], picks={}), {})

    def test_other_sources_keep_old_rule(self):
        v = self._view()
        v["sources"][0]["docs"][0].update(source_key="mfds_gmp", key="byl1")
        a = ct.topic_cases_by_href(self._docs(), v, lambda f: f["text"], picks={})
        b = ct.topic_cases_by_href(self._docs(), v, lambda f: f["text"])
        self.assertTrue(b)
        self.assertEqual(a, b)


class CounterpartsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = ct.load_counterparts()
        cls.clauses = _clauses()

    def test_both_sides_carry_their_evidence(self):
        n = 0
        for cid, rows in self.data["clauses"].items():
            self.assertIn(cid, self.clauses, cid)
            for r in rows:
                tgt = self.clauses.get(r["target"])
                self.assertIsNotNone(tgt, f"{cid} → {r['target']}")
                self.assertIn(r["evidence"], tgt["text"], f"{cid} → {r['target']}")
                if r.get("evidence_eu"):
                    self.assertIn(r["evidence_eu"], self.clauses[cid]["text"], cid)
                if r["agency"] == "MFDS":
                    self.assertTrue(r.get("item"), cid)
                n += 1
        self.assertGreater(n, 300)

    def test_doc_links_match_library(self):
        lib = {}
        for f in ("pics", "who"):
            for it in json.loads((DATA / "library" / f"{f}.json").read_text(encoding="utf-8"))["items"]:
                lib[it["official_url"]] = it
        for rows in self.data["doc_links"].values():
            for r in rows:
                self.assertIn(r["url"], lib, r)

    def test_language_trees(self):
        views = {lg: ct.build(ct.for_lang(ct.load_sources(), lg)) for lg in ("ko", "en")}
        ko = ct.counterparts_by_href(views["ko"], self.data)
        en = ct.counterparts_by_href(views["en"], self.data)
        h = "clauses/eu-gmp/annex1/9-30/"
        self.assertIn("MFDS", [r["agency"] for r in ko[h]])
        self.assertNotIn("MFDS", [r["agency"] for r in en[h]])
        self.assertIn("FDA", [r["agency"] for r in en[h]])
        for rows in en.values():
            for r in rows:
                self.assertFalse(r.get("item_label"), r)            # 영문 트리에 한글 목 표지 없음


class PublishedLinksTest(unittest.TestCase):
    """[2026-12-25] 실제 데이터로 화면이 거는 링크가 전부 그 언어 트리에 있는 페이지인가 — 끊긴 링크를 막는다.
    사례 원천은 공개 스냅샷(findings_docs.json — 공개 RPC 가 돌려준 행만 담는다)이라 숨긴 행은 고를 수 없다."""

    @classmethod
    def setUpClass(cls):
        import render
        cls.render = render
        cls.docs_data = json.loads((DATA / "findings_docs.json").read_text(encoding="utf-8"))
        docs = cls.docs_data["documents"]
        cls.findings = {f["finding_id"]: (d, f) for d in docs for f in d.get("findings") or []}
        cls.doc_pages = {"ko": {d["slug"] for d in docs},
                         "en": {d["slug"] for d in docs if render.doc_is_english(d)}}
        cls.views = {lg: ct.build(ct.for_lang(ct.load_sources(), lg)) for lg in ("ko", "en")}
        cls.extras = render.clause_text_extras(cls.docs_data, cls.views, [])
        cls.picks = ct.load_picks()

    def test_every_pick_is_drug_gmp_scope(self):
        import re
        device = re.compile(r"medical devices?|의료기기", re.I)
        office = "Medicinal Products, Medical Devices and Biocidal Products"   # 폴란드 의약품 등록청 이름(의약품 실사)
        for cid, rows in self.picks.items():
            for p in rows:
                hit = self.findings.get(p["finding_id"])
                if hit is None:
                    continue        # 숨겨진 지적 — 화면은 싣지 않는다(PicksDriftTest 가 상한을 본다)
                d, f = hit
                text = " ".join([f.get("text_orig") or "", f.get("text_ko") or "", d.get("source") or ""])
                text = text.replace(office, "").replace("의약품·의료기기·살생물제 등록청", "")
                self.assertIsNone(device.search(text), f"{cid} {d['firm_name']}: 의료기기 범위")

    def test_links_open_in_their_tree(self):
        n = 0
        for lg, ex in self.extras.items():
            pages = {c["href"] for _, c in ct.pages(self.views[lg])}
            for href, rows in ex["topic_cases"].items():
                self.assertIn(href, pages)
                for r in rows:
                    self.assertIn(r["doc_slug"], self.doc_pages[lg], f"{lg} {href} → findings/doc/{r['doc_slug']}/")
                    n += 1
            for href, rows in ex["counterparts"].items():
                for r in rows:
                    if r.get("href"):
                        self.assertIn(r["href"], pages, f"{lg} {href} → {r['href']}")
                    else:
                        self.assertTrue(r["url"].startswith("https://"), r)
        self.assertGreater(n, 600)

    def test_rendered_picks_show_their_quote(self):
        # 화면에 선 고른 사례는 고른 구절이 든 문장을 보이거나(발췌) 짧은 본문 전체를 보인다 — 엉뚱한 문장 없음.
        href_id = {lg: {c["href"]: c["id"] for _, c in ct.pages(v)} for lg, v in self.views.items()}
        n = 0
        for lg, ex in self.extras.items():
            for href, rows in ex["topic_cases"].items():
                if not rows or not rows[0].get("picked"):
                    continue
                want = {p["finding_id"]: p for p in self.picks[href_id[lg][href]]}
                for r in rows:
                    p = want[r["finding_id"]]
                    q = p.get("quote_ko") if ct._HANGUL.search(r["body"]) else p.get("quote")
                    if r["excerpt"]:
                        self.assertEqual(r["excerpt"]["hit"], q, f"{lg} {href}")
                    else:
                        self.assertTrue(len(r["body"]) <= ct.TOPIC_BODY_MAX or (q and q in r["body"]), f"{lg} {href}")
                    n += 1
        self.assertGreater(n, 600)

    def test_eu_cases_are_only_picked(self):
        for lg, ex in self.extras.items():
            for href, rows in ex["topic_cases"].items():
                if href.startswith("clauses/eu-gmp/"):
                    self.assertTrue(all(r.get("picked") for r in rows), f"{lg} {href}")


if __name__ == "__main__":
    unittest.main()
