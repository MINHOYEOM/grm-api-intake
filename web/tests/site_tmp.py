"""시험 임시 폴더를 프로세스마다 하나로 묶고, 끝나면 통째로 지운다.

왜(2026-12-23): 사이트를 짓는 시험은 `tempfile.mkdtemp(prefix="grmweb_…")` 로 폴더를 만들고 `addClassCleanup`·
`tearDownClass`·`atexit` 로 지운다. 프로세스가 강제 종료되면 셋 다 돌지 않아 한 번에 수백 MB 씩 남았다
(C 드라이브 Temp 에 grmweb_* 90여 개).

무엇을: 이 모듈을 import 하면 그 프로세스의 `tempfile` 기본 위치가 `grmweb_run_xxxxxxxx/` 하나가 된다.
  · 정상 종료·시험 실패·setUpClass 오류: 프로세스 끝(atexit)에 그 폴더를 통째로 지운다. 읽기 전용 파일은 풀고
    지우고, 잠깐 잡힌 파일은 다시 시도하고, 그래도 남으면 폴더 이름을 stderr 에 알린다.
  · 강제 종료: 남은 폴더는 다음에 이 모듈을 쓰는 실행이 치운다. 아래를 **모두** 만족할 때만 지운다.
      1. 이름이 grmweb_run_/grmweb_del_ + 8자, 링크·정션이 아닌 진짜 폴더
      2. 안에 우리 표식 파일이 있고, 표식에 적힌 이름이 폴더 이름과 맞는다
      3. 만든 지 12시간이 넘었고, 안의 파일·폴더도 12시간 동안 하나도 바뀌지 않았다
      4. 잠금 파일이 풀려 있다 = 만든 프로세스가 죽었다(잠금은 프로세스가 죽으면 운영체제가 푼다)
  12시간인 까닭(2026-12-26): 48시간으로 두었더니 강제 종료된 실행이 하루 30개 가까이, 하나에 1~2GB 씩 쌓였다.
  표식이 없는 옛 grmweb_* 폴더는 건드리지 않는다. 링크·정션은 링크만 지우고 가리키는 곳은 두고 온다.
"""
from __future__ import annotations

import atexit
import json
import os
import pathlib
import re
import shutil
import stat
import sys
import tempfile
import time

PREFIX, DEL_PREFIX = "grmweb_run_", "grmweb_del_"
MARKER, LOCK = "grm-test-root.json", "grm-test-root.lock"
KIND = "grm-test-tmp-root"
MAX_AGE_SEC = 12 * 3600
SWEEP_BUDGET_SEC = 60    # 시험 시작을 오래 막지 않는다 — 이 시간이 지나면 나머지는 다음 실행이 치운다
_NAME = re.compile(r"(?:grmweb_run_|grmweb_del_)([a-z0-9_]{8})")

ROOT: pathlib.Path | None = None


