#!/usr/bin/env python3
"""식약처 고시·안내서·법령의 본문 채우기 — 게시글 첨부(PDF·HWPX·HWP)와 국가법령정보센터 본문.

[2026-12-24] 게시판 RSS 의 description 은 늘 비어 있고 내용은 첨부에만 있어, 고시·안내서·예고가 본문 0자로
들어왔다(9월 이후 126건). 행정규칙·법령 14건은 Open API 본문 요청이 HTML 을 돌려줘 비었다.

`enrich_items` 는 **중복 제거 뒤 새 문서만** 받는다(`collect_who.enrich_whopir_items` 와 같은 자리).
등급·관련도는 이미 제목으로 정해진 뒤라 첨부 글자가 판정을 부풀리지 않는다.

저장(raw_json) — 자르지 않는다. 한 칸이 100만 자를 넘으면 나눠 담고 `fulltext(raw)` 로 다시 잇는다.
  · mfds_attachment_text / mfds_attachment_text_parts : 첨부 전문(파일마다 `[첨부] 이름` 줄로 시작)
  · mfds_attachments       : 파일별 이름·형식·글자 수·상태
  · mfds_attachment_status : ok | partial:<까닭> | <까닭>. 비면 까닭이 반드시 있다(`body_gap` 이 센다)
  · mfds_page_text         : 게시글 화면에 적힌 글
  · law_go_kr_body_excerpt : 법령·행정규칙 본문 전문(기존 칸)

같은 문서가 HWPX·PDF 로 함께 올라오면 HWPX 를 먼저 읽는다. 한글에서 만든 PDF 는 띄어쓰기가 사라진다.
403·429 는 다시 묻지 않고 그 자리에서 멈춘다.
"""
from __future__ import annotations

import io
import re
import struct
import time
import unicodedata
import zipfile
import zlib
from bisect import bisect_left, bisect_right
from html import unescape
from html.parser import HTMLParser
from typing import Any, Callable, Iterable
from urllib.parse import urljoin

import requests

import ema_document as ed
from grm_common import DEFAULT_USER_AGENT, SOURCE_MFDS, kr_egress_get, log

TEXT_KEY = "mfds_attachment_text"
PARTS_KEY = "mfds_attachment_text_parts"
FILES_KEY = "mfds_attachments"
STATUS_KEY = "mfds_attachment_status"
PAGE_KEY = "mfds_page_text"
LAW_TEXT_KEY = "law_go_kr_body_excerpt"
PART_CHARS = ed.PART_CHARS

BOARD_PREFIXES = ("data0005", "data0008", "data0009", "data0010", "data0011", "data0013", "seohan001")
LAW_PREFIXES = ("admrul", "law")
REQUEST_DELAY_SECONDS = 2.0
FETCH_TIMEOUT = 60
TIME_BUDGET_SECONDS = 600       # 매일 수집 작업(55분) 안에서 쓰는 상한. 남은 문서는 까닭을 달아 남긴다
MAX_ZIP_BYTES = 500_000_000     # 묶음 파일을 풀었을 때의 상한(비정상 압축 방어)

STATUS_OK = "ok"
STATUS_NO_ATTACHMENT = "no-attachment"
STATUS_BLOCKED = "not-attempted:blocked"
STATUS_BUDGET = "not-attempted:time-budget"

LAST_HEALTH: dict[str, Any] = {}


class Blocked(RuntimeError):
    """403·429 — 이 실행에서는 더 묻지 않는다."""


class FetchError(RuntimeError):
    pass


# ── 문서 판별 ────────────────────────────────────────────────────────────────
def _prefix(document_id: str) -> str:
    return str(document_id or "").split("-", 1)[0]


def is_target(source: str, document_id: str) -> bool:
    return source == SOURCE_MFDS and _prefix(document_id) in BOARD_PREFIXES + LAW_PREFIXES


def fulltext(raw: dict[str, Any]) -> str:
    """첨부 전문을 다시 잇는다."""
    head, rest = raw.get(TEXT_KEY), raw.get(PARTS_KEY)
    return (head if isinstance(head, str) else "") + "".join(
        p for p in (rest if isinstance(rest, list) else []) if isinstance(p, str))


