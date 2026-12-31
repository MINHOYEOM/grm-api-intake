"""[483 회신 점검 2026-12-23] /findings/reply/ 가드.

막는 것: 근거 없는 인용·빈 영문 질문이 공개되는 것, 영문 화면에 한글이 남는 것, 내린 자가점검 체크리스트의
옛 주소가 끊기는 것, 구독자 PDF 를 메일로 준다고 잘못 안내하는 것.
"""
import copy
import html as html_lib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR / "tests"))
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(WEB_DIR.parent))
import grm_i18n  # noqa: E402
import render  # noqa: E402
import reply_page  # noqa: E402
import response_cases_page  # noqa: E402

DOCS = json.loads((WEB_DIR / "data" / "findings_docs.json").read_text(encoding="utf-8"))
CASES = response_cases_page.load()
DATA = json.loads(reply_page.DATA_FILE.read_text(encoding="utf-8"))
TOPICS = json.loads(reply_page.TOPICS_FILE.read_text(encoding="utf-8"))
SUB = "https://example.com/subscribe"


def _html(lang: str, sub: str = SUB) -> str:
    env = render._make_env(lang) if lang == "ko" else render._make_env(lang, grm_i18n.Translator(lang))
    if lang == "en":
        env.globals["_"] = grm_i18n.Translator(lang).template_gettext()
    env.globals.update(sub_offer_checklist=lang == "ko", newsletter_form_action=sub)
    src = env.loader.get_source(env, "reply_check.html")[0]
    # 본문만 그린다(머리글·바닥글은 빌드 시험이 본다).
    body = src.split("{% block content %}")[1].rsplit("{% endblock %}", 1)[0]
    topics = reply_page.topics_view(TOPICS, DATA, DOCS, CASES, lang)
    return env.from_string(body).render(lang=lang, rel_root="../../", topics=topics, ui=TOPICS["ui"][lang],
                                        groups=reply_page.page_view(DATA, DOCS, CASES, lang))


class ReplyDataTest(unittest.TestCase):
    def test_live_data_passes_and_is_not_vacuous(self):
        self.assertEqual(reply_page.problems(DATA, DOCS, CASES), [])
        pub = reply_page.published(DOCS)
        self.assertTrue([q for q in reply_page.items(DATA) if q["finding_id"] in pub])
        self.assertTrue([q for q in reply_page.items(DATA) if q["cases"]])

    def test_broken_data_is_caught(self):
        def bad(fn):
            d = copy.deepcopy(DATA)
            fn(d["groups"][0])
            return reply_page.problems(d, DOCS, CASES)
        q0 = lambda g: g["items"][0]  # noqa: E731
        self.assertTrue(bad(lambda g: q0(g).update(quote_en=q0(g)["quote_en"] + " altered")))
        self.assertTrue(bad(lambda g: q0(g).update(question_en="")))
        self.assertTrue(bad(lambda g: q0(g).update(question_en="회신?")))
        self.assertTrue(bad(lambda g: q0(g).update(cases=["nope"])))
        self.assertTrue(bad(lambda g: q0(g).update(id=g["items"][1]["id"])))
        self.assertTrue(bad(lambda g: g.update(name_en="")))

    def test_requested_documents_are_verbatim_and_from_a_known_place(self):
        direct = [(g, i, n) for g, grp in enumerate(DATA["groups"]) for i, q in enumerate(grp["items"])
                  for n, r in enumerate(q["requests"]) if "case" not in r]
        linked = [(g, i, n) for g, grp in enumerate(DATA["groups"]) for i, q in enumerate(grp["items"])
                  for n, r in enumerate(q["requests"]) if "case" in r]
        self.assertTrue(direct and linked)

        def bad(where, **change):
            d = copy.deepcopy(DATA)
            g, i, n = where
            d["groups"][g]["items"][i]["requests"][n].update(change)
            return reply_page.problems(d, DOCS, CASES)
        self.assertTrue(bad(direct[0], en="FDA asked for something else."))
        self.assertTrue(bad(direct[0], ko="다른 문장."))
        self.assertTrue(bad(linked[0], request=99))
        self.assertTrue(bad(linked[0], case="nope"))

    def test_build_stops_on_broken_data(self):
        docs = {"documents": [copy.deepcopy(d) for d in DOCS["documents"]
                              if d["slug"] == DATA["groups"][0]["items"][0]["slug"]]}
        for f in docs["documents"][0]["findings"]:
            f["text_orig"] = "changed"
        with self.assertRaises(ValueError):
            reply_page.load_checked(docs, None)

    def test_every_case_is_reachable_from_a_question(self):
        used = {c for q in reply_page.items(DATA) for c in q["cases"]}
        self.assertEqual(used, {c["id"] for c in CASES["cases"]})


class ReplyPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ko, cls.en = _html("ko"), _html("en")

    def test_all_questions_listed_and_first_one_open_with_a_case(self):
        n = len(reply_page.items(DATA))
        for html in (self.ko, self.en):
            self.assertEqual(html.count('<input type="checkbox" data-k='), n)
        for html in (self.ko, self.en):  # 주제별 사례가 위에 있고 질문은 묶음마다 접혀 있다.
            self.assertEqual(html.count('<details class="rp-g ft">'), len(DATA["groups"]))
            self.assertNotIn('class="rp-q" open', html)
            self.assertLess(html.index('id="cases"'), html.index('id="questions"'))

    def test_requested_documents_are_shown_with_their_own_letter(self):
        want = sum(len(q["requests"]) for q in reply_page.items(DATA))
        for html, label in ((self.ko, "FDA가 요구한 자료"), (self.en, "What FDA asked for")):
            self.assertEqual(html.count(f"<h3>{label}</h3>"), sum(1 for q in reply_page.items(DATA) if q["requests"]))
            blocks = "".join(re.findall(r'<div class="rp-m rp-req">.*?</div>', html, re.S))
            self.assertEqual(blocks.count("<small>"), want)
            self.assertEqual(blocks.count("/findings/doc/"), want)

    def test_corrected_korean_is_shown_and_the_stored_text_stays(self):
        used = {c for q in reply_page.items(DATA) for c in q["cases"]}
        fixed = [t for c in CASES["cases"] if c["id"] in used
                 for t in (c["observation"], c["response"], c["judgment"]) if t.get("ko_view")]
        self.assertTrue(fixed, "견줄 문장이 없다 — 검사가 헛돈다")
        plain = html_lib.unescape(self.ko)
        for t in fixed:
            self.assertIn(reply_page._up(t["ko_view"]), plain)
            self.assertNotIn(t["ko"], plain)

    def test_cases_are_called_by_topic_not_by_company(self):
        used = {c for q in reply_page.items(DATA) for c in q["cases"]}
        for html, lang in ((self.ko, "ko"), (self.en, "en")):
            plain = html_lib.unescape(html)
            for c in CASES["cases"]:
                if c["id"] in used:
                    self.assertIn(f'<summary>{c["topic"][lang]}<small>', plain)
                    self.assertNotIn(c["firm"], plain)

    def test_english_page_has_no_korean(self):
        text = re.sub(r"<style.*?</style>|<script.*?</script>", "", self.en, flags=re.S)
        self.assertIsNone(re.search(r"[가-힣]", text))

    def test_korean_page_keeps_original_and_translation_notice(self):
        for q in reply_page.items(DATA):
            self.assertIn(q["question"], self.ko)
        self.assertIn('<p lang="en">', self.ko)
        self.assertIn("국문은 참고 번역입니다.", self.ko)

    def test_pdf_line_says_where_it_is_given(self):
        self.assertIn('<a href="#subscribe">주간 브리프 구독하고 인쇄용 질문지(PDF) 받기</a>', self.ko)
        self.assertLess(self.ko.index("<h2>점검 질문</h2>"), self.ko.index('id="rp-pdf-sub"'))
        self.assertNotIn("메일로", self.ko)
        self.assertNotIn("rp-pdf\"", self.en)                  # 국문 자료라 영문에는 권하지 않는다
        self.assertNotIn('class="rp-pdf"', _html("ko", ""))     # 구독 칸이 없으면 갈 곳이 없다

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_pdf_line_is_whole_before_and_after_subscribing(self):
        """구독한 브라우저는 #subscribe 링크가 숨는다 — 문장이 끊기지 않게 받기 링크 줄로 바뀐다(2026-12-23 라이브 오류)."""
        code = re.search(r'id="rp-pdf-get".*?<script>(.*?)</script>', self.ko, re.S).group(1)
        self.assertIn('<a href="../../welcome/index.html">483 회신 점검 질문지 받기</a>', self.ko)
        self.assertRegex(self.ko, r'id="rp-pdf-get" hidden>')          # 스크립트가 없으면 구독 안내 줄
        self.assertNotRegex(self.ko, r"\.rp-pdf\{[^}]*display")          # hidden 이 지지 않게
        for saved, shown in (("null", "rp-pdf-sub"), ("'1'", "rp-pdf-get")):
            js = ("const e={'rp-pdf-sub':{hidden:false},'rp-pdf-get':{hidden:true}},"
                  "document={getElementById:i=>e[i]},localStorage={getItem:k=>k==='grm-sub-ok'?%s:null};%s;"
                  "console.log(Object.keys(e).filter(k=>!e[k].hidden).join())" % (saved, code))
            r = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual((r.returncode, r.stdout.strip()), (0, shown), r.stderr)

    def test_no_other_sentence_contains_a_subscribe_link(self):
        """문장(p) 속 #subscribe 링크는 구독한 브라우저에서 빠진다 — 바꿔 끼우는 줄(rp-pdf-sub)만 허용한다."""
        hits = []
        for folder in ("templates", "partials"):
            for f in sorted((WEB_DIR / folder).glob("*.html")):
                src = re.sub(r"\{#.*?#\}", "", f.read_text(encoding="utf-8"), flags=re.S)
                hits += [(f.name, m.group(0)[:40]) for m in re.finditer(r"<p\b(?:(?!</p>).)*?</p>", src, re.S)
                         if 'href="#subscribe"' in m.group(0)]
        self.assertEqual(hits, [("reply_check.html", '<p class="rp-pdf" id="rp-pdf-sub">{% if ')])

    def test_no_promise_or_causal_wording(self):
        text = re.sub(r"<[^>]+>", " ", self.ko)
        for w in ("통과할", "승인받", "합격", "덕분에", "실패한 회사"):
            self.assertNotIn(w, text)

    def test_finding_link_points_at_an_existing_question(self):
        ids = {q["id"] for q in reply_page.items(DATA)}
        links = reply_page.finding_links(DATA, CASES)
        self.assertTrue(links)
        self.assertLessEqual(set(links.values()), ids)
        self.assertLessEqual({c["finding_id"] for c in CASES["cases"]}, set(links))


