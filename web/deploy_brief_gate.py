"""배포 직전 확인 — 저장소의 모든 브리프가 빌드 결과에 있는지. 하나라도 없으면 exit 1(배포하지 않음).

2026-12-23: 빌드 입력이 일부만 채워졌는데도 빌드는 성공해 12월 호가 없는 사이트가 배포됐다.
원본(web/data/briefs)과 결과(web/dist)를 직접 대조하므로 중간 단계가 무엇이든 빠진 호를 잡는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable


def missing_pages(data_dir: Path, dist_dir: Path,
                  has_english: Callable[[dict[str, Any]], bool] | None = None) -> list[str]:
    """빠진 것 목록. 국문·영문 브리프 페이지 전부와, 홈·목록·피드·사이트맵의 최신 호."""
    if has_english is None:
        from render import brief_has_english as has_english  # 영문 페이지가 나는 조건은 렌더러와 같은 함수
    briefs = [json.loads(p.read_text(encoding="utf-8")) for p in data_dir.glob("*.json")]
    if not briefs:
        return ["(브리프 원본 0개)"]
    out = []
    for prefix, group, extra in (("", briefs, ("sitemap.xml",)),
                                 ("en/", [b for b in briefs if has_english(b)], ())):
        dates = sorted(b["brief"]["publish_date"] for b in group)
        if not dates:
            continue
        out += [f"{prefix}briefs/{d}/index.html" for d in dates
                if not (dist_dir / f"{prefix}briefs" / d / "index.html").is_file()]
        for name in ("index.html", "archive/index.html", "rss.xml", *extra):
            f = dist_dir / (prefix + name)
            if not f.is_file() or f"briefs/{dates[-1]}/" not in f.read_text(encoding="utf-8"):
                out.append(f"{prefix}{name} 에 최신 호 {dates[-1]} 없음")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--dist", type=Path, required=True)
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    miss = missing_pages(args.data, args.dist)
    if miss:
        print("::error::빌드에 브리프가 빠졌습니다 — 배포하지 않습니다: " + ", ".join(miss))
        return 1
    print("브리프 전부 있음")
    return 0


if __name__ == "__main__":
    sys.exit(main())