def body_gap(source: str, document_id: str, raw: dict[str, Any]) -> str:
    """본문이 빈 까닭(본문이 있으면 ''). `unmarked` = 이 기능이 생기기 전에 저장된 행."""
    if not is_target(source, document_id):
        return ""
    status = str(raw.get(STATUS_KEY) or "")

    def has(*keys: str) -> bool:
        return any(str(raw.get(k) or "").strip() for k in keys)

    if has(TEXT_KEY, LAW_TEXT_KEY):
        return status if status.startswith("partial:") else ""
    # 첨부를 못 읽었으면 화면에 "발간을 알려드립니다" 한 줄이 있어도 본문이 있는 것으로 치지 않는다.
    if status in ("", STATUS_NO_ATTACHMENT) and has(PAGE_KEY, "description"):
        return ""
    return status or "unmarked"


# ── HTML ─────────────────────────────────────────────────────────────────────
class _Text(HTMLParser):
    """태그를 뺀 글자. 속성 안의 '>' 에 속지 않도록 정규식 대신 판독기를 쓴다."""
    BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "table", "ul", "dd", "dt"}
    SKIP = {"script", "style", "button", "select"}

    def __init__(self, cls: str = "") -> None:
        super().__init__(convert_charrefs=True)
        self.cls, self.depth, self.skip = cls, 0 if cls else 1, 0
        self.out: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self.skip += 1
        if self.cls and tag == "div":
            if self.depth:
                self.depth += 1
            elif self.cls in (dict(attrs).get("class") or "").split():
                self.depth = 1
        if self.depth and tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        if self.depth and tag in self.BLOCK:
            self.out.append("\n")
        if self.cls and tag == "div" and self.depth:
            self.depth -= 1

    def handle_data(self, data: str) -> None:
        if self.depth and not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def html_text(html: str, cls: str = "") -> str:
    """HTML → 줄 단위 글자. cls 를 주면 그 class 의 div 안만 읽는다."""
    parser = _Text(cls)
    parser.feed(html or "")
    parser.close()
    lines = (re.sub(r"[ \t\xa0]+", " ", x).strip() for x in "".join(parser.out).split("\n"))
    return "\n".join(x for x in lines if x)


_ATTACH_RE = re.compile(r'<strong>\s*([^<]+?)\s*</strong>\s*<a\s+href="([^"]*down\.do\?[^"]*)"', re.I)


def parse_board_page(html: str, page_url: str) -> tuple[str, list[dict[str, str]]]:
    """게시글 화면 → (화면에 적힌 글, 첨부 목록 [{name, url}])."""
    files = [{"name": unescape(n), "url": urljoin(page_url, unescape(h))} for n, h in _ATTACH_RE.findall(html)]
    return html_text(html, "bv_cont"), files


_LAW_TOKEN_RE = re.compile(r'(\[별(?:표|지)[^\]<]*\][^<"]*)<|href="([^"]*flDownload\.do\?[^"]*)"')


def parse_law_annexes(html: str) -> list[dict[str, str]]:
    """법령·행정규칙 화면의 별표 파일 [{name, url}]. 빈 서식(별지)은 이름만 본문에 남고 파일은 받지 않는다."""
    out: list[dict[str, str]] = []
    title = ""
    for name, href in _LAW_TOKEN_RE.findall(html):
        if name:
            title = re.sub(r"\s+", " ", unescape(name)).strip()
        elif title.startswith("[별표"):
            out.append({"name": title, "url": urljoin("https://www.law.go.kr/LSW/", unescape(href))})
    return out