class TopicCasesTest(unittest.TestCase):
    """[2026-12-25] 국문 화면의 '지적 주제로 찾기' — 근거 없는 글·엉뚱한 링크·영문 화면 노출을 막는다."""

    @classmethod
    def setUpClass(cls):
        cls.ko, cls.en = _html("ko"), _html("en")
        cls.view = reply_page.topics_view(TOPICS, DATA, DOCS, CASES, "ko")
        cls.view_en = reply_page.topics_view(TOPICS, DATA, DOCS, CASES, "en")
        cls.rows = [c for t in cls.view for g in t["groups"] for c in g["cases"]]

    def _bad(self, change, own=True):
        t = copy.deepcopy(TOPICS)
        change(next(c for c in reply_page.topic_cases(t) if ("id" in c) == own))
        return reply_page.topic_problems(t, DATA, DOCS, CASES)

    def test_live_data_passes(self):
        self.assertEqual(reply_page.topic_problems(TOPICS, DATA, DOCS, CASES), [])
        pub = reply_page.published(DOCS)
        self.assertTrue([c for c in reply_page.topic_cases(TOPICS) if c.get("finding_id") in pub])

    def test_broken_data_is_caught(self):
        other = [c for c in reply_page.topic_cases(TOPICS) if "id" in c][1]
        firm = next(d["firm_name"] for d in DOCS["documents"]
                    if d["slug"] == next(c for c in reply_page.topic_cases(TOPICS) if "id" in c)["doc_slug"])
        for key in ("response", "judgment", "requests"):
            self.assertTrue(self._bad(lambda c: c["evidence"][key].append("FDA said something else.")), key)
            self.assertTrue(self._bad(lambda c: c["evidence"].update({key: []})), key)
        for name, change in {
            "다른 서한 링크": lambda c: c.update(source_url=other["source_url"], letter_date=other["letter_date"]),
            "다른 문서": lambda c: c.update(doc_slug=other["doc_slug"]),
            "겹친 지적": lambda c: c.update(finding_id=other["finding_id"]),
            "서한 날짜": lambda c: c.update(letter_date="2020-01-01"),
            "조항": lambda c: c.update(cfr=["211.999"]),
            "업체명": lambda c: c.update(title=firm + " 회신"),
            "모르는 질문": lambda c: c.update(questions=["nope"]),
            "빈 글": lambda c: c.update(judgment=""),
        }.items():
            with self.subTest(name):
                self.assertTrue(self._bad(change))
        self.assertTrue(self._bad(lambda c: c.update(ref="nope"), own=False))
        self.assertTrue(self._bad(lambda c: c.update(line=""), own=False))

    def test_every_case_is_on_both_pages_with_its_letter(self):
        for lang, page, view in (("ko", self.ko, self.view), ("en", self.en, self.view_en)):
            rows = [c for t in view for g in t["groups"] for c in g["cases"]]
            self.assertEqual(page.count('<details class="fc" '), len(rows))
            self.assertEqual(len(rows), len(reply_page.topic_cases(TOPICS)))
            plain = html_lib.unescape(page)
            for c in rows:
                block = plain.split(f'id="{c["id"]}"')[1].split("</details>")[0]
                asked = [x for r in c["requests"] for x in (r["text"], *r["sub"])]
                self.assertTrue(c["response"] and c["judgment"] and asked, c["id"])
                for want in (c["title"], c["line"], *c["response"], *c["judgment"], *asked, c["letter_date"], *c["cfr"],
                             f'href="{c["source_url"]}"', f'href="../../{c["doc_href"]}"' if c["doc_href"] else ""):
                    self.assertIn(want, block)
                if lang == "ko":
                    self.assertTrue(c["line"].endswith("다."), c["id"])

    def test_english_text_is_the_letter_itself(self):
        """영문 회신·판단·요구는 저장된 서한 문장 그대로다 — 요약이나 국문이 섞이지 않는다."""
        letters = {f["finding_id"]: reply_page._norm(f["text_orig"]) for d in DOCS["documents"] for f in d["findings"]
                   if "text_orig" in f}   # 국문이 곧 원문인 식약처 글에는 이 칸이 없다(findings_docs_refresh)
        seen = 0
        for c in (c for t in self.view_en for g in t["groups"] for c in g["cases"]):
            text = letters.get(c["doc_href"].partition("#")[2])
            self.assertNotRegex(json.dumps(c, ensure_ascii=False), r"[가-힣]")
            if text:
                seen += 1
                for p in (*c["response"], *c["judgment"], *(x for r in c["requests"] for x in (r["text"], *r["sub"]))):
                    for piece in p.split("…"):
                        self.assertIn(piece.strip(), text, c["id"])
                    self.assertNotRegex(p, r"^(o|•|·) ")
        self.assertTrue(seen)

    def test_skipped_text_must_keep_the_letter_order(self):
        for quote, ok in (("a b", True), ("a … c", True), ("c … a", False), ("a … x", False), ("…", False), ("", False)):
            self.assertEqual(reply_page.quoted_in(quote, "a b\nc"), ok, quote)

    def test_missing_english_is_caught(self):
        """영문이 비면 국문으로 채우지 않고 빌드가 멈춘다."""
        for own in (True, False):
            for key in ("title_en", "line_en"):
                for bad in ("", "한글"):
                    self.assertTrue(self._bad(lambda c: c.update({key: bad}), own=own), (key, bad))
            self.assertTrue(self._bad(lambda c: c.update(line_en="FDA said something else."), own=own))
        for change in (lambda t: t["topics"][0].pop("name_en"), lambda t: t["topics"][0]["groups"][0].update(name_en=""),
                       lambda t: t["ui"]["en"].update(title=""), lambda t: t["ui"]["en"].pop("check"),
                       lambda t: t["ui"]["en"].update(topics="주제")):
            t = copy.deepcopy(TOPICS)
            change(t)
            self.assertTrue(reply_page.topic_problems(t, DATA, DOCS, CASES))
        t = copy.deepcopy(TOPICS)
        reply_page.topic_cases(t)[0].pop("title_en")
        with self.assertRaises(KeyError):
            reply_page.topics_view(t, DATA, DOCS, CASES, "en")

    def test_newest_letter_first(self):
        for t in self.view:
            for g in t["groups"]:
                dates = [c["letter_date"] for c in g["cases"]]
                self.assertEqual(dates, sorted(dates, reverse=True))

    def test_every_local_link_has_a_target(self):
        for page in (self.ko, self.en):
            ids = re.findall(r'\bid="([^"]+)"', page)
            self.assertEqual(len(ids), len(set(ids)))
            for target in re.findall(r'href="#([^"]+)"', page):
                if target != "subscribe":
                    self.assertIn(target, ids)

    def test_words_follow_the_house_terms(self):
        for c in self.rows:
            for text in (c["title"], c["line"], *c["response"], *c["judgment"], " ".join(r["text"] for r in c["requests"])):
                self.assertNotRegex(text, r"스모크|실험실|수계|(?<![가-힣]\()\b(OOS|OOL)\b", c["id"])

    def test_both_pages_have_the_same_structure(self):
        import test_render
        ko, en = (test_render.class_signature(_html(lang, sub="")) for lang in ("ko", "en"))
        self.assertEqual(set(ko), set(en))
        for name in ("ft", "fc", "rp-g", "rp-q", "ry-c"):
            self.assertEqual(ko[name], en[name], name)
        self.assertNotIn("findings/reply", test_render.INTENTIONAL_PRESENCE_DIFFS)

    def test_titles_come_from_the_view(self):
        self.assertIn("<h1>Why FDA found Form 483 responses inadequate</h1>", self.en)
        self.assertIn("<h1>483 회신 점검</h1>", self.ko)
        src = (WEB_DIR / "render.py").read_text(encoding="utf-8")
        for lang in ('DEFAULT_LANG', '"en"'):
            self.assertIn(f'response_cases, {lang}),\n        ui=reply_topics["ui"][{lang}]', src.replace("\r\n", "\n"))
            self.assertIn(f'page_title=reply_topics["ui"][{lang}]["page_title"]', src)

    def test_no_cases_no_topics(self):
        self.assertIsNone(reply_page.load_topics(DATA, DOCS, None))
        self.assertEqual(reply_page.topics_view(None, DATA, DOCS, None, "en"), [])


