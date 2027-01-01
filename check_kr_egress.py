"""kr-egress 함수 배포 뒤 확인 — 거절해야 할 것은 거절하는지, 허가 목록 전체를 끝까지 받는지.

  python check_kr_egress.py auth            인증·주소 제한(원 서버는 허용 네 곳만 한 번씩 친다)
  python check_kr_egress.py permit-pages    허가 목록 전 쪽을 중계로만 받는다. DB 는 건드리지 않는다

환경변수: GRM_KR_RELAY_URL, GRM_KR_RELAY_KEY, SUPABASE_ANON_KEY(auth), DATA_GO_KR_SERVICE_KEY(permit-pages).
출력에는 이름·상태·바이트 수·시간·줄 수만 싣는다. 주소와 열쇠는 찍지 않는다.
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import sys
import time

import grm_common as gc
import mfds_permit_sync as permit

ALLOWED = ("www.mfds.go.kr", "nedrug.mfds.go.kr", "www.law.go.kr", "apis.data.go.kr")
REFUSED_TARGETS = {
    "목록 밖 호스트": "https://example.com/",
    "이름을 덧붙인 호스트": f"https://{ALLOWED[0]}.example.com/",
    "다른 포트": f"https://{ALLOWED[0]}:8443/",
    "user@host": f"https://user@{ALLOWED[0]}/",
    "허용 이름@밖 호스트": f"https://{ALLOWED[0]}@example.com/",
    "IPv4 주소": "https://127.0.0.1/",
    "IPv6 주소": "https://[::1]/",
    "http 가 아닌 주소": f"ftp://{ALLOWED[0]}/",
}


def forged_service_role() -> str:
    """역할은 service_role 이지만 서명이 가짜인 열쇠. 게이트웨이 서명 확인(verify_jwt)이 꺼지면 통과해 버린다."""
    def part(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    head = part(b'{"alg":"HS256","typ":"JWT"}')
    body = part(json.dumps({"role": "service_role", "iss": "supabase", "exp": int(time.time()) + 3600}).encode())
    return f"{head}.{body}.{part(bytes(32))}"


def check_auth(redirect_url: str = "") -> int:
    key = os.environ.get("GRM_KR_RELAY_KEY", "").strip()
    anon = os.environ.get("SUPABASE_ANON_KEY", "").strip()
    if not (os.environ.get("GRM_KR_RELAY_URL", "").strip() and key and anon):
        print("FAIL GRM_KR_RELAY_URL·GRM_KR_RELAY_KEY·SUPABASE_ANON_KEY 가 필요하다")
        return 1
    ping = {"ping": True}
    failed = 0

    def report(name: str, ok: bool, detail: str) -> None:
        nonlocal failed
        failed += not ok
        print(f"{'OK  ' if ok else 'FAIL'} {name}: {detail}")

    def call(name: str, payload: dict, token: str | None, ok, **kw) -> None:
        try:
            resp = gc.kr_relay_call(payload, token, **kw)
        except Exception as e:  # noqa: BLE001 - 예외 글에는 주소가 실릴 수 있다
            report(name, False, type(e).__name__)
            return
        relayed = resp.headers.get("x-kr-relay") == "1"
        code = resp.headers.get("x-kr-relay-error") or ""
        report(name, ok(resp, relayed, code), f"status={resp.status_code} {code or ('전달' if relayed else '')}")

    def refused(resp, relayed, code):
        return not relayed and resp.status_code in (401, 403)

    call("인증 없음 거절", ping, None, refused)
    call("anon 열쇠 거절", ping, anon, refused, apikey=anon)
    call("틀린 열쇠 거절", ping, "wrong-key", refused)
    call("서명을 꾸민 service_role 거절", ping, forged_service_role(), refused)
    call("서비스 열쇠 통과(서울 실행)", ping, key,
         lambda r, relayed, c: relayed and r.json().get("region") == gc.KR_RELAY_REGION)
    for name, target in REFUSED_TARGETS.items():
        call(f"{name} 거절", {"url": target}, key, lambda r, relayed, code: code == "target_not_allowed")
    if redirect_url:
        call("밖으로 나가는 리디렉션 거절", {"url": redirect_url}, key,
             lambda r, relayed, code: code == "redirect_blocked")
    else:
        print("SKIP 밖으로 나가는 리디렉션: 그런 실제 주소를 주지 않았다(--redirect-url). 단위 시험만 확인")
    for host in ALLOWED:
        call(f"{host} 통과", {"url": f"https://{host}/", "timeout": 60}, key, lambda r, relayed, code: relayed)
    print(f"실패 {failed}건")
    return 1 if failed else 0


def check_permit_pages(max_pages: int = 0, delay: float = 0.5, sleep=time.sleep) -> int:
    key = (os.environ.get("DATA_GO_KR_SERVICE_KEY") or os.environ.get("DATA_GO_KR_KEY") or "").strip()
    if not key:
        print("FAIL DATA_GO_KR_SERVICE_KEY 가 필요하다")
        return 1
    page, last, rows, size, total, slowest = 1, 1, 0, 0, 0, 0.0
    while page <= last:
        params = {"serviceKey": key, "type": "json", "numOfRows": permit.PAGE_SIZE, "pageNo": page}
        started = time.monotonic()
        try:
            resp = gc.kr_relay_get(permit.PERMIT_DTL_API, params=params, timeout=140)
            body = resp.content
            took = time.monotonic() - started
            if resp.status_code != 200:
                raise RuntimeError(f"status={resp.status_code}")
            items, total = permit.parse_response(resp.json())   # 끝이 잘리면 JSON 이 깨진다
        except Exception as e:  # noqa: BLE001 - 예외 글에는 주소가 실릴 수 있다
            why = getattr(e, "reason", "") or (str(e) if str(e).startswith("status=") else "")
            print(f"FAIL {page}쪽 {type(e).__name__} {why} {time.monotonic() - started:.1f}s")
            return 1
        last = max(1, math.ceil(total / permit.PAGE_SIZE))
        rows += len(items)
        size += len(body)
        slowest = max(slowest, took)
        print(f"{page}/{last} status={resp.status_code} bytes={len(body)} seconds={took:.1f} rows={len(items)}", flush=True)
        if not items or (page < last and len(items) != permit.PAGE_SIZE):
            print(f"FAIL {page}쪽 줄 수 부족")
            return 1
        if max_pages and page >= max_pages:
            print(f"OK   {page}쪽까지만 확인(--max-pages) bytes={size} rows={rows} slowest={slowest:.1f}s")
            return 0
        page += 1
        sleep(delay)
    ok = rows == total
    print(f"{'OK  ' if ok else 'FAIL'} pages={last} rows={rows}/{total} bytes={size} slowest={slowest:.1f}s")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("auth", "permit-pages"))
    ap.add_argument("--redirect-url", default="")
    ap.add_argument("--max-pages", type=int, default=0)
    args = ap.parse_args(argv)
    if args.mode == "auth":
        return check_auth(args.redirect_url)
    return check_permit_pages(args.max_pages)


if __name__ == "__main__":
    sys.exit(main())
