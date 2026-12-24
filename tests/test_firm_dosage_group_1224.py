"""[적합판정 제형 묶음 2026-12-24 · 대표 승인 시안 3] firm.js 의 제형 표시 규칙을 node 로 실제 실행해
운영 값 251가지 전부에서 화면에 사라지는 것이 없는지 본다.

검사는 firm.js 와 따로 쓴 단순 분해(괄호 바깥 쉼표 · 앞 두 하이픈)로 원문을 읽고, 각 항목의
등급·제제류·제형(공정)·세부 제형이 표시 줄 또는 '제형 원문'에 보이는지 확인한다. 처음 보는
표기도 원문으로 남는지(새 값 대비)와 화면 조각이 원문을 버리지 않는지도 본다.
node 가 없으면 건너뛴다.
"""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
JS = (ROOT / "web" / "assets" / "firm.js").read_text(encoding="utf-8")
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "mfds_dosage_group_values_1224.json").read_text(encoding="utf-8"))
VALUES = [v["dosage_group"] for v in FIXTURE["values"]]
NODE = shutil.which("node")

GRADES = ("무균", "비무균", "생물")
CLASS_SHOWN = {"일반제제": "일반", "세팔로스포린제제": "세팔로스포린계", "페니실린제제": "페니실린계",
               "카바페넴제제": "카바페넴계", "세포독성항암제제": "세포독성 항암제"}


def _block() -> str:
    a = JS.index("  var DG_GRADES")
    b = JS.index("  // 화면 조각")
    return JS[a:b]