# ── 한글(HWP 5.x) ────────────────────────────────────────────────────────────
def _cfb_streams(data: bytes) -> dict[str, bytes]:
    """복합 파일(OLE) → {경로: 내용}. HWP 판독에 필요한 만큼만."""
    sect, mini = 1 << struct.unpack_from("<H", data, 30)[0], 1 << struct.unpack_from("<H", data, 32)[0]
    n_fat, dir_start = struct.unpack_from("<I", data, 44)[0], struct.unpack_from("<I", data, 48)[0]
    cutoff, minifat_start = struct.unpack_from("<II", data, 56)
    difat_start = struct.unpack_from("<I", data, 68)[0]
    end = 0xFFFFFFFA                                  # 이 이상은 끝·빈칸 표지

    def sector(i: int) -> bytes:
        return data[(i + 1) * sect:(i + 2) * sect]

    def ints(b: bytes) -> list[int]:
        return list(struct.unpack(f"<{len(b) // 4}I", b[:len(b) // 4 * 4]))

    difat, seen = list(struct.unpack_from("<109I", data, 76)), set()
    while difat_start < end and difat_start not in seen:
        seen.add(difat_start)
        more = ints(sector(difat_start))
        difat += more[:-1]
        difat_start = more[-1]
    fat: list[int] = []
    for i in [x for x in difat if x < end][:n_fat]:
        fat += ints(sector(i))

    def chain(start: int, table: list[int], read: Callable[[int], bytes]) -> bytes:
        out, visited = [], set()
        while start < len(table) and start not in visited:
            visited.add(start)
            out.append(read(start))
            start = table[start]
        return b"".join(out)

    directory = chain(dir_start, fat, sector)
    entries = [directory[i:i + 128] for i in range(0, len(directory) - 127, 128)]
    root_start = struct.unpack_from("<I", entries[0], 116)[0]
    ministream = chain(root_start, fat, sector)
    minifat = ints(chain(minifat_start, fat, sector)) if minifat_start < end else []
    streams: dict[str, bytes] = {}
    stack, done = [(struct.unpack_from("<I", entries[0], 76)[0], "")], set()
    while stack:
        i, parent = stack.pop()
        if i >= len(entries) or i in done:
            continue
        done.add(i)
        e = entries[i]
        name = e[:max(0, struct.unpack_from("<H", e, 64)[0] - 2)].decode("utf-16-le", "replace")
        left, right, child = struct.unpack_from("<III", e, 68)
        start, size = struct.unpack_from("<II", e, 116)
        stack += [(left, parent), (right, parent)]
        if e[66] == 1:
            stack.append((child, f"{parent}{name}/"))
        elif e[66] == 2:
            body = (chain(start, minifat, lambda k: ministream[k * mini:(k + 1) * mini]) if size < cutoff
                    else chain(start, fat, sector))
            if len(body) < size:
                raise ValueError(f"stream truncated: {parent}{name}")
            streams[parent + name] = body[:size]
    return streams


_HWP_PARA_TEXT = 67
_HWP_CHAR = {10: "\n", 13: "", 24: "-", 30: " ", 31: " "}        # 한 글자짜리 제어 문자
_HWP_SINGLE = {0, 10, 13, *range(24, 32)}                        # 나머지 제어 문자는 여덟 글자를 차지한다


def _hwp_para(body: bytes) -> str:
    units = struct.unpack(f"<{len(body) // 2}H", body[:len(body) // 2 * 2])
    out, i = bytearray(), 0
    while i < len(units):
        u = units[i]
        if u >= 32:
            out += struct.pack("<H", u)
            i += 1
        elif u in _HWP_SINGLE:
            out += _HWP_CHAR.get(u, "").encode("utf-16-le")
            i += 1
        else:
            out += ("\t" if u == 9 else "").encode("utf-16-le")
            i += 8
    return out.decode("utf-16-le", "replace")


_MIN_STRAY_PIECES = 3            # 한 쪽에서 제자리를 벗어난 조각이 이만큼 있어야 다시 맞춘다
_TOUCH_GAP = 0.7                 # 같은 줄에서 글자 높이의 이 비율 안에 붙어 있으면 한 줄로 본다(표의 칸은 더 떨어져 있다)


def _has_letter(text: str) -> bool:
    return any(c.isalpha() for c in text)


def _page_chars(page: Any) -> list[tuple]:
    """쪽의 글자마다 (x0, y0, x1, y1, 글자, 문단, 줄). 밀린 숫자의 빈자리는 낱말 안에 있어 글자 좌표가 필요하다."""
    import fitz
    out = []
    for b, block in enumerate(page.get_text("rawdict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]):
        for n, line in enumerate(block.get("lines", ())):
            out += [(*c["bbox"], c["c"], b, n) for span in line["spans"] for c in span["chars"]]
    return out


def _page_text_in_place(chars: list[tuple]) -> str | None:
    """줄 밖으로 밀린 숫자·괄호를 제자리에 끼운 쪽 글. 밀린 것이 거의 없으면 None. 순수 함수.

    글꼴이 다른 숫자·괄호를 따로 모아 둔 PDF 는 파일에 적힌 차례로 읽으면 "제조"와 "5"가 떨어진다.
    쪽 전체를 위치로 정렬하면 표에서 옆 칸 글이 섞이므로, 같은 줄에 바로 붙은 조각만 묶는다.
    chars: `_page_chars` 결과.
    """
    lines: dict[tuple, list[tuple]] = {}
    for w in chars:
        lines.setdefault((w[5], w[6]), []).append(w)
    keys = list(lines)
    order = {k: n for n, k in enumerate(keys)}
    lettered = {k for k in keys if any(_has_letter(w[4]) for w in lines[k])}
    home = {k: k for k in keys}

    def root(k: tuple) -> tuple:
        while home[k] != k:
            k = home[k]
        return k

    def touches(a: tuple, b: tuple, limit: float) -> bool:
        small = min(a[3] - a[1], b[3] - b[1])
        if min(a[3], b[3]) - max(a[1], b[1]) < 0.6 * small:
            return False
        return -0.3 * small <= max(a[0], b[0]) - min(a[2], b[2]) <= limit * small

    def join(ka: tuple, kb: tuple) -> None:
        ra, rb = root(ka), root(kb)
        if ra != rb:
            home[rb] = ra

    strays: set[tuple] = set()
    ink = sorted((c for c in chars if not c[4].isspace()), key=lambda c: c[1])
    tops = [c[1] for c in ink]
    for a in ink:
        ka = (a[5], a[6])
        if ka in lettered:
            continue
        reach = (a[3] - a[1]) / 2
        for b in ink[bisect_left(tops, a[1] - reach):bisect_right(tops, a[1] + reach)]:
            kb = (b[5], b[6])
            if home[ka] == kb or ka == kb or not touches(a, b, _TOUCH_GAP):
                continue
            join(kb, ka)
            if kb in lettered and abs(order[ka] - order[kb]) > 1:
                strays.add(ka)
    if len(strays) < _MIN_STRAY_PIECES:
        return None
    for ka, kb in zip(keys, keys[1:]):      # 이어 적힌 두 줄이 맞닿아 있으면 원래 한 줄이다
        if touches(lines[ka][-1], lines[kb][0], 0.3):
            join(ka, kb)

    groups: dict[tuple, list[tuple]] = {}
    for k in keys:
        groups.setdefault(root(k), []).append(k)
    placed = []
    for members in groups.values():
        anchor = min((k for k in members if k in lettered), key=order.get, default=members[0])
        if len(members) == 1:
            row = lines[members[0]]
        else:      # 밀린 조각에 딸린 공백은 본문 글자와 겹치므로 뺀다
            row = sorted((w for k in members for w in lines[k] if k in lettered or not w[4].isspace()),
                         key=lambda w: w[0])
        text = row[0][4]
        for prev, cur in zip(row, row[1:]):
            apart = cur[0] - prev[2] >= 0.12 * (cur[3] - cur[1])
            text += (" " if apart and not prev[4].isspace() and not cur[4].isspace() else "") + cur[4]
        placed.append((order[anchor], text))
    placed.sort(key=lambda p: p[0])
    return "\n".join(p[1] for p in placed)


def _ink(text: str) -> list[str]:
    """글자 묶음(차례 무관) — 순서만 바뀌었는지 확인용. 글자 위에 얹힌 결합 부호는 세지 않는다."""
    return sorted(c for c in text if not c.isspace() and not unicodedata.combining(c))


def _reordered_pdf_text(data: bytes) -> str:
    """밀린 쪽만 바로잡은 전문. 고칠 쪽이 없거나 실패하면 "" — 호출부가 원래 글을 쓴다."""
    try:
        import fitz
        out, changed = [], False
        with fitz.open(stream=data, filetype="pdf") as doc:
            for page in doc:
                plain = page.get_text("text")
                fixed = _page_text_in_place(_page_chars(page))
                if fixed is not None and _ink(fixed) == _ink(plain):
                    plain, changed = fixed, True
                out.append(plain)
        return _normalize("\n".join(out)) if changed else ""
    except Exception as e:  # noqa: BLE001 — 순서를 못 맞춰도 본문은 남긴다
        log("WARN", f"식약처 첨부 PDF 읽기 순서 보정 실패({type(e).__name__}) — 원래 순서로 둔다")
        return ""


def _pdf_text(data: bytes) -> tuple[str, str, int]:
    """PDF → (전문, 상태, 쪽수). 스캔본은 글자 인식을 하지 않고 `scan-no-text` 로 남긴다.

    수집 서버의 인식 엔진에는 영어 언어팩만 있어, 한글 스캔본을 돌리면 엉뚱한 글자가 본문으로 저장된다.
    """
    from collect_mfds_gmp_inspection import _extract_pdf_text
    text, status = _extract_pdf_text(data, max_chars=None)
    if status == "pdf-ok":
        text = _reordered_pdf_text(data) or text
    return (text, "pdf-ok", ed.pdf_page_count(data)) if text.strip() else ("", status, ed.pdf_page_count(data))


def extract_hwp_text(data: bytes) -> tuple[str, str]:
    """구형 한글 파일(HWP 5.x) → (전문, 상태). 표 안의 글도 나온 차례대로 담긴다."""
    try:
        streams = _cfb_streams(data)
        header = streams.get("FileHeader", b"")
        if not header.startswith(b"HWP Document File"):
            return "", "ole-not-hwp"
        flags = struct.unpack_from("<I", header, 36)[0]
        if flags & 2:
            return "", "hwp-encrypted"
        if flags & 4:
            return "", "hwp-distribution-only"
        sections = sorted((int(m.group(1)), s) for s in streams if (m := re.fullmatch(r"BodyText/Section(\d+)", s)))
        paras: list[str] = []
        for _, name in sections:
            body = streams[name]
            if flags & 1:
                body = zlib.decompressobj(-15).decompress(body)
            pos = 0
            while pos + 4 <= len(body):
                head = struct.unpack_from("<I", body, pos)[0]
                pos += 4
                tag, size = head & 0x3FF, head >> 20
                if size == 0xFFF:
                    size = struct.unpack_from("<I", body, pos)[0]
                    pos += 4
                if pos + size > len(body):
                    raise ValueError("record truncated")
                if tag == _HWP_PARA_TEXT:
                    paras.append(_hwp_para(body[pos:pos + size]))
                pos += size
        text = _normalize("\n".join(paras))
        return (text, "hwp-ok") if text else ("", "hwp-no-text")
    except Exception as e:  # noqa: BLE001 — 깨진 파일도 수집을 멈추지 않는다
        return "", f"hwp-parse-fail:{type(e).__name__}"


# ── 파일 하나 읽기 ───────────────────────────────────────────────────────────
def _normalize(text: str) -> str:
    from collect_mfds_gmp_inspection import _normalize_extracted_text
    return _normalize_extracted_text(text)


def _stem(name: str) -> str:
    """확장자·띄어쓰기를 뺀 이름 — 같은 문서의 HWPX·PDF 짝을 알아본다."""
    base = re.sub(r"\.(hwpx?|pdf|docx?|xlsx?|zip)$", "", unicodedata.normalize("NFKC", name).strip(), flags=re.I)
    return re.sub(r"\s+", "", base)


_FORMAT_ORDER = {"hwpx": 0, "docx": 1, "xlsx": 1, "hwp": 2, "pdf": 3, "zip": 9}


def _rank(name: str) -> int:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return _FORMAT_ORDER.get(ext, 5)


def _zip_members(data: bytes) -> list[tuple[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
            raise ValueError("bundle too large")
        out = []
        for i in infos:
            name = i.filename
            if not i.flag_bits & 0x800:               # 한글 윈도에서 묶은 파일 이름
                try:
                    name = name.encode("cp437").decode("cp949")
                except UnicodeError:
                    pass
            out.append((name.rsplit("/", 1)[-1], z.read(i)))
        return out


def read_file(name: str, data: bytes) -> list[dict[str, Any]]:
    """파일 → [{name, format, status, pages, text}]. 묶음(zip)이면 안의 문서마다 한 칸."""
    def one(fmt: str, status: str, text: str = "", pages: int = 0) -> list[dict[str, Any]]:
        return [{"name": name, "format": fmt, "status": status, "pages": pages, "text": text}]

    from collect_mfds_gmp_inspection import _detect_attachment_format
    kind = _detect_attachment_format(data)
    if kind == "pdf":
        text, status, pages = _pdf_text(data)
        return one("pdf", status, text, pages)
    if kind == "hwp-ole":
        text, status = extract_hwp_text(data)
        return one("hwp", status, text)
    if kind != "zip":
        return one("unknown", "unknown-format")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
        if any(re.search(r"Contents/section\d+\.xml$", n) for n in names):
            from clause_text_collect import hwpx_paragraphs
            text = _normalize("\n".join(hwpx_paragraphs(data)))
            return one("hwpx", "hwpx-ok" if text else "hwpx-no-text", text)
        office = ed._office_kind(data)
        if office:
            text = (ed.extract_docx_text if office == "docx" else ed.extract_xlsx_text)(data)
            return one(office, f"{office}-ok" if text.strip() else f"{office}-no-text", text)
        out: list[dict[str, Any]] = []
        for group in _groups([{"name": n, "data": d} for n, d in _zip_members(data)]):
            got = _first_readable(group, lambda f: read_file(f["name"], f["data"]))
            out += [{**g, "name": f"{name} > {g['name']}"} for g in got]
        return out or one("zip", "zip-empty")
    except Exception as e:  # noqa: BLE001
        return one("zip", f"zip-parse-fail:{type(e).__name__}")


def _groups(files: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """같은 문서끼리 모으고, 그 안에서는 읽기 좋은 형식부터."""
    by: dict[str, list[dict[str, Any]]] = {}
    for f in files:
        by.setdefault(_stem(f["name"]), []).append(f)
    return [sorted(g, key=lambda f: _rank(f["name"])) for g in by.values()]


def _first_readable(group: list[dict[str, Any]],
                    read: Callable[[dict[str, Any]], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """짝 가운데 글자가 나온 첫 파일. 모두 실패하면 실패 기록을 전부 돌려준다."""
    failed: list[dict[str, Any]] = []
    for f in group:
        got = read(f)
        if any(g["text"].strip() for g in got):
            return got
        failed += got
    return failed


# ── 받아 오기 ────────────────────────────────────────────────────────────────
def fetch(url: str) -> bytes:
    """GET 한 번(연결이 끊기거나 일시 오류 화면이면 한 번 더). 403·429 는 Blocked."""
    for attempt in range(2):
        time.sleep(REQUEST_DELAY_SECONDS)
        try:
            resp = kr_egress_get(url, timeout=FETCH_TIMEOUT,
                                 headers={"User-Agent": DEFAULT_USER_AGENT, "Accept": "*/*"})
        except requests.RequestException as e:
            if attempt:
                raise FetchError(type(e).__name__) from e
            continue
        if resp.status_code in (403, 429):
            raise Blocked(f"http-{resp.status_code}")
        if resp.status_code >= 400:
            raise FetchError(f"http-{resp.status_code}")
        data = resp.content or b""
        # 식약처는 열 수 없는 글에 "일시적으로 이용할 수 없습니다" 화면을 200 으로 돌려준다
        # (12-24 실측 118쪽 중 2쪽 — 몇 분 뒤 다시 물어도 같아 내려간 글로 보인다).
        if len(data) < 10_000 and b'class="error_page"' in data:
            if attempt:
                raise FetchError("page-unavailable")
            continue
        return data
    raise FetchError("unreachable")


def read_files(files: list[dict[str, str]], get: Callable[[str], bytes]) -> dict[str, Any]:
    """첨부 목록 → raw 에 더할 칸."""
    blocked: list[Blocked] = []

    def read(f: dict[str, str]) -> list[dict[str, Any]]:
        fail = {"name": f["name"], "format": "", "pages": 0, "text": ""}
        if blocked:
            return [{**fail, "status": STATUS_BLOCKED}]
        try:
            return [{**g, "url": f["url"]} for g in read_file(f["name"], get(f["url"]))]
        except Blocked as e:
            blocked.append(e)
            return [{**fail, "url": f["url"], "status": f"fetch-fail:{e}"}]
        except FetchError as e:
            return [{**fail, "url": f["url"], "status": f"fetch-fail:{e}"}]

    # 묶음(zip)은 맨 뒤 — 안의 문서가 따로 올라온 것과 같으면 두 번 담지 않는다.
    docs: list[dict[str, Any]] = []
    for group in sorted(_groups(files), key=lambda g: _rank(g[0]["name"]) == _FORMAT_ORDER["zip"]):
        have = {_stem(d["name"]) for d in docs if d["text"].strip()}
        docs += [d for d in _first_readable(group, read)
                 if " > " not in d["name"] or _stem(d["name"].split(" > ", 1)[1]) not in have]
    text = "\n\n".join(f"[첨부] {d['name']}\n{d['text']}" for d in docs if d["text"].strip())
    bad = [d["status"] for d in docs if not d["text"].strip()]
    out: dict[str, Any] = {
        FILES_KEY: [{k: v for k, v in {**d, "chars": len(d["text"])}.items() if k != "text"} for d in docs],
        STATUS_KEY: (STATUS_NO_ATTACHMENT if not docs else STATUS_OK if not bad
                     else f"partial:{bad[0]}" if text else bad[0]),
    }
    if text:
        parts = ed.split_parts(text, PART_CHARS)
        out[TEXT_KEY] = parts[0]
        if len(parts) > 1:
            out[PARTS_KEY] = parts[1:]
        if fulltext(out) != text:
            raise ValueError("첨부 전문 저장 불일치")
    if blocked:
        out["_blocked"] = True
    return out


def read_board(item: Any, get: Callable[[str], bytes]) -> dict[str, Any]:
    url = item.official_url or item.raw_payload.get("link") or ""
    html = get(url).decode("utf-8", "replace")
    if 'class="bv_cont' not in html:
        return {STATUS_KEY: "page-layout-unknown"}
    page_text, files = parse_board_page(html, url)
    out = read_files(files, get)
    title = re.sub(r"\W", "", item.headline or "")
    if re.sub(r"\W", "", page_text) not in ("", title):
        out[PAGE_KEY] = page_text
    return out


def law_page_url(item: Any) -> str:
    """이용자 ID 없이 열리는 국가법령정보센터 본문 주소."""
    kind, _, seq = item.document_id.partition("-")
    if not seq.isdigit():
        return ""
    if kind == "admrul":
        return f"https://www.law.go.kr/admRulLsInfoR.do?admRulSeq={seq}"
    m = re.search(r"efYd=(\d{8})", item.official_url or "")
    return f"https://www.law.go.kr/LSW/lsInfoR.do?lsiSeq={seq}" + (f"&efYd={m.group(1)}" if m else "")


def read_law(item: Any, get: Callable[[str], bytes]) -> dict[str, Any]:
    url = law_page_url(item)
    if not url:
        return {STATUS_KEY: "law-no-seq"}
    html = get(url).decode("utf-8", "replace")
    text = html_text(html)
    if "조회 실패" in html[:2000] or not re.search(r"\[시행\s", text):
        return {STATUS_KEY: "law-page-empty"}
    out = read_files(parse_law_annexes(html), get)
    if out[STATUS_KEY] == STATUS_NO_ATTACHMENT:
        out[STATUS_KEY] = STATUS_OK                  # 별표 없는 고시는 본문이 전부다
    elif not out[STATUS_KEY].startswith((STATUS_OK, "partial:")):
        out[STATUS_KEY] = f"partial:{out[STATUS_KEY]}"
    return {**out, LAW_TEXT_KEY: text}


# ── 진입점 ───────────────────────────────────────────────────────────────────
def enrich_items(items: Iterable[Any], *, get: Callable[[str], bytes] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 budget_seconds: float = TIME_BUDGET_SECONDS) -> dict[str, Any]:
    """새 문서의 raw_payload 를 제자리에서 채운다. 실패는 까닭을 남기고 항목은 그대로 둔다."""
    get = get or fetch
    targets = [i for i in items if isinstance(i.raw_payload, dict) and is_target(i.source, i.document_id)
               and not fulltext(i.raw_payload).strip()]
    health: dict[str, Any] = {"attempted": 0, "ok": 0, "partial": 0, "failed": 0, "reasons": {}, "docs": []}
    started, blocked_hosts = clock(), set()
    for item in targets:
        raw, law = item.raw_payload, _prefix(item.document_id) in LAW_PREFIXES
        health["attempted"] += 1
        if law in blocked_hosts:
            patch: dict[str, Any] = {STATUS_KEY: STATUS_BLOCKED}
        elif clock() - started > budget_seconds:
            patch = {STATUS_KEY: STATUS_BUDGET}
        else:
            try:
                patch = (read_law if law else read_board)(item, get)
            except Blocked as e:
                patch = {STATUS_KEY: f"fetch-fail:{e}", "_blocked": True}
            except FetchError as e:
                patch = {STATUS_KEY: f"fetch-fail:{e}"}
            except Exception as e:  # noqa: BLE001 — 한 문서의 실패가 수집을 멈추지 않는다
                patch = {STATUS_KEY: f"read-fail:{type(e).__name__}"}
        if patch.pop("_blocked", False):
            blocked_hosts.add(law)
        raw.update(patch)
        if raw.get(LAW_TEXT_KEY) and LAW_TEXT_KEY in patch:
            raw["law_go_kr_body_fetch_ok"] = True
            raw.pop("law_go_kr_body_error", None)     # 옛 요청의 실패 문구(본문은 다른 길로 채웠다)
        gap = body_gap(item.source, item.document_id, raw)
        health["ok" if not gap else "partial" if gap.startswith("partial:") else "failed"] += 1
        if gap:
            health["reasons"][gap] = health["reasons"].get(gap, 0) + 1
            health["docs"].append(item.document_id)
            log("WARN", f"식약처 본문 채우기 {item.document_id}: {gap}")
    if targets:
        log("INFO", f"식약처 본문 채우기: 대상 {health['attempted']} · 전문 {health['ok']} · "
                    f"일부 {health['partial']} · 실패 {health['failed']}")
    global LAST_HEALTH
    LAST_HEALTH = health
    return health


# ── 카드 입력용 첫머리(표시 단계) ────────────────────────────────────────────
_LEAD_RE = re.compile(
    r"^[ \t]*(?:제?[ \t]*\d{1,2}[ \t]*[.장절]?|[ⅠⅡI]\.?|[가○□■◇]\.?)?[ \t]*(?:\(?(?:개정|제정)[ \t]*이유"
    r"|(?:추진|발간)?[ \t]*배경|목[ \t]*적|개[ \t]*요)\)?(?:[ \t]*(?:및|과)[ \t]*[^\n]{1,12})?[ \t]*:?[ \t]*$"
    r"|^(?=제1조[ \t]*\(목적\))", re.M)


def _is_contents(after: str) -> bool:
    """차례의 한 줄인가 — 점선·쪽 번호가 붙거나 바로 뒤에 숫자만 있는 줄이 이어진다."""
    lines = [x.strip() for x in after.split("\n") if x.strip()][:6]
    return bool(re.search(r"[·.…]{4,}|\s\d{1,3}$|^\d{1,3}\W*$", lines[0])) or sum(x.isdigit() for x in lines) >= 2


def lead_text(raw: dict[str, Any]) -> str:
    """카드 입력에 줄 본문 첫머리. 안내서 표지·점검표·차례를 건너뛰고 '개정이유·배경·목적' 부터 준다."""
    text = str(raw.get(LAW_TEXT_KEY) or raw.get(TEXT_KEY) or raw.get(PAGE_KEY) or "")
    for m in _LEAD_RE.finditer(text[:200_000]):
        after = text[m.end():m.end() + 400].strip()
        if len(after) > 80 and not _is_contents(after):
            return after
    return re.sub(r"^\[첨부\][^\n]*\n", "", text)
