#!/usr/bin/env python3
"""hc_inspection_migration_check.py — HC 실사 DB(DHPID) 중단·복구 감시.

배경(2026-12-15 실측으로 바로잡음): Health Canada 는 **사이버보안 우려로 DHPID 를 스스로
내렸다**. 공식 안내 페이지(www.canada.ca, dcterms.modified 2026-11-20)에 "Website outages"
공지가 있고 복구 예정일은 없다. 옛 서버 `www.drug-inspections.canada.ca` 는 DNS·TCP 연결까지만
되고 응답이 없다(러너·국내 PC 동일 — IP 차단이 아니다).

★예전 판정("새 도메인으로 이전 중, GMP 미이전")은 오판이었다. `drug-inspection-results.canada.ca`
  는 정자·난자 기증 실사(Donor sperm and ova)용 별개 시스템이고(2024-01 부터 있었다), 공식
  페이지의 GMP 링크는 줄곧 옛 주소였다. 그 도메인에 GMP 가 생기기를 기다리는 신호는 오지 않는다.
  파일 이름의 "migration" 은 그때의 흔적이다(워크플로·문서가 이 이름으로 부른다).

그래서 복구 신호는 공식 안내 페이지에서 읽는다(읽기 전용, 비용 0):
  ① 중단 공지가 사라졌는가        ② 그 페이지가 가리키는 GMP 주소가 응답하는가
  ③ 그 GMP 링크가 수집기의 HC_HOST 와 같은가(복구 때 주소·구조가 바뀔 수 있다)

판정(verdict):
  outage          공지 있음 + GMP 주소 무응답 + 링크 그대로 — 원천 중단(보건부 공지, 외부). 조용히 기다린다
  restored        공지 없음 + GMP 주소 200 + 링크 그대로 — 복구. 소급 실행이 필요하다
  restored_moved  공지 없음 + GMP 주소 200 + 링크가 바뀜 — 복구됐지만 수집기 주소를 고쳐야 한다
  needs_review    신호가 엇갈린다(reasons 에 이유) — 사람이 한 번 본다
  unknown         공식 페이지를 못 읽었다 — 아무것도 단정하지 않는다

★읽기 실패 ≠ 공지 해제. 페이지를 못 읽었거나(HTTP·연결 실패) 읽은 것이 DHPID 안내 페이지로
  보이지 않으면 unknown 이다. 공지가 "없다"고 보려면 페이지가 제대로 읽혔고 중단을 뜻하는 말
  (offline·outage·unavailable·cybersecurity …)이 본문 어디에도 없어야 한다 — 문구가 바뀌어도
  이 낱말들이 남아 있으면 공지가 있는 것으로 본다. 그리고 공지가 없어도 GMP 주소가 응답하지
  않으면 restored 가 아니라 needs_review 다(두 신호가 모두 맞아야 복구).

사용:
  python hc_inspection_migration_check.py [--output report.json] [--timeout 20]

종료코드: 항상 0(진단 도구 — 원천이 내려가 있는 것은 이 스크립트의 실패가 아니다).
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import requests

NOTICE_PAGE = (
    "https://www.canada.ca/en/health-canada/services/inspecting-monitoring-drug-health-products/"
    "drug-health-product-inspections.html"
)
# 수집기(collect_hc_inspection_backfill.HC_HOST)와 같은 값이어야 한다 — 테스트가 잠근다.
# (수집기를 import 하지 않는 이유: 수집기는 Supabase 적재 모듈까지 끌고 온다.)
COLLECTOR_HOST = "https://www.drug-inspections.canada.ca"
EXPECTED_GMP_URL = f"{COLLECTOR_HOST}/gmp/index-en.html"
# 공식 페이지에서 GMP(의약품 실사) 버튼의 글자. 2026-12-15 실측.
GMP_LINK_TEXT = "drug inspections and establishment licences"

VERDICT_OUTAGE = "outage"
VERDICT_RESTORED = "restored"
VERDICT_RESTORED_MOVED = "restored_moved"
VERDICT_NEEDS_REVIEW = "needs_review"
VERDICT_UNKNOWN = "unknown"
# 사람에게 이슈로 알릴 판정. outage 는 조용히, unknown 은 실패 경보 쪽이 맡는다.
NOTIFY_VERDICTS = frozenset({VERDICT_RESTORED, VERDICT_RESTORED_MOVED, VERDICT_NEEDS_REVIEW})

NOTICE_PRESENT = "present"
NOTICE_ABSENT = "absent"
NOTICE_UNREADABLE = "unreadable"

# ★canada.ca(CDN)는 브라우저를 흉내 낸 UA 의 연결을 끊고 이 UA 에는 200 을 준다(2026-12-15 실측).
_UA = "GRM-source-check/1.0 (+https://grm-solutions.com)"

# 읽은 것이 DHPID 안내 페이지인지 — 오류 페이지·차단 페이지를 "공지 없음"으로 읽지 않기 위한 닻.
_PAGE_ANCHOR_RE = re.compile(r"inspections?\s+database|DHPID", re.I)
# 중단을 뜻하는 말. 실제 공지: "Website outages" / "... (DHPID) is temporarily offline while
# work is underway to restore service securely." 문구가 바뀌어도 이 중 하나는 남을 것으로 본다.
_OUTAGE_WORD_RE = re.compile(
    r"temporarily\s+offline|\boffline\b|\boutages?\b|\bunavailable\b|\bout\s+of\s+service\b"
    r"|cyber\s*security|restore\s+service",
    re.I,
)
_ANCHOR_RE = re.compile(r"""<a\b[^>]*?href=["']([^"']+)["'][^>]*>(.*?)</a>""", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_MAIN_RE = re.compile(r"<main\b.*?</main>", re.I | re.S)

HttpGet = Callable[..., Any]


def _get(http_get: HttpGet, url: str, timeout: int) -> tuple[int, str, str]:
    """(status, text, error). 연결 실패면 status=0 이고 error 에 예외 요약."""
    try:
        resp = http_get(url, timeout=timeout, headers={"User-Agent": _UA}, allow_redirects=True)
    except requests.RequestException as e:
        return 0, "", f"{type(e).__name__}: {str(e)[:200]}"
    return int(resp.status_code), resp.text or "", ""


def _plain(fragment: str) -> str:
    text = html_lib.unescape(_TAG_RE.sub(" ", fragment or "")).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _main_content(page_html: str) -> str:
    """본문(<main>)만. 없으면 전체 — 머리·꼬리 메뉴의 낱말로 공지를 오판하지 않기 위해서다."""
    m = _MAIN_RE.search(page_html or "")
    return m.group(0) if m else (page_html or "")


def notice_state(status: int, page_html: str) -> tuple[str, str]:
    """(present|absent|unreadable, 근거 한 줄).

    ★unreadable 이 기본값이다. absent 는 페이지가 200 이고 DHPID 안내 페이지로 보이며 중단을
      뜻하는 말이 본문에 하나도 없을 때만 나온다.
    """
    if status != 200:
        return NOTICE_UNREADABLE, f"HTTP {status}" if status else "연결 실패"
    main = _plain(_main_content(page_html))
    if not _PAGE_ANCHOR_RE.search(main):
        return NOTICE_UNREADABLE, "DHPID 안내 페이지로 보이지 않는다(본문에 database/DHPID 없음)"
    m = _OUTAGE_WORD_RE.search(main)
    if m:
        start = max(0, m.start() - 80)
        return NOTICE_PRESENT, main[start:m.end() + 120].strip()
    return NOTICE_ABSENT, ""


def find_gmp_link(page_html: str) -> str:
    """공식 페이지가 가리키는 GMP(의약품 실사) 주소. 못 찾으면 "".

    먼저 버튼 글자("Drug inspections and establishment licences")로 찾고, 없으면 경로에 `/gmp/`
    가 든 **바깥 호스트** 링크를 본다(canada.ca 자기 경로의 `/gmp/` 는 실사 DB 가 아니다).
    """
    anchors = [(href.strip(), _plain(body).lower())
               for href, body in _ANCHOR_RE.findall(_main_content(page_html))]
    for href, text in anchors:
        if text == GMP_LINK_TEXT and href.lower().startswith("http"):
            return href
    for href, _text in anchors:
        parts = urlsplit(href)
        if parts.scheme in ("http", "https") and "/gmp/" in parts.path.lower() + "/" \
                and parts.netloc.lower() not in ("www.canada.ca", "canada.ca"):
            return href
    return ""


def _same_url(a: str, b: str) -> bool:
    pa, pb = urlsplit(a), urlsplit(b)
    return (pa.scheme.lower(), pa.netloc.lower(), pa.path.rstrip("/")) == \
           (pb.scheme.lower(), pb.netloc.lower(), pb.path.rstrip("/"))


def _same_host(a: str, b: str) -> bool:
    pa, pb = urlsplit(a), urlsplit(b)
    return (pa.scheme.lower(), pa.netloc.lower()) == (pb.scheme.lower(), pb.netloc.lower())


def check(*, http_get: HttpGet | None = None, timeout: int = 20) -> dict[str, Any]:
    http_get = http_get or requests.get
    report: dict[str, Any] = {
        "notice_page_url": NOTICE_PAGE,
        "notice_page_status": 0,
        "notice": NOTICE_UNREADABLE,
        "notice_detail": "",
        "collector_host": COLLECTOR_HOST,
        "gmp_link": "",
        "gmp_link_changed": False,
        "gmp_host_changed": False,
        "gmp_probe_url": "",
        "gmp_status": 0,
        "gmp_error": "",
        "gmp_responding": False,
        "reasons": [],
        "checked": [],
        "verdict": VERDICT_UNKNOWN,
        "notify": False,
    }

    status, text, err = _get(http_get, NOTICE_PAGE, timeout)
    report["checked"].append({"url": NOTICE_PAGE, "status": status, "error": err})
    report["notice_page_status"] = status
    notice, detail = notice_state(status, text)
    report["notice"] = notice
    report["notice_detail"] = detail or err

    link = find_gmp_link(text) if notice != NOTICE_UNREADABLE else ""
    report["gmp_link"] = link
    if link:
        report["gmp_link_changed"] = not _same_url(link, EXPECTED_GMP_URL)
        report["gmp_host_changed"] = not _same_host(link, COLLECTOR_HOST)

    # GMP 주소 — 공식 페이지가 가리키는 곳. 링크를 못 찾았으면 수집기가 쓰는 옛 주소를 본다.
    probe_url = link or EXPECTED_GMP_URL
    g_status, _, g_err = _get(http_get, probe_url, timeout)
    report["checked"].append({"url": probe_url, "status": g_status, "error": g_err})
    report["gmp_probe_url"] = probe_url
    report["gmp_status"] = g_status
    report["gmp_error"] = g_err
    responding = g_status == 200
    report["gmp_responding"] = responding
    # 인증서 검증 실패는 서버가 TLS 까지는 답했다는 뜻이다 — 살아났을 수 있으니 사람이 본다.
    cert_failure = not g_status and "CERTIFICATE_VERIFY_FAILED" in g_err

    reasons: list[str] = report["reasons"]
    if notice == NOTICE_UNREADABLE:
        reasons.append(f"공식 안내 페이지를 못 읽었다({report['notice_detail']}) — 공지 해제로 보지 않는다")
        report["verdict"] = VERDICT_UNKNOWN
    else:
        if not link:
            reasons.append("공식 페이지에서 GMP 링크를 찾지 못했다(화면 구조가 바뀌었을 수 있다)")
        elif report["gmp_link_changed"]:
            reasons.append(f"공식 페이지의 GMP 링크가 바뀌었다: {link} (수집기 HC_HOST={COLLECTOR_HOST})")
        if cert_failure:
            reasons.append(f"GMP 주소가 TLS 로 답했지만 인증서 검증에 실패했다: {probe_url}")

        if notice == NOTICE_PRESENT:
            if responding:
                reasons.append(f"중단 공지가 남아 있는데 GMP 주소가 200 으로 응답한다: {probe_url}")
            report["verdict"] = VERDICT_NEEDS_REVIEW if reasons else VERDICT_OUTAGE
        else:  # NOTICE_ABSENT
            if responding and link:
                report["verdict"] = (VERDICT_RESTORED_MOVED if report["gmp_link_changed"]
                                     else VERDICT_RESTORED)
            else:
                if not responding and not cert_failure:
                    reasons.append(
                        f"중단 공지는 사라졌지만 GMP 주소가 응답하지 않는다: {probe_url} "
                        f"({g_err or f'HTTP {g_status}'})")
                report["verdict"] = VERDICT_NEEDS_REVIEW

    report["notify"] = report["verdict"] in NOTIFY_VERDICTS
    return report


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="HC 실사 DB(DHPID) 중단·복구 감시(읽기 전용)")
    p.add_argument("--output", help="JSON 리포트를 이 경로에도 기록.")
    p.add_argument("--timeout", type=int, default=20)
    args = p.parse_args(argv)

    report = check(timeout=args.timeout)
    payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    print(payload)
    if args.output:
        Path(args.output).write_text(payload, encoding="utf-8")
    return 0


__all__ = ["check", "find_gmp_link", "notice_state", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
