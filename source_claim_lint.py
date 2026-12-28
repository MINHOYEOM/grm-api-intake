"""카드 문장 ↔ 같은 카드에 실린 원문 대조 점검기 — **경고만**(발행을 막지 않는다). 2026-12-28.

28일호와 지난 네 호 정정에서 되풀이된 잘못 가운데 코드로 고를 수 있는 세 가지만 본다.
  PRIOR-INSPECTION  원문 지적이 이전 실사 지적을 인용하는데 카드는 그 말 없이 적음
  CONCERN-AS-FACT   원문은 우려·가능성(may·could·potential)인데 카드는 일어난 일로 적음
                    회수 카드는 사유 인용이 분류말('Contamination')뿐이면 공고 본문을 보라고 알림
  ACTION-PROPOSED   '당국 조치' 줄에 제안·권고, 또는 경고서한에서 업체가 한 회수·중단이 실림
건수·번호는 card_weight.finding_total_problems, 비준수 조치 배지는 inspection_card.ncr_actions 가 본다.

원문은 카드에 실린 글(483 관찰·경고서한 위반 전문, EU 비준수 진술서, 회수 사유 인용)만 쓴다 — 네트워크·DB 없음.
원문이 카드에 없는 유형은 보지 못하므로 `coverage` 가 못 본 카드 수를 낸다.
판정이 아니라 **원문을 다시 볼 자리**를 알려 준다.

CLI:  python source_claim_lint.py web/data/briefs/brief_web_2026_12_28.json [...]
"""
from __future__ import annotations

import json
import re
import sys
from typing import Any, Iterable

_LIST_KEY = {"fda_483_observations": "observations", "wl_violations": "violations"}

# ── 이전 실사 ──
_PRIOR_EN = re.compile(
    r"(?<!since the )(?<!since )(?<!conclusion of the )\b(?:previous|prior|last|earlier)\s+(?:FDA\s+|GMP\s+|CGMP\s+)?(?:inspections?\b|inspectional|Form\s+FDA|FDA[- ]483|483)"
    r"|\brepeat(?:ed)?\s+observations?\b|\bverbal\s+observations?\b"
    r"|\b(?:Form\s+)?FDA(?:\s+Form)?[- ]483\s+(?:dated|issued)\b", re.I)
_PRIOR_SAID = re.compile(r"이전|지난|앞선|반복|재발|과거|종전|\d{4}년?[^.]{0,12}실사|previous|prior|repeat|earlier|past|20\d\d inspection", re.I)

# ── 우려 → 사실 ──
_HEDGE_EN = re.compile(r"\b(?:(?-i:may)|might|could|can|would|potential(?:ly)?|possib\w+|risks?|likely|if|whether|prevent\w*|avoid\w*|"
                       r"ensure\w*|assur\w+|minimi[sz]e\w*|not|no|without|lack\w*|fail\w*|unable|intended|designed|should|evaluat\w+|assess\w*|"
                       r"determin\w+|concern\w*|suspect\w*|worst-case|inadequate\w*|insufficient\w*|never|cannot|nor)\b", re.I)
_HEDGE_KO = re.compile(r"수 있|수도 있|우려|가능성|가능한|위험|잠재|여부|막|방지|예방|않|못|없|미흡|미실시|부족|미수행|누락|평가|판단|확인|보증|보장|관리|"
                       r"정당화|의심|추정|경우|때|대비|최소|미치는|\?$")
