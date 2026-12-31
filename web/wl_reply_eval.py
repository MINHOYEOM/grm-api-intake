#!/usr/bin/env python3
"""경고서한에서 FDA 가 회사의 회신을 평가한 글을 지적과 나눠 문서 끝에 모은다.

자료에서는 '귀사는 … 문서를 제공하지 않았다' 같은 평가도 지적 한 건으로 들어 있다. 사람이 편지 전문과 대조해
어느 글이 평가인지, FDA 가 어느 묶음에 적었는지, 어느 지적과 짝인지를 `data/wl_reply_eval.json` 에 적었다.
분류·검색·집계가 쓰는 자료(findings_docs.json)는 바꾸지 않는다 — 문서 화면만 나눠 그린다.

명단의 글 하나 = `finding_id` + 언어별 `sha`(그때의 본문) + `cuts`([[끝 자리, 역할], …], 앞에서부터 이어진다).
  body   지적 본문            intro  FDA 의 도입 문단         lead:info|skip|weak  묶음 안내 문장
  reply  회신 평가            also   함께 적은 회사 이야기     common  어느 편지에나 있는 공통 안내(접는다)
  mark   화면에 그리지 않는 표지 — MARKS 에 있는 글만('D. 시정조치', '예를 들어…')

글이 사라지지 않는다: 조각을 모두 이으면 원래 본문이다(tests). 본문이 바뀌어 sha 가 다르면 그 글은 두 언어 모두 평소처럼
지적으로 보이고 `problems()` 에 나온다. 주간 갱신(grm-findings-docs.yml)이 그것을 이슈로 알린다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import finding_order

DATA_FILE = Path(__file__).resolve().parent / "data" / "wl_reply_eval.json"
SCHEMA_VERSION = "grm-wl-reply-eval/v1"
LANG_FIELD = {"ko": "text_ko", "en": "text_orig"}
GROUPS = ("info", "skip", "weak")
ROLES = {"body", "intro", "reply", "also", "common", "mark", *(f"lead:{g}" for g in GROUPS)}
#: 그리지 않아도 되는 글은 이것뿐이다(절 제목·예시 머리말·다음 절 번호).
MARKS = re.compile(r"(?:[CD]\. (?:Corrective Actions|시정조치(?:\(Corrective Actions\))?):?"
                   r"|,? ?(?:[Ff]or example|예를 들어|예를 들면)(?:…|:| 다음 사항| 다음과 같(?:다|습니다):)|III\.)")

LABELS = {
    "ko": {"title": "FDA의 회신 평가", "also": "FDA가 함께 적은 내용", "common": "공통 안내", "count": "{n}건",
           "finding": "지적",
           "info": "정보·증빙이 부족한 회신", "skip": "다루지 않은 내용", "weak": "미흡한 시정조치"},
    "en": {"title": "FDA’s assessment of the response", "also": "Also stated by FDA", "common": "Standard notice", "count": "{n}",
           "finding": "Finding",
           "info": "Insufficient information or documentation", "skip": "Not addressed", "weak": "Deficient corrective actions"},
}
#: 접은 칸의 이름에 적는 주제 — 접힌 글에 그 말이 있을 때만.
TOPICS = (
    (r"503A", "제503A조", "section 503A"),
    (r"503B", "제503B조", "section 503B"),
    (r"501\(a\)\(2\)\(A\)", "비위생적 조건", "insanitary conditions"),
    (r"contract (?:testing |manufacturing )?(?:laborator|facilit|manufactur)|위탁|수탁|계약", "위탁 시설", "contract facilities"),
    (r"consultant|컨설턴트", "제3자 컨설턴트", "third-party consultant"),
)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def load(path: Path = DATA_FILE) -> dict[str, list[dict[str, Any]]]:
    if not path.is_file():
        return {}
    obj = json.loads(path.read_text(encoding="utf-8"))
    if obj.get("schema_version") != SCHEMA_VERSION:
        raise SystemExit(f"wl_reply_eval 스키마 불일치: {obj.get('schema_version')!r}")
    return obj["documents"]


def pieces(item: dict[str, Any], lang: str, text: str) -> list[tuple[str, str]]:
    """[(역할, 글)] — 이으면 `text` 그대로."""
    out, at = [], 0
    for end, role in item[lang]["cuts"]:
        out.append((role, text[at:end]))
        at = end
    return out


def intact(item: dict[str, Any], finding: "dict[str, Any] | None") -> bool:
    return bool(finding) and all(sha(finding.get(k) or "") == item[lg]["sha"] for lg, k in LANG_FIELD.items())


def count_label(n: int, m: int) -> dict[str, str]:
    return {"ko": f"지적 {n}건 · 회신 평가 {m}건",
            "en": f"{n} finding{'' if n == 1 else 's'} · {m} response assessment{'' if m == 1 else 's'}"}


def _has_reply(item: dict[str, Any]) -> bool:
    return any(role == "reply" for _, role in item["ko"]["cuts"])


def attach(docs_data: "dict[str, Any] | None", manifest: "dict[str, list[dict[str, Any]]] | None" = None) -> list[str]:
    """문서 행에 `reply_eval`(그대로 있는 글만)과 `stated_label`(지적 n건 · 회신 평가 m건)을 단다. 반환 = problems()."""
    manifest = load() if manifest is None else manifest
    out: list[str] = []
    by_slug = {d.get("slug"): d for d in (docs_data or {}).get("documents") or []}
    for slug, items in manifest.items():
        doc = by_slug.get(slug)
        if doc is None:
            out.append(f"{slug}: 문서 화면이 없음")
            continue
        by_id = {f.get("finding_id"): f for f in doc.get("findings") or []}
        good = [i for i in items if intact(i, by_id.get(i["finding_id"]))]
        for i in items:
            if i not in good:
                out.append(f"{slug}: {i['finding_id']} "
                           + ("본문이 바뀌어 지적으로 보임" if i["finding_id"] in by_id else "공개 자료에 없음"))
        moved = {i["finding_id"] for i in good if not i.get("finding")}
        n = len(by_id) - len(moved)
        m = sum(map(_has_reply, good))
        if not (n and m):
            continue
        doc["reply_eval"] = {"items": good, "moved": moved, "n_findings": n, "n_reply": m}
        doc["stated_label"] = count_label(n, m)
    return out


def problems(docs_data: dict[str, Any]) -> list[str]:
    """명단이 지금 자료와 어긋난 곳. 빈 목록이면 모두 그대로."""
    return attach({"documents": [dict(d) for d in docs_data.get("documents") or []]})


def shown_findings(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """화면의 지적 목록 — 원문 차례(finding_order), 회신 평가를 뺀 것. 평가가 뒤에 붙은 지적은 지적 부분만 남긴 사본."""
    ev = doc.get("reply_eval")
    findings = finding_order.in_order(doc, doc.get("findings") or [])
    if not ev:
        return findings
    host = {i["finding_id"]: i for i in ev["items"] if i.get("finding")}
    out = []
    for f in findings:
        if f["finding_id"] in ev["moved"]:
            continue
        item = host.get(f["finding_id"])
        if item:
            f = {**f, **{k: "".join(t for r, t in pieces(item, lg, f[k]) if r == "body").strip()
                         for lg, k in LANG_FIELD.items()}}
        out.append(f)
    return out


def finding_numbers(doc: dict[str, Any]) -> dict[str, int]:
    """다른 자리에서 지적을 가리킬 때 쓰는 원문 번호. 모르거나 한 문서에 둘 이상인 번호는 뺀다."""
    nos = finding_order.numbers(doc)
    seen = Counter(nos.values())
    return {f["finding_id"]: nos[f["finding_id"]] for f in shown_findings(doc) if seen[nos.get(f.get("finding_id"))] == 1}


def finding_ref(doc: dict[str, Any], finding_id: str, nos: dict[str, int], lang: str,
                tr: Callable[[str], str] = str) -> str:
    """'지적 3'. 번호를 모르면 분류로 가리킨다('지적 · 컴퓨터화시스템')."""
    word = LABELS[lang]["finding"]
    no = nos.get(finding_id)
    if no:
        return f"{word} {no}"
    cat = next((f.get("category_label_ko") or "" for f in doc["findings"] if f["finding_id"] == finding_id), "")
    return f"{word} · {tr(cat)}" if cat else word


def anchor(item: dict[str, Any]) -> str:
    """평가 줄의 앵커 — 밖에 퍼진 finding_id 그대로. 지적 안에 박힌 평가만 뒤에 -r."""
    return item["finding_id"] + ("-r" if item.get("finding") else "")


def _sentence(text: str) -> str:
    """묶음 안내 문장 — 목록을 여는 끝 표시(':'·'…')를 마침표로."""
    return re.sub(r"[\s:….,]+$", "", text) + "."


def view(doc: dict[str, Any], lang: str, show: Callable[[str], Any],
         tr: Callable[[str], str] = str) -> "dict[str, Any] | None":
    """문서 끝 두 칸의 뷰. `show` 는 글 조각을 화면 글로 바꾸는 함수(회신 주소 숨김·용어 링크) — 화면 순서대로 부른다."""
    ev = doc.get("reply_eval")
    if not ev:
        return None
    lab, field = LABELS[lang], LANG_FIELD[lang]
    by_id = {f["finding_id"]: f for f in doc["findings"]}
    nos = finding_numbers(doc)
    on_page = {f["finding_id"] for f in shown_findings(doc)}
    intro: list[str] = []
    also: list[str] = []
    common: list[str] = []
    leads: dict[str, str] = {}
    rows: dict[str, list[dict[str, Any]]] = {}
    links: dict[str, str] = {}
    for item in ev["items"]:
        text = by_id[item["finding_id"]][field]
        reply = ""
        for role, t in pieces(item, lang, text):
            if role in ("intro", "also", "common"):
                {"intro": intro, "also": also, "common": common}[role].extend(
                    p.strip() for p in re.split(r"\n\s*\n", t) if p.strip())
            elif role.startswith("lead:"):
                leads[role[5:]] = leads.get(role[5:], "") + t
            elif role == "reply":
                reply += t
        if not reply:
            continue
        pairs = [{"id": p, "label": finding_ref(doc, p, nos, lang, tr)} for p in item.get("pairs") or [] if p in on_page]
        for p in pairs:
            links.setdefault(p["id"], anchor(item))
        rows.setdefault(item.get("group") or "", []).append(
            {"id": anchor(item), "finding_id": item["finding_id"], "text": reply.strip(), "pairs": pairs})
    out = {
        "title": lab["title"], "count": lab["count"].format(n=ev["n_reply"]), "links": links,
        "intro": [show(p) for p in intro],
        "groups": [{"title": lab.get(g, ""), "n": len(rs), "lead": show(_sentence(leads[g])) if leads.get(g) else "",
                    "items": [{**r, "text": show(r["text"])} for r in rs]}
                   for g, rs in sorted(rows.items(), key=lambda kv: bool(kv[0]))],
        "also_title": lab["also"], "also": [show(p) for p in also],
    }
    blob = " ".join(common)
    topics = [(ko, en)[lang == "en"] for rx, ko, en in TOPICS if re.search(rx, blob)]
    out["common_title"] = lab["common"] + (" · " + ", ".join(topics) if topics else "")
    out["common"] = [show(p) for p in common]
    return out


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="회신 평가 명단이 지금 문서 자료와 맞는지 본다(어긋나면 1).")
    ap.add_argument("--docs", type=Path, default=DATA_FILE.parent / "findings_docs.json")
    got = problems(json.loads(ap.parse_args(argv).docs.read_text(encoding="utf-8")))
    print("\n".join(f"- {p}" for p in got) if got else "회신 평가 명단: 모두 그대로")
    return 1 if got else 0


if __name__ == "__main__":
    sys.exit(main())
