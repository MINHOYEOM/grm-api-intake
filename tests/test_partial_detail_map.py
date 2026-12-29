"""483 '구체 내용' "원문 일부" 대상 표 (UI 2단 2026-11-12).

판정은 content_completeness.partial_detail_notice 한 곳 — 표는 그 결과의 지적 id 사본이다.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import content_completeness as cc  # noqa: E402
import partial_detail_map as pdm  # noqa: E402
import render  # noqa: E402

CUT = "Review of the preparation re"


class BuildTest(unittest.TestCase):
    def test_only_function_true_rows_survive(self):
        rows = [
            {"source": "FDA 483", "document_id": "fda483-163788", "number": "9", "finding_id": "a", "detail": CUT},
            {"source": "FDA 483", "document_id": "fda483-163788", "number": "9", "finding_id": "b", "detail": CUT + " done."},
            {"source": "FDA 483", "document_id": "fda483-163788", "number": "1", "finding_id": "c", "detail": CUT},
            {"source": "FDA 483", "document_id": "fda483-1", "number": "9", "finding_id": "d", "detail": CUT},
            {"source": "FDA 483", "document_id": "fda483-163788", "number": 14, "finding_id": "e", "detail": CUT},
        ]
        out = pdm.build(rows, "2026-11-12")
        self.assertEqual(out["finding_ids"], ["a", "e"])
        self.assertEqual(out["schema"], "grm-partial-detail/v1")

    def test_committed_table_matches_known_documents(self):
        data = json.loads((ROOT / "web" / "data" / "partial_detail_findings.json").read_text(encoding="utf-8"))
        ids = data["finding_ids"]
        self.assertTrue(ids, "표가 비었다")
        self.assertEqual(ids, sorted(set(ids)))
        n_obs = sum(len(v) for v in cc.KNOWN_PARTIAL_DETAILS["FDA 483"].values())
        self.assertLessEqual(len(ids), n_obs, "판정 목록보다 많은 지적 id")

    def test_loader_degrades_to_empty(self):
        temp_dir = tempfile.TemporaryDirectory(prefix="grm_pd_")
        self.addCleanup(temp_dir.cleanup)
        tmp = pathlib.Path(temp_dir.name)
        self.assertEqual(render.load_partial_detail_ids(tmp / "none.json"), frozenset())
        bad = tmp / "bad.json"
        bad.write_text(json.dumps({"schema": "x", "finding_ids": ["a"]}), encoding="utf-8")
        self.assertEqual(render.load_partial_detail_ids(bad), frozenset())
        good = tmp / "good.json"
        good.write_text(json.dumps({"schema": "grm-partial-detail/v1", "finding_ids": ["a", ""]}), encoding="utf-8")
        self.assertEqual(render.load_partial_detail_ids(good), frozenset({"a"}))

    def test_js_sentence_rule_matches_python(self):
        js = (ROOT / "web" / "assets" / "doc-detail.js").read_text(encoding="utf-8")
        self.assertIn(r"""var SENT_END = /[.!?][)"'”’]?\s*$/;""", js)
        self.assertEqual(cc._SENTENCE_END_RE.pattern, r"[.!?][)\"'”’]?\s*$")