# (이름, 영문, 국문) — 일어났다고 적으면 뜻이 무거워지는 결과만 둔다.
# 명사구("contamination control"·"규격 벗어남 조사")는 사건이 아니므로 **서술형만** 잡는다.
# (이름, 원문에서 찾을 말, 카드 영문 서술형, 카드 국문 서술형)
_CAUSE = r"\b(?:caus(?:ed|es|ing)|result(?:ed|s|ing)\s+in|led\s+to|leads\s+to)\s+(?:[\w-]+\s+){0,3}"
_BE = r"\b(?:was|were|is|are|been|became|got)\s+(?:[\w-]+ly\s+)?"
_OUTCOMES: tuple[tuple[str, str, str, str], ...] = (
    ("오염", r"contaminat|adulterat|foreign|particle|particulate|microb", _BE + r"(?:cross-)?contaminated\b|" + _CAUSE + r"(?:cross-)?contamination\b",
     r"오염(?:됐다|되었다|된 제품|된 의약품|이 발생했|이 일어났)"),
    ("혼입", r"mix|foreign|contain|contaminat|fragment|particle|particulate", _BE + r"mixed\s+(?:in|up)\b|" + _CAUSE + r"mix-?ups?\b|\bcontains?\s+(?:metal|glass|foreign|plastic)",
     r"혼입(?:됐|되었|된|이 발생|이 일어)|(?:이물|금속|유리|조각|입자)[^.]{0,6}(?:들어 있다|들어갔다|함유한다)"),
    ("환자 피해", r"harm|injur|infect|death|died|adverse", _CAUSE + r"(?:harm|injur\w+|infections?|deaths?)\b|\bpatients?\s+(?:were|was)\s+(?:harmed|injured|infected)\b",
     r"(?:감염|사망|부상|위해)(?:이 발생했|이 일어났|했다|을 입었)"),
    ("무균성 훼손", r"steril|asep|compromis", r"\bsterility\s+(?:was|were)\s+(?:compromised|lost)\b|\bcompromised\s+(?:the\s+)?sterility\b",
     r"무균(?:성|\s?상태|\s?조건)[^.]{0,4}(?:훼손됐|훼손했|깨졌|잃었|상실했)"),
    ("품질 영향", r"affect|impact", r"\b(?:has|have|had)\s+(?:affected|impacted)\s+(?:the\s+)?(?:product|drug|patient|batch|quality|safety)",
     r"(?:품질|제품|안전성|환자)[^.]{0,8}에 영향을 (?:줬|주었|미쳤|끼쳤)"),
)

# ── 제안 → 조치 ──
_ACTION_LABEL = re.compile(r"^\s*(?:당국\s*)?조치\s*:|^\s*(?:agency\s+|regulatory\s+|authority\s+)?actions?(?:\s+taken)?\s*:", re.I)
_PROPOSED_EN = re.compile(r"\b(?:propos\w+|recommend\w*|consider\w*|(?-i:may)|discretion|no information|plans? to|intends? to)\b", re.I)
_PROPOSED_KO = re.compile(r"제안|권고|검토|경고|예정|계획|요구|안내|수 있")
_AUTHORITY_LABEL = re.compile(r"^\s*당국\s*조치|^\s*(?:agency|regulatory|authority)\s+action", re.I)
_OFFER_KO = r"제안|권고"
_OFFER_EN = r"\b(?:propos(?:ed|es|al)|recommend(?:ed|s|ation)?)\b"
_CATEGORY_ONLY = re.compile(r"(?:microbial |chemical |product )?(?:contamination|quality|safety|performance|labelling and packaging)", re.I)
_ACTIONS: tuple[tuple[str, str, str], ...] = (
    ("회수", r"\brecall\w*\b", r"회수"),
    ("수입경보", r"\bimport alert\b", r"수입\s?경보|Import Alert"),
    ("공급 중단", r"\b(?:halt\w*|stop\w*|ceas\w+|suspen\w+|discontinu\w+|prohibit\w*)\b", r"(?:공급|생산|제조|유통|출하)[^,]{0,6}(?:중단|금지|중지|정지)"),
)

_EN_SPLIT = re.compile(r"(?<=[.;?!])\s+(?=[A-Z0-9“\"(\[])")
_KO_SPLIT = re.compile(r"(?<=[다음함됨임]\.)\s+|(?<=\?)\s+|\n+")
_REF = re.compile(r"\(?(?:관찰|위반|Observations?|Violations?)\s?(\d{1,2})", re.I)


