#!/usr/bin/env python3
"""[조항별 결과 통계] DB 표 `clause_outcome_stat`(180) → 커밋 스냅샷 `web/data/clause_outcome.json`.

계산은 DB 가 한다(`grm_refresh_clause_outcome()`, pg_cron 주 1회). 이 스크립트는 그 결과(표본 30건 이상인
조항만)를 service_role 로 읽어 조항 페이지 블록이 쓰는 스냅샷으로 내린다 — 계산을 REST 로 부르지 않는다.
렌더(web/clause_outcome_page.py)는 이 파일만 읽고, 없으면 블록이 조용히 꺼진다.

게이트(위반이면 파일을 건드리지 않고 exit 2): 0행 · 형식 위반 · 조항 수가 직전 파일보다 --max-drop-pct(기본 20%)
이상 감소. 내용이 같으면 쓰지 않고 exit 10. exit 0 = 썼다.

    SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... python clause_outcome_refresh.py
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials

sys.path.insert(0, str(Path(__file__).resolve().parent / "web"))
import clause_outcome_page as page  # noqa: E402

SCHEMA_VERSION = page.SCHEMA_VERSION
SOURCE = "FDA Data Dashboard - Inspections Citations; FDA warning letters"
DEFAULT_OUT = Path(__file__).resolve().parent / "web" / "data" / "clause_outcome.json"
TABLE = "clause_outcome_stat"
FIELDS = ("level", "clause_key", "n_insp", "n_wl", "wilson_lo", "wilson_hi", "base_n", "base_wl",
          "window_end", "observed_through", "refreshed_at")
PAGE_SIZE = 1000
DEFAULT_MAX_DROP_PCT = 20
EXIT_NO_CHANGE = 10


class SnapshotError(ValueError):
    """스냅샷을 만들 수 없는 입력."""


def fetch_rows(base_url: str, key: str, *, http: Any = None, page_size: int = PAGE_SIZE) -> list[dict[str, Any]]:
    """service_role 로 표본 충분(sufficient)한 행만 읽는다. 예외 본문은 출력하지 않는다(키 유출 방지)."""
    if http is None:
        import requests  # 지연 import — 테스트는 http 를 주입한다
        http = requests
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        r = http.get(f"{base_url}/rest/v1/{TABLE}",
                     params={"select": ",".join(FIELDS), "sufficient": "eq.true",
                             "order": "level.asc,clause_key.asc",
                             "limit": str(page_size), "offset": str(offset)},
                     headers=headers, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"{TABLE} read HTTP {r.status_code}")
        chunk = r.json()
        if not isinstance(chunk, list):
            raise RuntimeError(f"{TABLE} read: 배열이 아닌 응답")
        rows.extend(chunk)
        if len(chunk) < page_size:
            return rows
        offset += page_size


def _f(v: Any) -> "float | None":
    try:
        return None if v is None else round(float(v), 4)
    except (TypeError, ValueError):
        return None


def build_snapshot(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """표 행 → 스냅샷. 순수 함수(같은 입력이면 같은 바이트)."""
    rows = [r for r in rows if int(r.get("n_insp") or 0) >= page.MIN_SAMPLE]
    if not rows:
        raise SnapshotError("표본 충분한 행 0")
    first = rows[0]
    base = {"n": int(first["base_n"]), "k": int(first["base_wl"])}
    out: dict[str, list[dict[str, Any]]] = {"section": [], "code": []}
    for r in rows:
        if (int(r["base_n"]), int(r["base_wl"])) != (base["n"], base["k"]):
            raise SnapshotError("행마다 기준(base)이 다름 — 한 번의 계산이 아니다")
        lvl = r.get("level")
        if lvl not in out:
            raise SnapshotError(f"level: {lvl!r}")
        out[lvl].append({"key": str(r["clause_key"]), "n": int(r["n_insp"]), "k": int(r["n_wl"]),
                         "lo": _f(r.get("wilson_lo")), "hi": _f(r.get("wilson_hi"))})
    for v in out.values():
        v.sort(key=lambda e: e["key"])
    snap = {
        "schema_version": SCHEMA_VERSION, "source": SOURCE,
        "as_of": str(first["observed_through"])[:10], "window_end": str(first["window_end"])[:10],
        "base": base, "sections": out["section"], "codes": out["code"],
    }
    errs = page.validate(snap)
    if errs:
        raise SnapshotError(f"검증 실패 {errs[:5]}")
    return snap


def serialize(snap: dict[str, Any]) -> str:
    """머리 + 조항 하나 = 한 줄(주기 재생성의 diff 가 실제 변경분만 보이게)."""
    head = {k: v for k, v in snap.items() if k not in ("sections", "codes")}
    lines = [json.dumps(head, ensure_ascii=False)[:-1]]
    for axis in ("sections", "codes"):
        lines.append(f', "{axis}": [')
        rows = snap[axis]
        for i, e in enumerate(rows):
            lines.append(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + ("," if i < len(rows) - 1 else ""))
        lines.append("]")
    lines.append("}")
    return "\n".join(lines) + "\n"


def guard(old: "dict[str, Any] | None", new: dict[str, Any], *,
          max_drop_pct: int = DEFAULT_MAX_DROP_PCT) -> "str | None":
    """쓰면 안 되는 이유(문장) 또는 None. 변경 없음은 'unchanged'."""
    errs = page.validate(new)
    if errs:
        return f"검증 실패 {errs[:5]}"
    if old and old.get("schema_version") == SCHEMA_VERSION:
        if all(old.get(k) == new.get(k) for k in ("base", "sections", "codes", "window_end")):
            return "unchanged"
        before = len(old.get("sections") or []) + len(old.get("codes") or [])
        after = len(new["sections"]) + len(new["codes"])
        if before and (before - after) * 100 >= before * max_drop_pct:
            return f"조항 {before} → {after} (감소 {max_drop_pct}% 이상)"
    return None


def _load_old(path: Path) -> "dict[str, Any] | None":
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None


def main(argv: "list[str] | None" = None, *,
         fetch: "Callable[[str, str], list[dict[str, Any]]] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="조항별 결과 통계 공개 스냅샷 재생성")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--max-drop-pct", type=int, default=DEFAULT_MAX_DROP_PCT)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    creds = resolve_supabase_service_credentials(args)
    if creds is None:
        print("SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 필요합니다.", file=sys.stderr)
        return 2
    base = normalize_supabase_url(creds[0]) or ""
    try:
        rows = (fetch or fetch_rows)(base, creds[1])
        snap = build_snapshot(rows)
    except (RuntimeError, SnapshotError, KeyError, ValueError) as exc:
        print(f"스냅샷 실패(파일 무변경): {exc}", file=sys.stderr)
        return 2
    print(f"조항 {len(snap['sections'])}섹션 · {len(snap['codes'])}코드 (기준 {snap['as_of']}, 창 끝 {snap['window_end']})")
    reason = guard(_load_old(args.out), snap, max_drop_pct=args.max_drop_pct)
    if reason == "unchanged":
        print("변경 없음 — 쓰지 않습니다.")
        return EXIT_NO_CHANGE
    if reason:
        print(f"게이트 위반(파일 무변경): {reason}", file=sys.stderr)
        return 2
    if args.dry_run:
        print("dry-run — 쓰지 않습니다.")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(serialize(snap), encoding="utf-8", newline="\n")
    print(f"기록: {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
