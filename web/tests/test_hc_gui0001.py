"""[캐나다 GUI-0001 2026-12-22] 캐나다 조항 지적사례 페이지의 'Health Canada 해설서의 해석' 블록 가드.

막는 것:
- 원문 손실: 수집본은 canada.ca HTML 의 조문별 근거·해석을 자르지 않고 담는다. 화면은 그 글자를 그대로 낸다.
- 번호 바꿈: 해석 최상위 번호는 원문 `<ol start>` 순서 그대로(212개). 앵커는 번호마다 유일하다.
- 이용 조건 문장 누락: 출처(제목·저자 Health Canada)·원문 URL 판의 사본·법령 아님(비공식판) 문장이 블록마다 있다.
- 묶음 공통 해석을 지어 붙이는 것: 근거·해석이 없는 조문은 같은 묶음에 근거·해석을 가진 조문이 딱 하나일 때만 그것을 보인다.
- 영문 트리에 한국어가 섞이는 것.
뮤테이션: `HcGuiMutationTest` 가 출처 문장·앵커·행을 빼 보고 위 가드가 실제로 빨개지는지 잰다.
"""
import copy
import html as _html
import json
import pathlib
import re
import sys
import unittest

WEB = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

import render  # noqa: E402

_TAG = re.compile(r"<[^>]+>")
_HANGUL = re.compile(r"[가-힣]")


def _plain(s: str) -> str:
    return " ".join(_html.unescape(_TAG.sub(" ", s)).split())


def _render_block(block, lang, catalog=None):
    """블록만 렌더. catalog 를 주면 그 en 카탈로그로 번역한다(뮤테이션용)."""
    tr = render.Translator(lang, catalog) if catalog is not None else None
    env = render._make_env(lang, tr)
    return env.get_template("partials/hc_gui_block.html").render(hc_gui=block, lang=lang)


#: 블록 문구 — 국문 원문 = en.json 키(AGENTS.md 영문판 규칙). 시험이 기대하는 값이라 여기 따로 적는다.
KO_HEADING = "Health Canada 해설서의 해석 (GUI-0001)"
KO_UNOFFICIAL = ("이 지침은 캐나다 식품의약품법(Food and Drugs Act)이나 그 규정의 일부가 아니며, 둘이 다르면 "
                 "법령이 우선합니다. 공식판이 아닙니다.")
KO_LINK = "Health Canada 원문 보기"
EN_UNOFFICIAL = ("This guide does not constitute part of the Food and Drugs Act or its regulations; in the event of "
                 "any inconsistency, the Act and regulations take precedence. It is not an official version.")
BLOCK_KEYS = (KO_HEADING, "근거", "해석", "해석 {n}개 항목",
              "GUI-0001 은 '{group}' 묶음의 근거·해석을 {at} 아래 한곳에 둡니다. 아래는 그 내용입니다.",
              "원문(영어) 그대로 싣습니다. 국문 참고 번역은 아직 없습니다.",
              "출처: Health Canada, 「{title}」({implemented} 시행). 이 블록은 {url} 에 게시된 판(페이지 갱신 "
              "{modified})의 사본이며 {retrieved}에 받았습니다.",
              KO_UNOFFICIAL, KO_LINK)


def _all_text(rows):
    out = []
    for r in rows:
        for k in ("text", "heading", "caption"):
            if r.get(k):
                out.append(r[k])
        for tr in r.get("table") or []:
            out.extend(tr)
    return out


class HcGuiDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads(render.HC_GUI_PATH.read_text(encoding="utf-8"))
        cls.gui = render.load_hc_gui()
        docs = render.load_findings_docs()
        terms = json.loads(render.GLOSSARY_FILE.read_text(encoding="utf-8"))
        cls.views = [v for v in render.build_clause_views(
            docs, render.load_cfr_catalog(), terms, clauses_by_doc=render.load_findings_clauses())
            if v.get("family") == "hc"]

    def test_source_record(self):
        src = self.raw["source"]
        self.assertEqual(src["author"], "Health Canada")
        self.assertEqual(src["id"], "GUI-0001")
        self.assertTrue(src["url"].startswith("https://www.canada.ca/en/health-canada/"))
        self.assertIn("Good manufacturing practices guide for drug products", src["title"])
        self.assertRegex(src["modified"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(src["retrieved"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(src["html_sha256"], r"^[0-9a-f]{64}$")

    def test_sections_and_item_numbers_follow_the_source(self):
        """조문 34개(C.02.002~C.02.030), 해석 최상위 항목 212개. 각 조문의 번호는 1부터 빈틈없이 이어진다
        (원문 HTML 의 `<ol start>` 이어 붙임이 그렇다 — 12-22 수집본에서 확인)."""
        secs = self.raw["sections"]
        self.assertEqual(len(secs), 34)
        self.assertEqual(secs[0]["number"], "C.02.002")
        self.assertEqual(secs[-1]["number"], "C.02.030")
        self.assertEqual(sum(s["items"] for s in secs), 212)
        for s in secs:
            tops = [r["label"] for r in s["interpretation"] if r.get("depth") == 1 and r.get("label", "").isdigit()]
            with self.subTest(s["number"]):
                self.assertEqual(tops, [str(i) for i in range(1, len(tops) + 1)])
                self.assertEqual(len(tops), s["items"])

    def test_no_text_is_cut(self):
        """긴 행이 잘리지 않았다 — 말줄임표로 끝나는 행이 없고, 가장 긴 해석 행이 수백 자다."""
        longest = max(len(t) for s in self.raw["sections"] for t in _all_text(s["interpretation"]))
        self.assertGreater(longest, 600)
        for s in self.raw["sections"]:
            for t in _all_text(s["rationale"] + s["interpretation"]):
                self.assertFalse(t.endswith(("…", "...")) and len(t) in (200, 300, 480, 500, 1200), t[-40:])

    def test_stability_checklists_keep_their_checks(self):
        """C.02.027 뒤의 'Checklists – Stability' 표(체크 표시)가 버려지지 않는다."""
        s = self.gui["sections"]["C.02.027"]
        heads = [r.get("heading") for r in s["interpretation"] if r.get("heading")]
        self.assertTrue(any(h.startswith("Checklists") for h in heads))
        cells = [c for r in s["interpretation"] for tr in (r.get("table") or []) for c in tr]
        self.assertIn("✓", cells)

    def test_appendix_b_questions_are_kept_per_section(self):
        app = {a["title"]: a for a in self.raw["appendices"]}
        qa = next(a for t, a in app.items() if t.startswith("Appendix B"))
        covered = {n for p in qa["parts"] for n in p["sections"]}
        self.assertIn("C.02.015", covered)   # 원문 제목의 'C.02015' 오타도 번호로 읽는다
        self.assertTrue(all(p["rows"] for p in qa["parts"]))

    #: GUI-0001 이 근거·해석을 두지 않은 조문(같은 묶음에도 없음) — 블록이 없는 게 맞다. 'Sale'(C.02.003~003.2)은
    #: 조문 원문만 싣는다(12-22 수집본에서 확인).
    NO_GUI_BODY = {"C.02.003"}

    def test_every_hc_clause_page_has_a_gui_block(self):
        """캐나다 조항 페이지마다 해석 블록이 선다(C.02.029 는 해석이 한 문단 — 그래도 선다). 예외는 NO_GUI_BODY 뿐."""
        self.assertGreaterEqual(len(self.views), 20)
        missing = {v["section"] for v in self.views if render.build_hc_gui_block(v, "ko", self.gui) is None}
        self.assertEqual(missing, self.NO_GUI_BODY)
        for n in self.NO_GUI_BODY:
            s = self.gui["sections"][n]
            mates = [m for m in self.gui["sections"].values() if m["group"] == s["group"]]
            self.assertFalse(any(m["rationale"] or m["interpretation"] for m in mates), n)

    def test_shared_block_only_from_a_single_group_mate(self):
        sec = self.gui["sections"]
        b = render.build_hc_gui_block({"family": "hc", "section": "C.02.020"}, "ko", self.gui)
        self.assertEqual(b["shared_at"], "C.02.024.1")
        self.assertIn("C.02.024.1", _plain(_render_block(b, "ko")))
        self.assertEqual(b["rows"], render.hc_gui_rows(sec["C.02.024.1"]["interpretation"], anchors=True))
        own = render.build_hc_gui_block({"family": "hc", "section": "C.02.015"}, "ko", self.gui)
        self.assertEqual(own["shared_at"], "")
        # 같은 묶음에 해석 가진 조문이 둘이면 지어 붙이지 않는다.
        g = copy.deepcopy(self.gui)
        g["sections"]["C.02.020"]["group"] = "Quality control department"
        self.assertIsNone(render.build_hc_gui_block({"family": "hc", "section": "C.02.020"}, "ko", g))
        self.assertIsNone(render.build_hc_gui_block({"family": "cfr", "section": "211.22"}, "ko", self.gui))

    def test_rendered_block_is_lossless_and_carries_terms(self):
        src = self.raw["source"]
        for v in self.views:
            for lang in ("ko", "en"):
                b = render.build_hc_gui_block(v, lang, self.gui)
                if b is None:
                    continue
                html = _render_block(b, lang)
                text = _plain(html)
                with self.subTest(v["section"], lang=lang):
                    for t in _all_text(b["rows"]) + _all_text(b["rationale"]):
                        self.assertIn(" ".join(t.split()), text)
                    self.assertIn("Health Canada", text)
                    self.assertIn(src["title"], text)
                    self.assertIn(src["url"], text)
                    self.assertIn(KO_UNOFFICIAL if lang == "ko" else EN_UNOFFICIAL, text)
                    anchors = re.findall(r'id="(gui-[^"]+)"', html)
                    self.assertEqual(len(anchors), len(set(anchors)))
                    self.assertEqual(len(anchors), sum(1 for r in b["rows"] if r["top"]))
                    if lang == "en":
                        self.assertIsNone(_HANGUL.search(html), "영문 트리 해석 블록에 한국어")


def _lang_problems(gui, views, en_catalog=None, ko_as=None):
    """영문 블록에 한글이 한 글자라도 있거나, 국문 블록에 국문 문구가 빠지면 문제로 센다.
    en_catalog: 영문 빌드에 쓸 카탈로그(뮤테이션용). ko_as: 국문 블록을 이 언어 환경으로 그린다(뮤테이션용)."""
    bad = []
    for v in views:
        for lang in ("ko", "en"):
            b = render.build_hc_gui_block(v, lang, gui)
            if b is None:
                continue
            if lang == "en":
                html = _render_block(b, "en", en_catalog)
                if _HANGUL.search(html):
                    bad.append(f"{v['section']}/en: 한글")
            else:
                env_lang = ko_as or "ko"
                text = _plain(_render_block(b, env_lang))
                for want in (KO_HEADING, KO_UNOFFICIAL, KO_LINK):
                    if want not in text:
                        bad.append(f"{v['section']}/ko: 국문 문구 없음 {want[:20]}")
    return bad


class HcGuiLanguageTest(unittest.TestCase):
    """문구는 템플릿 `_()` + en.json 키(AGENTS.md 영문판 규칙). 영문 한글 0자 · 국문 문구 존재."""

    @classmethod
    def setUpClass(cls):
        cls.gui = render.load_hc_gui()
        docs = render.load_findings_docs()
        terms = json.loads(render.GLOSSARY_FILE.read_text(encoding="utf-8"))
        cls.views = [v for v in render.build_clause_views(
            docs, render.load_cfr_catalog(), terms, clauses_by_doc=render.load_findings_clauses())
            if v.get("family") == "hc"]
        cls.en = render.Translator("en").catalog

    def test_english_has_no_hangul_and_korean_has_korean_labels(self):
        self.assertEqual(_lang_problems(self.gui, self.views), [])

    def test_block_wording_lives_in_en_json(self):
        """블록 문구 9개가 전부 en.json 키이고 영문 값에 한글이 없다. 뷰에 별도 문구 상수를 두지 않는다."""
        for k in BLOCK_KEYS:
            with self.subTest(k[:20]):
                self.assertIn(k, self.en)
                self.assertIsNone(_HANGUL.search(self.en[k]))
        self.assertFalse(hasattr(render, "HC_GUI_LABELS"), "블록 전용 문구 상수가 돌아왔다 — en.json 키로")
        tmpl = (WEB / "partials" / "hc_gui_block.html").read_text(encoding="utf-8")
        for k in BLOCK_KEYS:
            self.assertIn(k, tmpl)

    def test_mutation_korean_value_in_en_json_fails(self):
        bad_cat = dict(self.en)
        bad_cat[KO_UNOFFICIAL] = KO_UNOFFICIAL   # 영문 값을 국문 그대로 둔 실수
        self.assertTrue(any("/en: 한글" in p for p in _lang_problems(self.gui, self.views, en_catalog=bad_cat)))

    def test_mutation_korean_tree_drawn_in_english_fails(self):
        self.assertTrue(any("/ko:" in p for p in _lang_problems(self.gui, self.views, ko_as="en")))


class HcGuiMutationTest(unittest.TestCase):
    """가드가 실제로 잡는지 — 블록에서 하나씩 빼 보고 위 시험 조건이 깨지는지 잰다."""

    @classmethod
    def setUpClass(cls):
        cls.gui = render.load_hc_gui()
        cls.src = cls.gui["source"]

    def _ok(self, b, lang="ko"):
        html = _render_block(b, lang)
        text = _plain(html)
        anchors = re.findall(r'id="(gui-[^"]+)"', html)
        return (all(" ".join(t.split()) in text for t in _all_text(b["rows"]))
                and self.src["url"] in text and KO_UNOFFICIAL in text and self.src["title"] in text
                and len(anchors) == len(set(anchors)) == sum(1 for r in b["rows"] if r["top"]))

    def test_mutations_are_caught(self):
        base = render.build_hc_gui_block({"family": "hc", "section": "C.02.011"}, "ko", self.gui)
        self.assertTrue(self._ok(base))
        self.assertFalse(self._ok(dict(base, title="")), "출처 제목을 빼도 통과")
        self.assertFalse(self._ok(dict(base, url="")), "원문 URL(사본 표시)을 빼도 통과")
        rows = [dict(r) for r in base["rows"]]
        rows[5]["anchor"] = rows[4]["anchor"] or "gui-1"
        rows[5]["top"] = True
        self.assertFalse(self._ok(dict(base, rows=rows)), "앵커가 겹쳐도 통과")
        tmpl = (WEB / "partials" / "hc_gui_block.html").read_text(encoding="utf-8")
        # 이용 조건 문장(출처·사본·비공식판)은 조건 없이 낸다 — if 로 감싸지 않는다.
        self.assertRegex(tmpl, r'<p class="fx-note">\{\{ _\(\'출처: Health Canada')
        self.assertIn(KO_UNOFFICIAL, tmpl)



def _notice_problems(html, src, lang):
    """출처·비공식판 표시가 화면에 보이는가. 접힌 <details> 안·hidden·display:none 이면 문제로 센다
    (대표 승인 조건 2026-12-22: 출처와 '비공식판' 표시를 붙여 게시)."""
    bad = []
    unofficial = KO_UNOFFICIAL if lang == "ko" else EN_UNOFFICIAL
    outside = re.sub(r"<details\b.*?</details>", " ", html, flags=re.S)   # 접힌 해석은 뺀다
    vis = _plain(outside)
    for name, want in (("출처 제목", src["title"]), ("원문 URL", src["url"]), ("비공식판", unofficial)):
        if want not in vis:
            bad.append(f"{name} 가 펼치지 않은 화면에 없음")
    m = re.search(r'<div class="hg-src"[^>]*>', html)
    if not m:
        bad.append("hg-src 없음")
    elif re.search(r"\bhidden\b|display\s*:\s*none", m.group(0)):
        bad.append("hg-src 가 숨김")
    if re.search(r"\.hg-src\s*\{[^}]*display\s*:\s*none", html):
        bad.append("hg-src CSS 가 숨김")
    return bad


class HcGuiNoticeVisibleTest(unittest.TestCase):
    """출처 표기와 비공식판 표시는 모든 hc 조항 페이지(국·영)에서 접지 않고 보인다."""

    @classmethod
    def setUpClass(cls):
        cls.gui = render.load_hc_gui()
        cls.src = cls.gui["source"]
        docs = render.load_findings_docs()
        terms = json.loads(render.GLOSSARY_FILE.read_text(encoding="utf-8"))
        cls.views = [v for v in render.build_clause_views(
            docs, render.load_cfr_catalog(), terms, clauses_by_doc=render.load_findings_clauses())
            if v.get("family") == "hc"]

    def test_source_and_unofficial_notice_are_visible_on_every_page(self):
        n = 0
        for v in self.views:
            for lang in ("ko", "en"):
                b = render.build_hc_gui_block(v, lang, self.gui)
                if b is None:
                    continue
                n += 1
                with self.subTest(v["section"], lang=lang):
                    self.assertEqual(_notice_problems(_render_block(b, lang), self.src, lang), [])
        self.assertGreater(n, 0)

    def test_mutations_hiding_the_notice_are_caught(self):
        b = render.build_hc_gui_block({"family": "hc", "section": "C.02.011"}, "ko", self.gui)
        html = _render_block(b, "ko")
        self.assertEqual(_notice_problems(html, self.src, "ko"), [])
        # 출처 블록을 접힌 해석 안으로 옮기면 실패해야 한다
        src_div = re.search(r'<div class="hg-src".*?</div>', html, flags=re.S).group(0)
        folded = html.replace(src_div, "").replace("</details>", src_div + "</details>")
        self.assertNotEqual(_notice_problems(folded, self.src, "ko"), [], "접힌 안으로 옮겨도 통과")
        hidden = html.replace('<div class="hg-src"', '<div class="hg-src" hidden', 1)
        self.assertNotEqual(_notice_problems(hidden, self.src, "ko"), [], "hidden 을 붙여도 통과")
        css = html.replace(".hg-src{", ".hg-src{display:none;", 1)
        self.assertNotEqual(_notice_problems(css, self.src, "ko"), [], "display:none 이어도 통과")


if __name__ == "__main__":
    unittest.main()