class ChecklistRetiredTest(unittest.TestCase):
    def test_old_addresses_go_to_the_same_language(self):
        rules = dict(render.RETIRED_PAGE_REDIRECTS)
        for pre in ("", "/en"):
            for tail in ("", "/", "/index.html"):
                self.assertEqual(rules[f"{pre}/findings/checklist{tail}"], f"{pre}/findings/reply/")
        self.assertIn("findings/reply/", render.EN_TREE_STATIC)
        self.assertNotIn("findings/checklist/", render.EN_TREE_STATIC)

    def test_no_screen_links_to_the_retired_page(self):
        for p in [*WEB_DIR.glob("templates/**/*.html"), *WEB_DIR.glob("partials/**/*.html"),
                  *WEB_DIR.glob("assets/*.js"), *WEB_DIR.glob("data/*_content*.md")]:
            self.assertNotIn("findings/checklist", p.read_text(encoding="utf-8"), p.name)
        self.assertFalse((WEB_DIR / "assets" / "checklist.js").exists())


class PromoCardSkipTest(unittest.TestCase):
    """홍보 카드가 회신 점검 본문을 가리지 않는다 — 앞서 정한 다른 제외 경로도 함께 남아 있어야 한다."""

    NODE = shutil.which("node")

    def _scheduled(self, lang, pathname):
        r = subprocess.run([self.NODE, str(WEB_DIR / "tests" / "promo_harness.js"), lang, "2026-12-23T00:00:00Z",
                            "{}", pathname], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["scheduled"]

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_skip_paths_from_both_changes_hold(self):
        for lang, path in (("ko", "/findings/reply/"), ("en", "/en/findings/reply/"),
                           ("ko", "/subscribe/"), ("ko", "/welcome/"), ("ko", "/admin/"),
                           ("ko", "/me/"), ("en", "/en/me/"), ("ko", "/glossary/")):
            self.assertEqual(self._scheduled(lang, path), 0, path)
        for lang, path in (("ko", "/findings/"), ("en", "/en/findings/"), ("en", "/en/glossary/")):
            self.assertEqual(self._scheduled(lang, path), 1, path)


if __name__ == "__main__":
    unittest.main()
