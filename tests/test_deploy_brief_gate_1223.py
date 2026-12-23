"""2026-12-23 — 링크 점검이 시간 제한에 끊겨 최신 호가 빠진 채 배포된 일의 재발 방지."""
import json
import subprocess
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


    def test_a_real_timeout_kill_keeps_every_brief(self):
        """배포의 시간 제한처럼 프로세스를 밖에서 죽인다 — 첫(최신) 호 점검에서 멈춰 있을 때."""
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import linkcheck; from pathlib import Path\n"
                "def slow(b, c): print('점검', flush=True); time.sleep(60)\n"
                "linkcheck.enrich_brief = slow\n"
                "linkcheck.run(Path(sys.argv[2]), Path(sys.argv[3]), checker=lambda u: 'ok')")
        p = subprocess.Popen([sys.executable, "-X", "utf8", "-c", code, str(ROOT / "web"),
                              str(self.tmp / "data"), str(self.tmp / "out")], stdout=subprocess.PIPE)
        p.stdout.readline()
        p.kill()
        p.wait()
        p.stdout.close()
        self.assertEqual({f.name for f in (self.tmp / "out").glob("*.json")},
                         {f.name for f in (self.tmp / "data").glob("*.json")})
        for f in (self.tmp / "out").glob("*.json"):
            json.loads(f.read_text(encoding="utf-8"))


class DeployGate(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = Path(self._t.name)
        _briefs(self.tmp / "data")
        self.dist = self.tmp / "dist"
        for pre in ("", "en/"):
            for x in DATES:
                (self.dist / f"{pre}briefs" / x).mkdir(parents=True)
                (self.dist / f"{pre}briefs" / x / "index.html").write_text("x", encoding="utf-8")
            (self.dist / f"{pre}archive").mkdir()
        self.surfaces = [pre + n for pre in ("", "en/") for n in ("index.html", "archive/index.html", "rss.xml")]
        self.surfaces.append("sitemap.xml")
        for n in self.surfaces:
            self._link(n, DATES[-1])

    def _link(self, name, d):
        (self.dist / name).write_text(f'<a href="briefs/{d}/index.html">', encoding="utf-8")

    def _missing(self, has_english=lambda b: True):
        return gate.missing_pages(self.tmp / "data", self.dist, has_english)

    def test_complete_build_passes(self):
        self.assertEqual(self._missing(), [])

    def test_missing_korean_or_english_brief_is_caught(self):
        for pre in ("", "en/"):
            f = self.dist / f"{pre}briefs" / DATES[1] / "index.html"
            f.unlink()
            self.assertEqual(self._missing(), [f"{pre}briefs/{DATES[1]}/index.html"])
            f.write_text("x", encoding="utf-8")

    def test_every_surface_must_name_the_newest_brief(self):
        for n in self.surfaces:
            with self.subTest(n):
                self._link(n, DATES[0])
                self.assertEqual(self._missing(), [f"{n} 에 최신 호 {DATES[-1]} 없음"])
                self._link(n, DATES[-1])

    def test_korean_only_brief_needs_no_english_page(self):
        (self.dist / "en/briefs" / DATES[-1] / "index.html").unlink()
        for n in self.surfaces:
            if n.startswith("en/"):
                self._link(n, DATES[1])
        self.assertEqual(self._missing(lambda b: b["brief"]["publish_date"] != DATES[-1]), [])

    def test_exit_code_blocks_the_deploy(self):
        argv = ["--data", str(self.tmp / "data"), "--dist", str(self.dist)]
        orig = gate.missing_pages
        self.addCleanup(setattr, gate, "missing_pages", orig)
        gate.missing_pages = lambda *a: []
        self.assertEqual(gate.main(argv), 0)
        gate.missing_pages = lambda *a: ["x"]
        self.assertEqual(gate.main(argv), 1)

    def test_empty_source_blocks(self):
        for p in (self.tmp / "data").glob("*.json"):
            p.unlink()
        self.assertTrue(self._missing())

    def test_workflow_runs_the_gate_between_build_and_deploy(self):
        y = (ROOT / ".github/workflows/grm-web-deploy.yml").read_text(encoding="utf-8")
        self.assertLess(y.index("python web/render.py --data"), y.index("python web/deploy_brief_gate.py"))
        self.assertLess(y.index("python web/deploy_brief_gate.py"), y.index("pages deploy"))
        step = y[y.index("- name: Every brief is in the build"):]
        self.assertNotIn("continue-on-error", step[:step.index("- name:", 10)])


if __name__ == "__main__":
    unittest.main()
