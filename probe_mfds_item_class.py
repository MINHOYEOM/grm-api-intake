#!/usr/bin/env python3
"""식약처 의약품 제품 허가정보 — 업체 하나로 제품·원료·첨가제·허가사항이 얼마나 오는지 실측(읽기 전용)."""
from __future__ import annotations
import collections, json, os, sys, time
from grm_common import http_get_json, mask_service_key

BASE = "https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08/"
LIST, DTL, MCPN = "getDrugPrdtPrmsnInq08", "getDrugPrdtPrmsnDtlInq08", "getDrugPrdtMcpnDtlInq08"
FIRMS = ["안국약품", "삼천당제약", "현진제약"]
KEY = (os.environ.get("DATA_GO_KR_SERVICE_KEY") or os.environ.get("DATA_GO_KR_KEY") or "").strip()


def call(op, rows=100, page=1, **kw):
    t = time.time()
    try:
        d = http_get_json(BASE + op, params={"serviceKey": KEY, "type": "json", "numOfRows": rows, "pageNo": page, **kw},
                          timeout=60, retries=1)
    except Exception as e:  # noqa: BLE001
        print(f"  [{op} {kw} p{page}] 실패 {type(e).__name__}: {mask_service_key(str(e))[:300]}")
        return None, []
    b = (d.get("body") if isinstance(d, dict) else None) or ((d.get("response") or {}).get("body") or {})
    it = b.get("items") or []
    if isinstance(it, dict):
        it = it.get("item") or [it]
    it = [x.get("item", x) if isinstance(x, dict) else x for x in it]
    print(f"  [{op} {kw} rows={rows} p{page}] 전체 {b.get('totalCount')} · 받음 {len(it)} · {len(json.dumps(it, ensure_ascii=False).encode())//1024}KB · {time.time()-t:.1f}초")
    return b.get("totalCount"), it


def cut(v, n=260):
    s = "" if v is None else str(v)
    return s if len(s) <= n else s[:n] + f"…({len(s)}자)"


def main():
    if not KEY:
        print("키 없음"); return 2
    print("== 1. 전체 규모"); call(LIST, 1); call(DTL, 1); call(MCPN, 1)
    for firm in FIRMS:
        print(f"\n== 2. {firm}")
        total, rows = call(LIST, 100, entp_name=firm)
        for p in range(2, int(total or 0) // 100 + 2):
            if (p - 1) * 100 < int(total or 0):
                rows += call(LIST, 100, p, entp_name=firm)[1]
        print("  업체명 표기:", collections.Counter(r.get("ENTP_NAME") for r in rows).most_common(8))
        print("  상태:", collections.Counter(r.get("CANCEL_NAME") for r in rows).most_common(8), "| 중복 품목코드:", len(rows) - len({r.get("ITEM_SEQ") for r in rows}))
        if rows:
            print("  목록 칸:", {k: sum(1 for r in rows if r.get(k)) for k in rows[0]})
        dt, dr = call(DTL, 100, entp_name=firm)          # 상세를 업체 단위로 한 번에 받을 수 있는가
        if dr:
            size = {k: sum(len(str(r.get(k) or "").encode()) for r in dr) // 1024 for k in dr[0]}
            print("  상세 채움 수:", {k: sum(1 for r in dr if r.get(k)) for k in dr[0]})
            print("  상세 용량KB(큰 것):", dict(sorted(size.items(), key=lambda x: -x[1])[:8]))
            for r in dr[:2]:
                print("  --- 상세 예")
                for k, v in r.items():
                    print(f"    {k}: {cut(v)}")
            hits = [r for r in dr if "카보머" in str(r.get("INGR_NAME")) or "카르복시비닐" in str(r.get("INGR_NAME"))]
            print("  첨가제에 카보머류:", [(r.get("ITEM_NAME"), cut(r.get("INGR_NAME"), 400)) for r in hits[:4]])
        mt, mr = call(MCPN, 100, entp_name=firm)
        for r in mr[:4]:
            print("  주성분 예:", cut(json.dumps(r, ensure_ascii=False), 500))
    print("\n== 3. 띄어쓰기·법인꼴·일부 이름으로도 찾히는가")
    for q in ("(주)안국약품", "안국약품(주)", "안국", "삼천당"):
        _, r = call(LIST, 100, entp_name=q)
        print("    ", collections.Counter(x.get("ENTP_NAME") for x in r).most_common(5))
    print("\n== 4. 바뀐 것만 받을 수 있는가")
    for kw in ({"start_change_date": "20261201", "end_change_date": "20261228"}, {"change_date": "20261222"},
               {"start_item_permit_date": "20261201", "end_item_permit_date": "20261228"}):
        call(LIST, 5, **kw); call(DTL, 5, **kw)
    print("\n== 5. 한 번에 몇 줄까지"); call(DTL, 500); call(LIST, 500)
    return 0


if __name__ == "__main__":
    sys.exit(main())
