#!/usr/bin/env python3
"""운영 DB 를 무겁게 쓰는 워크플로가 한 줄로 서는지(grm-db-heavy) 고정한다. 오프라인.

12-26 13:02 KST 멈춤: 큰 적용 직후 KG Link 와 문서 화면 갱신이 같은 초에 시작해 겹쳐 돌았다.
GitHub concurrency 의 기본값은 그룹마다 대기 1건만 남기고 나머지를 취소한다. `queue: max` 는 100건까지 줄 세운다
(docs.github.com 'Control workflow concurrency'). 이것이 빠지면 예약 실행이나 push 적용이 조용히 사라진다.
"""
from __future__ import annotations

import unittest
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"
HEAVY = {
    "grm-kg-link.yml": "link",
    "grm-findings-translate-apply.yml": "apply",
    "grm-findings-detail-apply.yml": "apply",
    "grm-findings-docs.yml": "refresh",
    "grm-monthly-topics.yml": "refresh",
    "grm-deficiency-cases-refresh.yml": "refresh",
    "grm-clause-outcome-refresh.yml": "refresh",
    "grm-fda-citation-firms-refresh.yml": "refresh",
}


def _load(name: str) -> dict:
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


class HeavyQueue(unittest.TestCase):
    def test_heavy_jobs_share_one_queue_without_cancelling(self):
        for name, job in HEAVY.items():
            self.assertEqual(_load(name)["jobs"][job]["concurrency"],
                             {"group": "grm-db-heavy", "cancel-in-progress": False, "queue": "max"}, name)

    def test_nobody_joins_the_group_with_other_settings(self):
        users = {p.name for p in WF.glob("*.yml") if "group: grm-db-heavy" in p.read_text(encoding="utf-8")}
        self.assertEqual(users, set(HEAVY))

    def test_push_applies_never_lose_a_batch_while_waiting(self):
        for name in ("grm-findings-translate-apply.yml", "grm-findings-detail-apply.yml"):
            c = _load(name)["concurrency"]
            self.assertEqual((c["cancel-in-progress"], c["queue"]), (False, "max"), name)

    def test_no_job_waits_for_another_member(self):
        # 줄 안의 잡이 같은 줄의 다른 워크플로를 부르고 기다리면 영원히 멈춘다.
        for name in HEAVY:
            text = (WF / name).read_text(encoding="utf-8")
            for other in HEAVY:
                self.assertNotIn(f"gh workflow run {other}", text, name)

    def test_health_check_follows_heavy_work(self):
        wf = _load("grm-db-io-health.yml")
        on = wf.get("on", wf.get(True))
        names = {_load(n)["name"] for n in HEAVY}
        self.assertTrue(on["workflow_run"]["workflows"])
        self.assertLessEqual(set(on["workflow_run"]["workflows"]), names)
        self.assertEqual(on["workflow_run"]["types"], ["completed"])


if __name__ == "__main__":
    unittest.main()
