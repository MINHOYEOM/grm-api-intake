"""잘못 격리된 회원 1명을 격리 리스트에서 뺀다 — 연락처 id 로 지정, 기본은 미리보기(`--apply` 라야 실제 해제).

서버가 남긴 회원 동의 기록(newsletter.has_member_consent)이 있는 연락처만 푼다. 기록이 없는 연락처는
풀어도 다음 스윕(quarantine_sweep.py)이 다시 격리하고, 가짜 가입을 되살리는 길이 된다.
격리 리스트에서만 빼며 국문·영문 구독 리스트와 수신거부 상태는 건드리지 않는다.

공개 저장소라 Actions 로그가 공개다: 이메일은 쓰지 않고 연락처 id 와 상태만 남긴다.

종료 코드: 0 = 해제함·미리보기·이미 풀려 있음 · 1 = 풀 수 없는 연락처 · 2 = 설정 누락 · 3 = Brevo 호출 실패.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import newsletter as nl  # noqa: E402
from quarantine_sweep import scrub  # noqa: E402


def release(sender: Any, contact_id: int, *, quarantine_id: "int | None" = None, apply: bool = False) -> "dict[str, Any]":
    contact = sender.get_contact(contact_id)
    if quarantine_id is None:
        quarantine_id = sender.find_quarantine_list_id()
    if quarantine_id is None:
        raise RuntimeError("격리 리스트를 찾지 못함")
    rep = {"contact_id": contact_id, "quarantine_list_id": quarantine_id}
    if quarantine_id not in [int(x) for x in contact.get("listIds") or []]:
        return {**rep, "verdict": "not_quarantined"}
    if not nl.has_member_consent(contact):
        return {**rep, "verdict": "refused_no_member_consent"}
    if not apply:
        return {**rep, "verdict": "would_release"}
    sender.remove_from_list(quarantine_id, contact_id)
    return {**rep, "verdict": "released"}


def main(argv: "list[str] | None" = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--contact-id", type=int, required=True, help="Brevo 연락처 id")
    ap.add_argument("--apply", action="store_true", help="실제로 푼다(없으면 미리보기)")
    args = ap.parse_args(argv)
    key = os.environ.get("NEWSLETTER_API_KEY", "")
    if not key:
        print("NEWSLETTER_API_KEY 없음 — 격리 해제 못 함", file=sys.stderr)
        return 2
    qid = nl._list_ids(nl._env("GRM_NEWSLETTER_QUARANTINE_LIST_ID"))
    try:
        rep = release(nl.BrevoSender(key), args.contact_id, quarantine_id=qid[0] if qid else None, apply=args.apply)
    except Exception as exc:
        print(f"격리 해제 실패: {type(exc).__name__}: {scrub(exc)}", file=sys.stderr)
        return 3
    print(json.dumps(rep, ensure_ascii=False))
    return 1 if rep["verdict"].startswith("refused") else 0


if __name__ == "__main__":
    raise SystemExit(main())