# [11-12 대표 결정] 상세는 끝맺음과 무관하게 싣고, 끝의 483 양식 바닥글 잡음만 화면에서 걷는다.
# 고정값은 공개 상세 10,992행 실측 표본에서 그대로 옮겼다(OCR 표기 그대로).
TRIM_CUT = [  # (원문 꼬리, 걷힌 뒤 끝, 걷힌 규칙 하나)
    ("mixing blades stored as clean and ready for use in production. SEE REVERSEOF THIS PAGE",
     "ready for use in production.", "see_reverse"),
    ("Records of the aseptic process simulation were not reviewed by the unit. THIS DOCUMENT LISTS "
     "OBSERVATIONS MADE BY THE FDA REPRESENTATIVE(S) DURING THE INSPECTION OF YOUR FACILITY. THEY ARE",
     "were not reviewed by the unit.", "fda_rep"),
    ("No written procedure covers the [redacted] cleaning step. Ths document lists O!ISl:RVATIONS MADE BY THE",
     "covers the [redacted] cleaning step.", "doc_lists"),
    ("Trend limits for APIs were not calculated from the [redacted] batches. FACILITIES AND EQUIPMENT SYSTEM",
     "calculated from the [redacted] batches.", "system_heading"),
    ("Your firm did not prepare to determine that the fill weight for each capsule is the same. "
     "Employee(s) Signature: Joanne E. Kind",
     "for each capsule is the same.", "signature"),
    ("Product sterilized when produced can be [redacted] to ensure sterility remains. Liatte Krueger, Invest igator,",
     "to ensure sterility remains.", "investigator"),
    ("The 45 day notification was sent to the Baltimore District Office on June 5, 2007. SEE",
     "Office on June 5, 2007.", "stray_see"),
    ("Monitoring was not performed in the area of the [redacted]. 15340 Vantage Pkwy E Ste 220 CITY, STATE, "
     "ZIP CODE, COUNTRY TYPE ESTABLISHMENT INSPECTED Houston, TX 77032-1901 Producer of Sterile Drugs",
     "15340 Vantage Pkwy E Ste 220", "address"),
    ("These methods are capable of accurately quantitating non-viable particulates. - ‘",
     "quantitating non-viable particulates.", "trailing_junk"),    # [11-12 2차] 국문 번역된 바닥글 · 지방청 머리글 줄
    ("실사 중 파티클 모니터링 기록이 검토되지 않았고 일탈 조사도 수행되지 않았다. -·------· "
     "이 문서는 실사 중 FDA 담당자가 작성한 관찰사항을 기재한 것이다. 이는",
     "일탈 조사도 수행되지 않았다.", "fda_rep"),
    ("출하 시험 중 OOT 처리 방법을 설명하는 절차가 추세 한도 없이 운영되고 있다. "
     "시설 및 장비 시스템(FACILITIES AND EQUIPMENT SYSTEM)",
     "추세 한도 없이 운영되고 있다.", "system_heading"),
    ("입자 시험 결과가 제품과 관련됨을 추가로 시사하는 자료가 검토되지 않았다. "
     "시설(FACILITY) 및 장비 시스템(SYSTEM)",
     "검토되지 않았다.", "system_heading"),
    ("The firm did not perform adequate environmental monitoring of the aseptic area during production. "
     "DISTRICT ADDRESS ANO PHONE NUMBER 6th & Kipling St. (P. 0. Box 25087) Denver, co 80225- 0087 "
     "FEJNUMBER (303) 236- 3000 Fax: (303) 236- 3100 3002946837",
     "aseptic area during production.", "district"),
    ("The firm did not perform adequate environmental monitoring of the aseptic area during production. "
     "DEP ART!\\fi:NT OF HEALTH AND HUMAi'l SERVICES FOODAND DRUG ADMINISTRATION D",
     "aseptic area during production.", "district"),
]
TRIM_KEEP = [  # 걷으면 안 되는 것 — 정상 문장 끝·본문이 뒤에 이어진 바닥글·짧은 본문
    "Ophthalmic Solution, 0.01%, Lot 022621A was compounded on 2/26/2021 using the LF [redacted]",
    "The deviation was not entered into the quality system",
    "CITY. STATE. ZIP CODE. COUNTRY TYPE ESTABUSI-NENT INSPECTED Laurel, MS 39440-4226 Producer of "
    "Non-Sterile Drugs A.Triple H cream lot AJCECAB [redacted] 6 that contains testosterone B. "
    "Progesterone capsules 100 mg lot",
    "The firm validated the process. COUNTRY TYPE ESTABLISHMENT INSPECTED Outsourcing Facility being "
    "conducted as described in SOP-SC-PR-4347, Version 12.0 dated October 31, 2022.",
    "Short note. SEE REVERSE OF THIS PAGE",
    "Colic Calm® Plus is a homeopathic product marketed for infants.",    # 국문 문장 끝도 본문 — 주소·지방청 칸 뒤에 국문 문장이 이어지면 걷지 않는다
    "본 시설은 규정을 준수하지 않았다. DISTRICT ADDRESS AND PHONE NUMBER (214)253-5200 이 실패는 다음 충전 라인에도 영향을 미친다.",
    "Examples of non-sterile powders include Hydromorphone, Morphine, Fentanyl, Bupivacaine and Clonidine.",
    "The deviation was not recorded in the quality system",
]


