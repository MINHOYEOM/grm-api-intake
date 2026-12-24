"""렌더 속도 수정(2026-12-23)이 결과를 바꾸지 않는지 — 기억·미리 만들기가 원래 계산과 같은 값을 내는가."""
import pathlib
import sys
import unittest
from unittest import mock

WEB = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
import render  # noqa: E402

# 종전 템플릿의 목차 반복문 그대로 — 새 함수가 이것과 바이트까지 같아야 한다.
_OLD_SIDE = '''<ol>
        {%- for c in doc.clauses %}{% if c.href %}
        <li class="d{{ c.depth }}"><a href="{{ rel_root }}{{ c.href }}"{% if c.href == clause.href %} aria-current="page"{% endif %}><small>{{ c.number }}</small>{% if c.title != c.number %}<span lang="{{ doc.source.lang }}">{{ c.title }}</span>{% endif %}</a></li>
        {%- endif %}{% endfor %}
</ol>'''
_NEW_SIDE = "<ol>{{ clause_side_list(doc, clause.href, rel_root) }}\n</ol>"


def _squash(s: str) -> str:
    return "".join(line.strip() for line in s.replace("><", ">\n<").splitlines())


class ClauseSideListTest(unittest.TestCase):
    DOC = {"source": {"lang": "en"}, "clauses": [
        {"href": "clauses/a/1/", "number": "1", "title": 'A & <b> "><small>"', "depth": 1},
        {"href": "", "number": "9", "title": "페이지 없음", "depth": 1},
        {"href": "clauses/a/2/", "number": "2", "title": "2", "depth": 2},
        {"href": "clauses/a/3/", "number": "3", "title": "셋", "depth": 3}]}

    def test_same_markup_as_the_loop_for_every_current_clause(self):
        env = render._make_env()
        old, new = env.from_string(_OLD_SIDE), env.from_string(_NEW_SIDE)
        for root in ("../../../", "../../../../en/"):
            for current in ("clauses/a/1/", "clauses/a/2/", "clauses/a/3/", "clauses/a/1/", "없는 주소"):
                ctx = {"doc": self.DOC, "clause": {"href": current}, "rel_root": root}
                got = new.render(ctx)
                self.assertEqual(_squash(got), _squash(old.render(ctx)))
                self.assertEqual(got.count("aria-current"), 0 if current == "없는 주소" else 1)


class TermHitsMemoTest(unittest.TestCase):
    KO = [(f"없는말{i}", f"none{i}") for i in range(60)] + [("공정 관리", "ipc"), ("수율", "yield"), ("관리", "control")]
    EN = [(f"absent{i}", f"none{i}") for i in range(60)] + [("process control", "ipc"), ("API", "api")]
    TEXTS = {"ko": ["회수율과 수율이 공정관리 대상이다. 관리 수율", "해당 없음", ""],
             "en": ["RAPID api and Process Control, API", "nothing here", ""]}

    def _spans(self, **kw):
        out = []
        for lang, sel in (("ko", self.KO), ("en", self.EN)):
            used: set[str] = set()
            out += [(render.term_link_spans(t, sel, used, lang, **kw), sorted(used))
                    for t in self.TEXTS[lang] * 2]
        return out

    def test_same_spans_with_and_without_memo(self):
        def reject(text, start, end):
            return start == 0 or text[start:end] == "관리"
        for kw in ({}, {"reject": reject}):
            with mock.patch.object(render, "_TERM_HITS_MIN", 10 ** 9):
                plain = self._spans(**kw)
            self.assertTrue(any(spans for spans, _ in plain))
            self.assertEqual(self._spans(**kw), plain)
            with mock.patch.object(render, "_TERM_HITS_MAX", 1):   # 매번 비워도 같다
                self.assertEqual(self._spans(**kw), plain)

    def test_a_changed_term_list_is_not_served_from_the_old_one(self):
        text = "공정 밸리데이션과 수율"
        self.assertEqual([t for *_, t in render.term_link_spans(text, self.KO, set())], ["yield"])
        more = self.KO + [("밸리데이션", "validation")]
        self.assertEqual([t for *_, t in render.term_link_spans(text, more, set())], ["validation", "yield"])
        more[-1] = ("밸리데이션", "renamed")     # 같은 목록 객체를 고쳐도 새로 센다
        self.assertEqual([t for *_, t in render.term_link_spans(text, more, set())], ["renamed", "yield"])

    def test_languages_and_lists_do_not_mix(self):
        """같은 글자·같은 목록이라도 국문·영문 판정은 다르다. 번갈아 불러도 기억이 섞이지 않는다."""
        text = "RAPID api 공정관리 수율"
        pad = [(f"absent{i}", f"none{i}") for i in range(60)]
        one = pad + [("공정 관리", "ipc"), ("API", "api")]
        two = pad + [("수율", "yield"), ("API", "api-two")]
        calls = [(sel, lang) for sel in (one, two) for lang in ("ko", "en")]
        with mock.patch.object(render, "_TERM_HITS_MIN", 10 ** 9):
            plain = [render.term_link_spans(text, sel, set(), lang) for sel, lang in calls]
        self.assertEqual(len({str(p) for p in plain}), 4)      # 네 경우의 답이 서로 다르다(섞이면 드러난다)
        for order in (range(4), reversed(range(4)), (0, 3, 1, 2, 0, 1)):
            for i in order:
                sel, lang = calls[i]
                self.assertEqual(render.term_link_spans(text, sel, set(), lang), plain[i], (i, lang))


if __name__ == "__main__":
    unittest.main()
