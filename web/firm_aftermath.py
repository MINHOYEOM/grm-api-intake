"""[이 회사의 그 뒤 2026-12-23] 브리프 483 카드에 그 회사의 다음 기록(판정·수입경보·경고서한)을 날짜순으로 붙인다.

정본은 `web/data/firm_aftermath.json` 하나이고 `firm_aftermath_refresh.py` 가 만든다. 화면은 이 파일만 읽는다.
싣는 조건
  · 실사 판정: 483 과 FEI·실사 종료일이 둘 다 같은 FDA 공개 판정.
  · 경고서한: 서한에 적힌 FEI 와 실사 종료일이 483 과 둘 다 같은 것. 이름만 같은 서한은 싣지 않는다.
  · 수입경보: 그 경고서한에 번호와 날짜가 적힌 것 가운데 실사 종료일 뒤의 것.
공개 기록이 없으면 칸을 만들지 않는다. 없다는 것을 '조치 없음'으로 쓰지 않는다.
서한에 적힌 회사 회신·FDA 판단은 `reply_cards.json` 의 `own` 항목이고 같은 확인 게이트를 지난다.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

DATA_FILE = Path(__file__).resolve().parent / "data" / "firm_aftermath.json"
SCHEMA_VERSION = 1
# 대표 승인(2026-12-23): 이 호부터 보인다. 그 전에 발행한 호는 그대로 둔다(`GRM_REPLY_PREVIEW=1` 이면 로컬에서 보인다).
FROM_ISSUE = "2026-12-28"
VERDICTS = ("VAI", "OAI")       # NAI(지적 없음)는 483 이 있는 실사에 나올 수 없어 받지 않는다
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WL_PREFIX = "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/"


def load(path: "Path | None" = None) -> dict[str, Any]:
    p = path or DATA_FILE
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"schema_version": SCHEMA_VERSION, "cards": {}}


def tail(url: Any) -> str:
    return str(url or "").rstrip("/").split("/")[-1].lower()


def visible(issue: str) -> bool:
    return issue >= FROM_ISSUE or os.environ.get("GRM_REPLY_PREVIEW") == "1"


def problems(data: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if data.get("schema_version") != SCHEMA_VERSION:
        errs.append("schema_version")
    for cid, e in (data.get("cards") or {}).items():
        end = str(e.get("inspection_end") or "")
        if not re.match(r"^fda483-\d+$", cid) or not re.match(r"^\d{7,10}$", str(e.get("fei") or "")):
            errs.append(f"{cid}: 카드 id·FEI 형식")
        if not (_DAY.match(end) and _DAY.match(str(e.get("published") or ""))):
            errs.append(f"{cid}: 날짜 형식")
        if e.get("verdict") and e["verdict"] not in VERDICTS:
            errs.append(f"{cid}: 모르는 판정 {e['verdict']}")
        letters = e.get("letters") or []
        if not e.get("verdict") and not letters:
            errs.append(f"{cid}: 실을 기록이 없음")
        for w in letters:
            if w.get("fei") != e.get("fei") or w.get("inspection_end") != end:
                errs.append(f"{cid}: 서한의 FEI·실사 종료일이 483 과 다름")
            if not str(w.get("url") or "").startswith(_WL_PREFIX) or not _DAY.match(str(w.get("date") or "")) \
                    or w["date"] < end:
                errs.append(f"{cid}: 서한 주소·날짜")
            if not str(w.get("basis") or "").strip():
                errs.append(f"{cid}: 서한의 실사 날짜 문구 없음")
            for a in w.get("import_alerts") or []:
                if not re.match(r"^\d{2}-\d{2,3}$", str(a.get("no") or "")) or not _DAY.match(str(a.get("date") or "")) \
                        or a["date"] < end:
                    errs.append(f"{cid}: 수입경보 번호·날짜")
    return errs


def load_checked(path: "Path | None" = None) -> dict[str, Any]:
    data = load(path)
    errs = problems(data)
    if errs:
        raise ValueError("'이 회사의 그 뒤' 자료 검사 실패:\n  " + "\n  ".join(errs))
    return data


def events(entry: dict[str, Any], tr: Any) -> list[dict[str, str]]:
    """날짜순 줄. `sub` 는 그 날짜가 무슨 날인지다. 말은 업체 화면의 규제 이력과 같이 쓴다.

    판정일은 공개되지 않으므로 판정은 실사 줄에 함께 적는다. 경고서한은 서한에 적힌 날짜를 쓴다.
    앞뒤로 놓인 것이 원인과 결과는 아니다 — 화면에는 설명 문단 없이 날짜와 사실만 둔다(대표 지시 12-23).
    """
    grade = {"VAI": tr("VAI 경미"), "OAI": tr("OAI 중대")}
    rows = [{"date": entry["inspection_end"], "sub": tr("실사 종료"), "label": tr("FDA 실사"), "href": "",
             "text": grade.get(entry.get("verdict"), "")}]
    seen = set()
    for w in entry.get("letters") or []:
        for a in w.get("import_alerts") or []:
            if (a["no"], a["date"]) not in seen:
                seen.add((a["no"], a["date"]))
                rows.append({"date": a["date"], "sub": tr("등재"), "href": "",
                             "label": tr("FDA 수입경보 {no}", no=a["no"]), "text": ""})
        rows.append({"date": w["date"], "sub": tr("서한 날짜"), "label": tr("FDA 경고서한"), "href": w["url"], "text": ""})
    rows.append({"date": entry["published"], "sub": tr("공개"), "label": "Form 483", "href": "", "text": ""})
    return sorted(rows, key=lambda r: r["date"])
