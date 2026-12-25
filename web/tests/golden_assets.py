"""골든의 자산 해시 자리표 — 해시는 골든에 적지 않고 실제 파일에서 다시 계산해 대조한다.

골든 37장이 `grm.css?v=73d2ca29` 같은 값을 품고 있어, 화면과 상관없는 PR 둘이 같은 자산을 고치면 늘 충돌했다.
mask() 는 빌드 산출물의 `assets/<이름>?v=<8자리>` 를 하나씩 검증한 뒤에만 `?v=@HASH@` 로 바꾼다.
  · 복사 자산: 산출물이 web/assets 원본과 바이트까지 같고, 주소의 값이 원본 sha1 앞 8자리다.
  · i18n-en.js(생성 자산): 산출물이 en.json 에서 따로 만든 기대값과 바이트까지 같고, 주소의 값이 그 sha1 이다.
하나라도 어긋나거나, 모르는 자산이거나, 산출물에 자리표가 그대로 있으면 AssertionError — 동결(--freeze)도 같이 멈춘다.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
PLACEHOLDER = b"@HASH@"
_URL = re.compile(rb"assets/([A-Za-z0-9_.-]+)\?v=([^\"'&\s<>]*)")


def _expected_bytes(name: str, web_dir: pathlib.Path) -> bytes:
    if name == "i18n-en.js":
        # render.py·grm_i18n.py 를 부르지 않는다 — 만드는 쪽이 틀리면 함께 틀리기 때문이다.
        catalog = json.loads((web_dir / "data" / "i18n" / "en.json").read_text(encoding="utf-8"))
        body = json.dumps(catalog, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return f"window.GRM_I18N={body};\n".encode("utf-8")
    src = web_dir / "assets" / name
    if not src.is_file():
        raise AssertionError(f"모르는 자산: {name} — web/assets 에 원본이 없다")
    data = src.read_bytes()
    if src.suffix in (".js", ".css") and b"\r" in data:
        raise AssertionError(f"자산 줄끝이 CRLF: {name}")
    return data


def mask(page: bytes, built_root: pathlib.Path, web_dir: pathlib.Path = WEB_DIR) -> bytes:
    if PLACEHOLDER in page:
        raise AssertionError("산출물에 골든 자리표가 그대로 있다")

    def check(m: re.Match) -> bytes:
        name, ver = m[1].decode(), m[2].decode("utf-8", "replace")
        want = _expected_bytes(name, web_dir)
        dist = built_root / "assets" / name
        if not dist.is_file():
            raise AssertionError(f"주소는 있는데 산출물에 자산이 없다: {name}")
        if dist.read_bytes() != want:
            raise AssertionError(f"산출물의 자산이 원본과 다르다: {name}")
        sha = hashlib.sha1(want).hexdigest()[:8]
        if ver != sha:
            raise AssertionError(f"자산 해시가 틀리다: {name}?v={ver} (실제 {sha})")
        return m[0][:m.start(2) - m.start()] + PLACEHOLDER

    return _URL.sub(check, page)