@unittest.skipUnless(shutil.which("node"), "node 없음")
class FormFooterTrimTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = (ROOT / "web" / "assets" / "doc-detail.js").read_text(encoding="utf-8")
        cls.block = src[src.index("// <form-footer-trim>"):src.index("// </form-footer-trim>")]

    def run_trim(self, texts):
        prog = (self.block + "\nconst fs=require('fs');const xs=JSON.parse(fs.readFileSync(0,'utf8'));"
                "process.stdout.write(JSON.stringify(xs.map(trimFormFooter)));")
        out = subprocess.run(["node", "-e", prog], input=json.dumps(texts).encode("utf-8"),
                             capture_output=True, check=True)
        return json.loads(out.stdout.decode("utf-8"))

    def test_cuts_footer_tails(self):
        got = self.run_trim([t for t, _, _ in TRIM_CUT])
        for (src, end, rule), g in zip(TRIM_CUT, got):
            self.assertTrue(g["text"].endswith(end), (rule, g["text"][-80:]))
            self.assertIn(rule, g["cuts"], (rule, g["cuts"]))
            self.assertTrue(src.startswith(g["text"]), "앞부분은 한 글자도 바뀌면 안 된다")

    def test_keeps_body_text(self):
        got = self.run_trim(TRIM_KEEP)
        for src, g in zip(TRIM_KEEP, got):
            self.assertEqual(g["text"], src, src[-80:])
            self.assertEqual(g["cuts"], [])

    def test_display_shows_unfinished_details(self):
        js = (ROOT / "web" / "assets" / "doc-detail.js").read_text(encoding="utf-8")
        self.assertNotIn("if (!whole && !partial[fid]) return;", js)
        self.assertIn("text = trimFormFooter(text).text;", js)
        self.assertIn("if (!whole && partial[fid]) {", js)


@unittest.skipUnless(shutil.which("node"), "node 없음")
class RedactionUnifyTest(unittest.TestCase):
    """[11-15] 국문 화면 가림 표시 통일 — 저장값 불변, 화면에서만."""

    def test_unifies_variants_and_keeps_lists(self):
        src = (ROOT / "web" / "assets" / "doc-detail.js").read_text(encoding="utf-8")
        block = src[src.index("// <redaction-unify>"):src.index("// </redaction-unify>")]
        prog = (block + "\nconst fs=require('fs');const xs=JSON.parse(fs.readFileSync(0,'utf8'));"
                "process.stdout.write(JSON.stringify(xs.map(unifyRedaction)));")
        cases = [
            ("[redacted] [redacted] 로트, 농도 () (4) 및 비중", "[비공개] 로트, 농도 [비공개] 및 비중"),
            ("Theb) (4) lot 와 (b)(6) (b) (7)(C)", "The[비공개] lot 와 [비공개]"),
            ("A, [redacted], [redacted] 및 항목 b) 다음", "A, [비공개], [비공개] 및 항목 b) 다음"),
            ("가림 없음 (4) 단계", "가림 없음 (4) 단계"),
        ]
        out = subprocess.run(["node", "-e", prog], input=json.dumps([c for c, _ in cases]).encode("utf-8"),
                             capture_output=True, check=True)
        got = json.loads(out.stdout.decode("utf-8"))
        self.assertEqual(got, [w for _, w in cases])
        self.assertIn("if (!isEn) text = unifyRedaction(text);", src)