def _try_lock(path: pathlib.Path) -> int | None:
    """잠금 파일을 잡으면 fd, 다른 프로세스가 잡고 있으면 None."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _is_link(path) -> bool:
    """심볼릭 링크 또는 Windows 정션(재분석 지점)인가."""
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _unlock_and_retry(func, path, _err) -> None:
    """rmtree 가 못 지운 것 — Windows 의 읽기 전용 파일이면 풀고 한 번 더. 그래도 안 되면 남긴다."""
    if os.name != "nt" or func not in (os.unlink, os.remove, os.rmdir):
        return
    try:
        if not _is_link(path):
            os.chmod(path, stat.S_IWRITE)
            func(path)
    except OSError:
        pass


def _rmtree(path) -> None:
    hook = "onexc" if sys.version_info >= (3, 12) else "onerror"
    shutil.rmtree(path, **{hook: _unlock_and_retry})


def _changed_after(root, cutoff: float) -> bool:
    """root 나 그 안의 무엇이든 cutoff 뒤에 바뀌었나. 링크·정션 안으로는 들어가지 않는다."""
    if os.lstat(root).st_mtime > cutoff:
        return True
    todo = [root]
    while todo:
        with os.scandir(todo.pop()) as entries:
            for e in entries:
                if e.stat(follow_symlinks=False).st_mtime > cutoff:
                    return True
                if e.is_dir(follow_symlinks=False) and not _is_link(e.path):
                    todo.append(e.path)
    return False


def _remove_tree(root: pathlib.Path) -> None:
    """안의 것을 지우고 표식은 맨 나중에 — 도중에 끊겨도 다음 실행이 알아보고 이어 치운다."""
    rest = [e for e in os.scandir(root) if e.name != MARKER]
    for e in rest:
        try:
            if _is_link(e.path):
                try:
                    os.unlink(e.path)
                except OSError:
                    os.rmdir(e.path)          # 정션은 rmdir 로 링크만 지운다
            elif e.is_dir(follow_symlinks=False):
                _rmtree(e.path)
            else:
                try:
                    os.unlink(e.path)
                except OSError as err:
                    _unlock_and_retry(os.unlink, e.path, err)
        except OSError:
            pass
    if all(e.name == MARKER for e in os.scandir(root)):
        (root / MARKER).unlink(missing_ok=True)
        os.rmdir(root)


def _stale(path: pathlib.Path, now: float) -> bool:
    m = _NAME.fullmatch(path.name)
    if not m or _is_link(path) or not path.is_dir():
        return False
    marker = path / MARKER
    if not marker.is_file() or _is_link(marker):
        return False
    info = json.loads(marker.read_text(encoding="utf-8"))
    if not (isinstance(info, dict) and info.get("kind") == KIND and info.get("name") == PREFIX + m.group(1)
            and isinstance(info.get("created"), (int, float)) and now - info["created"] > MAX_AGE_SEC):
        return False
    # grmweb_del_ 은 이미 판정을 거쳐 지우다 만 것이다 — 지우느라 바뀐 시각은 보지 않는다.
    return path.name.startswith(DEL_PREFIX) or not _changed_after(path, now - MAX_AGE_SEC)


def sweep(base: pathlib.Path, now: float | None = None) -> list[str]:
    """`base` 바로 아래에서 강제 종료로 남은 우리 폴더만 치운다. 지운 폴더 이름을 돌려준다."""
    now = time.time() if now is None else now
    removed = []
    started = time.monotonic()
    try:
        names = [n for n in os.listdir(base) if _NAME.fullmatch(n)]
    except OSError:
        return removed
    for name in names:
        if time.monotonic() - started > SWEEP_BUDGET_SEC:
            break
        path = pathlib.Path(base) / name
        try:
            if not _stale(path, now):
                continue
            fd = _try_lock(path / LOCK)
            if fd is None:                    # 만든 프로세스가 아직 살아 있다
                continue
            os.close(fd)
            # 이름을 먼저 바꾼다. 동시에 치우는 실행은 하나만 성공하고, Windows 는 안의 파일을
            # 누가 열고 있으면 이름 바꾸기가 실패하므로 그대로 남는다.
            target = path.with_name(DEL_PREFIX + name[-8:])
            if path != target:
                os.rename(path, target)
            _remove_tree(target)
            if not target.exists():
                removed.append(name)
        except (OSError, ValueError):
            continue                          # 정리는 덤이다 — 시험을 막지 않는다
    return removed


def install() -> pathlib.Path:
    """이 프로세스의 임시 폴더를 하나로 묶는다(두 번 불러도 한 번만)."""
    global ROOT
    if ROOT is not None:
        return ROOT
    base = pathlib.Path(tempfile.gettempdir())
    gone = sweep(base)
    if gone:
        print(f"[site_tmp] 강제 종료로 남았던 시험 폴더 {len(gone)}개를 지웠다", file=sys.stderr)
    root = pathlib.Path(tempfile.mkdtemp(prefix=PREFIX, dir=base))
    fd = _try_lock(root / LOCK)
    if fd is not None:                        # 잠그지 못했으면 표식도 없다 — 다른 실행이 죽은 폴더로 오해하지 않게
        (root / MARKER).write_text(json.dumps(
            {"kind": KIND, "name": root.name, "pid": os.getpid(), "created": time.time()}), encoding="utf-8")
    owner, before = os.getpid(), tempfile.tempdir

    def close() -> None:
        if os.getpid() != owner:              # fork 된 자식은 부모 폴더를 지우지 않는다
            return
        tempfile.tempdir = before
        if fd is not None:
            os.close(fd)
        for wait in (0, 0.2, 0.5, 1, 2):      # 백신·막 끝난 자식이 잠깐 잡고 있을 수 있다
            time.sleep(wait)
            try:
                if pathlib.Path.cwd().is_relative_to(root):
                    os.chdir(base)            # Windows 는 현재 폴더를 지우지 못한다
                _remove_tree(root)
            except OSError:
                pass
            if not root.exists():
                return
        print(f"[site_tmp] 시험 폴더를 다 지우지 못했다(다른 프로그램이 쓰는 중): {root}", file=sys.stderr)

    atexit.register(close)
    tempfile.tempdir = str(root)
    ROOT = root
    return root


install()
