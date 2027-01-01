#!/usr/bin/env python3
"""[483 구체 내용 · 2026-11-10] translations/detail_outbox/*.json → findings.detail_text·detail_text_ko PATCH.

지식 그래프 방향 전환 1단계. 483 관찰의 상세 원문(raw_signals fda_483_observations[].detail)과
구독 경로로 만든 국문을 findings 의 두 칸(migration 140)에 **한 PATCH 로 함께** 쓴다.

왜 기존 outbox(translations/outbox · findings_translate_apply_service.py)를 쓰지 않나:
  그 경로는 finding_text_ko 를 쓰는 일일 번역·WL 복원이 함께 쓰는 길이다. 상세는 칸이 다르고
  양이 많아(관찰 1만여 건) 한 길에 섞으면 그쪽 실행 시간(10분 제한)과 검증 규칙을 흔든다.

항목 모양(배열의 각 원소):
  {"finding_id", "finding_text_md5", "detail_text", "detail_text_ko"}
  - finding_text_md5 = 배치를 만들 때의 findings.finding_text md5. 라이브 표제가 바뀌었으면
    (재추출·복원) 그 관찰과의 대응이 깨졌을 수 있으므로 쓰지 않는다(matched_zero).
  - detail_text·detail_text_ko 는 둘 다 비어 있지 않아야 한다(반쪽 행을 만들지 않는다).
  - expected_detail_ko_md5(선택) = 배치를 만들 때의 라이브 detail_text_ko md5. 있으면 지금 국문이 그대로일
    때만 쓰고, 다르면 건너뛰고 ko_changed 로 보고한다. 칸이 없으면 검사하지 않는다.

멱등: 같은 배치를 다시 적용하면 라이브가 이미 같은 값인 항목은 PATCH 하지 않는다(unchanged, 2026-11-20).
[2027-01-02 전체 재적용] `--files` 없이 폴더 전체를 돌리면(수동 실행) 옛 묶음이 새 값·가린 값을 덮을 수 있다. 그래서
전체 재적용은 글마다 하나만 본다(`plan_newest`):
  1. 쓸 항목 = 가장 늦게 들어온 값. "들어온 때"는 main 의 첫 부모 기록에서 그 값이 파일에 새로 적힌 커밋 시각이다
     (파일 이름 순서가 아니고, 파일을 고쳐도 안 바뀐 항목은 새것이 되지 않는다). 같은 커밋 안에서는
     expected_detail_ko_md5 로 이어진 뒤쪽, 그다음 파일 이름 순.
  2. 라이브 칸이 비었거나, 라이브 값이 그 글의 이전 값(묶음 기록에 있는 값)일 때만 쓴다. 그 밖의 값은 더 새 결과로
     보고 두며 newer_live 로 센다.
  3. detail_edit 이 비운 글, 쓸 값이 detail_edit 이 가리기 전 값인 글은 읽지도 쓰지도 않는다(held_by_edit).
`--files`(병합 때 자동 실행)는 예전과 같다. git 쓰기 없음.
exit code: 자격증명/URL 오류 또는 항목 오류(errored·invalid·ko_changed>0) → 1, 그 외 0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from findings_translate_apply_service import _send_findings_request
from grm_cli import normalize_supabase_url as _normalize_base_url
import ko_source_check
from grm_cli import resolve_supabase_service_credentials as _resolve_credentials

DEFAULT_OUTBOX_DIR = "translations/detail_outbox"
ITEM_KEYS = ("finding_id", "finding_text_md5", "detail_text", "detail_text_ko")
# GET 투영: 표제 대조용 finding_text + 같은 값이면 PATCH 를 건너뛰기 위한 두 칸(2026-11-20).
GET_SELECT = "finding_text,detail_text,detail_text_ko"
# 응답만 늦고 저장은 됐을 수 있는 오류. 이때는 다시 읽어 확인한다(2026-12-25, 139건 중 1건이 저장되고도 실패로 남음).
TIMEOUT_ERRORS = ("timeout", "http_504")
RECHECK_WAIT_SECONDS = 5
_MD5_RE = re.compile(r"[0-9a-f]{32}")
_HANGUL_RE = re.compile(r"[가-힣]")


def md5_text(text: str) -> str:
    """Postgres md5(text) 와 같은 값(UTF-8 바이트의 md5 hex)."""
    return hashlib.md5(str(text).encode("utf-8")).hexdigest()


def validate_item(item: Any) -> str:
    """형식 오류 사유(없으면 ""). 순수 함수 — 요청 전에 거른다."""
    if not isinstance(item, dict) or not all(k in item for k in ITEM_KEYS):
        return "missing_keys"
    if not str(item["finding_id"]).strip():
        return "empty_finding_id"
    if not _MD5_RE.fullmatch(str(item["finding_text_md5"])):
        return "invalid_md5"
    if "expected_detail_ko_md5" in item:
        expected = item["expected_detail_ko_md5"]
        if not (isinstance(expected, str) and _MD5_RE.fullmatch(expected)):
            return "invalid_expected_detail_ko_md5"
    if not str(item["detail_text"]).strip() or not str(item["detail_text_ko"]).strip():
        return "empty_detail"
    if not _HANGUL_RE.search(str(item["detail_text_ko"])):
        return "ko_has_no_hangul"
    return ""


def load_items(paths: list[Path]) -> tuple[list[dict[str, Any]], list[str]]:
    items: list[dict[str, Any]] = []
    errors: list[str] = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{path.name}: {type(exc).__name__}")
            continue
        if not isinstance(data, list):
            errors.append(f"{path.name}: root_not_a_list")
            continue
        items.extend(x for x in data if isinstance(x, dict))
    return items, errors


Sender = Callable[..., tuple[int, list[dict[str, Any]] | None, str]]


def _recheck_after_timeout(base: str, key: str, item: dict[str, Any], before: dict[str, Any],
                           body: dict[str, str], *, send: Sender) -> tuple[bool, str]:
    """PATCH 시간 초과 뒤 그 행을 다시 읽는다. (이미 저장됨, 오류 사유) — 둘 다 비면 한 번 더 보내도 된다."""
    time.sleep(RECHECK_WAIT_SECONDS)
    _s, rows, err = send("get", base, key,
                         params={"finding_id": f"eq.{item['finding_id']}", "select": GET_SELECT})
    if err:
        return False, f"recheck GET {err}"
    if len(rows or []) != 1 or md5_text(str(rows[0].get("finding_text") or "")) != item["finding_text_md5"]:
        return False, "recheck heading_changed_or_missing"
    now = {k: str(rows[0].get(k) or "") for k in body}
    if now == body:
        return True, ""
    if now != {k: str(before.get(k) or "") for k in body}:   # 그 사이 다른 쪽이 고쳤다 — 덮어쓰지 않는다
        return False, "recheck value_changed"
    return False, ""


Value = tuple[str, str, str]          # (finding_id, detail_text, detail_text_ko)
History = dict[Value, int]            # 값 → 가장 늦게 새로 적힌 커밋 시각


def _value(item: dict[str, Any]) -> Value:
    return (str(item.get("finding_id")), str(item.get("detail_text")), str(item.get("detail_text_ko")))


def git_history(outbox_dir: str) -> History:
    """main 첫 부모 기록에서 값마다 새로 적힌 시각. 얕은 체크아웃이면 순서를 알 수 없어 멈춘다."""
    def git(*args: str, data: bytes | None = None) -> bytes:
        return subprocess.run(["git", *args], input=data, capture_output=True, check=True).stdout

    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise RuntimeError("shallow checkout — 전체 재적용은 전체 기록(fetch-depth: 0)이 필요하다")
    log = git("log", "--first-parent", "--diff-merges=first-parent", "--reverse", "--raw", "--no-abbrev",
              "--no-renames", "--format=C %ct", "--", outbox_dir).decode("utf-8", "replace")
    changes: list[tuple[int, str, str]] = []
    when = 0
    for line in log.splitlines():
        if line.startswith("C "):
            when = int(line[2:])
        elif line.startswith(":"):
            cols = line.split("\t")[0].split()
            if line.endswith(".json") and cols[4] != "D":
                changes.append((when, cols[2], cols[3]))
    wanted = sorted({sha for _, a, b in changes for sha in (a, b) if sha.strip("0")})
    out = git("cat-file", "--batch", data="".join(f"{s}\n" for s in wanted).encode())
    blobs: dict[str, set[Value]] = {}
    pos = 0
    for sha in wanted:
        end = out.index(b"\n", pos)
        size = int(out[pos:end].split()[2])
        try:
            data = json.loads(out[end + 1:end + 1 + size].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = []
        blobs[sha] = {_value(x) for x in data if isinstance(x, dict)} if isinstance(data, list) else set()
        pos = end + 1 + size + 1
    history: History = {}
    for when, old, new in changes:
        for value in blobs.get(new, set()) - blobs.get(old, set()):
            history[value] = max(when, history.get(value, 0))
    return history


def edit_guards(edit_items: list[dict[str, Any]]) -> tuple[set[str], set[tuple[str, str, str]]]:
    """detail_edit 항목 → (비운 글, (글, 칸, 가리기 전 지문))."""
    cleared = {str(x.get("finding_id")) for x in edit_items if x.get("op") == "clear_detail"}
    masked = {(str(x.get("finding_id")), col, str(x.get(old)))
              for x in edit_items if x.get("op") == "mask_names"
              for col, spans, old in (("detail_text", "spans", "old_detail_md5"),
                                      ("detail_text_ko", "spans_ko", "old_detail_ko_md5")) if x.get(spans)}
    return cleared, masked


def plan_newest(items: list[dict[str, Any]], history: History
                ) -> list[tuple[dict[str, Any], set[tuple[str, str]]]]:
    """글마다 (가장 새 항목, 라이브에 있어도 덮어도 되는 이전 값들). items 는 파일 이름 순."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(str(item["finding_id"]), []).append(item)
    older: dict[str, set[tuple[str, str]]] = {}
    for fid, en, ko in history:
        older.setdefault(fid, set()).add((en, ko))
    plans = []
    for fid, group in groups.items():
        replaced = {x.get("expected_detail_ko_md5") for x in group}

        def rank(pair: tuple[int, dict[str, Any]]) -> tuple[float, bool, int]:
            at, item = pair
            return (history.get(_value(item), float("inf")),
                    md5_text(str(item["detail_text_ko"])) not in replaced, at)

        newest = max(enumerate(group), key=rank)[1]
        known = older.get(fid, set()) | {_value(x)[1:] for x in group}
        plans.append((newest, known - {_value(newest)[1:]}))
    return plans


