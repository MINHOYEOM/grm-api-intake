"""링크드인 해부판 슬롯 누락 감시 — 코드가 고른 해부 순위만큼 슬롯이 실제로 있는지 대조한다.

배경(2026-12-14 호): 코드(`ranked_anatomy_cards`)는 해부 가능한 서한을 2건으로 셌는데, 슬롯 작성자(대외홍보팀
Routine)는 2위 서한을 쓰지 않았다. 금요일 해부판(a2)이 404 로 조용히 빠졌고, PC 작업은 이것을 '해부 가능한 서한
1건뿐'으로 보고했다. 규칙(코드)과 작성자의 판단이 어긋나면 이 감시가 드러낸다.

판정: 최신 발행 호(또는 `--pub`)에서 순위 k(≤ MAX_PER_ISSUE)마다 `<발행일>.a{k}.v3.json`(a1 은 옛 `<발행일>.v3.json`
도 인정)이 있어야 한다. 없으면 그 순위를 '빠짐'으로 낸다. 슬롯이 순위보다 많으면(규칙이 빼는 서한을 썼으면)
'남음'으로 낸다. 표준 라이브러리만 쓴다.

    python web/linkedin_anatomy_gap.py --data web/data/briefs [--pub 2026-12-14] [--report gap.json]
    종료 코드: 0 = 일치, 1 = 어긋남(빠짐·남음), 2 = 입력 없음
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import linkedin_anatomy as la  # noqa: E402

MAX_PER_ISSUE = 2  # linkedin_grm.MAX_PER_ISSUE 와 같다(수=a1, 금=a2). 무거운 import 를 피하려고 값만 둔다.
SLOTS_DIR = HERE / "data" / "linkedin_anatomy"


def _pub_of(doc: dict) -> str:
    return str((doc.get("brief") or {}).get("publish_date") or "")


def latest_brief(data_dir: Path) -> Path | None:
    files = sorted(data_dir.glob("brief_web_*.json"))
    return files[-1] if files else None


def slot_exists(pub: str, rank: int, slots_dir: Path) -> bool:
    if (slots_dir / f"{pub}.a{rank}.v3.json").exists():
        return True
    return rank == 1 and (slots_dir / f"{pub}.v3.json").exists()


def check(doc: dict, slots_dir: Path = SLOTS_DIR) -> dict[str, Any]:
    pub = _pub_of(doc)
    ranked = la.ranked_anatomy_cards(doc)
    want = min(len(ranked), MAX_PER_ISSUE)
    missing = [dict(rank=k, id=str(ranked[k - 1].get("id")), title_issue=ranked[k - 1].get("title_issue"))
               for k in range(1, want + 1) if not slot_exists(pub, k, slots_dir)]
    extra = [k for k in range(want + 1, MAX_PER_ISSUE + 1) if slot_exists(pub, k, slots_dir)]
    return dict(pub=pub, expected=want, missing=missing, extra=extra, ok=not missing and not extra)


def message(r: dict) -> str:
    if r["ok"]:
        return f"{r['pub']}: 해부 슬롯 {r['expected']}편 — 규칙과 일치"
    parts = [f"{r['pub']}: 해부 슬롯이 규칙과 어긋난다(규칙상 {r['expected']}편)"]
    for m in r["missing"]:
        parts.append(f"- a{m['rank']} 빠짐: {m['id']} {m.get('title_issue') or ''} — 슬롯을 쓰거나, 해부할 수 없는 유형이면 "
                     f"linkedin_anatomy.anatomy_eligible 규칙에 그 유형을 넣는다")
    for k in r["extra"]:
        parts.append(f"- a{k} 남음: 규칙은 {r['expected']}편인데 a{k} 슬롯이 있다")
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", default=str(HERE / "data" / "briefs"))
    ap.add_argument("--slots", default=str(SLOTS_DIR))
    ap.add_argument("--pub", help="발행일 YYYY-MM-DD(기본: 최신 호)")
    ap.add_argument("--report", help="판정 JSON 을 쓸 경로")
    a = ap.parse_args(argv)
    data = Path(a.data)
    path = data / f"brief_web_{a.pub.replace('-', '_')}.json" if a.pub else latest_brief(data)
    if not path or not path.exists():
        print(f"브리프 없음: {path}", file=sys.stderr)
        return 2
    r = check(json.loads(path.read_text(encoding="utf-8")), Path(a.slots))
    print(message(r))
    if a.report:
        Path(a.report).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
