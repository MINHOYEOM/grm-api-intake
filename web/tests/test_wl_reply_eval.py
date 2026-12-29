#!/usr/bin/env python3
"""회신 평가 명단(web/data/wl_reply_eval.json)과 문서 끝 두 칸 — 글이 하나도 사라지지 않는다.

CI(`unittest discover -s tests`)는 `tests/test_web_wl_reply_eval.py` shim 으로 순회. 직접:
  python web/tests/test_wl_reply_eval.py
"""
from __future__ import annotations

import copy
import html
import pathlib
import re
import sys
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = WEB_DIR.parent
for _p in (str(WEB_DIR), str(REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import render  # noqa: E402
import wl_reply_eval as w  # noqa: E402

LANGS = ("ko", "en")


def _flat(s: str) -> str:
    return "".join(s.split())


def _tail(s: str) -> str:
    """묶음 안내 문장 끝의 ':'·'…'는 화면에서 마침표가 된다 — 그 자리만 같게 본다."""
    return re.sub(r"[:….,]+$", "", _flat(s))


def _plain(x: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", x))


def _norm(x: str) -> str:
    return re.sub(r"\s+", " ", x).strip()


def _paras(x: str) -> list[str]:
    return [_plain(t) for t in re.findall(r"<p\b[^>]*>(.*?)</p>", x, re.S)]


def check_page(case: unittest.TestCase, page: str, doc: dict, lang: str) -> None:
    """지어진 화면의 글을 명단 순서로 다시 이으면 저장 본문과 글자까지 같다(태그는 벗기고 공백만 고른다).

    화면에 없는 것은 `mark` 조각과 묶음 안내 문장의 끝 표시뿐이고, 저장 본문에 없는 글도 없다.
    사이트를 실제로 짓는 test_render.WebFindingsDocPageTest.test_finding_text_is_verbatim 이 명단 문서마다 부른다.
    """
    field, slug = w.LANG_FIELD[lang], f"{doc['slug']} {lang}"

    def same(got: str, want: str, why: str) -> None:
        case.assertEqual(_norm(got), _norm(render.hide_reply_address(want.strip())), f"{slug} {why}")

    # 지적 카드 — shown_findings 와 순서·본문이 같다.
    cards = re.findall(r'<article class="fd-item" id="([^"]+)">(.*?)</article>', page, re.S)
    shown = w.shown_findings(doc)
    case.assertEqual([c[0] for c in cards], [f["finding_id"] for f in shown], f"{slug} 지적 순서·개수")
    for f, (_, art) in zip(shown, cards):
        # 우리 말(짝 링크·문단 라벨)만 뗀다. 짝 링크가 가리키는 평가 줄은 이 화면에 있어야 한다.
        for target in re.findall(r'<p class="fd-reply"><a href="#([^"]+)">', art):
            case.assertIn(f'<li id="{target}">', page, slug)
        art = re.sub(r'<p class="fd-reply">.*?</p>|<span class="fd-lab">.*?</span>', "", art, flags=re.S)
        got = [_plain(m.group(2)) for m in re.finditer(r"<(p|h3|li)\b[^>]*>(.*?)</\1>", art, re.S)]
        same(" ".join(got), f[field], f["finding_id"])

    # 문서 끝 두 칸을 읽는다.
    secs = re.findall(r'<section class="fd-ev[^>]*>(.*?)</section>', page, re.S)
    case.assertIn(len(secs), (1, 2), slug)
    first, *blocks = secs[0].split('<div class="ev-g">')
    also, _, common = (secs[1] if len(secs) == 2 else "").partition("<details")
    queue = {"intro": _paras(first), "also": _paras(also), "common": _paras(common)}
    leads_shown: dict[str, str] = {}
    replies: dict[str, str] = {}
    for block in blocks:
        title = re.search(r"<h3>(.*?)<span", block, re.S)
        lead = re.search(r'<p class="ev-l">(.*?)</p>', block, re.S)
        case.assertEqual(len(_paras(block)), block.count("<li ") + bool(lead), f"{slug} 묶음에 군글")
        if lead:
            leads_shown[_norm(title.group(1)) if title else ""] = _tail(_plain(lead.group(1)))
        for rid, li in re.findall(r'<li id="([^"]+)">(.*?)</li>', block, re.S):
            case.assertNotIn(rid, replies, slug)
            (replies[rid],) = _paras(li)

    # 명단 순서로 하나씩 꺼내 맞춘다.
    by_id = {f["finding_id"]: f for f in doc["findings"]}
    leads: dict[str, str] = {}
    for item in doc["reply_eval"]["items"]:
        reply = ""
        for role, text in w.pieces(item, lang, by_id[item["finding_id"]][field]):
            if role in queue:
                n = sum(1 for p in re.split(r"\n\s*\n", text) if p.strip())
                same(" ".join(queue[role][:n]), text, f"{role} {item['finding_id']}")
                del queue[role][:n]
            elif role.startswith("lead:"):
                leads[role[5:]] = leads.get(role[5:], "") + text
            elif role == "reply":
                reply += text
        if reply:
            case.assertIn(w.anchor(item), replies, slug)
            same(replies.pop(w.anchor(item)), reply, f"reply {item['finding_id']}")
    case.assertEqual(leads_shown, {w.LABELS[lang][g]: _tail(t) for g, t in leads.items()}, f"{slug} 묶음 안내")
    case.assertEqual((queue, replies), ({"intro": [], "also": [], "common": []}, {}), f"{slug} 저장 본문에 없는 글")


class ManifestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = w.load()
        cls.docs = render.load_findings_docs()
        cls.problems = w.attach(cls.docs, cls.manifest)
        cls.by_slug = {d["slug"]: d for d in cls.docs["documents"]}
        cls.live = [cls.by_slug[s] for s in cls.manifest if "reply_eval" in cls.by_slug.get(s, {})]

    def test_manifest_shape(self):
        self.assertGreaterEqual(len(self.manifest), 50)
        for slug, items in self.manifest.items():
            ids = [i["finding_id"] for i in items]
            self.assertEqual(len(ids), len(set(ids)), slug)
            moved = {i["finding_id"] for i in items if not i.get("finding")}
            for i in items:
                ko, en = ([r for _, r in i[lg]["cuts"]] for lg in LANGS)
                for roles in (ko, en):
                    self.assertLessEqual(set(roles), w.ROLES)
                    self.assertEqual("body" in roles, bool(i.get("finding")), i["finding_id"])
                # 두 언어 화면이 같은 칸을 그린다.
                order = [[r for r in roles if r != "mark"] for roles in (ko, en)]
                self.assertEqual(*[[r for n, r in enumerate(o) if not n or o[n - 1] != r] for o in order], i["finding_id"])
                for lg in LANGS:
                    ends = [e for e, _ in i[lg]["cuts"]]
                    self.assertEqual(ends, sorted(set(ends)))
                self.assertIn(i.get("group", "info"), w.GROUPS)
                self.assertFalse(set(i.get("pairs") or []) & moved, "짝은 회신 평가가 아니라 지적이다")
                self.assertTrue("reply" in ko or not (i.get("pairs") or i.get("group")), i["finding_id"])

    def test_most_letters_are_live(self):
        # 본문이 바뀐 글은 지적으로 되돌아간다. 그래도 명단 대부분이 살아 있어야 한다(자료 형식이 통째로 바뀐 경우를 잡는다).
        self.assertGreaterEqual(len(self.live), len(self.manifest) * 0.8, self.problems[:5])

    def test_cuts_cover_whole_text_and_only_marks_are_hidden(self):
        for doc in self.live:
            by_id = {f["finding_id"]: f for f in doc["findings"]}
            for i in doc["reply_eval"]["items"]:
                for lg in LANGS:
                    text = by_id[i["finding_id"]][w.LANG_FIELD[lg]]
                    self.assertEqual(i[lg]["cuts"][-1][0], len(text), i["finding_id"])
                    got = w.pieces(i, lg, text)
                    self.assertEqual("".join(t for _, t in got), text)
                    for role, t in got:
                        self.assertTrue(t.strip())
                        if role == "mark":
                            self.assertRegex(t.strip(), rf"\A(?:{w.MARKS.pattern})\Z")

    def test_every_text_is_on_the_page_once(self):
        """지적 + 회신 평가 + 함께 적은 내용 = 종전 화면의 글 전부(순서만 다르다)."""
        for doc in self.live:
            for lg in LANGS:
                v = w.view(doc, lg, render.hide_reply_address)
                shown = [render.finding_body(f, lg) for f in w.shown_findings(doc)]
                shown += v["intro"] + v["also"] + v["common"]
                shown += [r["text"] for g in v["groups"] for r in g["items"]]
                leads = [g["lead"] for g in v["groups"] if g["lead"]]
                before = []
                items = {i["finding_id"]: i for i in doc["reply_eval"]["items"]}
                for f in doc["findings"]:
                    item = items.get(f["finding_id"])
                    text = f[w.LANG_FIELD[lg]]
                    if not item:
                        before.append(render.finding_body(f, lg))
                        continue
                    ps = w.pieces(item, lg, text)
                    # 조각마다 회신 주소를 숨긴 것이 통째로 숨긴 것과 같다.
                    self.assertEqual("".join(_flat(render.hide_reply_address(t.strip())) for _, t in ps),
                                     _flat(render.hide_reply_address(text.strip())), f["finding_id"])
                    before.append("".join(render.hide_reply_address(t.strip()) for r, t in ps
                                          if r != "mark" and not r.startswith("lead:")))
                    for g in w.GROUPS:
                        lead = "".join(t for r, t in ps if r == f"lead:{g}")
                        if lead:
                            self.assertIn(_tail(lead), [_tail(x) for x in leads], f["finding_id"])
                self.assertEqual(sorted("".join(map(_flat, shown))), sorted("".join(map(_flat, before))), doc["slug"])

    def test_numbers_and_labels(self):
        for doc in self.live:
            ev, cards = doc["reply_eval"], [f["finding_id"] for f in w.shown_findings(doc)]
            self.assertEqual(len(cards), ev["n_findings"])
            numbered = {**doc, "finding_order": {fid: [n, n + 1] for n, fid in enumerate(cards, 1)}}
            self.assertEqual(doc["stated_label"]["ko"], f"지적 {ev['n_findings']}건 · 회신 평가 {ev['n_reply']}건")
            for lg in LANGS:
                v = w.view(doc, lg, str)
                rows = [r for g in v["groups"] for r in g["items"]]
                self.assertEqual(len(rows), ev["n_reply"])
                self.assertEqual(sum(g["n"] for g in v["groups"]), ev["n_reply"])
                ids = [r["id"] for r in rows]
                # 밖에 퍼진 #finding_id 는 지적 카드나 평가 줄 한 곳에 그대로 있다.
                anchors = ids + cards
                self.assertEqual(len(anchors), len(set(anchors)))
                self.assertLessEqual({f["finding_id"] for f in doc["findings"]}, set(anchors))
                # 원문 번호를 알면 그 번호로, 모르면 분류로 가리킨다. 우리가 센 순서는 적지 않는다.
                cat = {f["finding_id"]: f["category_label_ko"] for f in doc["findings"]}
                word = w.LABELS[lg]["finding"]
                bare = {k: v for k, v in doc.items() if k != "finding_order"}
                for d, want in ((numbered, lambda fid: f"{word} {cards.index(fid) + 2}"),
                                (bare, lambda fid: f"{word} · {cat[fid]}")):
                    for g in w.view(d, lg, str)["groups"]:
                        for r in g["items"]:
                            self.assertEqual([p["label"] for p in r["pairs"]], [want(p["id"]) for p in r["pairs"]])
                self.assertLessEqual(set(v["links"].values()), set(ids))
        self.assertEqual(w.count_label(1, 1)["en"], "1 finding · 1 response assessment")
        self.assertEqual(w.count_label(23, 17)["en"], "23 findings · 17 response assessments")

    def test_folded_text_is_generic(self):
        """접은 칸에는 그 회사 이야기(생산 중단·회수·반복 지적·실사에서 본 것)가 없다."""
        bad = {"en": re.compile(r"investigator|observed|recalled|voluntar|repeat|previous(?:ly)? (?:inspect|warn)|"
                                r"you (?:stated|indicated|committed|ceased)|your (?:letter|response)", re.I),
               "ko": re.compile(r"조사관|실사관|관찰했|회수를 개시|반복|이전 실사|밝혔|귀사의 (?:회신|답변)")}
        for doc in self.live:
            for lg in LANGS:
                for p in w.view(doc, lg, str)["common"]:
                    self.assertNotRegex(p, bad[lg], f"{doc['slug']} {lg}")

    def test_changed_text_falls_back_to_a_finding(self):
        slug = next(iter(self.manifest))
        base = copy.deepcopy(next(d for d in render.load_findings_docs()["documents"] if d["slug"] == slug))
        total = len(base["findings"])
        target = next(i["finding_id"] for i in self.manifest[slug] if not i.get("finding"))
        spec = {slug: self.manifest[slug]}

        ok = copy.deepcopy(base)
        self.assertEqual(w.attach({"documents": [ok]}, spec), [])
        n = ok["reply_eval"]["n_findings"]
        self.assertLess(n, total)
        for field in ("text_ko", "text_orig"):
            doc = copy.deepcopy(base)
            next(f for f in doc["findings"] if f["finding_id"] == target)[field] += " 바뀜"
            got = w.attach({"documents": [doc]}, spec)
            self.assertEqual(len(got), 1)
            self.assertIn(target, got[0])
            self.assertIn(target, [f["finding_id"] for f in w.shown_findings(doc)])
            self.assertEqual(doc["reply_eval"]["n_findings"], n + 1)
        gone = copy.deepcopy(base)
        gone["findings"] = [f for f in gone["findings"] if f["finding_id"] != target]
        self.assertIn("공개 자료에 없음", w.attach({"documents": [gone]}, spec)[0])
        self.assertIn("문서 화면이 없음", w.attach({"documents": []}, spec)[0])
        plain = copy.deepcopy(base)
        w.attach({"documents": [plain]}, {})
        self.assertIsNone(w.view(plain, "ko", str))
        self.assertEqual(w.shown_findings(plain), base["findings"])

    def test_similar_numbers_follow_the_page(self):
        doc = next(d for d in self.live if d["reply_eval"]["n_findings"] > 5)
        other = next(d for d in self.docs["documents"] if d["source"] == doc["source"] and d["firm_key"] != doc["firm_key"]
                     and render.doc_is_english(d))
        last = w.shown_findings(doc)[-1]["finding_id"]
        moved = next(iter(doc["reply_eval"]["moved"]))
        doc = {**doc, "finding_order": {last: [1, 7], moved: [2, 8]}}
        nos = {last: 7}
        for fid, want in ((last, nos[last]), (moved, None)):
            rows = render.doc_similar_view(doc, [[fid, other["document_id"], other["findings"][0]["finding_id"], 0.9]],
                                           {other["document_id"]: other})
            self.assertEqual([r["no"] for r in rows], [want])

    def test_brief_card_counts_what_the_page_shows(self):
        doc = self.live[0]
        index = render.build_doc_evidence_url_index({"documents": [doc]})
        self.assertEqual(list(index.values()), [(doc["slug"], doc["reply_eval"]["n_findings"])])

    def test_runtime_detail_script_stays_on_483(self):
        # doc-detail.js 는 지적 카드를 다시 그린다 — 경고서한 화면에는 실리지 않는다.
        self.assertTrue(all(d["source"] == "FDA Warning Letter" for d in self.live))
        src = (WEB_DIR / "render.py").read_text(encoding="utf-8")
        self.assertIn('detail_runtime=(doc.get("source") == "FDA 483")', src)

    def test_weekly_refresh_reports_drift(self):
        wf = (REPO_ROOT / ".github" / "workflows" / "grm-findings-docs.yml").read_text(encoding="utf-8")
        self.assertIn("web/wl_reply_eval.py", wf)
        self.assertIn("steps.reply_eval.outputs.warn == 'true'", wf)


if __name__ == "__main__":
    unittest.main()