def _sources(card: dict[str, Any]) -> dict[int, dict[str, str]]:
    """원문 지적 번호 → {en, ko} 전문."""
    dd = card.get("deterministic_detail") or {}
    rows = dd.get(_LIST_KEY.get(dd.get("type") or "", "")) or []
    out: dict[int, dict[str, str]] = {}
    for i, r in enumerate((r for r in rows if isinstance(r, dict)), 1):
        m = re.match(r"\s*(\d+)", str(r.get("number") or ""))
        slot = out.setdefault(int(m.group(1)) if m else i, {"en": "", "ko": ""})
        slot["en"] += " " + " ".join(str(r.get(k) or "") for k in ("deficiency", "statement", "title", "detail"))
        slot["ko"] += " " + " ".join(str(r.get(k) or "") for k in ("deficiency_ko", "statement_ko", "title_ko", "detail_ko"))
    if dd.get("type") == "eu_gmp_ncr_statement":
        said = " ".join(v for k, v in dd.items() if k not in ("type", "operations", "product_scope") and isinstance(v, str))
        if said:
            out[0] = {"en": said, "ko": ""}
    if not out:   # 회수 카드 — 사유 원문이 인용으로 실린다
        said = " ".join(str(q.get("original") or "") for q in card.get("quotes") or [] if isinstance(q, dict)).strip()
        if said:
            out[0] = {"en": said, "ko": ""}
    return out


def _claims(card: dict[str, Any], lang: str) -> Iterable[tuple[str, str, set[int]]]:
    """(칸 이름, 문장, 가리키는 번호). 번호 없는 문장은 빈 집합(= 전체 원문과 대조)."""
    src = card if lang == "ko" else (card.get("en") or {})
    pre = "" if lang == "ko" else "en."
    pairs = [(pre + k, src.get(k)) for k in ("title_issue", "hook_line", "summary", "implication")]
    pairs += [(f"{pre}{k}[{i}]", f) for k in ("key_facts", "checks") for i, f in enumerate(src.get(k) or [])]
    deep = card.get("deep_analysis") if lang == "ko" else None
    if isinstance(deep, dict):
        for i, v in enumerate(deep.get("key_violations") or []):
            if isinstance(v, dict):
                pairs += [(f"deep_analysis.key_violations[{i}].{k}", v.get(k)) for k in ("observation", "risk")]
        pairs += [(f"deep_analysis.{k}", deep.get(k)) for k in ("inspectional_significance", "administrative_risks")]
    for slot, text in pairs:
        if not isinstance(text, str):
            continue
        # 점검 질문은 '…했는가? (관찰 1)' 꼴이라 나누면 번호가 떨어져 나간다
        for s in [text] if "checks[" in slot else (_KO_SPLIT if lang == "ko" else _EN_SPLIT).split(text):
            if s and s.strip():
                yield slot, s.strip(), {int(n) for n in _REF.findall(s)}


