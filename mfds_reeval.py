"""식약처 재평가 공고 → 회원 시그널(migration 224 member_signal_list 와 같은 모양). 공개 화면 미사용 초안.

자료: web/data/mfds_reevaluation_notices.json — 공고 원문에서 읽은 번호·제목·주소·단계별 기한·대상 품목만.
- 시그널 id 는 공고마다 하나: 'mfds-notice:ntc0004:<seq>'. 해당 품목은 match 에 모은다.
- 품목코드가 있는 공고는 match.seqs(곧바로 해당). 코드 없는 공고는 제품명과 업체명이 둘 다 맞는 품목만
  match.check_seqs(확인 필요) + asks 'target'. 업체명이 빈 원문 줄은 이름만으로 잇지 않는다.
- 취하·유효기간만료 품목도 그대로 넣는다(화면이 허가 자료 상태로 기한에서 뺀다).
- stages 는 지난 단계까지 모두, label 은 단계 이름만. 지난 기한·다음 기한은 화면이 오늘 날짜로 정한다.
  단계가 하나인 공고는 due·due_label 로 준다. 다섯 공고 모두 단계마다 track 이 있고(164·527: 시험 종류, 491·494·526: 제출 자료)
  품목별 갈래는 공고에 없어 asks 'track' 으로 회원이 고른다(답 전에는 화면이 기한 하나를 고르지 않는다).
- `python mfds_reeval.py payload` → 224 mfds_member_signal_load 에 보내는 자료(JSON). 넣는 길은
  mfds_permit_sync.py --mode signals --apply 하나이고, SQL 시험도 같은 자료를 같은 함수로 넣는다.
  원료 규제(카보머)는 web/data/mfds_member_signal_ingredients.json 에 사람이 원문을 읽고 적는다.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable

DATA = Path(__file__).resolve().parent / "web" / "data" / "mfds_reevaluation_notices.json"
INGREDIENTS = DATA.parent / "mfds_member_signal_ingredients.json"
_ENTP_STRIP_RE = re.compile(r"\(주\)|㈜|\(유\)|\(재\)|\(사\)|주식회사|유한회사|유한책임회사|\s+")
_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
TARGET_ASK = {"id": "target", "label": "재평가 대상 여부", "label_en": "Re-evaluation target",
              "need": "제품명과 업체명 일치, 확인 필요", "need_en": "Product and company names match: please confirm",
              "options": [{"v": "yes", "ko": "대상", "en": "Target", "hit": True},
                          {"v": "no", "ko": "대상 아님", "en": "Not a target", "hit": False}]}
# 질문 모양은 다섯 공고가 같다(asks 'track'). 갈래 목록만 공고마다 다르다(자료 파일 track_ask).
# - 164·527: 시험 종류(생동·생체외·이미 마침) — 품목별 구분은 공고(본문·붙임 목록)에 없다(track_source).
# - 491·494·526: 제출 자료(자료 제출·계획서 제출) — 계획서를 내면 결과 기한은 '검토 결과 통보 시 결정'(공고에 날짜 없음).
# 화면에는 설명 대신 짧은 need 만 둔다. 답이 오기 전에는 기한 하나를 고르지 않는다.


def track_ask(notice: dict[str, Any]) -> dict[str, Any]:
    t = notice["track_ask"]
    return {"id": "track", "label": t["label"], "label_en": t["label_en"], "need": t["need"], "need_en": t["need_en"],
            "options": [dict(o, track=o["v"]) for o in t["options"]]}


def load(path: Path = DATA) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def entp_key(name: str | None) -> str:
    """mfds_permit_sync.entp_key·SQL mfds_entp_key 와 같은 규칙."""
    return _ENTP_STRIP_RE.sub("", name or "")


def name_key(name: str | None) -> str:
    """제품명 비교(SQL mfds_name_key 와 같은 규칙): 전각 대괄호를 반각으로, 공백 제거. 글자 포함 비교는 하지 않는다."""
    return re.sub(r"\s+", "", (name or "").replace("［", "[").replace("］", "]"))


def match_name(it: dict[str, Any]) -> str:
    """잇기에 쓰는 제품명: 공고 글자(item_name)와 허가 화면 표기가 다른 줄만 match_item_name(근거 match_source)."""
    return it.get("match_item_name") or it["item_name"]


def match_firm(it: dict[str, Any]) -> str | None:
    """잇기에 쓰는 업체명: 공고 뒤 허가 화면의 업체가 다른 줄만 match_entp_name(근거 match_source). 공고 글자는 entp_name 그대로."""
    return it.get("match_entp_name") or it.get("entp_name")


def signal_id(notice: dict[str, Any]) -> str:
    return f"mfds-notice:ntc0004:{notice['seq']}"


def _base(n: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": signal_id(n), "kind_code": n["kind_code"], "kind": n["kind"], "kind_en": n["kind_en"],
        "src": n["src"], "src_en": n["src_en"], "title": n["title"], "title_en": n["title_en"],
        "summary": "", "summary_en": None, "published": n["published"], "url": n["url"], "ref": False,
    }
    # 단계가 하나여도 stages 로 준다(화면은 stages 로만 제출 기한을 센다). 시그널 due 는 공고 밖 참고일(카보머 공식일 등) 몫.
    out["stages"] = [dict({"key": s["key"], "due": s["due"], "label": s["label"], "label_en": s["label_en"]},
                          **({"track": s["track"]} if s.get("track") else {}),
                          **({"due_text": s["due_text"], "due_text_en": s["due_text_en"]} if s.get("due_text") else {}))
                     for s in n["stages"]]
    unlinked = sum(1 for it in n["items"] if not it.get("item_seq") and not match_firm(it))
    if unlinked:
        out["unlinked"] = unlinked          # 원문 업체명이 비어 어느 회원에게도 이어지지 않는 줄
    asks = []
    if n["match"] == "name_and_firm":
        asks.append(TARGET_ASK)
    if any(s.get("track") for s in n["stages"]):
        asks.append(track_ask(n))
    if asks:
        out["asks"] = asks
    return out


def signals_for(doc: dict[str, Any], firm_rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """등록한 회사의 허가 품목(mfds_permit_item 줄) → 시그널. 걸리는 품목이 없는 공고는 뺀다."""
    rows = list(firm_rows)
    seqs = {r["item_seq"] for r in rows}
    by_name: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        by_name.setdefault((name_key(r.get("item_name")), entp_key(r.get("entp_name"))), []).append(r["item_seq"])
    out = []
    for n in doc["notices"]:
        if n["match"] == "item_seq":
            hit = sorted({it["item_seq"] for it in n["items"]} & seqs)
            if hit:
                out.append(dict(_base(n), match={"seqs": hit}))
        else:
            hit = sorted({s for it in n["items"] if match_firm(it)
                          for s in by_name.get((name_key(match_name(it)), entp_key(match_firm(it))), [])})
            if hit:
                out.append(dict(_base(n), match={"check_seqs": hit}))
    return out


def deadlines(signal: dict[str, Any], today: str) -> dict[str, Any]:
    """시그널 하나의 기한표(화면·메일 공통 기준 구현). 회원에게 대상 여부·시험 종류·제출 여부를 묻지 않는다.

    - tracks: 갈래마다 이름과 단계(날짜 그대로). 갈래가 없는 공고는 track None 한 줄.
      갈래마다 기한이 달라도 하나로 고르지 않고 모두 준다(화면은 표로 보인다).
    - 단계 passed 는 날짜 사실(due < today)만 뜻한다. 냈는지·안 냈는지는 모른다. 날짜 없는 단계는 None.
    - next_due: 모든 단계 중 오늘 이후(당일 포함) 가장 이른 날. 알림 기준. 없으면 None.
      next: 그 날짜인 단계들(track, key).
    날짜는 ISO 문자열(YYYY-MM-DD)이라 글자 비교로 앞뒤를 정한다.
    """
    stages = signal.get("stages") or []
    if not stages and signal.get("due"):
        stages = [{"key": "due", "due": signal["due"], "label": signal.get("due_label"),
                   "label_en": signal.get("due_label_en")}]
    names = {o["v"]: o for a in signal.get("asks", []) if a.get("id") == "track" for o in a.get("options", [])}
    tracks: list[dict[str, Any]] = []
    by: dict[Any, dict[str, Any]] = {}
    for x in stages:
        t = x.get("track")
        if t not in by:
            o = names.get(t, {})
            by[t] = {"track": t, "label": o.get("ko"), "label_en": o.get("en"), "stages": []}
            tracks.append(by[t])
        row = {"key": x["key"], "label": x.get("label"), "label_en": x.get("label_en"), "due": x.get("due"),
               "passed": (x["due"] < today) if x.get("due") else None}
        if x.get("due_text"):
            row.update(due_text=x["due_text"], due_text_en=x.get("due_text_en"))
        by[t]["stages"].append(row)
    ahead = sorted({x["due"] for x in stages if x.get("due") and x["due"] >= today})
    nxt = ahead[0] if ahead else None
    return {"next_due": nxt,
            "next": [{"track": x.get("track"), "key": x["key"]} for x in stages if nxt and x.get("due") == nxt],
            "tracks": tracks}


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
    keys = sorted(it.get("item_seq") or f"{name_key(match_name(it))}|{entp_key(match_firm(it))}"
                  for it in notice["items"])
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()[:16]


# 224 mfds_member_signal 의 칸(created_at 은 넣지 않는다 — 처음 들어온 때를 지킨다). 빠진 칸은 표의 기본값과 같게 채운다.
SIGNAL_COLS = (
    "id", "kind_code", "kind", "kind_en", "src", "src_en", "title", "title_en", "summary", "summary_en", "published",
    "url", "ref", "due", "due_label", "due_label_en", "stages", "asks", "steps", "steps_for", "steps_for_en", "refs",
    "match_by", "match_rule", "source_name", "fingerprint", "active")
_COL_DEFAULTS: dict[str, Any] = {"summary": "", "ref": False, "stages": [], "asks": [], "steps": [], "refs": [],
                                 "match_rule": {}, "active": True}


def _signal_row(d: dict[str, Any]) -> dict[str, Any]:
    extra = set(d) - set(SIGNAL_COLS) - {"unlinked"}
    if extra:
        raise ValueError(f"표에 없는 칸: {sorted(extra)}")
    return {c: (d[c] if d.get(c) is not None else _COL_DEFAULTS.get(c)) for c in SIGNAL_COLS}


def load_ingredients(path: Path = INGREDIENTS) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def payload(doc: dict[str, Any] | None = None, ingredients: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """224 mfds_member_signal_load 에 보내는 자료: [{signal:{칸}, targets:[{grp,no,item_seq,item_name,entp_name,entp_key,name_key}]}]."""
    doc = doc if doc is not None else load()
    ingredients = ingredients if ingredients is not None else load_ingredients()
    out: list[dict[str, Any]] = []
    for n in doc["notices"]:
        b = dict(_base(n), match_by="seqs" if n["match"] == "item_seq" else "check_seqs",
                 source_name="식약처 재평가 공고", fingerprint=item_fingerprint(n))
        targets = [{"grp": it.get("group") or "", "no": it["no"], "item_seq": it.get("item_seq"),
                    "item_name": it["item_name"], "entp_name": it.get("entp_name"),
                    "entp_key": entp_key(match_firm(it)) if match_firm(it) else None,
                    "name_key": name_key(match_name(it))} for it in n["items"]]
        out.append({"signal": _signal_row(b), "targets": targets})
    for sig in ingredients["signals"]:
        out.append({"signal": _signal_row(sig), "targets": []})
    return out


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["payload"]:
        sys.stdout.write(json.dumps(payload(), ensure_ascii=False) + "\n")
    else:
        sys.exit("usage: python mfds_reeval.py payload")
