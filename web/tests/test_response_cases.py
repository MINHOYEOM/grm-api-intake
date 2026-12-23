"""[회신 사례 2026-12-22] 조항 원문 페이지의 '회신이 왜 통하지 않았나' 묶음 가드.

막는 것:
- 인용문이 저장된 서한 원문과 어긋난 채 나가는 것(빌드가 멈춰야 한다).
- 요구 자료가 다른 서한·다른 조항의 것으로 연결되는 것.
- 영문 화면에 한글이 남는 것, 국문 화면에 원문·참고 번역 안내가 빠지는 것.
- 업체를 평가하거나 원인·결과로 설명하는 말이 사람이 쓴 문구에 들어가는 것.
"""
import copy
import html as html_lib
import json
import pathlib
import re
import sys
import tempfile
import unittest

WEB = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

import jinja2  # noqa: E402
import render  # noqa: E402
import response_cases_page as rc  # noqa: E402

_HANGUL = re.compile(r"[가-힣]")
_CLAUSES = ("211.192", "211.67")


def _on_clause(case):
    """조항 원문 페이지에 싣는 사례인지(clause_page=false 는 회신 점검 화면에서만 쓴다)."""
    return case.get("clause_page", True)


def _partial(view, lang):
    catalog = json.loads((WEB / "data" / "i18n" / "en.json").read_text(encoding="utf-8"))

    def tr(key, **kw):
        text = key if lang == "ko" else catalog[key]
        return text.format(**kw) if kw else text

    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(WEB)), autoescape=True,
                             undefined=jinja2.StrictUndefined)
    return env.get_template("partials/clause_response_cases.html").render(
        response_cases=view, lang=lang, rel_root="../", _=tr)


class ResponseCasesDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = render.load_findings_docs()
        cls.data = rc.load()

    def test_committed_quotes_are_verbatim(self):
        self.assertEqual(rc.problems(self.data, self.docs), [])
        self.assertEqual({c["clause"] for c in self.data["cases"] if _on_clause(c)}, set(_CLAUSES))

    def test_case_titles_stand_on_their_own(self):
        for c in self.data["cases"]:
            self.assertNotRegex(c["observation"]["en"], r"^(For example|Additionally|In addition|Further|Also|However)")
            self.assertNotRegex(c["observation"]["ko"], r"^(예를 들어|또한|아울러|그러나|더 나아가)")

    def _broken(self, change):
        data = copy.deepcopy(self.data)
        change(data)
        return rc.problems(data, self.docs)

    def test_each_quote_field_is_checked(self):
        for lang in rc.LANGS:
            for name, _q in rc.quotes(self.data["cases"][0]):
                with self.subTest(name=name, lang=lang):
                    def change(data):
                        dict(rc.quotes(data["cases"][0]))[name][lang] += " x"
                    self.assertTrue(any(f"{name}.{lang}" in e for e in self._broken(change)))

    def test_also_quote_is_checked(self):
        def change(data):
            next(c for c in data["cases"] if c.get("also"))["also"]["en"] += " x"
        self.assertTrue(any("also.en" in e for e in self._broken(change)))

    def test_wrong_links_are_reported(self):
        def wrong_clause(data):
            c = data["cases"][0]
            c["clause"] = next(x for x in _CLAUSES if x != c["clause"])
        for name, change in {
            "조항": wrong_clause,
            "지적": lambda d: d["cases"][0].update(finding_id="finding-none"),
            "서한 날짜": lambda d: d["cases"][0].update(letter_date="2026-09-22"),
            "링크": lambda d: d["cases"][0].update(source_url="https://example.com"),
            "질문": lambda d: d["checks"]["211.67"][0].update(request=99),
            "주제 없음": lambda d: d["cases"][0].pop("topic"),
            "주제에 업체명": lambda d: d["cases"][0]["topic"].update(ko=d["cases"][0]["firm"] + " 조사"),
            "빈 인용": lambda d: d["cases"][0]["judgment"].update(ko=" "),
        }.items():
            with self.subTest(name):
                self.assertTrue(self._broken(change))

    def test_build_stops_on_a_changed_quote(self):
        data = copy.deepcopy(self.data)
        data["cases"][0]["response"]["en"] = "The firm said something else."
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "cases.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                rc.load_checked(self.docs, path)
            self.assertIsNone(rc.load_checked(None, path))

    def test_our_own_words_do_not_judge_or_infer(self):
        ours = [v for r in self.data["reasons"].values() for v in r.values()]
        ours += [q[lang] for qs in self.data["checks"].values() for q in qs for lang in rc.LANGS]
        src = (WEB / "partials" / "clause_response_cases.html").read_text(encoding="utf-8")
        ours += re.findall(r"_\('([^']+)'", src)
        for text in ours:
            self.assertNotRegex(text, r"때문에|탓|부실|무능|엉터리|불성실|because of|negligent|careless")


class ResponseCasesViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = rc.load()
        cls.html = {(n, lg): _partial(rc.clause_view(cls.data, n, lg), lg)
                    for n in _CLAUSES for lg in rc.LANGS}

    def test_clause_without_cases_prints_nothing(self):
        self.assertIsNone(rc.clause_view(self.data, "211.100", "ko"))
        self.assertIsNone(rc.clause_view(self.data, "", "ko"))
        self.assertEqual(_partial(None, "ko").strip(), "")

    def test_reply_page_only_cases_stay_off_the_clause_page(self):
        only = [c for c in self.data["cases"] if not _on_clause(c)]
        self.assertTrue([c for c in only if c["clause"] in _CLAUSES], "견줄 사례가 없다 — 검사가 헛돈다")
        for c in only:
            for lang in rc.LANGS:
                view = rc.clause_view(self.data, c["clause"], lang)
                self.assertNotIn(c["id"], [v["id"] for v in (view or {"cases": []})["cases"]])

    def test_every_case_of_the_clause_is_drawn_newest_first(self):
        for n in _CLAUSES:
            want = sorted((c for c in self.data["cases"] if c["clause"] == n and _on_clause(c)),
                          key=lambda c: c["letter_date"], reverse=True)
            for lang in rc.LANGS:
                html = self.html[n, lang]
                pos = [html.index(f"findings/doc/{c['doc_slug']}/#{c['finding_id']}") for c in want]
                self.assertEqual(pos, sorted(pos))
                self.assertEqual(html.count('<details class="rc-case"'), len(want))
                self.assertEqual(html.count('class="rc-q"'), len(self.data["checks"][n]))

    def test_quotes_on_the_page_are_the_stored_text(self):
        for n in _CLAUSES:
            for lang in rc.LANGS:
                plain = html_lib.unescape(re.sub(r"<[^>]+>", "", self.html[n, lang]))
                for c in self.data["cases"]:
                    if c["clause"] == n and _on_clause(c):
                        for name, q in rc.quotes(c):
                            if name == "observation":  # 첫 글자만 대문자로 보인다
                                q = {k: v[:1].upper() + v[1:] for k, v in q.items()}
                            self.assertIn(q[lang], plain, f"{c['id']} {name}")
                            self.assertIn(q["en"], plain, f"{c['id']} {name}")

    def test_dates_read_as_letter_dates(self):
        for n in _CLAUSES:
            for c in self.data["cases"]:
                if c["clause"] == n and _on_clause(c):
                    self.assertIn(f"서한 날짜 {c['letter_date']}", self.html[n, "ko"])
                    self.assertIn(f"Letter dated {c['letter_date']}", self.html[n, "en"])

    def test_english_page_has_no_korean(self):
        for n in _CLAUSES:
            body = re.sub(r"\{#.*?#\}", "", self.html[n, "en"], flags=re.S)
            self.assertIsNone(_HANGUL.search(body))
            self.assertNotIn('class="rc-or"', body)

    def test_korean_page_has_the_original_and_the_notices(self):
        for n in _CLAUSES:
            html = self.html[n, "ko"]
            for text in ("회사 회신", "FDA 판단", "FDA가 요구한 자료", "내 회신 점검",
                         "회사 회신은 FDA가 서한에 요약한 내용입니다.", "국문은 참고 번역입니다.",
                         "이 지적 전체에 대한 요구 가운데 일부입니다."):
                self.assertIn(text, html)
            self.assertIn('class="rc-or" lang="en"', html)

    def test_page_words_come_from_the_catalog(self):
        src = (WEB / "partials" / "clause_response_cases.html").read_text(encoding="utf-8")
        catalog = json.loads((WEB / "data" / "i18n" / "en.json").read_text(encoding="utf-8"))
        keys = set(re.findall(r"_\('([^']+)'", src))
        self.assertGreater(len(keys), 15)
        self.assertEqual(sorted(k for k in keys if k not in catalog), [])


if __name__ == "__main__":
    unittest.main()
