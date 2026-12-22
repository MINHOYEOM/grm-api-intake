"""브리프 회신 칸 후보 — 이번 호 카드에서 규칙으로 고른다(언어 모델·외부 접속 없음, 쓰기 없음).

  python reply_candidates.py 2026-12-28                    # 표로 출력
  python reply_candidates.py 2026-12-28 --add fda483-1 관찰번호 사례id   # 확인된 사례를 '확인 전'으로 자료에 넣기

  · 경고서한: 지적 본문에 회사 회신이 적힌 카드.
  · 483: 관찰의 표준 문구에서 얻은 조항(findings_clauses.json)이 같은 사례 — 낱말이 가장 많이 겹치는
    순으로 최대 3건. 이미 대조한 사례만 보이고, `--new` 를 주면 저장된 경고서한 지적까지 찾는다.
후보는 후보일 뿐이다. 문제가 정말 같은지는 편집자가 원문을 보고 정하고, `web/reply_cards.py approve` 로
확인을 남겨야 화면에 나온다. 발행 흐름(grm-web-publish)은 이 표를 PR 요약에 보이기만 한다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))
import reply_cards  # noqa: E402
import wl_anatomy  # noqa: E402

DATA = ROOT / "web" / "data"
MAX_CASES = 3
_CLAUSE = re.compile(r"\b(211\.\d+)")
_RESPONSE = re.compile(r"\b(?:in )?your (?:\w+ )?response\b(?! to this letter)", re.I)
_STOP = frozenset("""your firm failed fail failure that this with from were have does which each there their been drug
drugs product products specifically example adequate adequately inadequate appropriate procedures procedure written
establish follow used using such include including during redacted observation observed""".split())


def _json(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _STOP}


def _phrase(text: str) -> str:
    """관찰 첫머리의 표준 문구 열쇠(앞 60자, 글자만)."""
    return re.sub(r"[^a-z]", "", re.sub(r"^\s*\([A-Z &]+\)", "", text or "").lower())[:60]


def phrase_clauses(docs: list[dict[str, Any]], edges: dict[str, Any]) -> dict[str, set[str]]:
    """483 표준 문구 → 21 CFR 211 조항(문단 제외). 관찰마다 붙은 조항만 쓴다(문서 전체 조항은 너무 넓다)."""
    by_finding: dict[str, set[str]] = {}
    for rows in edges.values():
        for row in rows:
            by_finding.setdefault(row[0], set()).update(_CLAUSE.findall(str(row[1])))
    out: dict[str, set[str]] = {}
    for d in docs:
        if d.get("source") != "FDA 483":
            continue
        for f in d.get("findings") or []:
            key, cl = _phrase(f.get("text_orig") or ""), by_finding.get(f["finding_id"])
            if len(key) == 60 and cl:
                out[key] = out.get(key, cl) & cl or out[key]      # 문서마다 다르면 공통 조항을 남긴다
    return out


def wl_pool(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """회신과 판단이 나뉘는 저장된 경고서한 지적."""
    out = []
    for d in docs:
        if d.get("source") != "FDA Warning Letter":
            continue
        for f in d.get("findings") or []:
            cl = {m for r in f.get("cfr_refs") or [] for m in _CLAUSE.findall(r)}
            if cl and wl_anatomy.split_wl_finding(f.get("text_orig") or "", "en"):
                out.append({"id": f["finding_id"], "firm": d["firm_name"], "slug": d["slug"], "clauses": cl,
                            "words": words(f["text_orig"][:900])})
    return out


def rank(obs_words: set[str], clauses: set[str], pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
    hits = [(len(obs_words & p["words"]), p) for p in pool if clauses & p["clauses"]]
    return [p for n, p in sorted(hits, key=lambda x: (-x[0], x[1]["id"])) if n >= 3][:MAX_CASES]


def candidates(brief: dict[str, Any], docs: list[dict[str, Any]], edges: dict[str, Any],
               data: dict[str, Any], new: bool = False) -> list[tuple[str, str, str, str]]:
    """(카드 id, 업체, 자리, 후보) 줄."""
    rows: list[tuple[str, str, str, str]] = []
    by_url = {(d.get("evidence_url") or "").rstrip("/").lower(): d for d in docs}
    known = [{"id": cid, "clauses": {c["clause"].split("(")[0]}, "words": words(c["observation_en"]),
              "firm": c["firm"]} for cid, c in (data.get("cases") or {}).items()]
    pool: "list[dict[str, Any]] | None" = None
    phrases = phrase_clauses(docs, edges)
    for c in brief.get("cards") or []:
        url = str((c.get("sources") or {}).get("official_url") or "").rstrip("/").lower()
        doc = by_url.get(url)
        if c.get("card_type") == "Warning Letter":
            n = sum(bool(_RESPONSE.search(f.get("text_orig") or "")) for f in (doc or {}).get("findings") or [])
            if n:
                rows.append((c["id"], c["headline_target"], f"지적 {n}건", "회사 회신이 적혀 있음"))
        elif "483" in str(c.get("card_type")):
            for o in (c.get("deterministic_detail") or {}).get("observations") or []:
                cl = phrases.get(_phrase(str(o.get("deficiency"))))
                if not cl:
                    continue
                w = words(f"{o.get('deficiency')} {str(o.get('detail') or '')[:900]}")
                hit, tag = rank(w, cl, known), "대조한 사례"
                if not hit and new:
                    if pool is None:
                        pool = wl_pool(docs)
                    hit, tag = rank(w, cl, pool), "새 사례"
                if hit:
                    rows.append((c["id"], c["headline_target"], f"관찰 {o.get('number')} · {', '.join(sorted(cl))}",
                                 f"{tag}: " + " / ".join(f"{p['firm']} ({p['id']})" for p in hit)))
    return rows


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="브리프 회신 칸 후보")
    ap.add_argument("issue")
    ap.add_argument("--new", action="store_true", help="아직 대조하지 않은 저장된 경고서한까지 찾는다")
    ap.add_argument("--add", nargs=3, metavar=("카드", "관찰", "사례"))
    a = ap.parse_args(argv)
    data = reply_cards.load()
    if a.add:
        card, obs, case = a.add
        if case not in data["cases"]:
            print(f"대조한 사례가 아닙니다: {case}", file=sys.stderr)
            return 1
        if any((e["issue"], e["card_id"]) == (a.issue, card) for k in ("wl", "fda483") for e in data[k]):
            print("이미 있는 카드입니다.", file=sys.stderr)
            return 1
        data["fda483"].append({"issue": a.issue, "card_id": card, "observation": obs, "case": case,
                               "questions": [], "checked": None})
        reply_cards.save(data)
        print("확인 전으로 넣었습니다.")
        return 0
    brief = json.loads((DATA / "briefs" / f"brief_web_{a.issue.replace('-', '_')}.json").read_text(encoding="utf-8"))
    rows = candidates(brief, _json("findings_docs.json")["documents"], _json("findings_clauses.json")["by_document"], data, a.new)
    print(f"### 회신 칸 후보 ({a.issue})\n")
    if not rows:
        print("후보 없음")
        return 0
    print("편집자가 원문을 대조해 확인한 것만 화면에 나온다.\n\n| 카드 | 업체 | 자리 | 후보 |\n|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(x.replace("|", "/") for x in r) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
