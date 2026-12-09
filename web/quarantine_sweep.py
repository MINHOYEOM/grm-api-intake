"""구독 폭탄 즉시 격리 — 구독 리스트의 '가입 경로 없는 신규 가입'을 격리 리스트에 **추가만** 한다.

배경(2026-12): 가짜 가입은 발송 직전(newsletter.BrevoSender.create_campaign)에만 잡혀, 그 사이 구독 목록과
성장 일보의 확정 구독자 수를 부풀렸다. 이 스윕이 하루 여러 번 같은 가드 함수를 불러 미리 격리한다.

규칙을 베끼지 않는다: 판정(`is_suspect_contact`)·수집(`find_suspect_emails`)·격리(`ensure_quarantine_list`·
`quarantine`)는 newsletter.py 의 것을 그대로 부른다. 구독 리스트에서 빼거나 삭제·blocklist 하지 않는다
(원복 = 격리 리스트에서 빼기). 이미 격리된 주소는 건너뛴다(멱등).

공개 저장소라 Actions 로그가 공개다: 이메일 주소는 어디에도 쓰지 않고 **개수만** 남긴다.

종료 코드: 0 = 새로 격리한 것 없음 · 1 = 새로 격리함(경보) · 2 = 설정 누락 · 3 = 격리 실패.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import newsletter as nl  # noqa: E402

_EMAIL_RE = re.compile(r"[^\s,;<>()\[\]\"']+@[^\s,;<>()\[\]\"']+")


def scrub(text: str) -> str:
    """오류 문구에 주소가 섞여도 로그에 남지 않게 마스킹한다."""
    return _EMAIL_RE.sub(lambda m: nl.mask_email(m.group(0)), str(text))


def target_list_ids() -> "list[int]":
    """발송 워크플로가 쓰는 같은 환경변수(KO·EN)."""
    ids = nl._list_ids(nl._env("GRM_NEWSLETTER_LIST_ID") + "," + nl._env("GRM_NEWSLETTER_LIST_ID_EN"))
    return list(dict.fromkeys(ids))


def sweep(sender: Any, list_ids: "list[int]", *, quarantine_id: "int | None" = None,
          dry_run: bool = False) -> "dict[str, Any]":
    """의심 주소 중 아직 격리 리스트에 없는 것만 격리한다. 보고는 개수만."""
    suspects = sender.find_suspect_emails(list_ids)          # 발송 가드와 같은 함수
    if quarantine_id is None:
        qid_env = nl._list_ids(nl._env("GRM_NEWSLETTER_QUARANTINE_LIST_ID"))
        quarantine_id = qid_env[0] if qid_env else (
            sender.find_quarantine_list_id() if not suspects else sender.ensure_quarantine_list())
    already: "set[str]" = set()
    if quarantine_id is not None and suspects:
        already = {e.lower() for e in sender._list_emails([quarantine_id])}
    fresh = [e for e in suspects if e.lower() not in already]
    if fresh and not dry_run:
        sender.quarantine(quarantine_id, fresh)               # 추가만
    return {"lists": list_ids, "quarantine_list_id": quarantine_id,
            "suspects_in_lists": len(suspects), "already_quarantined": len(suspects) - len(fresh),
            "newly_quarantined": len(fresh), "dry_run": dry_run,
            "verdict": "alarm" if fresh else "ok"}


def main(argv: "list[str] | None" = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", default="quarantine_sweep.json")
    ap.add_argument("--dry-run", action="store_true", help="격리하지 않고 개수만 센다")
    args = ap.parse_args(argv)
    key = os.environ.get("NEWSLETTER_API_KEY", "")
    list_ids = target_list_ids()
    if not key or not list_ids:
        print("NEWSLETTER_API_KEY 또는 GRM_NEWSLETTER_LIST_ID 없음 — 격리 스윕 못 함", file=sys.stderr)
        return 2
    try:
        rep = sweep(nl.BrevoSender(key), list_ids, dry_run=args.dry_run)
    except Exception as exc:  # 격리 실패도 실패다
        print(f"격리 스윕 실패: {type(exc).__name__}: {scrub(exc)}", file=sys.stderr)
        return 3
    Path(args.output).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False))
    if rep["newly_quarantined"]:
        print(f"::error::구독 폭탄 의심 {rep['newly_quarantined']}명을 격리 리스트로 옮겼다 — Brevo 에서 확인")
    return 1 if rep["newly_quarantined"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