class PyFormFooterTrimTest(unittest.TestCase):
    """[영문 483 정적 상세 2026-12-14] 파이썬 이식(web/detail_footer.py)이 같은 고정값을 같게 처리한다."""

    def test_cuts_footer_tails(self):
        from detail_footer import trim_form_footer
        for src, end, rule in TRIM_CUT:
            text, cuts = trim_form_footer(src)
            self.assertTrue(text.endswith(end), (rule, text[-80:]))
            self.assertIn(rule, cuts)
            self.assertTrue(src.startswith(text), "앞부분은 한 글자도 바뀌면 안 된다")

    def test_keeps_body_text(self):
        from detail_footer import trim_form_footer
        for src in TRIM_KEEP:
            self.assertEqual(trim_form_footer(src), (src, []))

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_same_answer_as_js(self):
        from detail_footer import FOOTER_RULES, trim_form_footer
        js = (ROOT / "web" / "assets" / "doc-detail.js").read_text(encoding="utf-8")
        block = js[js.index("// <form-footer-trim>"):js.index("// </form-footer-trim>")]
        import re
        self.assertEqual(re.findall(r'^\s*\["(\w+)", /', block, re.M), [n for n, _ in FOOTER_RULES],
                         "JS 규칙과 파이썬 규칙의 이름·순서가 다르다")
        texts = [t for t, _, _ in TRIM_CUT] + TRIM_KEEP
        prog = (block + "\nconst fs=require('fs');const xs=JSON.parse(fs.readFileSync(0,'utf8'));"
                "process.stdout.write(JSON.stringify(xs.map(trimFormFooter)));")
        out = subprocess.run(["node", "-e", prog], input=json.dumps(texts).encode("utf-8"),
                             capture_output=True, check=True)
        got = json.loads(out.stdout.decode("utf-8"))
        for t, g in zip(texts, got):
            self.assertEqual(list(trim_form_footer(t)), [g["text"], g["cuts"]])


