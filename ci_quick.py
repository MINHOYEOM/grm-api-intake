#!/usr/bin/env python3
"""PR 의 전체 시험(6개 조, 한 번에 약 80분어치 실행기) 앞에서 1분 안에 알 수 있는 것만 먼저 본다.

2026-12-28 저녁 6시간에 이런 실패 12번이 전체 시험을 끝까지 돌린 뒤에야 드러나 실행기 947분을 썼다.
★여기서 통과해도 전체 시험은 그대로 다 돈다. 이 목록은 전체 시험에서 아무것도 빼지 않는다(grm-ci.yml).
★새 검사를 넣을 때는 사이트를 짓지 않고 몇 초 안에 끝나는 것만. 2분을 넘기면 워크플로가 이 잡을 끊는다.

  python ci_quick.py      종료 코드 0 통과 · 1 실패. 하나가 실패해도 나머지를 마저 보고 한꺼번에 알린다.
"""
from __future__ import annotations

import hashlib
import re
import sys
import time
import unittest
from pathlib import Path

from ci_network_guard import run_guarded

ROOT = Path(__file__).resolve().parent
GOLDEN_DIR = ROOT / "web" / "tests" / "golden"
ASSET_DIR = ROOT / "web" / "assets"

# 전체 시험에 있는 것을 이름으로 부른다. 이름이 바뀌면 불러오지 못해 실패한다 — 조용히 빠지지 않는다.
CHECKS = (
    "test_findings_search_rpc.MigrationNumberSequenceTest",        # migration 번호가 이어지는가
    "test_cli_stdout_encoding.CliStdoutEncodingGuardTest",         # 좁은 콘솔에서 죽는 출력
    "test_python_string_lint.PythonStringLintTest",                # 출력 인코딩·정규식 글자
    "test_system_tree.SystemTreeTests",                            # GRM_SYSTEM.md 파일 목록
    "test_web_shims.WebTestShimExistenceTest",                     # 돌지 않는 웹 시험 파일
    "test_workflow_flag_resolution.EnvExampleCoverageTest",        # 설명 없는 설정 이름
)
_ASSET_REF = re.compile(r"assets/([\w./-]+)\?v=([0-9a-f]{8})\b")
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}


def syntax_errors(root: Path = ROOT) -> list[str]:
    files = [p for p in sorted(root.rglob("*.py")) if not _SKIP_DIRS & set(p.relative_to(root).parts)]
    bad = [] if files else ["파이썬 파일을 하나도 찾지 못했다"]
    for p in files:
        try:
            compile(p.read_bytes(), str(p), "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as e:
            bad.append(f"{p.relative_to(root).as_posix()}:{getattr(e, 'lineno', 0) or 0} {e}")
    return bad


def generated_assets() -> dict[str, bytes]:
    """저장소에 원본이 없고 빌드가 만들어 내는 자산(render.py 와 같은 함수로 만든다)."""
    sys.path.insert(0, str(ROOT / "web"))
    from grm_i18n import Translator, build_js_catalog
    catalog = Translator("en").catalog
    return {"i18n-en.js": build_js_catalog(catalog, catalog).encode("utf-8")}


def stale_golden_hashes(golden: Path = GOLDEN_DIR, assets: Path = ASSET_DIR, generated: dict[str, bytes] | None = None) -> list[str]:
    """기준 화면(골든)에 적힌 자산 해시가 지금 파일과 같은가. 본문이 같은지는 전체 시험이 본다."""
    generated = generated_assets() if generated is None else generated
    used: dict[tuple[str, str], list[str]] = {}
    for p in sorted(golden.glob("*.expected.*")):
        for ref in set(_ASSET_REF.findall(p.read_text(encoding="utf-8"))):
            used.setdefault(ref, []).append(p.name)
    if not used:
        return ["기준 화면에서 자산 해시를 하나도 찾지 못했다"]
    bad = []
    for (name, written), pages in sorted(used.items()):
        path = assets / name
        if name not in generated and not path.is_file():
            bad.append(f"{name}: 기준 화면 {len(pages)}장이 부르는데 파일이 없다")
            continue
        now = hashlib.sha1(generated[name] if name in generated else path.read_bytes()).hexdigest()[:8]
        if now != written:
            bad.append(f"{name}: 지금 {now}, 기준 화면 {written} — {', '.join(pages)} (python web/tests/test_render.py --freeze)")
    return bad


def run_checks(names=CHECKS) -> bool:
    sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful() and result.testsRun >= len(names)


def look() -> int:
    failed = []
    for title, check in (("문법", syntax_errors), ("기준 화면의 자산 해시", stale_golden_hashes)):
        started = time.perf_counter()
        problems = check()
        print(f"{title}: {'실패' if problems else '통과'} ({time.perf_counter() - started:.1f}초)", flush=True)
        for line in problems:
            print(f"::error::{title} — {line}", flush=True)
        if problems:
            failed.append(title)
    if not run_checks():
        failed.append("가벼운 시험")
    print(f"가벼운 검사 실패: {', '.join(failed)}" if failed else "가벼운 검사 통과 — 이어서 전체 시험이 돈다", flush=True)
    return 1 if failed else 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    return run_guarded(lambda _guard: look())


if __name__ == "__main__":
    sys.exit(main())
