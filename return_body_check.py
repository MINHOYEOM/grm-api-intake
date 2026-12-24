"""반납 직전 본문 대조 — `본문 통과` 뒤에 본문이 바뀐 호를 막는다(2026-12-23, 12-28 호부터).

기준 = 그 가지에서 `copyedit.json` 이 마지막으로 `본문 통과` 가 된 커밋의 본문 세 파일(delta·deep_delta·scaffold).
따로 적어 두는 값이 없으므로 교열 지시문이 바뀌지 않고, 회신 칸 파일(`reply*.json`)은 대조하지 않는다.
쓰는 곳: `reply_stage.py finish`(반납 전)와 `delta_bridge.py`(가져가기 전 — 반납 도구를 거치지 않은 것도 잡는다).
`본문 통과` 기록이 없는 가지(옛 흐름·백업)는 대조할 기준이 없으므로 종전대로 둔다.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

BODY_PASSED = "본문 통과"
FILES = ("delta.json", "deep_delta.json", "scaffold.json")
_MISSING = object()


class HistoryError(RuntimeError):
    """git 기록을 읽지 못함 — '기록이 없음'과 다르다."""


def _git(cwd: "str | Path", *args: str) -> "bytes | None":
    try:
        r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as e:
        raise HistoryError(str(e)) from e
    return r.stdout if r.returncode == 0 else None


def _passed_commit(cwd: "str | Path", ref: str, folder: str) -> str:
    out = _git(cwd, "log", "--format=%H", ref, "--", f"{folder}/copyedit.json")
    if out is None:
        raise HistoryError(f"{ref} 의 기록을 읽지 못함")
    for sha in out.decode("ascii").split():
        blob = _git(cwd, "show", f"{sha}:{folder}/copyedit.json")
        try:
            status = json.loads(blob.decode("utf-8")).get("status") if blob else None
        except (ValueError, AttributeError):
            continue
        if status == BODY_PASSED:
            return sha
    return ""


def baseline(cwd: "str | Path", ref: str, folder: str) -> "tuple[str, dict[str, str | None]]":
    """(`본문 통과` 커밋, 그때의 본문 파일). 기록이 없으면 ("", {}). 읽지 못하면 HistoryError."""
    sha = _passed_commit(cwd, ref, folder)
    where = _git(cwd, "rev-parse", "--git-path", "shallow")
    edge = Path(cwd) / where.decode("utf-8").strip() if where else None
    if edge and edge.is_file() and (not sha or sha in edge.read_text(encoding="ascii").split()):
        # 얕은 사본의 끝 커밋은 모든 파일을 '방금 넣은 것'으로 보여 기준이 될 수 없다.
        raise HistoryError("가지의 기록이 잘려 있음")
    if not sha:
        return "", {}
    files: "dict[str, str | None]" = {}
    for name in FILES:
        blob = _git(cwd, "show", f"{sha}:{folder}/{name}")
        files[name] = None if blob is None else blob.decode("utf-8")
    return sha, files


def _slots(old: Any, new: Any, path: str = "") -> list[str]:
    """달라진 칸 이름. 영문 묶음(`en`)과 심층 묶음은 한 단계 더 들어간다."""
    if type(old) is type(new) and old == new:
        return []
    if isinstance(old, dict) and isinstance(new, dict) and path.count(".") < 1:
        out: list[str] = []
        for k in [*old, *(k for k in new if k not in old)]:
            out += _slots(old.get(k, _MISSING), new.get(k, _MISSING), f"{path}.{k}" if path else str(k))
        return out
    return [path or "(전체)"]


def _cards(name: str, doc: dict[str, Any]) -> "tuple[dict[str, Any], dict[str, Any]]":
    """(카드별 내용 — 순서 그대로, 그 밖의 칸)."""
    if name == "deep_delta.json":
        return doc, {}
    cards = doc.get("cards")
    rest = {k: v for k, v in doc.items() if k != "cards"}
    if isinstance(cards, dict):
        return cards, rest
    if isinstance(cards, list):
        return {str(c.get("id") if isinstance(c, dict) else i): c for i, c in enumerate(cards)}, {**rest, "카드 줄 수": len(cards)}
    return {}, doc


def _names(*texts: "str | None") -> dict[str, str]:
    for text in texts:
        try:
            return {str(c["id"]): str(c.get("headline_target") or "") for c in json.loads(text or "")["cards"]}
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return {}


def changes(old: "dict[str, str | None]", new: "dict[str, str | None]") -> list[str]:
    """카드 하나에 한 줄. 줄바꿈·들여쓰기만 다른 것은 같은 것으로 본다."""
    names = _names(old.get("scaffold.json"), new.get("scaffold.json"))
    out: list[str] = []
    for name in FILES:
        a, b = old.get(name), new.get(name)
        if a is None or b is None:
            if (a is None) != (b is None):
                out.append(f"{name}: " + ("`본문 통과` 때 없던 파일" if a is None else "파일이 없어짐"))
            continue
        try:
            da, db = json.loads(a), json.loads(b)
        except ValueError:
            if a != b:
                out.append(f"{name}: JSON 으로 읽을 수 없음")
            continue
        if not (isinstance(da, dict) and isinstance(db, dict)):
            if da != db:
                out.append(f"{name}: 모양이 다름")
            continue
        (ca, ra), (cb, rb) = _cards(name, da), _cards(name, db)

        def label(cid: str) -> str:
            return f"{name} · {names[cid]} (`{cid}`)" if names.get(cid) else f"{name} · `{cid}`"
        for cid in ca:
            if cid not in cb:
                out.append(f"{label(cid)}: 카드가 없어짐")
            elif slots := _slots(ca[cid], cb[cid]):
                out.append(f"{label(cid)}: {', '.join(slots)}")
        out += [f"{label(cid)}: 카드가 늘어남" for cid in cb if cid not in ca]
        if [c for c in ca if c in cb] != [c for c in cb if c in ca]:
            out.append(f"{name}: 카드 순서")
        if rest := _slots(ra, rb):
            out.append(f"{name}: {', '.join(rest)}")
    return out


def short(lines: list[str], limit: int = 20) -> list[str]:
    return lines if len(lines) <= limit else [*lines[:limit], f"그 밖에 {len(lines) - limit}줄"]
