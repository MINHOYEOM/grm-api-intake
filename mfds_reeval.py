"""식약처 재평가 공고 → 회원 시그널 자료(공개 화면 미사용 초안).

자료: web/data/mfds_reevaluation_notices.json (공고 원문에서 읽은 번호·제목·주소·단계별 기한·대상 품목만).
- 품목코드가 있는 공고(match=item_seq)는 허가 자료 item_seq 로 바로 잇는다.
- 품목코드가 없는 공고(match=name_and_firm)는 제품명과 업체명이 둘 다 맞을 때만 '확인 필요'로 둔다.
- 취하·유효기간만료 등 정상이 아닌 품목에는 기한을 띄우지 않는다.
- 지난 단계는 '지난 기한'으로 구분하고, 다음에 올 기한이 먼저 온다.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Iterable

DATA = Path(__file__).resolve().parent / "web" / "data" / "mfds_reevaluation_notices.json"
ACTIVE = "정상"
_ENTP_STRIP_RE = re.compile(r"\(주\)|㈜|\(유\)|\(재\)|\(사\)|주식회사|유한회사|유한책임회사|\s+")


def load(path: Path = DATA) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def entp_key(name: str | None) -> str:
    """mfds_permit_sync.entp_key 와 같은 규칙."""
    return _ENTP_STRIP_RE.sub("", name or "")


def name_key(name: str | None) -> str:
    """제품명 비교: 공백과 전각 대괄호만 접는다(글자 포함 비교는 하지 않는다)."""
    return re.sub(r"\s+", "", (name or "").replace("［", "[").replace("］", "]"))


def stage_view(notice: dict[str, Any], today: date) -> list[dict[str, Any]]:
    """단계마다 state = next(다음에 올 기한) / later / past(지난 기한). 다음 기한이 맨 앞, 지난 기한은 맨 뒤."""
    t = today.isoformat()
    upcoming = sorted((s for s in notice["stages"] if s["due"] >= t), key=lambda s: (s["due"], s["key"]))
    past = sorted((s for s in notice["stages"] if s["due"] < t), key=lambda s: (s["due"], s["key"]), reverse=True)
    out: list[dict[str, Any]] = []
    first_due = upcoming[0]["due"] if upcoming else None
    for s in upcoming:
        out.append(dict(s, state="next" if s["due"] == first_due else "later"))
    for s in past:
        out.append(dict(s, state="past", state_label="지난 기한"))
    return out


def match_firm_items(doc: dict[str, Any], permit_rows: Iterable[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """회원 회사의 허가 품목(mfds_permit_item 줄) → 재평가 시그널 줄.

    match: item_seq(품목코드 일치) / name_and_firm(제품명·업체명 둘 다 일치 → 확인 필요).
    정상이 아닌 품목은 stages 를 비우고 상태만 둔다.
    """
    rows = list(permit_rows)
    by_seq = {r["item_seq"]: r for r in rows}
    by_name = {(name_key(r.get("item_name")), entp_key(r.get("entp_name"))): r for r in rows}
    out: list[dict[str, Any]] = []
    for n in doc["notices"]:
        stages = stage_view(n, today)
        for it in n["items"]:
            if n["match"] == "item_seq":
                r = by_seq.get(it["item_seq"])
                how = "item_seq"
            else:
                if not it.get("entp_name"):
                    continue                      # 업체명이 없으면 이름만으로 잇지 않는다
                r = by_name.get((name_key(it["item_name"]), entp_key(it["entp_name"])))
                how = "name_and_firm"
            if r is None:
                continue
            active = (r.get("cancel_name") or "") == ACTIVE
            out.append({
                "id": f"mfds-notice:ntc0004:{n['seq']}:{r['item_seq']}",
                "kind": "reevaluation", "notice_id": n["id"], "notice_no": n["notice_no"],
                "title": n["title"], "url": n["url"], "published": n["published"],
                "item_seq": r["item_seq"], "item_name": r.get("item_name"),
                "match": how, "check_needed": how != "item_seq",
                "status": r.get("cancel_name"),
                "stages": stages if active else [],
                "due": next((s["due"] for s in stages if s["state"] == "next"), None) if active else None,
            })
    return out


def watch_codes(doc: dict[str, Any]) -> dict[str, str]:
    """품목코드 → 공고 id (전체 받기 때 허가 자료에 있는지·상태를 세는 데 쓴다)."""
    out: dict[str, str] = {}
    for n in doc["notices"]:
        if n["match"] == "item_seq":
            for it in n["items"]:
                out.setdefault(it["item_seq"], n["id"])
    return out


def item_fingerprint(notice: dict[str, Any]) -> str:
    """공고 대상 묶음 지문(바뀜 감지용): 품목코드 또는 제품명|업체명을 정렬해 잇는다."""
    import hashlib
    keys = sorted(it.get("item_seq") or f"{name_key(it['item_name'])}|{entp_key(it.get('entp_name'))}"
                  for it in notice["items"])
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()[:16]
