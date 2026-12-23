#!/usr/bin/env python3
"""회신 칸 단계 — 본문 교열을 통과한 호에 회사 회신·FDA 판단을 채운 뒤 한 번에 반납한다.

    python company/editorial/reply_stage.py prepare company/run/<D> --by 이름   # 기자: 할 일 표 + 영문 초안 reply.json
    python company/editorial/reply_stage.py check   company/run/<D>             # 기자·교열: reply.json 검사(쓰지 않음)
    python company/editorial/reply_stage.py letter  company/run/<D> <카드>      # 저장된 서한 본문(FDA 사이트가 막힐 때)
    python company/editorial/reply_stage.py finish  company/run/<D> [--last]    # 교열: copyedit.json 을 `완료` 로
    python company/editorial/reply_stage.py publish <D> --brief 발행본 --branch 브랜치 --lines 파일   # 발행 조립 워크플로

순서: 본문 교열이 `copyedit.json` 을 `본문 통과` 로 올린다 → 회신 칸 기자 `reply.json` → 교열 `reply_check.json` → `finish`.
브릿지는 `완료` 만 가져간다. 이 단계가 돌지 않아 `본문 통과` 에 머문 호는 종합상황실 14:15 확인이 이슈로 알리고 티로 대장이 정한다.

`finish` exit: 0=반납해도 된다(copyedit.json 을 고쳐 썼다) · 3=재작업이 필요하다(아무것도 안 바꿈) · 2=본문이 통과하지 않음.
`--last` 는 남은 카드를 비우고 까닭과 함께 끝낸다. 빈 카드와 까닭은 발행 PR 과 이슈에 나온다.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "web"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import firm_aftermath  # noqa: E402
import reply_candidates  # noqa: E402
import reply_cards  # noqa: E402

BODY_PASSED = "본문 통과"
LETTERS = "reply_letters.json"        # 이번 호가 옮길 경고서한 본문 — 공개 지적을 DB 에서 직접 읽은 것(reply_letters.py)
AFTERMATH = "firm_aftermath.json"     # 그날 아침 만든 '그 뒤' 자료(있으면 저장소 것 대신 쓴다)


def _today() -> str:
    return f"{datetime.now(timezone(timedelta(hours=9))):%Y-%m-%d}"


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _issue(folder: Path) -> str:
    """호 날짜 — 폴더 이름이 날짜가 아니면(리허설) 스캐폴드의 날짜."""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", folder.name):
        return folder.name
    return str(_read(folder / "scaffold.json")["brief"]["run_date_kst"])


def assemble(folder: Path) -> dict[str, Any]:
    """발행 때와 같은 코드로 조립한 이번 호. 실행 폴더의 파일은 고치지 않는다."""
    out = ROOT / "_scaffold" / "brief_reply.json"
    out.parent.mkdir(exist_ok=True)
    cmd = [sys.executable, "-X", "utf8", str(ROOT / "assemble_publish_brief.py"), "--scaffold", str(folder / "scaffold.json"),
           "--delta", str(folder / "delta.json"), "--out", str(out)]
    if (folder / "deep_delta.json").is_file():
        cmd += ["--deep", str(folder / "deep_delta.json")]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"조립 실패: {(r.stderr or r.stdout).strip()[-400:]}")
    return _read(out)


def materials(folder: "Path | None", letters: "dict[str, Any] | None" = None) -> dict[str, Any]:
    docs, pool, after = reply_cards._live()
    if folder and (folder / AFTERMATH).is_file():
        after = firm_aftermath.load_checked(folder / AFTERMATH)
    if folder and (folder / LETTERS).is_file():
        letters = _read(folder / LETTERS)
    return {"docs": reply_cards.merge_letters(docs, letters), "base": docs, "letters": letters, "pool": pool, "after": after, "edges": reply_candidates._json("findings_clauses.json")["by_document"]}


def todo(brief: dict[str, Any], data: dict[str, Any], m: dict[str, Any], issue: str) -> list[tuple[str, str, str]]:
    return reply_candidates.todo(brief, m["docs"]["documents"], m["edges"], data, m["after"], issue)


def settle(raw: "bytes | None", check: "dict[str, Any] | None", brief: dict[str, Any], data: dict[str, Any],
           m: dict[str, Any], issue: str) -> dict[str, Any]:
    """교열이 통과시킨 카드를 `data` 에 넣고 남은 카드를 까닭과 함께 센다."""
    why: dict[str, str] = {}
    before = {(k, e["card_id"]) for k in ("wl", "fda483", "own", "none") for e in data.get(k) or [] if e["issue"] == issue}
    general = ""
    if raw is None:
        general = "기자 결과 없음"
    elif check is None:
        general = "교열 결과 없음"
    else:
        try:
            draft = json.loads(raw.decode("utf-8"))
            if draft.get("issue") != issue:
                raise ValueError(f"reply.json 의 호가 {issue} 가 아님")
            # 앞서 넣은 카드(재발행)는 다시 넣지 않는다.
            _, left = reply_cards.land(raw, check, data, brief, m["docs"], m["pool"], m["after"], _today())
            for line in left:
                cid = line.split(" ", 1)[0]
                if not any(cid == c for _, c in before):
                    why[cid] = line.split(": ", 1)[-1]
        except (ValueError, KeyError, TypeError, AttributeError) as ex:
            general = f"회신 자료를 쓸 수 없음: {ex}"
    rows = todo(brief, data, m, issue)
    names = {c["id"]: str(c.get("headline_target") or "") for c in brief.get("cards") or []}
    lost = reply_candidates.NOT_FOUND
    blank = []
    for c, n, w in rows:
        reason = why.pop(c, "") or general
        if w.startswith(lost):        # '회신 없음'으로 읽히지 않게 이 까닭을 먼저 적는다
            reason = w.split(" — ")[0] + ("" if m.get("letters") else "(이번 호 서한 자료를 DB 에서 읽지 못함)") + (f" / {reason}" if reason else "")
        blank.append({"card_id": c, "firm": n, "reason": reason or f"쓰지 않음({w})"})
    blank.sort(key=lambda b: not b["reason"].startswith(lost))
    blank += [{"card_id": c, "firm": names.get(c, ""), "reason": w} for c, w in why.items()]
    after = [(k, e) for k in ("wl", "fda483", "own", "none") for e in data.get(k) or [] if e["issue"] == issue]
    saved = [names.get(e["card_id"], "") for k, e in after if k in ("wl", "own") and (e.get("checked") or {}).get("against") == reply_cards.AGAINST[1]]
    return {"filled": sum(k != "none" for k, _ in after), "blank": blank, "saved_text": saved,
            "none": [{"card_id": e["card_id"], "firm": names.get(e["card_id"], ""), "reason": e["reason"]}
                     for k, e in after if k == "none"]}


def lines(res: dict[str, Any]) -> str:
    out = [f"회신 칸: 채운 카드 {res['filled']}장 · 못 채운 카드 {len(res['blank'])}장 · 실을 것이 없는 카드 {len(res['none'])}장"]
    out += [f"- 못 채움 · {b['firm']} (`{b['card_id']}`): {' '.join(str(b['reason']).split())}" for b in res["blank"]]
    out += [f"- 실을 것 없음 · {b['firm']} (`{b['card_id']}`): {' '.join(str(b['reason']).split())}" for b in res["none"]]
    if res.get("saved_text"):
        out.append("- FDA 사이트가 열리지 않아 저장된 본문과 대조한 카드: " + ", ".join(res["saved_text"]))
    return "\n".join(out) + "\n"


def _case(data: dict[str, Any], case: str) -> str:
    c = (data.get("cases") or {}).get(case, {})
    return (f"{c.get('observation_en')}\n      문제: {c.get('problem_ko')} / 회신: {c.get('response_ko')}"
            f" / 판단: {c.get('judgment_ko')}")


def prepare(folder: Path, by: str) -> int:
    ce = _read(folder / "copyedit.json")
    if ce.get("status") != BODY_PASSED:
        print(f"보류: 본문이 아직 통과하지 않음(copyedit.json status={ce.get('status')})")
        return 2
    issue, brief, m, data = _issue(folder), assemble(folder), materials(folder), reply_cards.load()
    rows = todo(brief, data, m, issue)
    print(f"할 일 {len(rows)}장" + ("" if m["letters"] else f" · {LETTERS} 없음 — 지적 3건 미만 서한은 못 찾은 것으로 나온다"))
    urls = {c["id"]: (c.get("sources") or {}).get("official_url") or "" for c in brief["cards"]}
    for cid, firm, what in rows:
        own = [w["url"] for w in ((m["after"].get("cards") or {}).get(cid) or {}).get("letters") or []]
        print(f"- {cid} · {firm} · {what} · {' '.join(own) or urls.get(cid, '')}")
    for r in reply_candidates.candidates(brief, m["docs"]["documents"], m["edges"], data):
        if r[3].startswith("대조한 사례") and any(r[0] == x[0] for x in rows):
            print(f"  사례 후보 {r[0]} · {r[2]} · {r[3]}")
            no = r[2].split(" ")[1]
            for o in next(((c.get("deterministic_detail") or {}).get("observations") or [] for c in brief["cards"] if c["id"] == r[0]), []):
                if str(o.get("number")) == no:
                    print(f"    관찰 {no}: {' '.join(str(o.get(k) or '') for k in ('deficiency', 'detail'))}")
            for case in re.findall(r"\(([0-9a-f]{12}-[0-9a-z]+)\)", r[3]):
                print(f"    사례 {case}: {_case(data, case)}")
    path = folder / "reply.json"
    if path.exists():
        print("reply.json 이 이미 있어 초안을 새로 쓰지 않았다")
        return 0
    draft = {"issue": issue, "by": by, **reply_candidates.draft(brief, m["docs"]["documents"], data, m["after"], issue),
             "fda483": [], "none": []}
    path.write_text(json.dumps(draft, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"초안: {path.as_posix()} — 경고서한 {len(draft['wl'])}장 · 483 {len(draft['own'])}장")
    return 0


def check(folder: Path) -> int:
    raw = (folder / "reply.json").read_bytes()
    draft, m, brief = json.loads(raw.decode("utf-8")), materials(folder), assemble(folder)
    bad = {k: v for k, v in reply_cards.draft_problems(draft, reply_cards.load(), brief, m["docs"], m["pool"],
                                                       m["after"]).items() if v}
    for (kind, cid), errs in bad.items():
        print(f"{cid} ({kind}): " + " / ".join(errs))
    by_id = {c["id"]: c for c in brief["cards"]}
    for kind, e in reply_cards._flat(draft):
        c = by_id.get(str(e.get("card_id"))) or {}
        letters = ((m["after"].get("cards") or {}).get(c.get("id")) or {}).get("letters") or []
        url = [w["url"] for w in letters] if kind == "own" and letters else [(c.get("sources") or {}).get("official_url")]
        print(f"- {kind} · {e.get('card_id')} · {c.get('headline_target') or ''} · " + " ".join(str(u) for u in url))
        if kind == "fda483":
            for o in (c.get("deterministic_detail") or {}).get("observations") or []:
                if str(o.get("number")) == str(e.get("observation")):
                    print(f"  관찰 {o['number']}: {' '.join(str(o.get(k) or '') for k in ('deficiency', 'detail'))}")
            print(f"  사례 {e.get('case')}: {_case(reply_cards.load(), str(e.get('case')))}")
        if kind == "wl":
            print(f"  시사점(drop 과 견줄 글): {c.get('implication')}\n  {(c.get('en') or {}).get('implication')}")
    have = {str(e.get("card_id")) for _, e in reply_cards._flat(draft)}
    for cid, firm, what in todo(brief, reply_cards.load(), m, _issue(folder)):
        if cid not in have:
            print(f"빠진 카드 {cid} · {firm} · {what} — 채우지 못하면 그 까닭과 함께 빈 카드로 알려진다")
    first = folder / "reply.r1.json"
    if first.is_file():
        old = {(k, e.get("card_id")): e for k, e in reply_cards._flat(_read(first))}
        new = {(k, e.get("card_id")): e for k, e in reply_cards._flat(draft)}
        print("1차와 달라진 카드: " + (", ".join(sorted(str(k[1]) for k in {*old, *new} if old.get(k) != new.get(k))) or "없음"))
    print(f"카드 {len(reply_cards._flat(draft))}장 가운데 고칠 것 {len(bad)}장 · sha256 {hashlib.sha256(raw).hexdigest()}")
    return 1 if bad else 0


def letter(folder: Path, card_id: str) -> int:
    """그 카드가 옮길 경고서한의 저장된 본문 — FDA 사이트가 열리지 않을 때 견주는 글."""
    m = materials(folder)
    card = next((c for c in assemble(folder)["cards"] if c["id"] == card_id), {})
    urls = [w["url"] for w in ((m["after"].get("cards") or {}).get(card_id) or {}).get("letters") or []]
    want = {firm_aftermath.tail(u) for u in urls or [(card.get("sources") or {}).get("official_url")] if u}
    found = [f for d in m["docs"]["documents"] if firm_aftermath.tail(d.get("evidence_url")) in want for f in d["findings"]]
    for f in found:
        print(f"## {f['finding_id']}\n{f.get('text_orig')}\n")
    if not found:
        print("저장된 본문 없음")
    return 0 if found else 1


def _optional(folder: Path) -> "tuple[bytes | None, dict[str, Any] | None]":
    raw = (folder / "reply.json").read_bytes() if (folder / "reply.json").is_file() else None
    try:
        chk = _read(folder / "reply_check.json")
    except (OSError, ValueError):
        chk = None
    return raw, chk if isinstance(chk, dict) else None


def finish(folder: Path, last: bool) -> int:
    path = folder / "copyedit.json"
    ce = _read(path)
    if ce.get("status") == "완료" and ce.get("published") is True:
        print("이미 반납한 호")
        return 0
    if ce.get("status") != BODY_PASSED:
        print(f"본문이 통과하지 않아 반납할 수 없음(status={ce.get('status')})")
        return 2
    raw, chk = _optional(folder)
    try:
        res = settle(raw, chk, assemble(folder), copy.deepcopy(reply_cards.load()), materials(folder), _issue(folder))
    except Exception as ex:  # noqa: BLE001 — 회신 칸 때문에 발행이 멈추지 않는다
        res = {"filled": 0, "blank": [{"card_id": "", "firm": "모든 카드", "reason": f"회신 칸 검사 실패: {ex}"[:300]}], "none": []}
    print(lines(res), end="")
    if res["blank"] and not last:
        print("재작업 필요 — copyedit.json 은 그대로 뒀다")
        return 3
    ce.update(status="완료", published=True, reply=res)
    path.write_text(json.dumps(ce, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("copyedit.json 을 `완료` 로 썼다 — 커밋·push 하면 반납이다")
    return 0


def _show(branch: str, path: str) -> "bytes | None":
    r = subprocess.run(["git", "show", f"{branch}:{path}"], cwd=ROOT, capture_output=True)
    return r.stdout if r.returncode == 0 else None


def publish(issue: str, brief: Path, branch: str, out: Path, letters: "Path | None" = None) -> int:
    """발행 조립에서 부른다. 어떤 실패도 발행을 막지 않는다 — 자료 파일을 되돌리고 까닭을 남긴다."""
    keep = reply_cards.DATA_FILE.read_bytes()
    try:
        raw = _show(branch, f"company/run/{issue}/reply.json")
        chk = _show(branch, f"company/run/{issue}/reply_check.json")
        # 발행 직전에 DB 에서 다시 읽은 서한으로 인용을 검사한다. 못 읽었으면 아침에 브랜치에 둔 것을 쓴다.
        got = letters.read_bytes() if letters and letters.is_file() else _show(branch, f"company/run/{issue}/{LETTERS}")
        data, m = reply_cards.load(), materials(None, json.loads(got.decode("utf-8")) if got else None)
        res = settle(raw, json.loads(chk.decode("utf-8")) if chk else None, _read(brief), data, m, issue)
        reply_cards.keep_letters(data, m["docs"], m["base"])
        reply_cards.save(data)
        errs = reply_cards.problems(reply_cards.load(), m["base"], m["pool"], m["after"])
        if errs:
            raise ValueError("; ".join(errs[:3]))
    except Exception as ex:  # noqa: BLE001
        reply_cards.DATA_FILE.write_bytes(keep)
        res = {"filled": 0, "blank": [{"card_id": "", "firm": "모든 카드", "reason": f"회신 칸을 넣지 못함: {ex}"[:300]}], "none": []}
    out.write_text(lines(res), encoding="utf-8", newline="\n")
    print(lines(res), end="")
    return 10 if res["blank"] else 0


def main(argv: "list[str] | None" = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="회신 칸 단계")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("prepare", "check", "finish"):
        p = sub.add_parser(name)
        p.add_argument("folder", type=Path)
        if name == "prepare":
            p.add_argument("--by", required=True)
        if name == "finish":
            p.add_argument("--last", action="store_true")
    p = sub.add_parser("letter")
    p.add_argument("folder", type=Path)
    p.add_argument("card_id")
    p = sub.add_parser("publish")
    p.add_argument("issue")
    p.add_argument("--brief", type=Path, required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--lines", type=Path, required=True)
    p.add_argument("--letters", type=Path, help="방금 DB 에서 읽은 경고서한(reply_letters.py)")
    a = ap.parse_args(argv)
    if a.cmd == "prepare":
        return prepare(a.folder, a.by)
    if a.cmd == "check":
        return check(a.folder)
    if a.cmd == "letter":
        return letter(a.folder, a.card_id)
    if a.cmd == "finish":
        return finish(a.folder, a.last)
    return publish(a.issue, a.brief, a.branch, a.lines, a.letters)


if __name__ == "__main__":
    raise SystemExit(main())
