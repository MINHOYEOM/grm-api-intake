"""브리프 카드 틀·문장 점검기 — **경고만**(발행을 막지 않는다). 2026-12-22.

대표 피드백(11-10·11-21): 카드 구조가 정착되지 않았고, AI 말투가 남아 있으며, 현장 표현이 부족하다.
판정은 속도보다 수준·완성도이고, 게이트 통과가 곧 완성도는 아니다.

이 모듈은 발행본 카드(`brief_web_*.json` 의 `cards`)를 카드 유형별 **고정 틀**에 대 보고,
틀 누락과 AI 말투를 카드 id 와 함께 센다. 순수 함수 — 네트워크·파일 쓰기 없음.

`inject_slots.lint_prose_style` 와 나눠 맡는다.
  · 그쪽(델타 단계): 금지어 목록·용어 표기·맺음 반복률.
  · 이쪽(발행본 카드 단계): 유형별 틀(사실 칸 표지·점검 질문형·출처 번호), 문장 끝 해석 맺음,
    금지어 목록에 없는 연결 상투어, 추상명사 삼단 나열, 같은 문서 중복 카드.
  해석 맺음은 **문장 끝**에서만 센다(문장 중간 '…수 있다는' 같은 인용·사실 서술은 걸지 않는다).

오탐을 줄이는 규칙(근거는 tests/test_brief_card_lint.py):
  · 사실 칸(key_facts)·점검(checks)·원문 인용(quotes)은 말투 검사를 하지 않는다 — 원자료 표기다.
  · 삼단 나열은 세 낱말이 모두 추상 접미(성·화·력)일 때만, 그리고 그 나열이 사실 칸에 그대로
    있으면(원문 표기) 세지 않는다. '저울·작업실 온도·시간' 같은 구체 나열은 걸리지 않는다.
  · 출처 번호 '(관찰 N)'·'(위반 N)'·'(지적 N)' 요구는 사실 칸에 번호 항목이 있는 카드에만.
  · 묶음 카드(지적 없는 실사 여러 건)는 단건 틀을 대지 않는다.
  · 원문을 확보하지 못해 표 한 줄(card_weight=row)로 낸 고시·지침은 사실 칸을 요구하지 않는다(중복 검사만).
  · 483 관찰 건수는 관찰이 1번부터 빠짐없이 공개된 카드에만 요구한다.

CLI:  python brief_card_lint.py web/data/briefs/brief_web_2026_12_21.json [...]  (유형별 경고 수)
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

# ── 카드 유형 → 틀 계열 ─────────────────────────────────────────────────────────
FAMILY_483 = "483"
FAMILY_WL = "경고서한"
FAMILY_RECALL = "회수"
FAMILY_ADMIN = "행정처분"
FAMILY_INSP = "식약처 실사"
FAMILY_RULE = "규정·지침"
FAMILY_WHO = "WHO"
FAMILY_IMPORT_ALERT = "수입경보"

_FAMILY_BY_TYPE = {
    "FDA 483 실사 관찰": FAMILY_483,
    "Warning Letter": FAMILY_WL,
    "Recall": FAMILY_RECALL, "Recall(UK)": FAMILY_RECALL, "Recall(HC)": FAMILY_RECALL,
    "회수·판매중지": FAMILY_RECALL,
    "행정처분": FAMILY_ADMIN,
    "GMP실사": FAMILY_INSP,
    "고시·개정법령": FAMILY_RULE, "지침·안내서": FAMILY_RULE, "규제 소식": FAMILY_RULE,
    "WHO": FAMILY_WHO,
    "FDA 수입경보": FAMILY_IMPORT_ALERT,
}


def card_family(card: dict[str, Any]) -> str:
    return _FAMILY_BY_TYPE.get(str(card.get("card_type") or ""), "기타")


# 유형별 고정 틀 — 사실 칸(key_facts)에 있어야 하는 표지. 한 줄 안의 대안은 튜플(어느 하나면 된다).
# 근거: 12-07 이후 새 편집팀 발행본이 실제로 쓰는 표지(공유 노트 brief-structure-1222.md).
_NUM = r"\s?\d+"
REQUIRED_FACT_LABELS: dict[str, tuple[tuple[str, ...], ...]] = {
    FAMILY_483: ((rf"관찰{_NUM}:",),),
    FAMILY_WL: ((rf"위반{_NUM}:",), ("당국 조치:", "조치:")),
    FAMILY_RECALL: (("사유:",), ("제품·범위:", "제품:"), ("등급:", "구분:", "회수 등급:", "Class:")),
    FAMILY_ADMIN: (("위반:",), ("처분:",), ("근거:",)),
    FAMILY_INSP: ((rf"지적{_NUM}:", "평가 결과:"),),
    FAMILY_RULE: (("바뀌는 것:", "적용 대상:", "시행일:"),),
    FAMILY_WHO: (("결론:",),),
    FAMILY_IMPORT_ALERT: (("적용 조항:", "사유:"), ("당국 조치:",)),
}
# 사실 칸 번호 항목 → 점검 질문에 붙여야 하는 출처 번호.
_SOURCE_TAG = {FAMILY_483: "관찰", FAMILY_WL: "위반", FAMILY_INSP: "지적"}
# 앞면 한 줄(hook_line)이 있어야 하는 계열 — 처음 보는 사람이 한눈에 '무슨 일'인지 아는 줄.
_HOOK_REQUIRED = {FAMILY_483, FAMILY_WL, FAMILY_RECALL, FAMILY_ADMIN, FAMILY_INSP,
                  FAMILY_IMPORT_ALERT}

# ── 말투 규칙 ──────────────────────────────────────────────────────────────────
# 문장 끝 해석 맺음 — 사실을 말하지 않고 해석·당위로 끝내는 꼬리.
_INTERP_ENDINGS: tuple[tuple[str, str], ...] = (
    ("~신호다", r"신호(?:다|이다|로 읽힌다|로 볼 수 있다)"),
    ("~필요가 있다", r"필요가 있다"),
    ("~차례다", r"차례다"),
    ("~읽힌다·해석된다", r"(?:읽힌다|해석된다)"),
    ("~보여 준다·드러난다", r"(?:보여\s?준다|드러난다|드러낸다)"),
    ("~시사한다·의미한다", r"(?:시사한다|의미한다|방증한다)"),
    ("~셈이다·대목이다", r"(?:셈이다|대목이다)"),
    ("~것으로 보인다", r"것으로 보인다"),
    ("~관건·쟁점이 된다", r"(?:관건|쟁점|지점|핵심)이 된다"),
    ("~도움이 된다·편이 낫다", r"(?:도움이 된다|편이 (?:낫다|좋다))"),
    ("~볼 만하다·주목된다", r"(?:볼 만하다|주목된다|주목할 만하다)"),
    ("~중요하다", r"중요하다"),
)
_INTERP_RE = tuple((lab, re.compile(p + r"\s*[.。]?\s*$")) for lab, p in _INTERP_ENDINGS)

# 문장 어디에 있어도 AI 티가 나는 상투어·연결어.
_CLICHES: tuple[tuple[str, str], ...] = (
    ("'일반적으로'", r"일반적으로"),
    ("'~라는 점에서'", r"(?:다는|라는|된|한|인) 점에서"),
    ("'~만큼' 연결", r"(?:된|한|난|진|운|은|는|인) 만큼[ ,]"),
    ("'점검해 둘'", r"점검해\s?둘"),
    ("'기준점이 될'", r"기준점이 될"),
    ("'핵심축·핵심 축'", r"핵심\s?축"),
    ("'시사점'", r"시사점"),
    ("'경각심'", r"경각심"),
    ("'~에 있어(서)'", r"에 있어(?:서)?(?![가-힣])"),
    ("'눈여겨'", r"눈여겨"),
    ("'선제적'", r"선제적"),
    ("'만전'", r"만전"),
    # '효과적'·'체계적' 은 넣지 않는다 — 483·경고서한이 FDA 원문 'effective'·'systematically'를 옮긴 말이다
    # (11-16호 '효과적인 밸리데이션 통제', 11-23호 '품질 자료를 체계적으로 분석' — 실제 카드 오경보).
    ("'~할 수 있다는 신호'", r"수 있다는 신호"),
)
_CLICHE_RE = tuple((lab, re.compile(p)) for lab, p in _CLICHES)

# 추상명사 삼단 나열 — '신뢰성·투명성·일관성', '표준화, 고도화, 그리고 체계화'.
_ABS = r"[가-힣]{1,6}(?:성|화|력)"
_SEP = r"\s?(?:·|,|및|과|와|그리고)\s?(?:그리고\s)?"
_JOSA = r"(?:을|를|이|가|은|는|의|에|과|와|도|만|으로|로)"
_TRIAD_RE = re.compile(rf"(?<![가-힣])({_ABS}){_SEP}({_ABS}){_SEP}({_ABS})(?=$|[^가-힣]|{_JOSA}(?![가-힣]))")
# 'A, B, 그리고 C' — 추상어가 아니어도 영어식 삼단 접속은 AI 티다.
_AND_TRIAD_RE = re.compile(r"[^,.\n]{1,20}, [^,.\n]{1,20}, 그리고 ")

PROSE_SLOTS = ("title_issue", "hook_line", "summary", "implication")
_SENT_SPLIT = re.compile(r"(?<=[다요]\.)\s+|(?<=[.?!])\s+(?=[가-힣A-Z「『'\"(])")

# 같은 문서 중복 카드 — 고시 번호·규정 이름.
_NOTICE_NO_RE = re.compile(r"제\s?(20\d{2}-\d+)\s?호")
_DOC_NAME_RE = re.compile(r"「([^」]{4,60})」")


@dataclass(frozen=True)
class CardFinding:
    code: str        # FRAME-FACTS · FRAME-HOOK · FRAME-CHECK-Q · FRAME-CHECK-TAG · FRAME-483-SUMMARY · STYLE-END · STYLE-CLICHE · STYLE-TRIAD · DUP-DOC
    card_id: str
    family: str
    detail: str

    def __str__(self) -> str:
        return f"[{self.code}] {self.family} {self.card_id} — {self.detail}"


@dataclass
class CardLintReport:
    findings: list[CardFinding] = field(default_factory=list)
    cards_by_family: Counter = field(default_factory=Counter)

    def by_family(self) -> dict[str, Counter]:
        out: dict[str, Counter] = defaultdict(Counter)
        for f in self.findings:
            out[f.family][f.code] += 1
        return out

    def lines(self, limit_ids: int = 3) -> list[str]:
        """사람이 읽는 요약 — (계열, 코드·내용) 별로 묶어 카드 id 몇 개만."""
        grouped: dict[tuple[str, str, str], list[str]] = defaultdict(list)
        for f in self.findings:
            grouped[(f.family, f.code, f.detail)].append(f.card_id)
        out = []
        for (fam, code, detail), ids in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            out.append(f"{fam} [{code}] {detail} {len(ids)}장 (예: {', '.join(ids[:limit_ids])})")
        return out


# ── 개별 검사(순수) ────────────────────────────────────────────────────────────
def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s and s.strip()]


def interp_endings(text: str) -> list[str]:
    """문장 끝 해석 맺음 라벨들(문장마다 하나까지)."""
    out = []
    for s in split_sentences(text):
        for lab, rx in _INTERP_RE:
            if rx.search(s):
                out.append(lab)
                break
    return out


def cliches(text: str) -> list[str]:
    return [lab for lab, rx in _CLICHE_RE if rx.search(text or "")]


def triads(text: str, source_text: str = "") -> list[str]:
    """추상명사 삼단 나열·'A, B, 그리고 C'. 같은 나열이 `source_text`(사실 칸·인용)에 있으면 원문 표기라 뺀다."""
    out = []
    for m in _TRIAD_RE.finditer(text or ""):
        words = m.group(1), m.group(2), m.group(3)
        if all(w in source_text for w in words):
            continue
        out.append("·".join(words))
    for m in _AND_TRIAD_RE.finditer(text or ""):
        if m.group(0) not in source_text:
            out.append(m.group(0).strip())
    return out


def _text(v: Any) -> str:
    """문자열 칸만 글로 본다 — 예상 못 한 모양(None·숫자·목록)은 빈 글."""
    return v if isinstance(v, str) else ""


def _facts(card: dict[str, Any]) -> list[str]:
    v = card.get("key_facts")
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _checks(card: dict[str, Any]) -> list[str]:
    v = card.get("checks")
    return [x for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []


def _is_bundle(card: dict[str, Any]) -> bool:
    """여러 건을 한 장에 묶은 카드(지적 없는 실사 묶음 등) — 단건 틀을 대지 않는다."""
    if isinstance(card.get("merged_items"), list) and len(card["merged_items"]) > 1:
        return True
    return any(f.startswith("건수:") for f in _facts(card))


def _full_483_disclosure(card: dict[str, Any]) -> bool:
    """관찰이 1번부터 빠짐없이 공개된 483인가 — 그때만 요약에 전체 건수를 요구한다.
    일부만 공개된 483(관찰 14만, 1·2·3·5)은 전체 건수를 알 수 없다(11-30호 실제 카드 오경보)."""
    dd = card.get("deterministic_detail")
    obs = dd.get("observations") if isinstance(dd, dict) else None
    nums = set()
    for o in obs if isinstance(obs, list) else []:
        if not isinstance(o, dict):
            continue
        m = re.match(r"\s*(\d+)", str(o.get("number") or ""))
        if m:
            nums.add(int(m.group(1)))
    if nums:
        return nums == set(range(1, max(nums) + 1))
    return any(f.strip().startswith("관찰 수:") for f in _facts(card))


def _source_less_row(card: dict[str, Any]) -> bool:
    """원문을 확보하지 못해 표 한 줄로 낸 고시·지침(card_weight 규칙) — 사실 칸이 빈 것은 편집이 아니라 수집 몫."""
    return card_family(card) == FAMILY_RULE and card.get("card_weight") == "row"


_REF_RE = re.compile(r"\(([CMO]\d+)\)")


def _stems(text: str) -> set[str]:
    """낱말 앞 두 글자(한글) — 조사·어미가 달라도 같은 말로 본다."""
    return {w[:2] for w in re.findall(r"[가-힣]{2,}", text)} - {"있는", "않는", "하는", "했는", "않았", "회사", "기준", "따로"}


def ref_mismatches(card: dict[str, Any]) -> list[str]:
    """점검 질문 끝 번호가 화면 지적 목록(`inspection.items[].no`)과 맞는가.

    ① 목록에 없는 번호 ② 그 번호의 지적과 겹치는 말이 하나도 없는데 다른 번호와는 둘 이상 겹침.
    483·경고서한의 '(관찰 N)'·'(위반 N)' 은 보지 않는다(일부만 공개된 목록이 있어 없는 번호가 오류가 아니다).
    2026-12-28 호 189945: 질문은 원문 큰 번호(1·2)로 C2 를 달았는데 화면의 C2 는 벽 손상이었다."""
    insp = card.get("inspection")
    items = {str(i.get("no")): i for i in ((insp or {}).get("items") or []) if isinstance(i, dict) and i.get("no")}
    if not items:
        return []
    out = []
    for q in _checks(card):
        for ref in _REF_RE.findall(q):
            if ref not in items:
                out.append(f"({ref}) 은 지적 목록에 없는 번호")
                continue
            words = _stems(q)
            score = {k: len(words & _stems(str(i.get("text") or ""))) for k, i in items.items()}
            best = max(score, key=lambda k: score[k])
            if score[ref] == 0 and score[best] >= 2:
                out.append(f"({ref}) 이 가리키는 지적과 질문이 다름 — ({best}) 인지 확인")
    return out


def lint_card(card: dict[str, Any]) -> list[CardFinding]:
    cid = str(card.get("id") or "?")
    fam = card_family(card)
    facts = _facts(card)
    checks = _checks(card)
    out: list[CardFinding] = []

    def add(code: str, detail: str) -> None:
        out.append(CardFinding(code, cid, fam, detail))

    # ── 틀 ──
    if fam in REQUIRED_FACT_LABELS and not _is_bundle(card) and not _source_less_row(card):
        for alts in REQUIRED_FACT_LABELS[fam]:
            if not any(re.match(a, f.strip()) for a in alts for f in facts):
                add("FRAME-FACTS", f"사실 칸 표지 없음 '{alts[0]}'")
        if fam in _HOOK_REQUIRED and not _text(card.get("hook_line")).strip():
            add("FRAME-HOOK", "앞면 한 줄(hook_line) 비어 있음")
        if fam == FAMILY_483 and facts and _full_483_disclosure(card) and not re.search(r"Form 483\(관찰사항\s?\d+건\)", _text(card.get("summary"))):
            add("FRAME-483-SUMMARY", "요약에 'Form 483(관찰사항 N건)' 없음")
    for c in checks:
        if not re.search(r"\?\s*(?:\([^)]*\))?\s*$", c):
            add("FRAME-CHECK-Q", "점검이 질문형(…는가?)이 아님")
            break
    tag = _SOURCE_TAG.get(fam)
    if tag and checks and any(re.match(rf"{tag}{_NUM}:", f.strip()) for f in facts):
        if any(not re.search(rf"\({tag}\s?\d", c) for c in checks):
            add("FRAME-CHECK-TAG", f"점검에 출처 번호 '({tag} N)' 없음")

    for detail in ref_mismatches(card):
        add("REF-MISMATCH", detail)

    # ── 말투(산문 칸만) ──
    quotes = card.get("quotes")
    source_text = "\n".join(facts + [str(q) for q in (quotes if isinstance(quotes, list) else [])])
    for slot in PROSE_SLOTS:
        text = card.get(slot)
        if not isinstance(text, str) or not text.strip():
            continue
        for lab in dict.fromkeys(interp_endings(text)):
            add("STYLE-END", f"해석 맺음 {lab}")
        for lab in cliches(text):
            add("STYLE-CLICHE", f"상투어 {lab}")
        for t in triads(text, source_text):
            add("STYLE-TRIAD", f"삼단 나열 '{t}'")
    return out


def duplicate_docs(cards: Iterable[dict[str, Any]]) -> list[CardFinding]:
    """같은 호에서 같은 규정 문서(고시 번호·「규정 이름」)를 다룬 규정·지침 카드가 둘 이상이면 경고."""
    seen: dict[str, list[str]] = defaultdict(list)
    for c in cards:
        if card_family(c) != FAMILY_RULE:
            continue
        blob = " ".join(_text(c.get(k)) for k in ("title_issue", "summary"))
        keys = {f"고시 {m}" for m in _NOTICE_NO_RE.findall(blob)} or {f"「{m}」" for m in _DOC_NAME_RE.findall(blob)}
        for k in keys:
            seen[k].append(str(c.get("id") or "?"))
    out = []
    for k, ids in seen.items():
        if len(ids) > 1:
            out.extend(CardFinding("DUP-DOC", i, FAMILY_RULE, f"같은 문서 {k} 를 {len(ids)}장이 다룸") for i in ids[1:])
    return out


def lint_cards(cards: Iterable[dict[str, Any]]) -> CardLintReport:
    cards = [c for c in cards if isinstance(c, dict)]
    rep = CardLintReport()
    for c in cards:
        rep.cards_by_family[card_family(c)] += 1
        rep.findings.extend(lint_card(c))
    rep.findings.extend(duplicate_docs(cards))
    return rep


# ── CLI ────────────────────────────────────────────────────────────────────────
def _table(per_issue: list[tuple[str, CardLintReport]]) -> list[str]:
    fam_cards: Counter = Counter()
    fam_codes: dict[str, Counter] = defaultdict(Counter)
    for _, rep in per_issue:
        fam_cards.update(rep.cards_by_family)
        for fam, cnt in rep.by_family().items():
            fam_codes[fam].update(cnt)
    codes = sorted({code for cnt in fam_codes.values() for code in cnt})
    if not codes:
        return [f"경고 없음 (카드 {sum(fam_cards.values())}장)"]
    lines = ["계열 | 카드 | " + " | ".join(codes), "---|---|" + "|".join("---" for _ in codes)]
    for fam, n in fam_cards.most_common():
        lines.append(f"{fam} | {n} | " + " | ".join(str(fam_codes[fam].get(c, 0)) for c in codes))
    return lines


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    import argparse
    ap = argparse.ArgumentParser(description="브리프 카드 틀·문장 점검(경고만, 항상 exit 0)")
    ap.add_argument("briefs", nargs="+", help="brief_web_*.json")
    ap.add_argument("--detail", action="store_true", help="호마다 경고 줄도 출력")
    args = ap.parse_args(argv)
    print("### 카드 틀·문장 점검(경고만 — 발행을 막지 않음)\n")
    per_issue = []
    for path in args.briefs:
        with open(path, encoding="utf-8") as f:
            rep = lint_cards((json.load(f) or {}).get("cards") or [])
        per_issue.append((path, rep))
    print("\n".join(_table(per_issue)))
    if args.detail:
        for path, rep in per_issue:
            print(f"\n#### {path}\n")
            for line in rep.lines():
                print("- " + line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
