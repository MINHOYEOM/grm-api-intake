"""2026-12-23 — 링크 점검이 시간 제한에 끊겨 최신 호가 빠진 채 배포된 일의 재발 방지."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
import deploy_brief_gate as gate  # noqa: E402
import linkcheck  # noqa: E402

DATES = ("2026-11-30", "2026-12-07", "2026-12-14")


def _briefs(d: Path) -> None:
    d.mkdir()
    for x in DATES:
        card = {"links": {"official": f"https://example.com/{x}"}, "official_url": f"https://example.com/{x}",
                "link_check": {}}
        (d / f"brief_web_{x.replace('-', '_')}.json").write_text(
            json.dumps({"brief": {"publish_date": x}, "cards": [card]}), encoding="utf-8")


class InterruptedLinkCheck(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = Path(self._t.name)
        _briefs(self.tmp / "data")

    def test_all_briefs_survive_a_kill_midway_and_newest_goes_first(self):
        seen = []

        def killed(url):
            seen.append(url)
            raise KeyboardInterrupt      # 시간 제한으로 끊긴 상황
        orig = linkcheck.enrich_brief
        linkcheck.enrich_brief = lambda b, c: c(b["brief"]["publish_date"])
        self.addCleanup(setattr, linkcheck, "enrich_brief", orig)
        with self.assertRaises(KeyboardInterrupt):
            linkcheck.run(self.tmp / "data", self.tmp / "out", checker=killed)
        self.assertEqual(seen, [DATES[-1]])
        got = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (self.tmp / "out").glob("*")}
        want = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (self.tmp / "data").glob("*")}
        self.assertEqual(got, want)


class DeployGate(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = Path(self._t.name)
        _briefs(self.tmp / "data")
        self.dist = self.tmp / "dist"
        for x in DATES:
            (self.dist / "briefs" / x).mkdir(parents=True)
            (self.dist / "briefs" / x / "index.html").write_text("x", encoding="utf-8")
        (self.dist / "archive").mkdir()
        self._link(DATES[-1])

    def _link(self, d):
        for p in ("index.html", "archive/index.html"):
            (self.dist / p).write_text(f'<a href="briefs/{d}/index.html">', encoding="utf-8")

    def _rc(self):
        return gate.main(["--data", str(self.tmp / "data"), "--dist", str(self.dist)])

    def test_complete_build_passes(self):
        self.assertEqual(self._rc(), 0)

    def test_missing_brief_blocks(self):
        (self.dist / "briefs" / DATES[1] / "index.html").unlink()
        self.assertEqual(self._rc(), 1)

    def test_home_pointing_at_an_older_brief_blocks(self):
        self._link(DATES[0])
        self.assertEqual(self._rc(), 1)

    def test_empty_source_blocks(self):
        for p in (self.tmp / "data").glob("*.json"):
            p.unlink()
        self.assertEqual(self._rc(), 1)

    def test_workflow_runs_the_gate_between_build_and_deploy(self):
        y = (ROOT / ".github/workflows/grm-web-deploy.yml").read_text(encoding="utf-8")
        self.assertLess(y.index("python web/render.py --data"), y.index("python web/deploy_brief_gate.py"))
        self.assertLess(y.index("python web/deploy_brief_gate.py"), y.index("pages deploy"))
        step = y[y.index("- name: Every brief is in the build"):]
        self.assertNotIn("continue-on-error", step[:step.index("- name:", 10)])


if __name__ == "__main__":
    unittest.main()
