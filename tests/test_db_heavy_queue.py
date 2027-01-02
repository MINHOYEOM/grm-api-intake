#!/usr/bin/env python3
"""운영 DB 를 무겁게 쓰는 워크플로가 한 줄로 서는지(grm-db-heavy) 고정한다. 오프라인.

12-26 13:02 KST 멈춤: 큰 적용 직후 KG Link 와 문서 화면 갱신이 같은 초에 시작해 겹쳐 돌았다.
GitHub concurrency 의 기본값은 그룹마다 대기 1건만 남기고 나머지를 취소한다. `queue: max` 는 100건까지 줄 세운다
(docs.github.com 'Control workflow concurrency'). 이것이 빠지면 예약 실행이나 push 적용이 조용히 사라진다.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"
HEAVY = {
    "grm-kg-link.yml": "link",
    "grm-findings-translate-apply.yml": "apply",
    "grm-findings-detail-apply.yml": "apply",
    "grm-findings-docs.yml": "refresh",
    "grm-findings-facets.yml": "refresh",
    "grm-findings-refresh-bundle.yml": "refresh",
    "grm-monthly-topics.yml": "refresh",
    "grm-deficiency-cases-refresh.yml": "refresh",
    "grm-clause-outcome-refresh.yml": "refresh",
    "grm-fda-citation-firms-refresh.yml": "refresh",
    "grm-cfr-refs-fix.yml": "fix",
    "grm-mfds-signal-products.yml": "link",
    "grm-product-change-candidates.yml": "link",
    "grm-ema-nitrosamines.yml": "load",
    "grm-ema-signals.yml": "load",
    "grm-mhra-signals.yml": "load",
    "grm-foreign-permit-sync.yml": "load",
    "grm-foreign-maker-sync.yml": "load",
    "grm-mfds-validity-sync.yml": "sync",
    "grm-mfds-quasi-dmf-sync.yml": "sync",
    "grm-source-reconcile.yml": "reconcile",
    "grm-glossary-cases.yml": "refresh",
}
# 한 워크플로에서 줄을 서는 두 번째 잡
ALSO = {"grm-source-reconcile.yml": "content"}


def _text(name: str) -> str:
    return (WF / name).read_text(encoding="utf-8")


def _block(text: str, key: str, indent: int) -> str:
    """`key:` 아래에 더 깊게 들여 쓴 부분. 그 깊이에 정확히 하나 있어야 한다(없거나 둘이면 실패)."""
    lines = text.splitlines()
    pad = " " * indent
    heads = [i for i, l in enumerate(lines) if re.match(rf"{pad}{re.escape(key)}:\s*(#.*)?$", l)]
    if len(heads) != 1:
        raise AssertionError(f"{key}: (들여쓰기 {indent}) 가 {len(heads)}개 — 1개여야 한다")
    out = []
    for line in lines[heads[0] + 1:]:
        if line.strip() and not line.lstrip().startswith("#") and len(line) - len(line.lstrip()) <= indent:
            break
        out.append(line)
    return "\n".join(out)


def _concurrency(text: str, indent: int) -> dict[str, str]:
    """concurrency 블록의 모든 값(주석 제외). 같은 키가 두 번이면 실패."""
    pairs = re.findall(r"(?m)^\s*([\w-]+):\s*([^#\n]*?)\s*(?:#.*)?$", _block(text, "concurrency", indent))
    out = dict(pairs)
    if len(out) != len(pairs):
        raise AssertionError(f"concurrency 키 중복: {pairs}")
    return out


def _name(name: str) -> str:
    return re.search(r"(?m)^name:\s*(.+?)\s*$", _text(name)).group(1)


class HeavyQueue(unittest.TestCase):
    def test_heavy_jobs_share_one_queue_without_cancelling(self):
        for name, job in [*HEAVY.items(), *ALSO.items()]:
            self.assertEqual(_concurrency(_block(_block(_text(name), "jobs", 0), job, 2), 4),
                             {"group": "grm-db-heavy", "cancel-in-progress": "false", "queue": "max"}, name)

    def test_nobody_joins_the_group_with_other_settings(self):
        users = {p.name for p in WF.glob("*.yml") if re.search(r"group:\s*[\"']?grm-db-heavy", p.read_text(encoding="utf-8"))}
        self.assertEqual(users, set(HEAVY))
        for name in HEAVY:
            self.assertEqual(len(re.findall(r"(?m)^\s+group:\s*[\"']?grm-db-heavy", _text(name))), 1 + (name in ALSO), name)

    def test_push_applies_never_lose_a_batch_while_waiting(self):
        for name in ("grm-findings-translate-apply.yml", "grm-findings-detail-apply.yml"):
            self.assertEqual(_concurrency(_text(name), 0),
                             {"group": name[len("grm-"):-len(".yml")], "cancel-in-progress": "false", "queue": "max"}, name)

    def test_no_job_waits_for_another_member(self):
        # 줄 안의 잡이 같은 줄의 다른 워크플로를 부르고 기다리면 영원히 멈춘다.
        for name in HEAVY:
            text = _text(name)
            for other in HEAVY:
                self.assertNotIn(f"gh workflow run {other}", text, name)

    def test_health_check_follows_heavy_work(self):
        run = _block(_block(_text("grm-db-io-health.yml"), "on", 0), "workflow_run", 2)
        listed = re.findall(r"(?m)^\s*-\s+(.+?)\s*$", _block(run, "workflows", 4))
        self.assertEqual(set(listed), {_name(n) for n in (
            "grm-kg-link.yml", "grm-findings-translate-apply.yml", "grm-findings-detail-apply.yml", "grm-findings-docs.yml",
            "grm-findings-refresh-bundle.yml")})
        self.assertRegex(run, r"(?m)^    types: \[completed\]$")


if __name__ == "__main__":
    unittest.main()