def lint_card(card: dict[str, Any]) -> list[tuple[str, str]]:
    src = _sources(card)
    out: list[tuple[str, str]] = []
    said = {lang: list(_claims(card, lang)) for lang in ("ko", "en")}

    for no, s in sorted(src.items()):
        m = _PRIOR_EN.search(s["en"])
        if not m:
            continue
        for lang, claims in said.items():
            about = [t for slot, t, refs in claims if no in refs]
            if about and not any(_PRIOR_SAID.search(t) for t in about):
                around = " ".join(s["en"][max(0, m.start() - 60): m.end() + 60].split())
                out.append(("PRIOR-INSPECTION", f"{no}번 원문이 이전 실사를 말하는데 {lang} 문장엔 없음 — …{around}…"))

    for lang, claims in (said.items() if src else ()):   # 원문이 없으면 문장 대조는 건너뛰고 조치 줄·회수 사유만 본다
        hedge = _HEDGE_EN if lang == "en" else _HEDGE_KO
        for slot, text, refs in claims:
            if ".checks" in "." + slot.removeprefix("en.") or hedge.search(text):   # 점검 질문은 사실 서술이 아니다
                continue
            for name, orig, en, ko in _OUTCOMES:
                if not re.search(en if lang == "en" else ko, text, re.I):
                    continue
                body = [x for n, s in src.items() if not refs or n in refs for x in _EN_SPLIT.split(s["en"])]
                hits = [x for x in body if re.search(orig, x, re.I)]
                if not any(not _HEDGE_EN.search(x) for x in hits):
                    why = " ".join(hits[0].split())[:140] if hits else "원문에 그 말이 없음"
                    out.append(("CONCERN-AS-FACT", f"{slot} '{name}' — {text[:90]} ⟵ {why}"))

    whole = [x for s in src.values() for x in _EN_SPLIT.split(s["en"])]
    warning_letter = card.get("card_type") in ("WL", "Warning Letter", "경고서한") or (card.get("deterministic_detail") or {}).get("type") == "wl_violations"
    for lang in ("ko", "en"):
        facts = (card if lang == "ko" else (card.get("en") or {})).get("key_facts") or []
        for f in facts:
            if not (isinstance(f, str) and _ACTION_LABEL.search(f)):
                continue
            for part in re.split(r"[,;·]", _ACTION_LABEL.sub("", f)):
                if re.search(_OFFER_KO if lang == "ko" else _OFFER_EN, part, re.I):
                    out.append(("ACTION-PROPOSED", f"{lang} 조치 줄에 제안·권고 — {part.strip()[:80]}"))
                    continue
                if (_PROPOSED_KO if lang == "ko" else _PROPOSED_EN).search(part):
                    continue
                for name, en, ko in _ACTIONS:
                    if not re.search(ko if lang == "ko" else en, part, re.I):
                        continue
                    hits = [x for x in whole if re.search(en, x, re.I)]
                    if warning_letter and name != "수입경보" and _AUTHORITY_LABEL.search(f):
                        out.append(("ACTION-PROPOSED", f"{lang} '{name}'은 업체가 한 일일 수 있음(당국 조치로 적힘) — {part.strip()[:80]}"))
                    elif hits and all(_PROPOSED_EN.search(x) for x in hits):
                        out.append(("ACTION-PROPOSED", f"{lang} '{name}' — {part.strip()[:60]} ⟵ {' '.join(hits[0].split())[:140]}"))
    out += _recall_reason(card)
    return out


def _recall_reason(card: dict[str, Any]) -> list[tuple[str, str]]:
    """회수 카드의 사유 인용이 분류말뿐인데 단정으로 적었나 — 공고 본문은 '우려'일 수 있다(28일호 점안액)."""
    said = [" ".join(str(q.get("original") or "").split()) for q in card.get("quotes") or [] if isinstance(q, dict)]
    if not said or not all(_CATEGORY_ONLY.fullmatch(x.rstrip(".")) for x in said):
        return []
    text = " ".join(str(card.get(k) or "") for k in ("title_issue", "summary"))
    if "회수" not in text or re.search(r"우려|수 있|가능성|의심", text):
        return []
    return [("CONCERN-AS-FACT", f"사유 인용이 분류말('{said[0]}')뿐 — 공고 본문이 우려인지 확인된 일인지 볼 것: {str(card.get('title_issue') or '')[:40]}")]


def coverage(cards: Iterable[dict[str, Any]]) -> tuple[int, int]:
    """(원문이 카드에 있어 대조한 수, 못 본 수)."""
    flags = [bool(_sources(c)) for c in cards]
    return sum(flags), len(flags) - sum(flags)


def lines(cards: Iterable[dict[str, Any]]) -> list[str]:
    """발행 조립 경고 줄."""
    return [f"{code} {c.get('id')} {str(c.get('headline_target') or '')[:30]} — {msg}" for c in cards for code, msg in lint_card(c)]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):     # 한국어 Windows 콘솔(cp949)에서 '—' 로 죽지 않게
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    for path in (sys.argv[1:] if argv is None else argv):
        with open(path, encoding="utf-8") as f:
            cards = json.load(f).get("cards") or []
        seen, missed = coverage(cards)
        print(f"## {path} — 원문 대조 {seen}장, 원문이 카드에 없어 못 본 {missed}장")
        for c in cards:
            for code, msg in lint_card(c):
                print(f"- [{code}] {c.get('id')} {str(c.get('headline_target') or '')[:30]} | {msg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
