"""[2026-12-24] 업체 화면 '규제 이력'의 국내(식약처) 기록 — 203 firm_mfds_timeline.

실제 web/assets/firm.js 를 node 의 작은 가짜 DOM(test_firm_history_1223 의 것) 위에 돌려 확인한다:
적합판정 '현재 유효' 칸, 같은 날·같은 사유 회수 묶음과 품목 링크, 행정처분 접기(처분 줄은 늘 보임),
GMP 실사의 실사일·공개일 두 줄, 최근 10줄 + '더 보기', 요약 줄, 영문(제목·날짜·영문 문장만),
203 이 없거나 실패할 때 종전 화면이 그대로인 것(해외 업체 이력 불변).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import test_firm_history_1223 as base

ROOT = Path(__file__).resolve().parents[1]
FIRM_JS = ROOT / "web" / "assets" / "firm.js"
EN_JSON = ROOT / "web" / "data" / "i18n" / "en.json"

_ROUTE = "  if (u.endsWith('/rpc/firm_event_timeline'))"
assert base.HARNESS.count(_ROUTE) == 1
HARNESS = base.HARNESS.replace(
    _ROUTE,
    "  if (u.endsWith('/rpc/firm_mfds_timeline')) return sc.mfds ? resp(200, sc.mfds) : resp(404, { message: 'not found' });\n"
    + _ROUTE, 1)
_DUMP = "let out = [{ d: depth, tag: n.tagName, cls: n.className, own: n._text }];"
assert HARNESS.count(_DUMP) == 1
HARNESS = HARNESS.replace(
    _DUMP, "let out = [{ d: depth, tag: n.tagName, cls: n.className, own: n._text, hid: !!n.hidden, href: n.href || '' }];", 1)

ITEM = "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq="
RECALLS = "https://nedrug.mfds.go.kr/pbp/CCBAI01"

BIBO = "○ 해당품목 판매업무정지 3개월(2026. 12. 10. ~ 2027. 3. 9.)\n\n" + "\n".join(
    f"{i:>2}. 품목{i}정" for i in range(1, 33))
LEAD = "\n".join(f"○ 해당 품목 수입업무정지 {i}개월\n * 해당 품목: '원료{i}'" for i in range(1, 6))

DOC_GMP = {"raw_signal_id": "rawsig-gmp", "published_date": "2025-02-24", "source": "MFDS",
           "obs_cnt": 11, "public_obs_cnt": 11, "categories": ["qc_lab_controls"]}
DOC_RC = {"raw_signal_id": "rawsig-rc1", "published_date": "2026-05-14", "source": "MFDS",
          "obs_cnt": 1, "public_obs_cnt": 1, "categories": ["qc_lab_controls"]}
# 국내 사건과 상관없는 다른 기관 문서 — 종전 행 그대로 남아야 한다.
DOC_OTHER = {"raw_signal_id": "rawsig-other", "published_date": "2023-01-05", "source": "EMA",
             "obs_cnt": 1, "public_obs_cnt": 1, "categories": ["qc_lab_controls"]}
# 식약처 문서인데 203 에 없다 = 공개 지적이 하나도 없다(검토에서 뺀 지적만, 운영 31건·30곳). 프로파일은 건수와 함께 돌려준다.
DOC_MFDS_HIDDEN = {"raw_signal_id": "rawsig-hidden", "published_date": "2024-05-03", "source": "MFDS",
                   "obs_cnt": 1, "public_obs_cnt": 1, "categories": ["other_quality_system"]}


def ev(kind, pub, ref, **kw):
    e = {"kind": kind, "published_on": pub, "doc_id": "d-" + ref, "ref": ref, "product": None, "reason": None,
         "item_seq": None, "sanction": None, "text_ko": None, "text_en": None}
    e.update(kw)
    return e


MFDS = {"firm_key": "미래바이오제약(주)", "events": [
    ev("mfds_admin_action", "2026-11-25", "rawsig-a1", sanction=BIBO,
       text_ko="○ 의약품 공급자는 경제적 이익등을 제공해서는 안 된다.\n둘째 지적",
       text_en="A supplier must not provide economic benefits."),
    ev("mfds_recall", "2026-05-14", "rawsig-rc1", product="탄시나정", reason="유통제품 품질부적합 우려",
       item_seq="201905304", text_ko="회수", text_en="Recall due to suspected quality nonconformity."),
    ev("mfds_recall", "2026-05-14", "rawsig-rc2", product="이모나캡슐", reason="유통제품 품질부적합 우려",
       item_seq=None, text_ko="회수", text_en="Recall due to suspected quality nonconformity."),
    ev("mfds_recall", "2026-03-04", "rawsig-rc3", product="셀비다정", reason="품질부적합(주성분 함량미달)",
       item_seq="202102839", text_ko="회수", text_en="Recall for low assay."),
    ev("mfds_admin_action", "2026-01-20", "rawsig-a2", sanction=LEAD, text_ko="1) 보관시설을 갖추지 않았다.",
       text_en="Did not have storage facilities."),
    ev("mfds_gmp_inspection", "2025-02-24", "rawsig-gmp", inspected_on="2024-09-13",
       text_ko="평가 결과: 지적(보완)사항 있음. 중요 1건, 기타 10건.",
       text_en="Result: deficiencies found. Major 1, Other 10."),
], "certs": [{"valid_until": "2027-04-24", "product_kind": "완제의약품", "dosage_group": "내용고형제(정제, 캡슐제)",
              "address": "경기도 안성시 공단2로 104"}]}


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class FirmMfdsScreenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="firm_mfds_"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.en = json.loads(EN_JSON.read_text(encoding="utf-8"))
        cls.n = 0

    def run_case(self, *, lang="ko", mfds=MFDS, events=None, docs=(DOC_GMP, DOC_RC, DOC_OTHER), insp=None,
                 harness=HARNESS):
        insp = insp if insp is not None else {"totals": {}, "inspections": []}
        sc = {"lang": lang, "key": "미래바이오제약(주)", "profile": base._profile(list(docs)), "insp": insp,
              "events": events, "mfds": mfds, "clickCat": False, "i18n": self.en if lang == "en" else None}
        type(self).n += 1
        p = self.tmp / f"sc_{self.n}.json"
        p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        out = subprocess.check_output(["node", "-e", harness, str(FIRM_JS), str(p)], encoding="utf-8", timeout=60)
        return json.loads(out)

    @staticmethod
    def top(res):
        return [n for n in res["tree"] if n.get("d") == 1]

    @staticmethod
    def subtree(res, start):
        """tree[start] 아래 노드들(깊이가 더 깊은 동안)."""
        tree = res["tree"]
        d0 = tree[start]["d"]
        out = []
        for n in tree[start + 1:]:
            if n["d"] <= d0:
                break
            out.append(n)
        return out

    def item_index(self, res, needle):
        tree = res["tree"]
        for i, n in enumerate(tree):
            if n.get("d") == 1 and "fh-item" in (n.get("cls") or ""):
                text = "".join((m.get("own") or m.get("text") or "") for m in self.subtree(res, i))
                if needle in text:
                    return i
        self.fail(f"줄 없음: {needle}")

    def text_of(self, nodes):
        return "".join((m.get("own") or m.get("text") or "") for m in nodes)

    # ── 국문 ───────────────────────────────────────────────────────────────
    def test_certs_on_top_then_years(self):
        res = self.run_case()
        top = self.top(res)
        self.assertEqual(top[0]["cls"], "fh-year")
        self.assertEqual(top[0]["own"], "현재 유효")
        cert = self.text_of(self.subtree(res, res["tree"].index(top[1])))
        self.assertIn("식약처 GMP 적합판정", cert)
        self.assertIn("2027-04-24", cert)
        self.assertIn("까지 유효", cert)
        # [2026-12-24 제형 묶음] 종류·주소 한 줄 + 제형 줄, 원천 값은 '제형 원문'(처음엔 닫힘)에 그대로.
        self.assertIn("완제의약품 · 경기도 안성시 공단2로 104", cert)
        sub = self.subtree(res, res["tree"].index(top[1]))
        self.assertTrue(any(n.get("cls") == "fh-dg-f" for n in sub), "제형 줄이 없다")
        self.assertIn("내용고형제(정제, 캡슐제)", cert)
        self.assertTrue(any(n.get("cls") == "fh-dg-raw" and n["hid"] for n in sub), "제형 원문이 처음부터 펼쳐져 있다")
        self.assertEqual(top[2]["own"], "2026")

    def test_recall_grouping_and_links(self):
        res = self.run_case()
        i = self.item_index(res, "식약처 회수 · 2품목")
        sub = self.subtree(res, i)
        text = self.text_of(sub)
        self.assertIn("탄시나정, 이모나캡슐", text)
        self.assertIn("유통제품 품질부적합 우려", text)
        hrefs = [n["href"] for n in sub if n.get("tag") == "A"]
        self.assertEqual(hrefs, [ITEM + "201905304", RECALLS])   # 품목 번호 없는 이모나캡슐은 이름만
        self.assertNotIn("원문", res["text"].replace("제형 원문", ""))   # 회수 줄에 '원문' 링크 없음(적합판정 '제형 원문' 버튼은 제외)
        # 묶음 펼침 칸(품목 목록·회수 목록 링크)은 처음엔 닫혀 있다.
        self.assertTrue(any(n.get("cls") == "fh-kr-x" and n["hid"] for n in sub))
        j = self.item_index(res, "셀비다정")
        self.assertIn("식약처 회수", self.text_of(self.subtree(res, j)))
        self.assertNotIn("품목", self.text_of(self.subtree(res, j)).split("셀비다정")[0].replace("식약처 회수", ""))

    def test_sanction_fold_plan_b(self):
        res = self.run_case()
        i = self.item_index(res, "판매업무정지 3개월")
        lis = [n for n in self.subtree(res, i) if n.get("tag") == "LI"]
        self.assertEqual(len(lis), 33)                       # 접힌 줄도 DOM 에 있다
        self.assertFalse(lis[0]["hid"])                      # 처분 줄
        self.assertEqual(lis[0]["own"], "해당품목 판매업무정지 3개월(2026. 12. 10. ~ 2027. 3. 9.)")
        shown = [n for n in lis if not n["hid"]]
        self.assertEqual(len(shown), 5)                      # 처분 1 + 품목 4
        self.assertEqual(lis[32]["own"], "32. 품목32정")      # 줄 중간에서 자르지 않는다
        btn = [n for n in self.subtree(res, i) if n.get("cls") == "fh-kr-more"]
        self.assertEqual([b["own"] for b in btn], ["대상 품목 28줄 더 보기"])
        self.assertIn("의약품 공급자는 경제적 이익등을 제공해서는 안 된다.", self.text_of(self.subtree(res, i)))
        self.assertNotIn("둘째 지적", self.text_of(self.subtree(res, i)))

    def test_sanction_lines_always_shown_even_past_five(self):
        res = self.run_case()
        i = self.item_index(res, "수입업무정지 1개월")
        lis = [n for n in self.subtree(res, i) if n.get("tag") == "LI"]
        self.assertEqual(len(lis), 10)
        s_lines = [n for n in lis if "수입업무정지" in n["own"]]
        self.assertEqual(len(s_lines), 5)
        self.assertTrue(all(not n["hid"] for n in s_lines))
        self.assertTrue(all(n["hid"] for n in lis if "수입업무정지" not in n["own"]))
        self.assertEqual([n["own"] for n in self.subtree(res, i) if n.get("cls") == "fh-kr-more"],
                         ["대상 품목 5줄 더 보기"])
        self.assertTrue(all(not n["own"].startswith(("○", "*")) for n in lis))

    def test_gmp_dates_two_lines_and_doc_replaced(self):
        res = self.run_case()
        i = self.item_index(res, "식약처 GMP 실사")
        sub = self.subtree(res, i)
        d = sub[0]
        self.assertEqual(d["cls"], "fh-d two")
        self.assertEqual(d["own"], "2024-09-13")
        self.assertEqual([n["own"] for n in sub[1:3]], ["실사일", "2025-02-24 공개"])
        # 같은 문서의 종전 '문서' 행은 맨 위 줄로 다시 나오지 않는다(펼침 안에만).
        top_rows = [n for n in self.top(res) if n.get("cls") == "fp-doc-row"]
        self.assertEqual(len(top_rows), 1)                   # 다른 기관 문서(DOC_OTHER)만 종전 행

    def test_mfds_doc_without_public_finding_dropped(self):
        docs = (DOC_GMP, DOC_RC, DOC_OTHER, DOC_MFDS_HIDDEN)
        res = self.run_case(docs=docs)
        self.assertEqual(len([n for n in self.top(res) if n.get("cls") == "fp-doc-row"]), 1)
        self.assertNotIn("2024-05-03", json.dumps(res, ensure_ascii=False))
        # 203 이 없으면(404) 종전 화면 그대로 — 그 문서도 종전 행으로 남는다.
        old = self.run_case(mfds=None, docs=docs)
        self.assertIn("2024-05-03", json.dumps(old, ensure_ascii=False))

    def test_gmp_many_findings_first_only_with_count(self):
        many = dict(MFDS, events=[ev("mfds_gmp_inspection", "2026-12-01", "rawsig-g6", inspected_on="2026-09-17",
                                     text_ko="\n".join(f"품질 기타 [별표 1] 제{i}호: 자료를 제출할 것." for i in range(1, 7)))],
                    certs=[])
        res = self.run_case(mfds=many, docs=())
        i = self.item_index(res, "식약처 GMP 실사")
        texts = [n["own"] for n in self.subtree(res, i) if (n.get("cls") or "").startswith("fh-kr-r")]
        self.assertEqual(texts, ["품질 기타 [별표 1] 제1호: 자료를 제출할 것.", "지적 6건"])

    def test_summary_line(self):
        res = self.run_case()
        self.assertEqual(res["sub"], "회수 3건 · 행정처분 2건 · 식약처 GMP 실사 1건 · 적합판정 1곳 · 2023-01-05 ~ 2026-11-25")

    def test_summary_counts_inspection_known_only_through_483(self):
        """[2026-12-29] 실사 사건이 다른 이름 앞에 있어 483 만 온 업체 — 목록이 'FDA 실사 OAI'로 그리므로 요약도 센다.
        같은 실사의 483 두 장은 한 번, 실사와 잇지 못한 483 은 세지 않는다. 날짜가 하루뿐이면 한 번만 적는다."""
        def e483(ref, at, same, verdict):
            return {"kind": "fda_483", "at": at, "occurred_on": at, "published_on": "2026-11-16", "event_id": "fda483|" + ref,
                    "source_ref": ref, "same_inspection_as": same, "verdict": verdict, "fei": "3008425092"}
        one = [e483("r1", "2026-05-19", "fdainsp|1", "OAI")]
        res = self.run_case(mfds={"events": [], "certs": []}, docs=(), events={"events": one, "sites": 1})
        self.assertEqual(res["sub"], "실사 1건 · 중대 지적(OAI) 1건 · 2026-05-19")
        more = one + [e483("r2", "2026-05-19", "fdainsp|1", "OAI"), e483("r3", "2024-08-27", None, None)]
        res = self.run_case(mfds={"events": [], "certs": []}, docs=(), events={"events": more, "sites": 1})
        self.assertEqual(res["sub"], "실사 1건 · 중대 지적(OAI) 1건 · 2024-08-27 ~ 2026-05-19")

    def test_summary_empty_when_no_inspection_and_no_kr(self):
        empty = dict(MFDS, events=[], certs=[])
        res = self.run_case(mfds=empty, events=None, docs=(), insp=None)
        self.assertEqual(res["sub"], "")

    def test_summary_kr_only_without_zero_inspection(self):
        res = self.run_case(insp=None)
        self.assertTrue(res["sub"].startswith("회수 3건"), res["sub"])
        self.assertNotIn("실사 0건", res["sub"])
        self.assertNotIn("기록이 없습니다", res["sub"])
        self.assertNotIn("OAI", res["sub"])

    def test_latest_ten_then_more(self):
        many = dict(MFDS, events=[ev("mfds_admin_action", f"2026-{m:02d}-01", f"r{m}", sanction="○ 경고",
                                     text_ko="사유") for m in range(12, 0, -1)], certs=[])
        res = self.run_case(mfds=many, docs=())
        top = self.top(res)
        visible_items = [n for n in top if "fh-item" in (n.get("cls") or "")]
        self.assertEqual(len(visible_items), 10)
        fold = [n for n in top if n.get("cls") == "fh-fold"]
        self.assertEqual(len(fold), 1)
        self.assertTrue(fold[0]["hid"])
        self.assertEqual(len([n for n in self.subtree(res, res["tree"].index(fold[0]))
                              if n.get("d") == 2 and "fh-item" in (n.get("cls") or "")]), 2)
        self.assertEqual([n["own"] for n in top if n.get("cls") == "fh-more"], ["더 보기 · 2건"])

    def test_no_explainer_text(self):
        res = self.run_case()
        for word in ("기준", "범위", "사업자", "추정", "출처"):
            self.assertNotIn(word, res["text"] + res["sub"])

    # ── 영문 ───────────────────────────────────────────────────────────────
    def test_english_titles_dates_sentence_only(self):
        res = self.run_case(lang="en", docs=(DOC_GMP, DOC_RC))
        text = res["text"]
        self.assertIsNone(re.search(r"[가-힣]", text), text)
        for s in ("Currently valid", "MFDS GMP certificate", "Expires", "MFDS recall · 2 products",
                  "Recall due to suspected quality nonconformity.", "MFDS enforcement action",
                  "A supplier must not provide economic benefits.", "MFDS GMP inspection", "Published 2025-02-24"):
            self.assertIn(s, text)
        self.assertNotIn(ITEM, json.dumps(res["tree"]))
        self.assertEqual(res["sub"], "3 recalls · 2 enforcement actions · 1 MFDS GMP inspection · 1 GMP certificate"
                                     " · 2024-09-13 ~ 2026-11-25")

    # ── 203 이 없을 때 ─────────────────────────────────────────────────────
    def test_without_203_overseas_history_unchanged(self):
        # 203 미적용(404)이면 2026-12-23 화면(firm_mfds_timeline 경로가 없는 하네스)과 한 글자도 다르지 않다.
        for kw in ({"events": base.EVENTS, "docs": (base.DOC_WL, base.DOC_483), "insp": base.INSP},
                   {"events": None, "docs": (base.DOC_WL, base.DOC_MFDS), "insp": base.INSP}):
            new = self.run_case(mfds=None, **kw)
            old = self.run_case(mfds=None, harness=base.HARNESS, **kw)
            self.assertEqual(new["text"], old["text"])
            self.assertEqual(new["sub"], old["sub"])
            self.assertEqual([(n.get("d"), n.get("cls")) for n in new["tree"]],
                             [(n.get("d"), n.get("cls")) for n in old["tree"]])

    def test_empty_203_answer_keeps_previous_screen(self):
        empty = {"firm_key": "x", "events": [], "certs": []}
        new = self.run_case(mfds=empty, events=None, docs=(base.DOC_WL,), insp=base.INSP)
        old = self.run_case(mfds=None, events=None, docs=(base.DOC_WL,), insp=base.INSP)
        self.assertEqual(new["text"], old["text"])
        self.assertEqual(new["sub"], old["sub"])

    def test_new_js_keys_in_catalog(self):
        src = FIRM_JS.read_text(encoding="utf-8")
        block = src[src.index("// ── [203 2026-12-24]"):src.index("  function renderHistory() {")]
        keys = set(re.findall(r'_t\("((?:[^"\\]|\\.)*)"', block))
        self.assertTrue(keys)
        missing = sorted(k for k in keys if k not in self.en)
        self.assertEqual(missing, [])


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class NoAddrLeavesMfdsTextTest(unittest.TestCase):
    """#2523 의 회신 주소 숨김(_noAddr)이 식약처 글을 건드리지 않는다 — 국내 글엔 미국 우편번호·회신 문장이 없다.
    (국내 줄은 203 글을 그대로 쓰고 _noAddr 를 지나지 않지만, 펼친 칸 문서 상자는 지난다. 운영 식약처 공개 지적
    2,426건 중 _ZIP 꼴 0건, 2026-12-24.)"""

    def test_mfds_texts_unchanged(self):
        src = (ROOT / "web" / "assets" / "firm.js").read_text(encoding="utf-8")
        start = src.index("  var _ZIP = ")
        end = src.index("  var _bodyText = ")
        texts = [BIBO, LEAD,
                 "품질 경영 기타 [별표 1] 제3.3호 카목: 모의 회수의 추가 설명자료를 제출할 것.",
                 "완제의약품 · 경기도 화성시 향남읍 제약공단2길 34-40",
                 "해당품목 판매업무정지 1개월(2026. 12. 22. ~ 2027. 1. 21.): 노즈스위퍼스프레이(염화나트륨)",
                 "불순물(N-nitroso-propranolol) 허용기준 초과 검출 우려에 따른 영업자 회수",
                 "시설장비 분야의 기타 지적사항이다. [별표 1] 제2.1호와 관련하여, 멸균 공정에 사용되는 장비의 밸리데이션 "
                 "및 점검 방법과 주기를 타당하게 마련해야 한다. 회신은 식품의약품안전처 의약품품질과로 제출한다. 우편번호 28159"]
        js = src[start:end] + "\nconst T=" + json.dumps(texts, ensure_ascii=False) + \
            ";process.stdout.write(JSON.stringify(T.map(function(t){return _noAddr(t)===t;})));"
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertEqual(json.loads(out), [True] * len(texts))

    def test_noaddr_still_cuts_fda_reply(self):
        # 같은 함수가 살아 있는지(빈 함수로 바뀌면 위 시험이 늘 통과하므로) — FDA 회신 주소는 잘려야 한다.
        src = (ROOT / "web" / "assets" / "firm.js").read_text(encoding="utf-8")
        start, end = src.index("  var _ZIP = "), src.index("  var _bodyText = ")
        t = ("Your firm failed to validate the process. Your response should be sent to: Food and Drug "
             "Administration, 10903 New Hampshire Avenue, Silver Spring, MD 20993")
        js = src[start:end] + "\nprocess.stdout.write(_noAddr(" + json.dumps(t) + "));"
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertEqual(out, "Your firm failed to validate the process.")


class SamhyunAliasRedirectTest(unittest.TestCase):
    """203 삼현제약 별칭 — 사라지는 정적 업체 주소는 남는 주소로 301(국·영)."""

    def test_redirect_pair(self):
        import sys
        sys.path.insert(0, str(ROOT / "web"))
        import grm_findings
        import render
        self.assertEqual(grm_findings.FIRM_KEY_ALIASES.get("(주)삼현제약"), "주식회사삼현제약")
        new = render._firm_slug("주식회사삼현제약")
        old = render._firm_slug("(주)삼현제약")
        rules = render.build_firm_alias_redirects(grm_findings.FIRM_KEY_ALIASES, {"주식회사삼현제약": new}, {new})
        self.assertIn((f"/findings/firm/{old}/", f"/findings/firm/{new}/"), rules)
        self.assertIn((f"/en/findings/firm/{old}/", f"/en/findings/firm/{new}/"), rules)


if __name__ == "__main__":
    unittest.main()