class StaticDetailViewTest(unittest.TestCase):
    """영문 문서 페이지 '구체 내용' 화면 값 — 저장값 무절단, 바닥글만 화면에서 걷는다."""

    def test_view_trims_and_flags_partial(self):
        body = "Records of the aseptic process simulation were not reviewed by the unit."
        details = {"a": body + " SEE REVERSE OF THIS PAGE", "b": CUT, "c": CUT}
        doc = {"findings": [{"finding_id": "a"}, {"finding_id": "b"}, {"finding_id": "c"},
                            {"finding_id": "d"}]}
        got = render.doc_static_details(doc, details, frozenset({"b"}))
        self.assertEqual(got[0], {"text": body, "partial": False})
        self.assertEqual(got[1], {"text": CUT, "partial": True})
        self.assertEqual(got[2], {"text": CUT, "partial": False})
        self.assertIsNone(got[3])
        self.assertIsNone(render.doc_static_details(doc, {}, frozenset()))

    def test_js_sentence_rule_is_the_same(self):
        self.assertEqual(render._DETAIL_SENT_END.pattern, cc._SENTENCE_END_RE.pattern)

    def test_runtime_skips_statically_rendered(self):
        js = (ROOT / "web" / "assets" / "doc-detail.js").read_text(encoding="utf-8")
        self.assertIn('if (!art || art.querySelector(".fd-detail")) return;', js)

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_only_first_finding_opens_and_long_text_folds(self):
        """[2026-12-28 대표 결정] 첫 지적의 상세만 펼친다. 첫 지적에 상세가 없으면 다른 것을 대신 펼치지 않는다.
        10줄을 넘는 상세만 접어 두고 '더 보기'로 편다."""
        js = (ROOT / "web" / "assets" / "doc-detail.js").read_text(encoding="utf-8")
        body = js.split("// <first-open>", 1)[1].split("// </first-open>", 1)[0]
        self.assertIn("        art.appendChild(box);\n        openFirst(art);", js.replace("\r\n", "\n"))
        prog = """
var _t=function(s){return s};var getComputedStyle=function(){return {lineHeight:"26px"}};
function P(h){var c={};return {offsetHeight:h,c:c,classList:{add:function(x){c[x]=1},remove:function(x){delete c[x]}},focus:function(){this.f=1}}}
function box(h){var p=P(h),b={open:false,p:p,more:null,querySelector:function(q){return q==="p"?p:b.more},insertBefore:function(m){b.more=m},removeChild:function(){b.more=null}};p.parentNode=b;return b}
function item(b){return {b:b,querySelector:function(){return this.b}}}
function run(items,late){var document={querySelector:function(){return items[0]},createElement:function(){return {addEventListener:function(t,f){this.go=f}}}};
""" + body + """
openFirst(firstItem);if(late){items.forEach(function(it,i){it.b=late[i]});items.slice().reverse().forEach(openFirst)}
openFirst(firstItem);var r=items.map(function(it){return it.b?[it.b.open,!!it.b.more,!!it.b.p.c["fd-clip"]]:null});
var b=items[0].b;if(b&&b.more){b.more.go();r.push([b.open,!!b.more,!!b.p.c["fd-clip"],!!b.p.f])}return r}
console.log(JSON.stringify([
 run([item(box(100)),item(box(900))]),
 run([item(box(900)),item(box(900))]),
 run([item(null),item(box(100))]),
 run([item(null),item(null)],[box(900),box(100)]),
 run([item(null),item(null)],[null,box(900)])]));
"""
        out = subprocess.run(["node", "-e", prog], capture_output=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr.decode("utf-8", "replace"))
        shut = [False, False, False]
        self.assertEqual(json.loads(out.stdout), [
            [[True, False, False], shut],
            [[True, True, True], shut, [True, False, False, True]],
            [None, shut],
            [[True, True, True], shut, [True, False, False, True]],
            [None, shut]])

    def test_detail_loader_degrades_and_round_trips(self):
        import findings_docs_refresh as fdr
        temp_dir = tempfile.TemporaryDirectory(prefix="grm_den_")
        self.addCleanup(temp_dir.cleanup)
        tmp = pathlib.Path(temp_dir.name)
        self.assertEqual(render.load_findings_detail_en(tmp / "none.json"), {})
        bad = tmp / "bad.json"
        bad.write_text(json.dumps({"schema_version": "x", "details": {"a": "b"}}), encoding="utf-8")
        self.assertEqual(render.load_findings_detail_en(bad), {})
        good = tmp / "good.json"
        long_text = "x" * 50000 + " end."
        self.assertEqual(fdr.write_details_en(good, {"b": long_text, "a": "Ünïcode “q”."}, "2026-12-14"), 2)
        self.assertEqual(render.load_findings_detail_en(good), {"a": "Ünïcode “q”.", "b": long_text})

    def test_fetch_keeps_values_whole_and_rejects_foreign_rows(self):
        import findings_docs_refresh as fdr
        long_text = "y" * 30000
        rows = {"f1": long_text + "  ", "f2": None, "f3": "  "}
        got = fdr.fetch_details_en("u", "k", ["f2", "f1", "f3", "f1"], pacing=0,
                                   get=lambda ids: [{"finding_id": i, "detail_text": rows[i]} for i in ids])
        self.assertEqual(got, {"f1": long_text})
        with self.assertRaises(RuntimeError):
            fdr.fetch_details_en("u", "k", ["f1"], pacing=0,
                                 get=lambda ids: [{"finding_id": "other", "detail_text": "x"}])
        docs = [{"source": "FDA 483", "findings": [{"finding_id": "z"}, {"finding_id": "a"}]},
                {"source": "Warning Letter", "findings": [{"finding_id": "w"}]}]
        self.assertEqual(fdr.detail_en_finding_ids(docs), ["a", "z"])

    def test_committed_detail_file_is_loadable(self):
        details = render.load_findings_detail_en()
        self.assertTrue(details, "findings_detail_en.json 이 비었거나 깨졌다")


if __name__ == "__main__":
    unittest.main()
