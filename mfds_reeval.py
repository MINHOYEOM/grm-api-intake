"""식약처 재평가 공고 → 회원 시그널(migration 224 member_signal_list 와 같은 모양). 공개 화면 미사용 초안.

자료: web/data/mfds_reevaluation_notices.json — 공고 원문에서 읽은 번호·제목·주소·단계별 기한·대상 품목만.
- 시그널 id 는 공고마다 하나: 'mfds-notice:ntc0004:<seq>'. 해당 품목은 match 에 모은다.
- 품목코드가 있는 공고는 match.seqs(곧바로 해당). 코드 없는 공고는 제품명과 업체명이 둘 다 맞는 품목만
  match.check_seqs(확인 필요) + asks 'target'. 업체명이 빈 원문 줄은 이름만으로 잇지 않는다.
- 취하·유효기간만료 품목도 그대로 넣는다(화면이 허가 자료 상태로 기한에서 뺀다).
- stages 는 지난 단계까지 모두, label 은 단계 이름만. 지난 기한·다음 기한은 화면이 오늘 날짜로 정한다.
  단계가 하나인 공고는 due·due_label 로 준다. 다섯 공고 모두 단계마다 track 이 있고(164·527: 시험 종류, 491·494·526: 제출 자료)
  품목별 갈래는 공고에 없어 asks 'track' 으로 회원이 고른다(답 전에는 화면이 기한 하나를 고르지 않는다).
- `python mfds_reeval.py seed` → migration 224 의 시드 블록(원문 자료와 시드가 갈리지 않게 시험이 대조한다).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable

DATA = Path(__file__).resolve().parent / "web" / "data" / "mfds_reevaluation_notices.json"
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
            hit = sorted({s for it in n["items"] if it.get("entp_name")
                          for s in by_name.get((name_key(it["item_name"]), entp_key(it["entp_name"])), [])})
            if hit:
                out.append(dict(_base(n), match={"check_seqs": hit}))
    return out


def common_first_due(signal: dict[str, Any]) -> str | None:
    """모든 갈래의 첫 기한(날짜 있는 단계 중 가장 이른 날)이 같으면 그 날짜, 다르거나 없으면 None.

    491·494·526 은 자료 제출·계획서 제출 모두 첫 기한이 같아, 대상 여부·갈래를 고르기 전에도 그 날짜를 준다.
    164·527 은 갈래마다 다르므로 None(하나로 고르면 생체외 품목에 생동 기한이 '남음'으로 나간다).
    """
    stages = signal.get("stages") or []
    if not stages:
        return signal.get("due")
    firsts = {}
    for x in stages:
        if x.get("due"):
            k = x.get("track") or ""
            firsts[k] = min(firsts.get(k, x["due"]), x["due"])
    tracks = {x.get("track") or "" for x in stages}
    if tracks - set(firsts) or len(set(firsts.values())) != 1:
        return None
    return next(iter(firsts.values()))


def item_deadline_state(signal: dict[str, Any], item_seq: str, answers: dict[str, str], today: str) -> dict[str, Any]:
    """한 품목의 기한 상태(화면·메일이 같은 규칙을 쓰게 하는 기준 구현).

    answers = 그 회원·시그널·품목의 member_answer {question: answer}. 차례대로 본다.
    1. asks 에 target 이 있으면(이름으로 맞춘 공고) 답부터: 'no' 면 not_target(기한 없음).
       답이 없으면 confirm_target. due 는 모든 갈래의 첫 기한이 같을 때만 그 날짜(common_first_due), 지났어도 그대로.
    2. 단계에 track 이 있는데 'track' 답이 없거나 맞는 단계가 없는 값이면 → choose_track. due 는 1 과 같은 규칙,
       갈래마다 첫 기한이 다르면(164·527) 기한 하나를 고르지 않는다.
       가장 이른 날짜를 대표로 쓰면 생체외 품목이 이미 지난 기한인데도 생동 기한으로 '남음'이 나간다.
       모르는 값을 '지남'으로 두면 갈래 이름이 바뀔 때 거짓 '지남'이 나간다.
    3. 제출함은 단계마다(question 'submitted_<단계 key>' = 'yes'). 낸 단계는 빼고 본다. 모두 냈으면 → submitted.
       품목 하나로 끝내면 계획서를 낸 뒤 결과보고서 기한까지 사라진다.
    4. 날짜 없는 단계(due None, 계획서 검토 결과 통보 때 정해짐)는 회원이 '기한 직접 추가'로 적은 날
       (question 'due_result', YYYY-MM-DD)이 있으면 그 날을 쓴다. 공고에 적힌 날짜는 덮지 않는다.
    5. 남은 단계 중 오늘 이후 가장 이른 날 → open. 남은 날짜가 없고 날짜 없는 단계가 남으면 → waiting_notice
       (남은 날도 '지남'도 없음). 그 밖에는 → overdue.
       open·waiting_notice·overdue 에는 missed(지났는데 내지 않은 단계 key 목록)를 함께 준다.
    6. 'exclusion' == 'requested'(제외 신청)는 상태를 바꾸지 않고 exclusion 칸만 더한다. 결과가 나오기 전이라 기한은 그대로다.
    갈래를 바꾸면 새 갈래의 단계 key 로만 제출 표시를 본다(key 는 갈래마다 다르다). 공고 날짜가 바뀌어도 key 는 그대로다.
    되돌리면 그 답(submitted_<key>)이 지워지고 다시 계산된다. 'yes' 가 아닌 값은 내지 않은 것으로 본다
    (준비 중 = 'preparing' 은 회원이 고른 값으로 저장되지만 기한 상태는 답 없음과 같다).
    날짜는 ISO 문자열(YYYY-MM-DD)이라 글자 비교로 앞뒤를 정한다. 그날 당일은 아직 지나지 않은 것으로 본다.
    """
    del item_seq  # 상태는 답으로만 정한다(대상 여부는 match·target 답이 정함)
    none = {"due": None, "stages": []}
    if any(a.get("id") == "target" for a in signal.get("asks", [])):
        t = answers.get("target")
        if t == "no":
            return dict(none, state="not_target")
        if t != "yes":
            # 고르기 전에도 기한이 비면 안 된다: 갈래 첫 기한이 같으면 그 날짜(지났어도 '지남'으로 단정하지 않는다)
            return dict(none, state="confirm_target", due=common_first_due(signal))
    if signal.get("stages"):
        stages = signal["stages"]
        if any(x.get("track") for x in stages):
            mine = [x for x in stages if x.get("track") and x["track"] == answers.get("track")]
            if not mine:
                return {"state": "choose_track", "due": common_first_due(signal), "stages": stages}
            stages = mine
    else:
        stages = [{"key": "due", "due": signal["due"], "label": signal.get("due_label")}]
    left = [x for x in stages if answers.get("submitted_" + x["key"]) != "yes"]
    if not left:
        return {"state": "submitted", "due": None, "stages": stages}
    own = answers.get("due_result") or ""
    if _ISO_RE.fullmatch(own):
        left = [dict(x, due=own) if x.get("due") is None else x for x in left]
    # 지난 단계를 내지 않았으면 다음 기한이 있어도 함께 남긴다(놓친 신청서가 사라지지 않게).
    missed = [x["key"] for x in left if x.get("due") and x["due"] < today]
    extra = {"missed": missed}
    if answers.get("exclusion") == "requested":   # 제외 신청: 결과 전이라 기한·남은 날은 그대로 보인다
        extra["exclusion"] = "requested"
    ahead = sorted(x["due"] for x in left if x.get("due") and x["due"] >= today)
    if ahead:
        return dict({"state": "open", "due": ahead[0], "stages": left}, **extra)
    if any(x.get("due") is None for x in left):
        return dict({"state": "waiting_notice", "due": None, "stages": left}, **extra)
    return dict({"state": "overdue", "due": None, "stages": left}, **extra)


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
    keys = sorted(it.get("item_seq") or f"{name_key(it['item_name'])}|{entp_key(it.get('entp_name'))}"
                  for it in notice["items"])
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()[:16]


def _q(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def _j(v: Any) -> str:
    return _q(json.dumps(v, ensure_ascii=False, separators=(",", ":"))) + "::jsonb"


SEED_BEGIN = "-- >>> seed: python mfds_reeval.py seed (손으로 고치지 않는다)"
SEED_END = "-- <<< seed"


# 다시 넣을 때 바꾸는 칸. created_at 은 넣지 않는다(바뀌면 옛 시그널이 '새 시그널'로 나간다).
_UPSERT_SET = ", ".join(f"{c} = excluded.{c}" for c in (
    "kind_code", "kind", "kind_en", "src", "src_en", "title", "title_en", "summary", "published", "url", "due",
    "due_label", "due_label_en", "stages", "asks", "match_by", "source_name", "fingerprint"))


def seed_sql(doc: dict[str, Any]) -> str:
    lines = [SEED_BEGIN]
    for n in doc["notices"]:
        b = _base(n)
        lines.append(
            "insert into public.mfds_member_signal (id, kind_code, kind, kind_en, src, src_en, title, title_en, summary, "
            "published, url, due, due_label, due_label_en, stages, asks, match_by, source_name, fingerprint) values ("
            + ", ".join([_q(b["id"]), _q(b["kind_code"]), _q(b["kind"]), _q(b["kind_en"]), _q(b["src"]), _q(b["src_en"]),
                         _q(b["title"]), _q(b["title_en"]), "''", _q(b["published"]) + "::date", _q(b["url"]),
                         (_q(b["due"]) + "::date") if b.get("due") else "null", _q(b.get("due_label")),
                         _q(b.get("due_label_en")), _j(b.get("stages", [])), _j(b.get("asks", [])),
                         _q("seqs" if n["match"] == "item_seq" else "check_seqs"), _q("식약처 재평가 공고"),
                         _q(item_fingerprint(n))])
            + ") on conflict (id) do update set " + _UPSERT_SET + ";")
        lines.append("delete from public.mfds_member_signal_target where signal_id = " + _q(b["id"]) + ";")
        vals = []
        for it in n["items"]:
            vals.append("(" + ", ".join([_q(b["id"]), _q(it.get("group") or ""), _q(it["no"]), _q(it.get("item_seq")),
                                         _q(it["item_name"]), _q(it.get("entp_name")),
                                         _q(entp_key(it.get("entp_name")) if it.get("entp_name") else None),
                                         _q(name_key(it["item_name"]))]) + ")")
        lines.append("insert into public.mfds_member_signal_target "
                     "(signal_id, grp, no, item_seq, item_name, entp_name, entp_key, name_key) values\n  "
                     + ",\n  ".join(vals) + ";")
    lines.append(SEED_END)
    return "\n".join(lines)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["seed"]:
        sys.stdout.write(seed_sql(load()) + "\n")
    else:
        sys.exit("usage: python mfds_reeval.py seed")
