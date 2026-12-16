#!/usr/bin/env python3
"""FDA 경고서한 편지 페이지를 다시 받아 수신인 주소의 나라를 읽는다 — 드라이런 전용(쓰기 0).

## 왜 (2026-12-16 기본 축 점검 #3)

경고서한 1,344건 전부 국가 값이 비어 있었다. 편지 본문(`wl_body_full`)은 인사말 뒤부터라 주소가 없고,
수집기도 주소 블록을 읽지 않았다. 앞으로 들어오는 편지는 수집기(`collect_intake.wl_recipient_country`)가
같은 함수로 채운다. 이 스크립트는 **과거분**을 같은 함수로 다시 읽어 결과 JSON 을 만든다.

DB 반영은 이 결과와 다른 근거(FEI·업체 실사 기록)를 합쳐 마이그레이션 192 의 규칙(근거가 한 나라로 모일 때만)
으로 한다. 이 스크립트는 DB 에 쓰지 않는다.

입력: URL 또는 FDA 경고서한 슬러그를 공백/줄바꿈으로 나열한 파일.
출력: [{"url", "status", "recipient_country"}] JSON. 중간에 끊겨도 이미 받은 URL 은 건너뛴다(이어받기).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import collect_intake as ci

WL_PREFIX = "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/"


def _urls(path: str) -> list[str]:
    with open(path, encoding="utf-8") as fh:
        tokens = fh.read().split()
    return [t if t.startswith("http") else WL_PREFIX + t for t in tokens]


def run(urls: list[str], out_path: str, sleep: float) -> dict[str, int]:
    done: dict[str, dict] = {}
    if os.path.exists(out_path):
        with open(out_path, encoding="utf-8") as fh:
            done = {r["url"]: r for r in json.load(fh)}
    counts = {"fetched": 0, "skipped": 0, "country": 0, "no_country": 0, "failed": 0}
    for i, url in enumerate(urls):
        if url in done and done[url]["status"] == ci.WL_BODY_STATUS_OK:
            counts["skipped"] += 1
            continue
        html, status = ci._fetch_wl_letter_html(url)
        if status == ci.WL_BODY_STATUS_BOT_BLOCK:
            print(f"[wl-country] FDA 봇 차단 — {i}번째에서 멈춤", flush=True)
            break
        country = ci.wl_recipient_country(ci._wl_html_to_text(html)) if html else ""
        done[url] = {"url": url, "status": status, "recipient_country": country}
        counts["fetched"] += 1
        counts["country" if country else ("no_country" if html else "failed")] += 1
        if counts["fetched"] % 25 == 0:
            _save(done, out_path)
            print(f"[wl-country] {i + 1}/{len(urls)} {counts}", flush=True)
        time.sleep(sleep)
    _save(done, out_path)
    return counts


def _save(done: dict[str, dict], out_path: str) -> None:
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(list(done.values()), fh, ensure_ascii=False, indent=0)
    os.replace(tmp, out_path)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("input", help="URL·슬러그 목록 파일")
    ap.add_argument("output", help="결과 JSON(이어받기)")
    ap.add_argument("--sleep", type=float, default=1.2, help="요청 사이 쉬는 초(기본 1.2)")
    args = ap.parse_args(argv)
    counts = run(_urls(args.input), args.output, args.sleep)
    print(f"[wl-country] 끝 {counts}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