def apply_item(base: str, key: str, item: dict[str, Any], *, send: Sender = _send_findings_request,
               older: set[tuple[str, str]] | None = None) -> tuple[str, str]:
    """(outcome, detail) — outcome ∈ succeeded·matched_zero·unchanged·newer_live·ko_changed·ko_held·errored.

    older 가 있으면 전체 재적용이다: 라이브가 비었거나 older 안의 값일 때만 쓴다."""
    fid = str(item["finding_id"])
    _s, rows, err = send("get", base, key, params={"finding_id": f"eq.{fid}", "select": GET_SELECT})
    if err:
        return "errored", f"{fid}: GET {err}"
    live = [r for r in (rows or []) if md5_text(str(r.get("finding_text") or "")) == item["finding_text_md5"]]
    if not live:
        return "matched_zero", ""
    body = {"detail_text": str(item["detail_text"]), "detail_text_ko": str(item["detail_text_ko"])}
    # [DB 용량 3단계 · 2026-11-20] 라이브가 이미 같은 값이면 PATCH 를 보내지 않는다. 수동 전체 재적용(약 1만 건)과
    # 수정된 배치 파일 재적용이 detail_text(TOAST 큰 칸)를 같은 값으로 통째로 다시 써 findings 빈자리를 키웠다(11-11 6회).
    if all(k in live[0] for k in body) and all(str(live[0].get(k) or "") == v for k, v in body.items()):
        return "unchanged", ""
    # [국문 대조 · 2026-12-25] 표제 적용기의 expected_ko_md5 와 같은 규칙. 이미 새 값인 행은 위에서 unchanged 로
    # 끝나므로 재실행·시간 초과 뒤 재시도에서 헛경보가 없다.
    if older is not None:
        now = (str(live[0].get("detail_text") or ""), str(live[0].get("detail_text_ko") or ""))
        prepared_on_live = item.get("expected_detail_ko_md5") == md5_text(now[1])   # 이 라이브를 보고 만든 고침
        if now != ("", "") and now not in older and not prepared_on_live:
            return "newer_live", ""
    elif "expected_detail_ko_md5" in item:
        live_md5 = md5_text(str(live[0].get("detail_text_ko") or ""))
        if live_md5 != item["expected_detail_ko_md5"]:
            return "ko_changed", (f"{fid}: live detail_text_ko changed since the batch was prepared "
                                  f"(expected md5 {item['expected_detail_ko_md5']}, live {live_md5}) — not written")
    # [원문 대조 · 2027-01-01] 용어·부정문·괄호 영어. 숫자는 판독본에 양식 번호가 섞여 findings_detail_qa 가 따로 본다.
    found = ko_source_check.held(body["detail_text"], body["detail_text_ko"], numbers=False,
                                 live_ko=str(live[0].get("detail_text_ko") or ""), ok=item.get(ko_source_check.OK_KEY))
    if found:
        return "ko_held", f"{fid}: {ko_source_check.HELD_REASON} {ko_source_check.reason_text(found)} — not written"
    _s, prows, perr = send("patch", base, key, params={"finding_id": f"eq.{fid}"}, json_body=body)
    if perr in TIMEOUT_ERRORS:
        saved, why = _recheck_after_timeout(base, key, item, live[0], body, send=send)
        if saved:
            return "succeeded", ""
        if why:
            return "errored", f"{fid}: PATCH {perr}, {why}"
        _s, prows, perr = send("patch", base, key, params={"finding_id": f"eq.{fid}"}, json_body=body)
    if perr:
        return "errored", f"{fid}: PATCH {perr}"
    n = len(prows or [])
    if n == 1:
        return "succeeded", ""
    if n == 0:
        return "matched_zero", ""
    return "errored", f"{fid}: PATCH matched {n} rows"


