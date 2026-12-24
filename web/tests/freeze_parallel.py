"""[12-24] 골든 동결의 세 벌(single·multi·resources)을 동시에 짓는다 — `test_render.py --freeze` 와 같은 결과.

왜: 문서 화면 갱신(grm-findings-docs.yml)의 '골든 동결' 단계가 세 벌을 차례로 지었다. 세 빌드는 입력과
출력 폴더가 서로 다르고 서로의 결과를 읽지 않으므로 프로세스를 나눠 동시에 지을 수 있다.

같음의 근거: 빌드 함수(`_build_single`·`_build_multi`·`_build_resources`)와 골든 목록은 test_render.py 의 것을
그대로 import 한다 — 여기서 새로 정의하지 않는다. 프로세스는 spawn 으로 띄워(운영체제와 무관하게) 부모의 전역 상태를
물려받지 않는다. 한 프로세스에서 차례로 지은 결과와 바이트까지 같은지는 `--check` 로 잰다(같지 않으면 exit 1).

  python web/tests/freeze_parallel.py            # 동시에 짓고 골든을 쓴다
  python web/tests/freeze_parallel.py --check    # 차례로 한 번·동시에 한 번 짓고 바이트 비교만(골든은 안 쓴다)

빌드 하나가 실패하면 나머지가 끝날 때까지 기다린 뒤 **실패한 빌드 전부**의 오류를 적고 골든은 하나도 쓰지 않는다.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import multiprocessing as mp
import pathlib
import shutil
import sys
import tempfile
import time
import traceback

TESTS_DIR = pathlib.Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

KINDS = ("single", "multi", "resources")


def _goldens(tr) -> dict[str, list]:
    return {"single": tr.SINGLE_GOLDENS, "multi": tr.MULTI_GOLDENS, "resources": tr.RESOURCE_GOLDENS}


def build(kind: str, out: str) -> float:
    """빌드 한 벌 — test_render.freeze() 가 부르는 것과 같은 함수·같은 인자."""
    import test_render as tr
    t = time.monotonic()
    out_p = pathlib.Path(out)
    if kind == "single":
        tr._build_single(out_p)
    elif kind == "multi":
        tr._build_multi(out_p, out_p.parent)   # freeze() 처럼 scratch 는 출력의 부모(tmp) 폴더
    elif kind == "resources":
        tr._build_resources(out_p)
    else:
        raise ValueError(kind)
    return time.monotonic() - t


def build_all_parallel(tmp: pathlib.Path) -> dict[str, float]:
    """세 벌을 각자의 tmp 하위 폴더에 동시에 짓는다. 실패가 있으면 전부 모아 RuntimeError."""
    secs: dict[str, float] = {}
    errs: list[str] = []
    ctx = mp.get_context("spawn")
    with cf.ProcessPoolExecutor(max_workers=len(KINDS), mp_context=ctx) as pool:
        # multi 는 scratch(출력의 부모)에 multi_data 를 만든다 — 벌마다 부모를 따로 둬 서로 닿지 않게 한다.
        futs = {pool.submit(build, k, str(tmp / k / k)): k for k in KINDS}
        for fut in cf.as_completed(futs):
            k = futs[fut]
            try:
                secs[k] = fut.result()
            except Exception:  # noqa: BLE001 — 나머지 빌드도 끝까지 보고 전부 적는다
                errs.append(f"[{k}] 빌드 실패:\n{traceback.format_exc()}")
    if errs:
        raise RuntimeError("\n".join(errs))
    return secs


def build_all_serial(tmp: pathlib.Path) -> dict[str, float]:
    """test_render.freeze() 와 같은 순서·같은 프로세스."""
    import test_render as tr
    secs = {}
    t = time.monotonic(); tr._build_single(tmp / "single"); secs["single"] = time.monotonic() - t
    t = time.monotonic(); tr._build_multi(tmp / "multi", tmp); secs["multi"] = time.monotonic() - t
    t = time.monotonic(); tr._build_resources(tmp / "resources"); secs["resources"] = time.monotonic() - t
    return secs


def _files(root: pathlib.Path, kind: str, parallel: bool) -> pathlib.Path:
    return root / kind / kind if parallel else root / kind


def freeze() -> None:
    import test_render as tr
    tr.GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_freeze_par_"))
    try:
        t = time.monotonic()
        secs = build_all_parallel(tmp)
        print("  빌드(동시): " + " · ".join(f"{k} {secs[k]:.0f}초" for k in KINDS)
              + f" · 전체 {time.monotonic() - t:.0f}초")
        for kind in KINDS:                       # freeze() 와 같은 순서로 쓴다
            for rel, name in _goldens(tr)[kind]:
                shutil.copyfile(_files(tmp, kind, True) / rel, tr.GOLDEN_DIR / name)
                print(f"  froze {name}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"골든 동결 완료 → {tr.GOLDEN_DIR}")


def check() -> int:
    """차례로 지은 것과 동시에 지은 것의 골든 대상 파일이 바이트까지 같은지. 같으면 0."""
    import test_render as tr
    a = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_freeze_ser_"))
    b = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_freeze_par_"))
    try:
        t = time.monotonic(); s = build_all_serial(a); ts = time.monotonic() - t
        t = time.monotonic(); p = build_all_parallel(b); tp = time.monotonic() - t
        print(f"차례로 {ts:.0f}초 ({', '.join(f'{k} {s[k]:.0f}' for k in KINDS)}) · "
              f"동시에 {tp:.0f}초 ({', '.join(f'{k} {p[k]:.0f}' for k in KINDS)})")
        diff = 0
        n = 0
        for kind in KINDS:
            for rel, name in _goldens(tr)[kind]:
                x = (_files(a, kind, False) / rel).read_bytes()
                y = (_files(b, kind, True) / rel).read_bytes()
                n += 1
                if x != y:
                    diff += 1
                    print(f"  다름: {name}")
                else:
                    print(f"  같음: {name} sha256={hashlib.sha256(x).hexdigest()[:16]}")
        print(f"골든 {n}개 중 다름 {diff}개")
        # 골든 대상만이 아니라 지은 사이트 전체도 견준다(파일 목록·내용).
        tree_diff = 0
        total = 0
        for kind in KINDS:
            ra, rb = _files(a, kind, False), _files(b, kind, True)
            fa = {p.relative_to(ra).as_posix() for p in ra.rglob("*") if p.is_file()}
            fb = {p.relative_to(rb).as_posix() for p in rb.rglob("*") if p.is_file()}
            total += len(fa | fb)
            for rel in sorted(fa ^ fb):
                tree_diff += 1
                print(f"  [{kind}] 한쪽에만 있음: {rel}")
            for rel in sorted(fa & fb):
                if (ra / rel).read_bytes() != (rb / rel).read_bytes():
                    tree_diff += 1
                    if tree_diff <= 20:
                        print(f"  [{kind}] 내용 다름: {rel}")
        print(f"사이트 전체 파일 {total}개 중 다름 {tree_diff}개")
        return 1 if diff or tree_diff else 0
    finally:
        shutil.rmtree(a, ignore_errors=True)
        shutil.rmtree(b, ignore_errors=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if "--check" in sys.argv:
        raise SystemExit(check())
    freeze()