def run_rule(values):
    prog = ("var _t = function (s) { return s; };\n" + _block() +
            "\nvar vs = %s;\nconsole.log(JSON.stringify(vs.map(function (s) {"
            " return {lines: dgLines(s), raw: dgNeedsRaw(s) ? dgSplitTop(s) : null, rows: dgSummarize(s).length}; })));"
            % json.dumps(values, ensure_ascii=False))
    r = subprocess.run([NODE, "-e", prog], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def split_top(s):
    out, buf, d = [], "", 0
    for ch in s:
        d += (ch == "(") - (ch == ")" and d > 0)
        if ch == "," and d == 0:
            out.append(buf.strip()); buf = ""
        else:
            buf += ch
    out.append(buf.strip())
    return [x for x in out if x]


def pieces(item):
    """(등급, 제제류 원문, 나머지) — firm.js 와 같은 계약을 따로 적은 것."""
    parts = item.split("-", 2)
    if len(parts) == 3 and (parts[0] in GRADES or parts[0] == ""):
        return parts[0], parts[1], parts[2]
    return "", "", item


def words(paren):
    """'(정제, 캡슐제, 시럽제(고형))' → ['정제', '캡슐제', '시럽제(고형)']"""
    p = paren.strip()
    if p.startswith("(") and p.endswith(")"):
        p = p[1:-1]
    return split_top(p)


def norm(t):
    return re.sub(r"[\s\-·,()]", "", t)


@unittest.skipUnless(NODE, "node 없음")
class DosageGroupAllValuesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = dict(zip(VALUES, run_rule(VALUES)))

    def test_fixture_is_the_full_set(self):
        self.assertEqual(len(VALUES), 251)
        self.assertEqual(sum(v["rows"] for v in FIXTURE["values"]), 590)

    def test_nothing_disappears(self):
        lost = []
        checked = {"items": 0, "detail": 0, "empty": 0}
        for s in VALUES:
            o = self.out[s]
            shown = " ".join(o["lines"])
            raw = o["raw"] or []
            for it in split_top(s):
                checked["items"] += 1
                g, cls, rest = pieces(it)
                i = rest.find("(")
                form, det = (rest, "") if i < 0 else (rest[:i].strip(), rest[i:])
                if not form and not cls and not words(det):
                    checked["empty"] += 1
                    if it not in raw:
                        lost.append(("빈 항목이 원문에 없음", s, it))
                    continue
                line = next((ln for ln in o["lines"] if g and ln.startswith(g + " ")), None)
                if g and line is None:
                    lost.append(("등급", s, it)); continue
                where = line if g else shown
                if cls:
                    ch, _, cd = cls.partition("(")
                    want = cd.rstrip(")") if cd else CLASS_SHOWN.get(ch, ch)
                    # 일반제제만 있는 제형은 괄호 없이 — 그 경우 '일반'이 보이지 않아도 손실이 아니다
                    if want != "일반" and want not in where:
                        lost.append(("제제류", s, it))
                if form:
                    if form not in where:
                        lost.append(("제형", s, it))
                else:
                    for w in words(det):
                        head = w.split("(")[0].strip()
                        if head and head not in where:
                            lost.append(("공정", s, it))
                if form:
                    for w in words(det):
                        checked["detail"] += 1
                        if w not in shown and it not in raw:
                            lost.append(("세부 제형", s, it, w))
            if not o["raw"] and norm(s) != norm("".join(o["lines"])):
                lost.append(("원문 없이 글자가 빠짐", s))
        self.assertEqual(lost[:10], [], f"화면에서 사라진 것 {len(lost)}건")
        self.assertEqual(checked["empty"], 2)
        self.assertEqual(checked["detail"], 893)   # 제형 뒤 괄호의 세부 제형 수(공정만 적힌 항목 제외)

    def test_raw_kept_whenever_text_is_not_all_shown(self):
        with_raw = sum(1 for s in VALUES if self.out[s]["raw"])
        self.assertEqual(with_raw, 249)        # '' 과 '--(의료용 고압가스)' 만 원문 없이 다 보인다
        for s in VALUES:
            if self.out[s]["raw"]:
                self.assertEqual(self.out[s]["raw"], split_top(s), s)   # 원문 = 항목 그대로, 빼지 않음

    def test_approved_mockup_lines(self):
        longest = max(VALUES, key=len)
        self.assertEqual(self.out[longest]["lines"], [
            "무균 주사제(일반·세팔로스포린계·세포독성 항암제)",
            "비무균 내용고형제(일반·세팔로스포린계·페니실린계) · 내용액제(일반·성호르몬제) · 그 밖의 액제",
        ])
        self.assertEqual(self.out["비무균-세팔로스포린제제-내용고형제(정제, 캡슐제)"]["lines"],
                         ["비무균 내용고형제(세팔로스포린계)"])
        self.assertEqual(self.out["비무균-일반제제-내용고형제(정제, 캡슐제), 무균-일반제제-주사제(주사제, 동결건조주사제)"]["lines"],
                         ["무균 주사제", "비무균 내용고형제"])
        self.assertEqual(self.out["생물-독소-(배양, 정제, 원액 제조)"]["lines"], ["생물 배양·정제·원액 제조(독소)"])
        no_grade = "내용고형제(정제, 캡슐제, 구강붕해정), 주사제(주사제, 분말주사제), 점안제(점안제), 내용액제(경구용액제, 시럽제(액상), 현탁제)"
        self.assertEqual(self.out[no_grade]["lines"], ["내용고형제 · 주사제 · 점안제 · 내용액제"])   # 표제 없음
        self.assertTrue(self.out["비무균-세팔로스포린제제-내용고형제(정제, 캡슐제)"]["raw"])      # 짧아도 원문

    def test_unseen_values_keep_their_text(self):
        new = ["무균-신규제제-주사제(주사제), 비무균-일반제제-새제형(가, 나)", "알 수 없는 표기; 형식 다름",
               "비무균-일반제제-", "(()", "무균--주사제"]
        for s, o in zip(new, run_rule(new)):
            if o["raw"] is None:
                self.assertEqual(norm(s), norm("".join(o["lines"])), s)
            else:
                self.assertEqual(o["raw"], split_top(s), s)


class DosageGroupWiringTest(unittest.TestCase):
    def test_cert_row_falls_back_to_the_original_line(self):
        body = JS[JS.index("  function buildCertRow("):JS.index("  function renderHistory(")]
        self.assertIn("dosageBlock(String(c.dosage_group))", body)
        self.assertIn('dg ? "" : c.dosage_group', body)       # 묶지 못하면 원문 그대로 한 줄
        blk = JS[JS.index("  function dosageBlock("):JS.index("  function buildCertRow(")]
        self.assertIn("catch (e) { return null; }", blk)
        self.assertNotIn("innerHTML", blk)

    def test_english_page_keeps_hiding_the_line(self):
        body = JS[JS.index("  function buildCertRow("):JS.index("  function renderHistory(")]
        self.assertIn("if (!_isEn) {", body)
        self.assertLess(body.index("if (!_isEn) {"), body.index("dosageBlock("))


if __name__ == "__main__":
    unittest.main()
