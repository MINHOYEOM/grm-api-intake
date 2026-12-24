"""시험용 사이트 공유 빌드 — 같은 입력(SINGLE_FIXTURES · 패치 없음)의 사이트를 프로세스당 한 번만 짓는다.

왜(2026-12-16): render 시험 클래스 60여 개가 setUpClass 에서 **같은 입력**으로
`render.render_site(SINGLE_FIXTURES, out, render_doc_pages=…)` 를 다시 불러 사이트를 70번 가까이 새로
지었다. CI 기록 기준 계획 1,902초가 실측 12,828초였고, 샤드 하나가 45분 벽에 닿아 PR 이 막혔다.

무엇을: 입력별(doc_pages 켬/끔)로 한 번 지은 원본(master)을 비공개 임시 폴더에 두고, 부르는 쪽 `out` 에는
**매번 새 복사본**을 만든다. 시험이 결과물을 고치거나 지워도 원본과 다른 클래스는 오염되지 않는다
(원본 경로는 밖으로 내주지 않는다). 결과는 `render.render_site(...)` 를 직접 부른 것과 바이트까지 같다.

안전장치 — 어긋나면 조용히 공유하지 않고 종전처럼 새로 짓는다(느려질 뿐 틀리지 않는다):
  · 환경 지문: render 가 쓰는 저장소 모듈(web/ 아래 전부 + 그들이 잡은 루트 모듈)의 전역 값 id,
    os.environ, 입력 픽스처·web/data 파일(크기·mtime). 누가 render 의 전역을 mock.patch 하거나 바꾼 채
    부르면 지문이 달라 원본을 쓰지 않는다. 원본을 지은 뒤 처음 import 된 모듈은 무관하다.
  · 원본 무결성: 지은 직후 원본 전체의 내용 해시를 기록하고, 복사할 때마다 다시 대조한다.
  · 다른 시험이 전역·환경을 되돌리지 않고 바꿔 두면, 그 환경에서 새로 지은 것을 새 원본으로 삼는다
    (변형별로 최근 원본 둘까지 둔다 — 잠깐 패치된 환경이 멀쩡한 원본을 밀어내지 않게). 다시 지을 때
    어긋난 항목 이름을 stderr 에 한 줄 남긴다.

2026-12-22 에 넓힌 것:
  · 전역 값이 문자열·숫자·참거짓이면 id 대신 **값**으로 견준다. 같은 값으로 패치한 빌드(예: 반응 계층을
    켠 SUPABASE_URL·ANON_KEY)는 결과도 같으므로 서로 나눠 쓴다. 함수·목록·경로는 종전대로 같은 객체여야 한다.
  · `build_shared` — 다른 입력(합성 여러 호·자료 노트)의 빌드도 이름을 붙여 같은 안전장치로 나눠 쓴다.

쓰지 말 곳: 두 번 짓는 것 자체를 보는 시험(WebRenderDeterminismTest), 함수·파일 경로를 바꿔치기한 채 짓는 곳.
`stats` 는 진단용(built·reused·fallback 횟수)이다.
"""
from __future__ import annotations

import atexit
import copy
import hashlib
import os
import pathlib
import shutil
import sys
import tempfile
import time

