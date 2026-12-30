#!/usr/bin/env python3
"""국내 회사(mfds_permit_item.entp_key)와 해외 허가 회사를 잇는다(migration 246 foreign_firm_link).

저절로 잇는 것(auto)은 이름이 완전히 같을 때뿐이다. 다음을 모두 만족해야 한다.
  - 대소문자·문장부호·법인 표기의 긴 꼴/짧은 꼴만 다르다(foreign_permit_sync.holder_key 가 같다)
  - 법인 표기(Inc, Co Ltd …)가 들어 있다. 'MERCK' 처럼 상호만 있으면 어느 법인인지 알 수 없다
  - 그 영문 표기를 쓰는 국내 회사가 하나뿐이다
  - 국문 이름은 한국 법인인데(코리아·한국…) 영문 표기에 Korea 가 없는 경우가 아니다(본사 이름을 적은 것)
관계(relation)는 셋이다. same_company 같은 회사, affiliate 국내 본사의 계열, parent_group 한국 법인이 속한 해외 그룹의 회사.
회원 화면에서는 same_company 만 회원 자신의 허가이고, 나머지 둘은 회사 이름을 밝혀 따로 묶는다.
나머지는 까닭(basis)과 함께 candidate 로만 남긴다. 회원 화면에는 나가지 않고, 사람이 공식 자료의 주소를 확인해
evidence_url 을 적고 confirmed 로 바꾼 것만 나간다. confirmed·rejected 는 이 도구가 다시 건드리지 않는다.
"""
from __future__ import annotations

import collections
from typing import Any, Iterable

from foreign_permit_sync import holder_key

LEGAL = set("inc corp co ltd llc lp gmbh bv nv sa ag plc kft ab as oy srl spa kg uc eeig snc llp".split())
# 회사를 가르지 못하는 업종 낱말. 후보를 고를 때만 뺀다(auto 판정에는 쓰지 않는다).
GENERIC = set("pharm pharms pharma pharmaceutical pharmaceuticals biopharma biopharm laboratories labs laboratory "
              "healthcare hlthcare medical medcl and the of".split())
PLACES = set("usa us u s america korea europe eu uk ireland netherlands nl deutschland germany hungary austria japan "
             "canada international global".split())


def core(name: str) -> tuple[str, ...]:
    return tuple(w for w in holder_key(name).split() if w not in LEGAL and w not in GENERIC and w not in PLACES)


def _korean_arm_with_parent_name(entp_key: str, eng: str) -> bool:
    return ("코리아" in entp_key or "한국" in entp_key) and "korea" not in eng.lower() and "hankook" not in eng.lower()


def propose(domestic: Iterable[tuple[str, str]], firms: Iterable[tuple[str, str, str, int]]) -> list[dict[str, Any]]:
    """domestic = (entp_key, 영문명), firms = (country, holder_key, 표기, 판매 중 제품 수)."""
    dom = sorted({(k, (e or "").strip()) for k, e in domestic if k and core(e or "")})
    owners: dict[str, set[str]] = collections.defaultdict(set)
    for k, e in dom:
        owners[holder_key(e)].add(k)
    by_key: dict[str, list[tuple]] = collections.defaultdict(list)
    by_head: dict[str, list[tuple]] = collections.defaultdict(list)
    for f in sorted({(c, h, n, int(a)) for c, h, n, a in firms if h}):
        by_key[f[1]].append(f)
        c = core(f[2])
        if c:
            by_head[c[0]].append((c, f))
    out: dict[tuple, dict[str, Any]] = {}
    rank = {"exact_name": 0, "exact_name_unclear": 1, "same_name_other_form": 2, "name_starts_same": 3}

    def put(k: str, f: tuple, basis: str, relation: str) -> None:
        old = out.get((k, f[0], f[1]))
        if old and rank[old["basis"]] <= rank[basis]:
            return
        out[(k, f[0], f[1])] = {"entp_key": k, "country": f[0], "holder_key": f[1], "relation": relation, "basis": basis,
                               "status": "auto" if basis == "exact_name" else "candidate"}

    for k, e in dom:
        hk, dc = holder_key(e), core(e)
        clear = bool(set(hk.split()) & LEGAL) and len(owners[hk]) == 1 and not _korean_arm_with_parent_name(k, e)
        for f in by_key.get(hk, []):
            arm = _korean_arm_with_parent_name(k, e)
            put(k, f, "exact_name" if clear else "exact_name_unclear", "parent_group" if arm else "same_company")
        for fc, f in by_head.get(dc[0], []):
            if f[1] == hk or fc[:len(dc)] != dc:
                continue
            words = set(f[1].split())
            other = bool(words & PLACES) or "korea" in e.lower()
            put(k, f, "same_name_other_form" if fc == dc else "name_starts_same",
                "parent_group" if "코리아" in k or "한국" in k else
                "same_company" if fc == dc and not other else "affiliate")
    return [out[x] for x in sorted(out)]


def refresh(rpc: Any, today: str) -> dict[str, Any]:
    src = rpc("foreign_firm_link_sources", {})
    rows = propose([tuple(x) for x in src["domestic"]], [tuple(x) for x in src["firms"]])
    if not src["domestic"] or not src["firms"]:
        raise RuntimeError("국내 회사나 해외 회사 목록이 비어 있다")
    saved = rpc("foreign_firm_link_put", {"p_rows": rows, "p_today": today})
    return {"auto": sum(r["status"] == "auto" for r in rows), "candidate": sum(r["status"] == "candidate" for r in rows),
            "saved": saved}
