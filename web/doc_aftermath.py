"""[이 실사 뒤 2026-12-25 · 대표 승인] 483 문서 페이지에 그 실사의 다음 공개 기록(판정·수입경보·경고서한)을 날짜순으로 붙인다.

정본은 `web/data/doc_aftermath.json` 하나이고 `doc_aftermath_refresh.py` 가 `grm-findings-docs.yml` 안에서 만든다.
화면은 이 파일만 읽는다. 연결 조건은 브리프 카드의 '이 회사의 그 뒤'(web/firm_aftermath.py)와 같고, 거기에
211 연결표(`firm_event_wl_link`)가 이은 서한을 더한다.
  · 실사 판정: 483 과 FEI·실사 종료일이 둘 다 같은 FDA 공개 판정.
  · 경고서한: 서한의 FEI 와 실사 종료일이 483 과 둘 다 같은 것(`link: fei`), 또는 211 표가 날짜·이름으로 이은 것 중
    우리 공개 문서의 업체 키가 483 과 같은 것(`link: name`). 같은 서한은 FDA 주소 끝으로 한 번만 싣는다.
  · 수입경보: 그 서한에 번호와 날짜가 적힌 것 가운데 실사 종료일과 서한 날짜 사이의 것.
공개 기록이 없으면 칸을 만들지 않는다. 없다는 것을 '조치 없음'·'없음'으로 쓰지 않는다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from firm_aftermath import VERDICTS, tail

DATA_FILE = Path(__file__).resolve().parent / "data" / "doc_aftermath.json"
SCHEMA_VERSION = 1
LINKS = ("fei", "name")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WL_PREFIX = "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/"


def empty() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "docs": {}}


def load(path: "Path | None" = None) -> dict[str, Any]:
    p = path or DATA_FILE
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else empty()


def firm_key_match(a: Any, b: Any) -> bool:
    """이름으로 이은 서한의 업체 대조 — 글자·숫자만 남겨 같아야 한다(법인 접미어 차이만 허용하지 않는다)."""
    norm = lambda s: re.sub(r"[^0-9a-z]", "", str(s or "").lower())  # noqa: E731
    return bool(norm(a)) and norm(a) == norm(b)


def problems(data: dict[str, Any]) -> list[str]:
    """화면에 거꾸로 된 경과·다른 법인 기록이 오르지 않게 막는 검사(빌드와 갱신이 같이 쓴다)."""
    errs: list[str] = []
    if data.get("schema_version") != SCHEMA_VERSION:
        errs.append("schema_version")
    for did, e in (data.get("docs") or {}).items():
        end = str(e.get("inspection_end") or "")
        if not re.match(r"^fda483-\d+$", did) or not re.match(r"^\d{7,10}$", str(e.get("fei") or "")):
            errs.append(f"{did}: 문서 id·FEI 형식")
        if not _DAY.match(end):
            errs.append(f"{did}: 실사 종료일 형식")
        if e.get("verdict") and e["verdict"] not in VERDICTS:
            errs.append(f"{did}: 모르는 판정 {e['verdict']}")
        letters = e.get("letters") or []
        if not e.get("verdict") and not letters:
            errs.append(f"{did}: 실을 기록이 없음")
        tails = [tail(w.get("url")) for w in letters]
        if len(set(tails)) != len(tails):
            errs.append(f"{did}: 같은 서한이 두 번")
        for w in letters:
            if w.get("link") not in LINKS:
                errs.append(f"{did}: 서한 연결 근거 없음")
            elif w["link"] == "fei" and w.get("fei") != e.get("fei"):
                errs.append(f"{did}: 서한 FEI 가 483 과 다름(다른 법인)")
            if w.get("inspection_end") != end:
                errs.append(f"{did}: 서한의 실사 종료일이 483 과 다름")
            day = str(w.get("date") or "")
            if not str(w.get("url") or "").startswith(_WL_PREFIX) or not _DAY.match(day):
                errs.append(f"{did}: 서한 주소·날짜 형식")
            elif day < end:
                errs.append(f"{did}: 서한 날짜가 실사 종료일보다 앞섬")
            for a in w.get("import_alerts") or []:
                ad = str(a.get("date") or "")
                if not re.match(r"^\d{2}-\d{2,3}$", str(a.get("no") or "")) or not _DAY.match(ad):
                    errs.append(f"{did}: 수입경보 번호·날짜 형식")
                elif not end <= ad <= day:
                    errs.append(f"{did}: 수입경보 날짜가 실사·서한 사이가 아님")
    return errs


def load_checked(path: "Path | None" = None) -> dict[str, Any]:
    data = load(path)
    errs = problems(data)
    if errs:
        raise ValueError("'이 실사 뒤' 자료 검사 실패:\n  " + "\n  ".join(errs))
    return data


def rows(entry: dict[str, Any], tr: Callable[..., str], letter_href: Callable[[str], str],
         alert_href: Callable[[str], str]) -> list[dict[str, str]]:
    """날짜순 줄. 483 자신의 '공개' 줄은 넣지 않는다(페이지 머리에 이미 있다).

    `letter_href(url)` 은 우리 경고서한 문서 주소(없으면 FDA 원문), `alert_href(no)` 는 수입경보 목록의 그 번호 거르기.
    판정일은 공개되지 않으므로 판정은 실사 줄에 함께 적는다. 앞뒤 순서가 원인과 결과라는 뜻은 아니다 —
    화면에는 설명 문단 없이 날짜와 사실만 둔다(대표 지시 12-23).
    """
    grade = {"VAI": tr("VAI 경미"), "OAI": tr("OAI 중대")}
    g = grade.get(entry.get("verdict") or "", "")
    out = [{"date": entry["inspection_end"], "sub": tr("실사 종료"),
            "label": tr("FDA 실사 · 판정 {grade}", grade=g) if g else tr("FDA 실사"), "href": "", "mark": ""}]
    seen: set[tuple[str, str]] = set()
    for w in entry.get("letters") or []:
        for a in w.get("import_alerts") or []:
            if (a["no"], a["date"]) in seen:
                continue
            seen.add((a["no"], a["date"]))
            out.append({"date": a["date"], "sub": tr("등재"), "label": tr("FDA 수입경보 {no}", no=a["no"]),
                        "href": alert_href(a["no"]), "mark": "on"})
        out.append({"date": w["date"], "sub": tr("서한 날짜"), "label": tr("FDA 경고서한"),
                    "href": letter_href(w["url"]), "mark": "on"})
    return sorted(out, key=lambda r: r["date"])