TESTS_DIR = pathlib.Path(__file__).resolve().parent
WEB_DIR = TESTS_DIR.parent
REPO_ROOT = WEB_DIR.parent
SINGLE_FIXTURES = TESTS_DIR / "fixtures" / "single"
for _p in (str(TESTS_DIR), str(WEB_DIR), str(REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import site_tmp  # noqa: E402,F401  (임시 폴더를 프로세스 끝에 지운다)
import render  # noqa: E402

# 변형별 원본(경로, 환경 지문, 내용 해시, render_site 가 돌려준 manifest), 최근 것이 앞.
# 열쇠는 doc_pages 값(기본 입력) 또는 build_shared 에 준 이름이다.
_MASTERS: dict = {}
_KEEP = 3   # 변형별로 남겨 둘 원본 수(잠깐 패치된 환경이 멀쩡한 원본을 밀어내지 않게)
stats = {"built": 0, "reused": 0, "fallback": 0}
# 공유 빌드를 부를 때마다 (이름, 짓는 데 든 초 — 베꼈으면 0). ci_shard 가 시험 단위별로 거둬 묶음 배정에 쓴다.
events: list[tuple[str, float]] = []
_IN_CACHE: dict[tuple, bool] = {}   # 모듈 파일 → 저장소 안인가(경로 resolve 는 느려 한 번만)


class _Val:
    """전역 값 하나 — 글자·수·참거짓은 값으로, 나머지는 같은 객체인가로 견준다.
    객체를 잡고 있으므로 원본이 사는 동안 id 가 다른 객체에 재사용되지 않는다."""

    __slots__ = ("v",)
    _PLAIN = (str, int, float, bool, type(None))

    def __init__(self, v):
        self.v = v

    def __eq__(self, other):
        a, b = self.v, other.v
        return a is b or (type(a) is type(b) and type(a) in self._PLAIN and a == b)

    __hash__ = None


def tree_digest(root: pathlib.Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\1")
    return h.hexdigest()


def _file_sig(root: pathlib.Path) -> tuple:
    if not root.exists():
        return ()
    return tuple(sorted((p.relative_to(root).as_posix(), st.st_size, st.st_mtime_ns)
                        for p in root.rglob("*") if p.is_file() for st in (p.stat(),)))


def _render_modules() -> list:
    """render 가 쓰는 저장소 모듈 — web/ 아래 모듈 전부 + 그 모듈들이 전역으로 잡고 있는 저장소 루트 모듈."""
    repo, web = REPO_ROOT.resolve(), WEB_DIR.resolve()
    tests_dirs = (TESTS_DIR, (REPO_ROOT / "tests").resolve())

    def _in(m, root) -> bool:
        f = getattr(m, "__file__", None)
        if not f:
            return False
        key = (f, root)
        if key not in _IN_CACHE:
            try:
                fp = pathlib.Path(f).resolve()
                _IN_CACHE[key] = fp.is_relative_to(root) and not any(fp.is_relative_to(t) for t in tests_dirs)
            except (OSError, ValueError):
                _IN_CACHE[key] = False
        return _IN_CACHE[key]

    web_mods = [m for m in list(sys.modules.values()) if _in(m, web)]
    seen = {id(m): m for m in web_mods}
    for m in web_mods:
        for v in list(vars(m).values()):
            vm = v if isinstance(v, type(sys)) else sys.modules.get(getattr(v, "__module__", "") or "")
            if vm is not None and id(vm) not in seen and _in(vm, repo):
                seen[id(vm)] = vm
    return list(seen.values())


def env_fingerprint() -> dict:
    fp: dict = {("mod", m.__name__): {k: _Val(v) for k, v in list(vars(m).items())}
                for m in _render_modules()}
    fp[("env",)] = tuple(sorted(os.environ.items()))
    fp[("fixtures",)] = _file_sig(TESTS_DIR / "fixtures")
    fp[("data",)] = _file_sig(WEB_DIR / "data")
    return fp


def same_env(stored: dict, now: dict) -> bool:
    """원본을 지을 때 있던 것(모듈 전역·환경·입력)이 지금도 전부 같은가. 그 뒤 새로 import 된 모듈은 무관."""
    return all(now.get(k) == v for k, v in stored.items())


def _copy(src: pathlib.Path, out: pathlib.Path) -> None:
    shutil.copytree(src, out, dirs_exist_ok=True, copy_function=shutil.copyfile)


def _fresh(out: pathlib.Path, doc_pages: bool) -> dict:
    return render.render_site(SINGLE_FIXTURES, out, render_doc_pages=doc_pages)


def _drift(stored: dict, now: dict) -> list:
    return [k for k, v in stored.items() if now.get(k) != v]


def _changed_names(stored: dict, now: dict) -> list:
    """어긋난 항목 이름 — 모듈이면 '모듈.전역' 까지."""
    out = []
    for k in _drift(stored, now):
        old, new = stored[k], now.get(k)
        if k[0] == "mod" and isinstance(new, dict):
            out += [f"{k[1]}.{n}" for n in {**old, **new} if n not in old or n not in new or old[n] != new[n]]
        else:
            out.append(k[-1])
    return out


def _key_label(key) -> str:
    return f"doc_pages={key}" if isinstance(key, bool) else str(key)


def build_single_shared(out: pathlib.Path, *, doc_pages: bool) -> dict:
    """`render.render_site(SINGLE_FIXTURES, out, render_doc_pages=doc_pages)` 와 같은 결과를 `out` 에 만들고,
    그 호출이 돌려줬을 manifest 를 돌려준다(원본을 지을 때 받은 값의 깊은 복사 — 고쳐도 원본은 그대로)."""
    return build_shared(doc_pages, out, lambda master: _fresh(master, doc_pages))


def build_shared(key, out: pathlib.Path, build) -> dict:
    """`build(out)` 의 결과를 `key` 이름으로 나눠 쓴다. `build` 는 받은 경로에 사이트를 짓고 manifest 를 돌려주며,
    입력은 `key` 와 저장소 파일(web/data · web/tests/fixtures)·render 전역만으로 정해져야 한다."""
    out = pathlib.Path(out)
    masters = _MASTERS.setdefault(key, [])
    if masters:
        now = env_fingerprint()
        drift = None
        for entry in list(masters):
            d = _drift(entry[1], now)
            if d:
                drift = drift or d
                continue
            if tree_digest(entry[0]) != entry[2]:   # 원본이 바뀌었다 — 버린다
                masters.remove(entry)
                shutil.rmtree(entry[0].parent, ignore_errors=True)
                continue
            _copy(entry[0], out)
            masters.remove(entry)      # 쓴 것을 맨 앞으로(오래 안 쓴 원본부터 버린다)
            masters.insert(0, entry)
            stats["reused"] += 1
            events.append((_key_label(key), 0.0))
            return copy.deepcopy(entry[3])
        # 맞는 원본이 없다 — 종전처럼 지금 환경에서 새로 짓고, 그것을 새 원본으로 삼는다.
        stats["fallback"] += 1
        print(f"[shared_site_build] rebuild {_key_label(key)}: "
              f"{[k[-1] for k in (drift or [])[:5]] or 'master changed'}", file=sys.stderr)
    before = env_fingerprint()
    master_root = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_shared_"))
    atexit.register(shutil.rmtree, master_root, ignore_errors=True)   # 원본은 프로세스 끝에 지운다
    master = master_root / "site"
    started = time.perf_counter()
    try:
        manifest = build(master)
        after = env_fingerprint()
        _copy(master, out)
        # 짓는 동안 처음 import 된 모듈은 받아들이되, 이미 있던 것이 바뀌었으면 원본으로 삼지 않는다.
        if same_env(before, after):
            masters.insert(0, (master, after, tree_digest(master), manifest))
            stats["built"] += 1
            events.append((_key_label(key), time.perf_counter() - started))
            for old in masters[_KEEP:]:
                shutil.rmtree(old[0].parent, ignore_errors=True)
            del masters[_KEEP:]
            return copy.deepcopy(manifest)
        # 결과는 맞지만 나눠 쓸 수 없다 — 다음 시험이 같은 사이트를 또 짓는다. 까닭을 남긴다.
        print(f"[shared_site_build] not kept {_key_label(key)}: 짓는 동안 바뀐 것 "
              f"{_changed_names(before, after)[:5]}", file=sys.stderr)
    except BaseException:
        shutil.rmtree(master_root, ignore_errors=True)
        raise
    shutil.rmtree(master_root, ignore_errors=True)
    return manifest
