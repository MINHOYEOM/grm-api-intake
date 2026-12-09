"""[조항별 결과 통계] 조항 페이지 블록 — 로더·뷰(순수 함수).

정본: `web/data/clause_outcome.json`(clause_outcome_refresh.py 가 DB 표 `clause_outcome_stat`(180)에서 내려받아
커밋하는 스냅샷, fda_citation_firms.json 과 같은 경로). 파일이 없거나 형식이 다르면 블록이 조용히 꺼진다
(빌드 계속 — 출력 0, 골든 byte-diff 0).

말하는 것: "이 조항이 지적된 FDA 실사 N건 중 K건이 실사 종료 뒤 1년 안에 같은 업체(FEI)의 경고서한으로
이어졌다". 시간 순서의 사실만 쓴다 — 원인이라고 말하지 않는다. 표본 실사 수 30 미만은 스냅샷에 싣지 않고
(refresh 가 거른다) 여기서도 다시 거른다.
"""
from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "grm-clause-outcome/v1"
DATA_FILE = Path(__file__).resolve().parent / "data" / "clause_outcome.json"
#: 표본 실사 수 최소(DB 의 sufficient 와 같은 기준).
MIN_SAMPLE = 30
#: 조항 페이지에 싣는 하위 조항 수.
SUB_TOP_N = 5

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def pct1(k: int, n: int) -> str:
    """k/n 을 퍼센트로, 소수 1자리 반올림(half-up). 예: 49/124 -> '39.5'."""
    if n <= 0:
        return "0.0"
    return str((Decimal(k) * 100 / Decimal(n)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def lift1(k: int, n: int, base_k: int, base_n: int) -> str:
    """(k/n)/(base_k/base_n), 소수 1자리. 기준이 0 이면 ''."""
    if n <= 0 or base_k <= 0 or base_n <= 0:
        return ""
    v = (Decimal(k) / Decimal(n)) / (Decimal(base_k) / Decimal(base_n))
    return str(v.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _valid_entry(e: Any) -> bool:
    return (isinstance(e, dict) and isinstance(e.get("key"), str) and e["key"].startswith("21 CFR ")
            and isinstance(e.get("n"), int) and isinstance(e.get("k"), int)
            and e["n"] >= 1 and 0 <= e["k"] <= e["n"])


def validate(snap: Any) -> list[str]:
    """형식 검사. 비어 있으면 정상 — 로더·refresh 가 같이 쓴다."""
    if not isinstance(snap, dict) or snap.get("schema_version") != SCHEMA_VERSION:
        return ["schema_version"]
    errs: list[str] = []
    for f in ("as_of", "window_end"):
        if not _DATE_RE.match(str(snap.get(f) or "")):
            errs.append(f)
    b = snap.get("base")
    if (not isinstance(b, dict) or not isinstance(b.get("n"), int) or not isinstance(b.get("k"), int)
            or b["n"] < 1 or not 0 <= b["k"] <= b["n"]):
        errs.append("base")
    for axis in ("sections", "codes"):
        rows = snap.get(axis)
        if not isinstance(rows, list):
            errs.append(axis)
            continue
        for e in rows:
            if not _valid_entry(e):
                errs.append(f"{axis}:entry")
                break
    return errs


def load_snapshot(path: "Path | None" = None) -> "dict[str, Any] | None":
    """스냅샷. 없거나 깨졌거나 스키마·내용이 다르면 None(블록 생략, 빌드 계속).
    path 기본값은 호출 시점의 DATA_FILE(테스트가 모듈 상수를 바꿔 끼울 수 있게)."""
    path = DATA_FILE if path is None else path
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if validate(obj):
        return None
    return obj


def _row(e: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {"key": e["key"], "code": e["key"], "n": e["n"], "k": e["k"],
            "pct": pct1(e["k"], e["n"]), "lift": lift1(e["k"], e["n"], base["k"], base["n"]),
            "lo": e.get("lo"), "hi": e.get("hi")}


def clause_view(snapshot: "dict[str, Any] | None", section: str, *,
                top_n: int = SUB_TOP_N) -> "dict[str, Any] | None":
    """`211.84` 조항 페이지용 뷰. 그 섹션 자체 값(head)과 하위 조항 상위 N(subs; 비율 ↓, 표본 ↓, 코드).
    둘 다 없으면(데이터 없음·표본 30 미만) None → 템플릿이 아무것도 내지 않는다."""
    if not snapshot or not section or validate(snapshot):
        return None
    base = snapshot["base"]
    skey = f"21 CFR {section}"
    head = next((e for e in snapshot["sections"] if e["key"] == skey and e["n"] >= MIN_SAMPLE), None)
    subs = [e for e in snapshot["codes"]
            if e["n"] >= MIN_SAMPLE and e["key"] != skey
            and e["key"].startswith(skey) and e["key"][len(skey):len(skey) + 1] == "("]
    subs.sort(key=lambda e: (-(e["k"] / e["n"]), -e["n"], e["key"]))
    if head is None and not subs:
        return None
    return {
        "head": _row(head, base) if head else None,
        "subs": [_row(e, base) for e in subs[:top_n]],
        "more": max(0, len(subs) - top_n),
        "base_pct": pct1(base["k"], base["n"]),
        "base_n": base["n"],
        "window_end": snapshot["window_end"],
        "as_of": snapshot["as_of"],
        "source": snapshot.get("source") or "",
    }