def run(paths: list[Path], base: str, key: str, *, dry_run: bool = False,
        send: Sender = _send_findings_request, history: History | None = None,
        edit_items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    items, errors = load_items(paths)
    report: dict[str, Any] = {"mode": "dry_run" if dry_run else "apply", "files": [p.name for p in paths],
                              "items_total": len(items), "invalid": 0, "succeeded": 0,
                              "matched_zero": 0, "unchanged": 0, "ko_changed": 0, "ko_held": 0, "errored": 0, "errors": errors}
    valid: list[dict[str, Any]] = []
    for item in items:
        why = validate_item(item)
        if why:
            report["invalid"] += 1
            report["errors"].append(f"{item.get('finding_id', '?')}: {why}")
            continue
        valid.append(item)
    plans: list[tuple[dict[str, Any], set[tuple[str, str]] | None]] = [(x, None) for x in valid]
    if history is not None:
        cleared, masked = edit_guards(edit_items or [])
        plans = []
        report.update(newer_live=0, held_by_edit=0)
        for item, older in plan_newest(valid, history):
            fid = str(item["finding_id"])
            if fid in cleared or any((fid, c, md5_text(str(item[c]))) in masked
                                     for c in ("detail_text", "detail_text_ko")):
                report["held_by_edit"] += 1
            else:
                plans.append((item, older))
        report["superseded"] = len(valid) - len({str(x["finding_id"]) for x in valid})
    for item, older in ([] if dry_run else plans):
        outcome, detail = apply_item(base, key, item, send=send, older=older)
        report[outcome] += 1
        if detail:
            report["errors"].append(detail)
    report["errors"] = report["errors"][:200]
    return report


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="483 상세 원문·국문 → findings.detail_text·detail_text_ko PATCH.")
    p.add_argument("--outbox-dir", default=DEFAULT_OUTBOX_DIR)
    p.add_argument("--files", nargs="*", default=None,
                   help="이 파일들만(워크플로가 이번 push 로 바뀐 배치만 넘긴다). 없으면 폴더 전체.")
    p.add_argument("--edit-dir", default="translations/detail_edit", help="전체 재적용 때 건드리지 않을 글")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--output", help="리포트 JSON 경로")
    p.add_argument("--supabase-url")
    p.add_argument("--service-role-key")
    args = p.parse_args(argv)
    if args.files is not None:
        paths = [Path(f) for f in args.files if f.endswith(".json") and Path(f).is_file()]
    else:
        paths = sorted(Path(args.outbox_dir).glob("*.json"))
    creds = _resolve_credentials(args)
    if creds is None:
        print("findings_detail_apply: Supabase 자격 증명 필요", file=sys.stderr)
        return 1
    base = _normalize_base_url(creds[0])
    if base is None:
        print("findings_detail_apply: SUPABASE_URL must start with https://", file=sys.stderr)
        return 1
    history, edit_items = None, []
    if args.files is None:
        edit_items, edit_errors = load_items(sorted(Path(args.edit_dir).glob("*.json")))
        if edit_errors:                      # 가린 목록을 못 읽은 채 전체를 다시 쓰지 않는다
            print(f"findings_detail_apply: detail_edit 읽기 실패 {edit_errors}", file=sys.stderr)
            return 1
        history = git_history(args.outbox_dir)
    report = run(paths, base, creds[1], dry_run=args.dry_run, history=history, edit_items=edit_items)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    print(payload)
    if args.output:
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
    return 1 if (report["errored"] or report["invalid"] or report["ko_changed"] or report.get("ko_held")) else 0


if __name__ == "__main__":
    raise SystemExit(main())
