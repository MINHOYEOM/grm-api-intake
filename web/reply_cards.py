"""[브리프 회신 칸 2026-12-23 · 대표 승인] 브리프 카드의 회사 회신·FDA 판단 칸.

발행된 호의 자료(web/data/briefs)는 고치지 않는다 — 화면을 만들 때 `web/data/reply_cards.json` 을 덧붙인다.
  · `wl`     경고서한 카드: 위반별 회사 회신 / FDA 판단.
  · `fda483` 483 카드: 조항과 문제가 모두 같은 다른 회사 경고서한 사례(`cases` 참조).
  · `own`    483 카드: 같은 실사로 이어진 그 회사 경고서한의 회신·판단(`firm_aftermath.json` 에 그 서한이 있어야 한다).
             이 칸이 나오면 다른 회사 사례와 안내 칸은 붙이지 않는다.
  · `letters` 문서 정본(지적 3건 이상만 싣는다)에 없는 서한에서 옮긴 줄의 원문. 지을 때마다 이것으로 인용을 검사한다.
  · `none`   원문을 보고 싣지 않기로 한 카드(이유 필수) — 남은 일 목록에서 빠진다.
  · 사례가 없는 483 카드는 자료 없이 안내 한 칸과 점검 화면 링크만 붙는다.

★확인하지 않은 항목은 공개되지 않는다. 사람이 원문과 대조한 뒤 `checked`(누가·언제·내용 지문)를 남긴 항목만
  화면에 나온다. 문장을 한 글자라도 고치면 지문이 달라져 다시 확인할 때까지 내려간다.

    python web/reply_cards.py status                               # 항목별 확인 상태
    python web/reply_cards.py show 2026-12-07 fda483-196566        # 대조할 문장
    python web/reply_cards.py approve 2026-12-07 fda483-196566 --by 이름   # --kind own 으로 그 회사 회신 칸
    python web/reply_cards.py add 초안.json                         # reply_candidates.py --draft 로 만든 초안 넣기
    python web/reply_cards.py none 2026-12-28 fda483-1 --by 이름 --reason 이유
    python web/reply_cards.py check-draft reply.json                 # 기자·교열이 push 전에 돌리는 검사(쓰지 않음)
    python web/reply_cards.py land reply.json reply_check.json       # 교열이 통과시킨 카드만 확인 기록과 함께 넣기

  확인 전 화면은 `GRM_REPLY_PREVIEW=1` 로 지을 때만 보인다(배포 워크플로는 이 값을 쓰지 않는다).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import firm_aftermath

HERE = Path(__file__).resolve().parent
DATA_FILE = HERE / "data" / "reply_cards.json"
NOTE_FROM = "2026-11-23"        # 이 호부터 483 카드에 고정 안내 문장이 실린다(그 전 호는 문장이 다르다)
REPLY_VOLUNTARY = "회신은 의무가 아니다. 15영업일 안에 받은 회신은 FDA가 후속 조치를 정할 때 검토한다."
_KINDS = ("wl", "fda483", "own")
AGAINST = ("FDA 공식 서한", "저장된 본문")     # 교열이 무엇과 대조했는가. 사이트가 막히면(403·429) 우회하지 않고 저장된 본문과 견준다


def _norm(s: Any) -> str:
    # 저장할 때 태그가 있던 자리(`<strong>(b)(4)</strong>.`, `“<strong>(b)(4)</strong>”`)에 생긴 문장부호 옆 공백은
    # 다른 글자로 보지 않는다. 글자와 문장부호 자체는 그대로 견준다.
    return re.sub(r" (?=[.,;:>”)\]])|(?<=[<“(\[]) ", "", re.sub(r"\s+", " ", str(s or ""))).strip()


def _mismatch(bit: str, text: str) -> str:
    """원문과 갈라지는 자리(▲)를 보인다."""
    n = next((i for i in range(len(bit), 0, -1) if bit[:i] in text), 0)
    return f"{bit[max(0, n - 40):n]}▲{bit[n:n + 30]}" if n >= 15 else bit[:60]


def load(path: "Path | None" = None) -> dict[str, Any]:
    p = path or DATA_FILE
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"cases": {}, "wl": [], "fda483": []}


def letter_urls(card: dict[str, Any], after: "dict[str, Any] | None") -> list[str]:
    """이 카드가 회신을 옮길 경고서한: 경고서한 카드는 그 서한, 483 은 같은 실사로 이어진 서한."""
    if card.get("card_type") == "Warning Letter":
        return [str((card.get("sources") or {}).get("official_url") or "")]
    if "483" not in str(card.get("card_type")):
        return []
    return [str(w["url"]) for w in (((after or {}).get("cards") or {}).get(card.get("id")) or {}).get("letters") or []]


def split_letters(card: dict[str, Any], after: "dict[str, Any] | None",
                  docs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """(본문을 찾은 서한, 못 찾은 서한 주소). 못 찾은 것은 '회신 없음'이 아니다."""
    urls = letter_urls(card, after)
    tails = {firm_aftermath.tail(u) for u in urls} - {""}
    found = [d for d in docs if d.get("source") == "FDA Warning Letter" and firm_aftermath.tail(d.get("evidence_url")) in tails
             and d.get("findings")]
    have = {firm_aftermath.tail(d.get("evidence_url")) for d in found}
    return found, [u for u in urls if firm_aftermath.tail(u) not in have]


def merge_letters(docs_data: dict[str, Any], letters: "dict[str, Any] | None") -> dict[str, Any]:
    """문서 정본에 DB 에서 직접 읽은 서한(`reply_letters.py`)을 겹친다. 같은 서한은 방금 읽은 것을 쓴다."""
    new = (letters or {}).get("documents") or []
    tails = {firm_aftermath.tail(d.get("evidence_url")) for d in new}
    return {**docs_data, "documents": [d for d in docs_data.get("documents") or []
                                       if firm_aftermath.tail(d.get("evidence_url")) not in tails] + new}


def keep_letters(data: dict[str, Any], docs: dict[str, Any], base: dict[str, Any]) -> None:
    """문서 정본에 없는 서한에서 옮긴 줄은 그 원문을 자료에 함께 남긴다 — 배포 때마다 인용을 다시 검사한다."""
    known = {f["finding_id"] for d in base.get("documents") or [] for f in d.get("findings") or []}
    used = {r["finding_id"] for k in ("wl", "own") for e in data.get(k) or [] for r in e.get("rows") or []} - known
    for d in docs.get("documents") or []:
        for f in d.get("findings") or []:
            if f.get("finding_id") in used:
                data.setdefault("letters", {})[f["finding_id"]] = {"url": d["evidence_url"], "text": f["text_orig"]}


def digest(entry: dict[str, Any], data: dict[str, Any]) -> str:
    """항목 내용의 지문. 483 항목은 참조하는 사례까지 넣는다."""
    body = {k: v for k, v in entry.items() if k != "checked"}
    if "case" in entry:
        body["_case"] = (data.get("cases") or {}).get(entry["case"])
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def is_checked(entry: dict[str, Any], data: dict[str, Any]) -> bool:
    c = entry.get("checked") or {}
    return bool(c.get("by") and c.get("date") and c.get("digest") == digest(entry, data))


def question_pool(checklist: dict[str, Any], cases: "dict[str, Any] | None") -> dict[str, dict[str, str]]:
    """국문 질문 → {en, id}. 새 질문을 카드에서 짓지 않는다 — 점검 화면·조항 묶음에 있는 질문만 쓴다."""
    pool = {k["ko"]: {"en": k["en"], "id": ""} for v in ((cases or {}).get("checks") or {}).values() for k in v}
    pool.update({q["question"]: {"en": q["question_en"], "id": q["id"]}
                 for g in checklist["groups"] for q in g["items"]})
    return pool


def problems(data: dict[str, Any], docs_data: "dict[str, Any] | None",
             pool: "dict[str, dict[str, str]]", after: "dict[str, Any] | None" = None) -> list[str]:
    errs: list[str] = []
    kept = data.get("letters") or {}
    text = {fid: _norm(x["text"]) for fid, x in kept.items()}
    text.update({f["finding_id"]: _norm(f.get("text_orig")) for d in (docs_data or {}).get("documents") or []
                 for f in d.get("findings") or [] if f.get("finding_id")})
    letter_of = {fid: firm_aftermath.tail(x["url"]) for fid, x in kept.items()}
    letter_of.update({f["finding_id"]: firm_aftermath.tail(d.get("evidence_url")) for d in (docs_data or {}).get("documents") or []
                      for f in d.get("findings") or [] if f.get("finding_id")})

    def quoted(where: str, fid: str, *parts: str) -> None:
        if fid not in text:
            if docs_data is not None:     # 정본 없이 짓는 시험 빌드에만 견줄 원문이 없다
                errs.append(f"{where}: 저장된 원문이 없어 인용을 검사할 수 없음 — {fid}")
            return
        for part in parts:
            for bit in str(part).split(" […] "):
                if not bit.strip() or _norm(bit) not in text[fid]:
                    errs.append(f"{where}: 저장된 원문에 없는 문장 — {_mismatch(_norm(bit), text[fid])}")

    def korean(where: str, obj: dict[str, Any], *keys: str) -> None:
        errs.extend(f"{where}: {k} 비었음" for k in keys if not re.search(r"[가-힣]", str(obj.get(k) or "")))

    for cid, c in (data.get("cases") or {}).items():
        quoted(cid, c["finding_id"], c["observation_en"], c["response_en"], c["judgment_en"])
        korean(cid, c, "problem_ko", "response_ko", "judgment_ko")
    seen = set()
    for kind in _KINDS:
        for e in data.get(kind) or []:
            key = (e["issue"], e["card_id"], "own" if kind == "own" else "")
            where = " ".join(key).strip()
            if key in seen:
                errs.append(f"{where}: 같은 카드가 두 번")
            seen.add(key)
            for r in e.get("rows") or []:
                quoted(where, r["finding_id"], r["response_en"], r["judgment_en"])
                korean(where, r, "label_ko", "response_ko", "judgment_ko")
            if kind in ("wl", "own") and not e.get("rows"):
                errs.append(f"{where}: 회신·판단 줄이 없음")
            if kind == "own" and after is not None:
                urls = {firm_aftermath.tail(w["url"])
                        for w in ((after.get("cards") or {}).get(e["card_id"]) or {}).get("letters") or []}
                for r in e.get("rows") or []:
                    if r["finding_id"] in letter_of and letter_of[r["finding_id"]] not in urls:
                        errs.append(f"{where}: 이 483 과 이어진 경고서한의 문장이 아님")
                if not urls:
                    errs.append(f"{where}: 같은 실사로 이어진 경고서한이 없음")
            if kind == "fda483":
                if e["case"] not in (data.get("cases") or {}):
                    errs.append(f"{where}: 모르는 사례 {e['case']}")
                errs += [f"{where}: 모르는 질문 — {q[:40]}" for q in e.get("questions") or [] if q not in pool]
    for e in data.get("none") or []:
        if not (e.get("issue") and e.get("card_id") and str(e.get("reason") or "").strip() and e.get("by")):
            errs.append(f"{e.get('issue')} {e.get('card_id')}: 싣지 않는 이유·사람 없음")
    return errs


def load_checked(docs_data: "dict[str, Any] | None", checklist: dict[str, Any],
                 cases: "dict[str, Any] | None", path: "Path | None" = None,
                 after: "dict[str, Any] | None" = None) -> dict[str, Any]:
    """`cases` 는 문서 정본과 무관하게 읽은 사례 파일이다 — 화면용(정본이 없으면 None)을 넘기면 질문이 빠진다."""
    data = load(path)
    data["_pool"] = question_pool(checklist, cases)
    data["_after"] = after if after is not None else firm_aftermath.load_checked()
    errs = problems(data, docs_data, data["_pool"], data["_after"])
    if errs:
        raise ValueError("브리프 회신 칸 자료 검사 실패:\n  " + "\n  ".join(errs))
    shown = [(kind, e) for kind in _KINDS for e in data.get(kind) or []
             if is_checked(e, data) or os.environ.get("GRM_REPLY_PREVIEW") == "1"]
    data["_public"] = {(e["issue"], e["card_id"]): (kind, e) for kind, e in shown if kind != "own"}
    data["_own"] = {(e["issue"], e["card_id"]): e for kind, e in shown if kind == "own"}
    return data


def _doc_href(slug: str, fid: str, lang: str, en_paths: "set[str] | None") -> str:
    href = f"findings/doc/{slug}/"
    return f"{href}#{fid}" if lang == "ko" or href in (en_paths or ()) else ""


def attach(views: list[dict[str, Any]], cards: list[dict[str, Any]], issue: str, data: dict[str, Any],
           lang: str, tr: Any, en_paths: "set[str] | None" = None) -> None:
    """카드 뷰에 `aftermath`·`reply_wl`·`reply_case`·`reply_note` 를 붙인다(views 와 cards 는 같은 순서)."""
    ko = lang == "ko"

    def pairs(e: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"no": r["no"], "label": r["label_ko"] if ko else "", "clause": r["clause"],
                 "response": r["response_ko"] if ko else r["response_en"],
                 "judgment": r["judgment_ko"] if ko else r["judgment_en"],
                 "orig": f"{r['response_en']} {r['judgment_en']}" if ko else ""} for r in e["rows"]]
    for cv, card in zip(views, cards):
        kind, e = (data.get("_public") or {}).get((issue, card.get("id")), ("", None))
        if kind == "wl":
            drop = e["drop"]["ko" if ko else "en"]
            # 시사점에 같은 말이 남으면 두 번 나온다 — 뺄 문장을 못 찾으면 칸을 붙이지 않는다.
            if drop and drop not in (cv.get("implication") or ""):
                continue
            if drop:
                cv["implication"] = cv["implication"].replace(drop, "", 1).strip()
                cv["imp_label"], cv["imp_sub"] = tr("더 알아둘 사실"), tr("원문 기준")
            cv["reply_wl"] = pairs(e)
            cv["reply_source_line"] = issue < firm_aftermath.FROM_ISSUE     # 이미 발행한 호에만 남는 출처 줄
            continue
        if "483" not in str(card.get("card_type")) or cv.get("weight") == "row":
            continue
        after = ((data.get("_after") or {}).get("cards") or {}).get(card.get("id")) if firm_aftermath.visible(issue) else None
        if after:
            own = (data.get("_own") or {}).get((issue, card.get("id")))
            cv["aftermath"] = {"rows": firm_aftermath.events(after, tr), "replies": pairs(own) if own else []}
            if own:                 # 그 회사의 실제 회신이 있으면 다른 회사 사례·안내는 붙이지 않는다
                continue
        if issue < NOTE_FROM or cv.get("weight") == "":
            continue
        if kind == "fda483":
            c, pool = data["cases"][e["case"]], data["_pool"]
            qs = [{"text": q if ko else pool[q]["en"], "id": pool[q]["id"]} for q in e.get("questions") or []]
            cv["reply_case"] = {
                "firm": card.get("headline_target", ""), "other": c["firm"], "observation": e["observation"],
                "problem": c["problem_ko"] if ko else c["observation_en"], "letter_date": c["letter_date"],
                "clause": c["clause"], "response": c["response_ko"] if ko else c["response_en"],
                "judgment": c["judgment_ko"] if ko else c["judgment_en"],
                "orig": [c["response_en"], c["judgment_en"]] if ko else [], "questions": qs,
                "anchor": next((q["id"] for q in qs if q["id"]), ""),
                "doc_href": _doc_href(c["doc_slug"], c["finding_id"], lang, en_paths)}
            continue
        cv["reply_note"] = True
        # 안내가 밖으로 나왔으니 접힌 분석 안의 같은 문장은 뺀다(다른 내용이 있으면 그대로 둔다).
        deep = cv.get("deep_analysis")
        rem = deep.get("required_remediation") if isinstance(deep, dict) else None
        if isinstance(rem, dict) and rem.get("deadline") == REPLY_VOLUNTARY:
            rest = {**rem, "deadline": ""}
            cv["deep_analysis"] = {**deep, "required_remediation": rest if rem.get("items") else None}


def any_shown(views: list[dict[str, Any]]) -> bool:
    return any(cv.get("reply_wl") or cv.get("reply_case") or cv.get("reply_note") or cv.get("aftermath")
               for cv in views)


def _live() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """(문서 정본, 질문 모음, 그 뒤 자료) — 발행본을 지을 때와 같은 것."""
    import reply_page
    import response_cases_page
    docs = json.loads((HERE / "data" / "findings_docs.json").read_text(encoding="utf-8"))
    cases = response_cases_page.load()
    return docs, question_pool(reply_page.load_checked(docs, cases), cases), firm_aftermath.load_checked()


def _flat(draft: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [(k, e) for k in (*_KINDS, "none") for e in draft.get(k) or []]


def draft_problems(draft: dict[str, Any], data: dict[str, Any], brief: dict[str, Any], docs: dict[str, Any],
                   pool: dict[str, Any], after: dict[str, Any]) -> dict[tuple[str, str], list[str]]:
    """`reply.json` 의 카드마다 넣을 수 없는 이유. 빈 목록이면 넣을 수 있다."""
    issue, cards = draft.get("issue"), {c["id"]: c for c in brief.get("cards") or []}
    known = {f["finding_id"] for d in docs.get("documents") or [] for f in d.get("findings") or [] if f.get("finding_id")}
    letter = {f["finding_id"]: str(d.get("evidence_url") or "").rstrip("/").lower()
              for d in docs.get("documents") or [] for f in d.get("findings") or [] if f.get("finding_id")}
    have = {("wl/483" if k in ("wl", "fda483") else k, e["issue"], e["card_id"])
            for k in (*_KINDS, "none") for e in data.get(k) or []}
    out: dict[tuple[str, str], list[str]] = {}
    for kind, e in _flat(draft):
        cid = str(e.get("card_id") or "")
        errs, card = [], cards.get(cid)
        if e.get("issue", issue) != issue or not card:
            errs.append("이 호에 없는 카드")
        if (kind, cid) in out:
            errs.append("같은 카드가 두 번")
        if ("wl/483" if kind in ("wl", "fda483") else kind, issue, cid) in have:
            errs.append("이미 자료에 있는 카드")
        if card and kind != "none" and (card.get("card_type") == "Warning Letter") != (kind == "wl"):
            errs.append("카드 종류가 다름")
        entry = {**{k: v for k, v in e.items() if k != "checked"}, "issue": issue}
        if kind == "none":
            if not str(e.get("reason") or "").strip():
                errs.append("싣지 않는 이유 없음")
        else:
            try:
                errs += problems({"cases": data.get("cases") or {}, "letters": data.get("letters") or {}, kind: [entry]},
                                 docs, pool, after)
                for r in entry.get("rows") or []:
                    if r["finding_id"] not in known:
                        continue
                    if kind == "wl" and card and letter[r["finding_id"]] != str(
                            (card.get("sources") or {}).get("official_url") or "").rstrip("/").lower():
                        errs.append("이 카드의 경고서한 문장이 아님")
                    if not (str(r["no"]).strip() and str(r["response_en"]).strip() and str(r["judgment_en"]).strip()):
                        errs.append("위반 번호·회신·판단 가운데 빈칸")
                if kind == "wl" and card:
                    for lang, text in (("ko", card.get("implication")), ("en", (card.get("en") or {}).get("implication"))):
                        if entry["drop"][lang] and entry["drop"][lang] not in str(text or ""):
                            errs.append(f"drop.{lang}: 시사점에 없는 문장")
            except (KeyError, TypeError) as ex:
                errs.append(f"항목 꼴이 다름: {ex}")
        out[(kind, cid)] = errs
    return out


def land(raw: bytes, check: dict[str, Any], data: dict[str, Any], brief: dict[str, Any], docs: dict[str, Any],
         pool: dict[str, Any], after: dict[str, Any], today: str) -> tuple[int, list[str]]:
    """교열이 `pass` 한 카드만 확인 기록과 함께 `data` 에 넣는다. (넣은 수, 넣지 않은 줄)."""
    draft = json.loads(raw.decode("utf-8"))
    if check.get("issue") != draft.get("issue") or check.get("reply_sha256") != hashlib.sha256(raw).hexdigest():
        raise ValueError("교열이 본 reply.json 과 지금 reply.json 이 다름")
    by = str(check.get("by") or "").strip()
    if not by or by == str(draft.get("by") or "").strip():
        raise ValueError("대조한 쪽 이름이 없거나 쓴 쪽과 같음")
    verdict = {(c.get("kind"), c.get("card_id")): c for c in check.get("cards") or []}
    bad = draft_problems(draft, data, brief, docs, pool, after)
    n, left = 0, []
    for kind, e in _flat(draft):
        key = (kind, e.get("card_id"))
        v = verdict.get(key) or {}
        why = ([] if v.get("result") == "pass" else [f"교열 {v.get('result') or '판정 없음'}: {v.get('reason') or ''}"]) + bad.get(key, [])
        if not why and kind != "none" and v.get("against") not in AGAINST:
            why = ["무엇과 대조했는지 적지 않음"]
        card = next((c for c in brief.get("cards") or [] if c["id"] == e.get("card_id")), {})
        if not why and kind == "none" and split_letters(card, after, docs.get("documents") or [])[1] and v.get("against") != AGAINST[0]:
            why = ["경고서한을 못 찾은 카드는 공식 서한과 대조해야 실을 것이 없다고 할 수 있음"]
        if why:
            left.append(f"{e.get('card_id')} ({kind}): " + " / ".join(why))
            continue
        if kind == "none":
            data.setdefault("none", []).append({"issue": draft["issue"], "card_id": e["card_id"], "reason": e["reason"],
                                                "by": by, "date": today})
        else:
            entry = {"issue": draft["issue"], **{k: x for k, x in e.items() if k not in ("issue", "checked")}}
            entry["checked"] = {"by": by, "date": today, "against": v["against"], "digest": digest(entry, data)}
            data.setdefault(kind, []).append(entry)
        n += 1
    return n, left


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="브리프 회신 칸 확인 도구")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    for name in ("show", "approve"):
        p = sub.add_parser(name)
        p.add_argument("issue")
        p.add_argument("card_id")
        if name == "approve":
            p.add_argument("--by", required=True, help="원문과 대조한 사람")
            p.add_argument("--date", default="")
        p.add_argument("--kind", choices=_KINDS, default="")
    p = sub.add_parser("add")
    p.add_argument("file", type=Path)
    p = sub.add_parser("check-draft")
    p.add_argument("file", type=Path)
    p = sub.add_parser("land")
    p.add_argument("file", type=Path)
    p.add_argument("check", type=Path)
    p = sub.add_parser("none")
    p.add_argument("issue")
    p.add_argument("card_id")
    p.add_argument("--by", required=True)
    p.add_argument("--reason", required=True)
    a = ap.parse_args(argv)
    data = load()
    from datetime import datetime, timedelta, timezone
    today = f"{datetime.now(timezone(timedelta(hours=9))):%Y-%m-%d}"
    if a.cmd == "status":
        for k in _KINDS:
            for e in data.get(k) or []:
                what = e.get("case") or ("이 회사 회신" if k == "own" else "회신·판단")
                print("확인함" if is_checked(e, data) else "확인 전", e["issue"], e["card_id"], what)
        return 0
    if a.cmd == "none":
        data.setdefault("none", []).append({"issue": a.issue, "card_id": a.card_id, "reason": a.reason,
                                            "by": a.by, "date": today})
        save(data)
        print(f"싣지 않음으로 기록: {a.issue} {a.card_id}")
        return 0
    if a.cmd in ("check-draft", "land"):
        raw = a.file.read_bytes()
        draft = json.loads(raw.decode("utf-8"))
        issue = str(draft.get("issue") or "")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", issue):
            print("reply.json 의 issue 가 날짜 꼴이 아님", file=sys.stderr)
            return 1
        brief = json.loads((HERE / "data" / "briefs" / f"brief_web_{issue.replace('-', '_')}.json").read_text(encoding="utf-8"))
        docs, pool, after = _live()
        if a.cmd == "check-draft":
            bad = {k: v for k, v in draft_problems(draft, data, brief, docs, pool, after).items() if v}
            for (kind, cid), errs in bad.items():
                print(f"{cid} ({kind}): " + " / ".join(errs))
            print(f"카드 {len(_flat(draft))}장 가운데 고칠 것 {len(bad)}장 · sha256 {hashlib.sha256(raw).hexdigest()}")
            return 1 if bad else 0
        try:
            n, left = land(raw, json.loads(a.check.read_text(encoding="utf-8")), data, brief, docs, pool, after, today)
        except ValueError as ex:
            print(f"넣지 않았습니다: {ex}", file=sys.stderr)
            return 1
        if n:
            save(data)
        print(f"넣은 카드 {n}장 · 넣지 않은 카드 {len(left)}장")
        for x in left:
            print(f"- {x}")
        return 0
    if a.cmd == "add":
        draft = json.loads(a.file.read_text(encoding="utf-8"))
        have = {(k, e["issue"], e["card_id"]) for k in _KINDS for e in data.get(k) or []}
        n = 0
        for k in _KINDS:
            for e in draft.get(k) or []:
                if (k, e["issue"], e["card_id"]) not in have:
                    data.setdefault(k, []).append({**e, "checked": None})     # 초안에 적힌 확인은 받지 않는다
                    n += 1
        docs = json.loads((HERE / "data" / "findings_docs.json").read_text(encoding="utf-8"))
        errs = [x for x in problems(data, docs, {}, firm_aftermath.load()) if "모르는 질문" not in x]
        if errs:
            print("넣지 않았습니다:\n  " + "\n  ".join(errs), file=sys.stderr)
            return 1
        save(data)
        print(f"확인 전으로 {n}건 넣었습니다.")
        return 0
    e = next((x for k in _KINDS for x in data.get(k) or [] if (x["issue"], x["card_id"]) == (a.issue, a.card_id)
              and (k == a.kind if a.kind else k != "own")), None)
    if e is None:
        print("그런 항목이 없습니다.", file=sys.stderr)
        return 1
    if a.cmd == "show":
        print(json.dumps({"항목": e, "사례": data["cases"].get(e.get("case"))}, ensure_ascii=False, indent=1))
        return 0
    e["checked"] = {"by": a.by, "date": a.date or today,
                    "digest": digest(e, data)}
    save(data)
    print(f"확인 기록: {a.issue} {a.card_id}")
    return 0


def save(data: dict[str, Any], path: "Path | None" = None) -> None:
    out = {k: v for k, v in data.items() if not k.startswith("_")}
    (path or DATA_FILE).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n",
                                   encoding="utf-8", newline="\n")


if __name__ == "__main__":
    sys.exit(main())
