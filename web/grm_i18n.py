"""GRM 웹 다국어(i18n) — 문구 사전·추출기·검사기 (2026-09-03 다국어 2단계).

설계(설계 문서 docs/specs/GRM_다국어_영문판_설계_2026-09-03.md §3·§7):
- **키 = 한국어 원문 그대로**(gettext 방식). 키를 새로 짓지 않으므로 템플릿·JS·파이썬의
  문장은 그 자리에서 `_("…")`·`_t("…")`·`tr("…")` 로 감싸기만 한다. 한국어 빌드는 항등이라
  산출물이 바이트 단위로 불변이다(리팩터 증명 = 전 파일 md5 대조).
- 영어 카탈로그 `web/data/i18n/en.json` = {한국어 키: 영어}. **키 결손은 en 빌드에서 즉시
  실패**한다 — 영어 페이지에 한국어가 조용히 남는 것을 막는다(이 저장소의 "조용한 0장
  금지" 규율과 같은 결).
- 치환 슬롯은 세 층 공통 `{name}` 문법(`_("문서 {n}건", n=x)`). 템플릿 층은 값을 escape
  한다(종전 `{{ x }}` 와 같은 결과). 슬롯 집합은 키와 번역이 같아야 한다(검사기가 본다).
- 카탈로그 정합은 **추출기가 소스에서 키를 읽어** 검사한다(손목록 없음): 템플릿은 Jinja
  AST, JS 는 `_t("…")` 리터럴, 파이썬은 `tr("…")`/`N_("…")` AST. 감싸지 않은 한글이 남으면
  검사기가 파일:줄 을 대며 실패한다. 데이터 비교값(`it.state == '신규'`)처럼 화면 문구가
  아닌 리터럴만 `i18n-ignore` 마커로 면제한다(마커 남용은 코드 리뷰가 본다).
- Admin 콘솔(admin.html·admin.js)은 운영자 전용·한국어 고정이라 대상이 아니다.

CLI:
  python web/grm_i18n.py lint            # 감싸지 않은 한글 + 카탈로그 결손/고아/슬롯 불일치
  python web/grm_i18n.py keys            # 소스에서 추출한 키 전량(JSON 배열)
  python web/grm_i18n.py missing [lang]  # 카탈로그에 없는 키(번역 배치 입력)
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

from jinja2 import Environment
from markupsafe import Markup, escape

WEB_DIR = Path(__file__).resolve().parent
I18N_DIR = WEB_DIR / "data" / "i18n"
TEMPLATES_DIR = WEB_DIR / "templates"
PARTIALS_DIR = WEB_DIR / "partials"
ASSETS_DIR = WEB_DIR / "assets"
RENDER_PY = WEB_DIR / "render.py"

DEFAULT_LANG = "ko"
SUPPORTED_LANGS = ("ko", "en")

# 운영자 전용 화면 — 한국어 고정(영어 트리에 실리지 않는다).
EXCLUDED_TEMPLATES = frozenset({"admin.html"})
# site-popup.js 는 base.html 이 한국어 트리에만 싣고 스크립트도 `lang` 이 다르면 아무것도
# 띄우지 않는다(WebSitePopupTest 가 두 조건을 고정). 문구는 site-popup.json 데이터라 사전에 없다.
# admin-ops.js 는 운영 센터 렌더러 — admin.html 에만 실리는 운영자 전용 한국어 화면이다.
# site-promo.js(홍보 카드)도 같다 — 문안은 전부 site-promo.json 의 ko/en 칸이고 코드에는 `_t()` 키가 없다
# (WebSitePromoTest 가 코드에 한글 문안이 없음을 고정).
# word-match.js: 검색어를 읽기만 하고 화면 문구가 없다(한글은 모두 견줄 자료) — 문구가 생기지 않는지는
#   tests/test_search_words_shared_1230.py 가 본다.
EXCLUDED_ASSETS = frozenset({"admin.js", "admin-ops.js", "site-popup.js", "site-promo.js", "word-match.js"})

IGNORE_MARK = "i18n-ignore"
TEMPLATE_FUNCS = ("_",)
JS_FUNC = "_t"
# 파이썬 층에서 키를 여는 이름들. `tr` 은 기본 번역기, `N_` 은 키 등록 전용 no-op,
# `_tr`·`en_tr` 은 **언어 트리를 도는 루프**가 쓰는 이름이다(다국어 3·4단계). 이 목록에
# 없는 이름으로 부르면 그 키는 추출되지 않아 카탈로그 검사를 빠져나가고, 결손이 렌더
# 시점(영어 빌드)에야 터진다 — 실제로 `en_tr`·`_tr` 에서 두 번 그랬다.
PY_FUNCS = ("tr", "N_", "_tr", "en_tr")

SLOT_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
HANGUL_RE = re.compile(r"[\u3131-\u318E\uAC00-\uD7A3]")


class MissingTranslation(KeyError):
    """카탈로그에 없는 키 — en 빌드는 여기서 멈춘다(한국어 잔존 금지)."""


# ── 카탈로그 ──────────────────────────────────────────────────────────────────
def catalog_path(lang: str, i18n_dir: Path = I18N_DIR) -> Path:
    return i18n_dir / f"{lang}.json"


def load_catalog(lang: str, i18n_dir: Path = I18N_DIR) -> dict[str, str]:
    """언어 카탈로그 로드. 기본 언어(ko)는 항등이라 빈 사전. 형식이 어긋나면 즉시 실패."""
    if lang == DEFAULT_LANG:
        return {}
    if lang not in SUPPORTED_LANGS:
        raise ValueError(f"모르는 언어 코드: {lang!r} (허용: {SUPPORTED_LANGS})")
    path = catalog_path(lang, i18n_dir)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError(f"카탈로그가 비었거나 dict 가 아니다: {path}")
    for k, v in data.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValueError(f"카탈로그 항목은 문자열→문자열이어야 한다: {k!r}")
    return data


def slots_of(text: str) -> frozenset[str]:
    return frozenset(SLOT_RE.findall(text))


# [2026-09-23] 복수 표지 `{s}` — 영문은 수에 따라 명사가 변한다. 문구표에 `s` 를 그대로
# 박아 두면 1건일 때 "1 items"·"1 observations" 가 나간다(링크드인 캡션의 66b4573 과
# 같은 결함이 en.json 에도 있었다). `{s}` 는 일반 슬롯이 아니라 **호출부가 준 `n` 값에서
# 계산**한다 — 호출자가 `s=` 를 직접 넘길 필요가 없고, 한국어 키에는 `{s}` 가 아예 없으므로
# 한국어 출력은 이 로직을 절대 타지 않는다(바이트 불변 유지).
def plural_suffix(n: Any) -> str:
    """`n` 이 정확히 1(int 1 또는 문자열 "1")이면 빈 문자열, 그 외(부재 포함)는 "s"."""
    return "" if n in (1, "1") else "s"


def fill(text: str, slots: dict[str, Any],
         convert: Callable[[Any], str] = str) -> str:
    """`{name}` 슬롯 치환. 없는 이름은 KeyError(조용히 `{name}` 을 남기지 않는다).

    예외가 `{s}`(복수 표지) — 호출부가 `s` 를 직접 주지 않는 한 슬롯 `n` 의 값으로 계산해
    채운다(`n` 이 없으면 "s" — 복수가 기본값)."""
    def _sub(m: "re.Match[str]") -> str:
        name = m.group(1)
        if name == "s" and "s" not in slots:
            return convert(plural_suffix(slots.get("n")))
        if name not in slots:
            raise KeyError(f"치환 슬롯 값 없음: {{{name}}} in {text!r}")
        return convert(slots[name])
    return SLOT_RE.sub(_sub, text)


class Translator:
    """언어 하나에 묶인 번역 함수. `tr("문서 {n}건", n=5)` → 문자열(escape 없음)."""

    __slots__ = ("lang", "catalog")

    def __init__(self, lang: str = DEFAULT_LANG,
                 catalog: "dict[str, str] | None" = None) -> None:
        if lang not in SUPPORTED_LANGS:
            raise ValueError(f"모르는 언어 코드: {lang!r}")
        self.lang = lang
        self.catalog = {} if lang == DEFAULT_LANG else (
            catalog if catalog is not None else load_catalog(lang))

    def lookup(self, text: str) -> str:
        # 빈 문자열은 언어와 무관하게 빈 문자열 — 선택 필드(link_label 등)가 비어 있을 때
        # "" 를 카탈로그에 등록하라고 요구하지 않는다.
        if self.lang == DEFAULT_LANG or not text:
            return text
        try:
            return self.catalog[text]
        except KeyError:
            raise MissingTranslation(f"[{self.lang}] 번역 없음: {text!r}") from None

    def __call__(self, text: str, **slots: Any) -> str:
        # 슬롯 치환은 **항상** 돈다 — 슬롯이 있는 키를 값 없이 부르면 `{n}` 이 화면에
        # 그대로 남는 대신 KeyError 로 멈춘다(조용한 결손 금지).
        return fill(self.lookup(text), slots)

    def template_gettext(self) -> Callable[..., Markup]:
        """템플릿 전역 `_` — 값은 escape, 문구 자체는 Markup(종전 템플릿 원문과 바이트 동일)."""
        def _(text: str, **slots: Any) -> Markup:
            return Markup(fill(self.lookup(text), slots,
                               convert=lambda v: str(escape(v))))
        return _


def noop(text: str) -> str:
    """`N_("…")` — 모듈 상수를 키로 표시만 한다(번역은 쓰는 자리에서 `tr(상수)`)."""
    return text


# 기본 언어 번역기(항등) — 헬퍼 함수의 `tr=` 기본값. 테스트가 헬퍼를 직접 부르면 한국어.
KO = Translator(DEFAULT_LANG)


# ── JS 층 ────────────────────────────────────────────────────────────────────
# 각 자산 파일 머리에 그대로 들어가는 shim. 사전(window.GRM_I18N)은 영어 페이지에서만
# 실리고, 없으면 항등이라 한국어 페이지의 동작은 종전과 같다. 슬롯 치환은 사전 유무와
# 무관하게 돌아야 하므로(`_t("{n}건", {n: 5})` 은 한국어에서도 치환이 필요) shim 이 직접 한다.
# 파일마다 사본을 두는 이유: 공유 스크립트 하나에 의존하면 그 로드 실패가 전 페이지의
# 문구를 `{n}건` 그대로 노출시킨다. 사본은 검사기가 바이트 동일을 강제한다.
# [2026-09-23] `k === "s"` 분기 — 복수 표지 `{s}`(Python 층 `fill()`·`plural_suffix()` 와
# 같은 규칙). 값 객체가 `s` 를 직접 안 주면 `n` 에서 계산한다(`n` 도 없으면 "s" — 복수
# 기본값). 한국어 문구표는 `{s}` 를 쓰지 않으므로 이 분기는 영어 페이지에서만 걸린다.
JS_SHIM = (
    "  var _t = function (s, v) {\n"
    "    var d = window.GRM_I18N, r = (d && Object.prototype.hasOwnProperty.call(d, s)) ? d[s] : s;\n"
    "    return v ? r.replace(/\\{(\\w+)\\}/g, function (m, k) {\n"
    "      if (k === \"s\" && !Object.prototype.hasOwnProperty.call(v, \"s\")) {\n"
    "        var pn = v.n;\n"
    "        return (pn === 1 || pn === \"1\") ? \"\" : \"s\";\n"
    "      }\n"
    "      return Object.prototype.hasOwnProperty.call(v, k) ? String(v[k]) : m; }) : r;\n"
    "  };\n"
)


# [2026-12-23] 지적 글 끝에 붙은 "회신은 다음 주소로 … Silver Spring, MD 20993" — 지적 내용이 아니라 FDA 의 연락처다.
#   저장된 글은 자르지 않고 **보여 줄 때만** 뺀다. 화면(JS_BODY_SHIM)과 정적 페이지(render.finding_body)가 같은 규칙을 쓴다.
#   빼는 조건: 끝 1,000자 안에 미국 우편번호가 있고, 그 앞 520자 안에 FDA 로 회신하라는 문장이 있고,
#   주소 뒤에 지적 내용이 이어지지 않는다. 하나라도 아니면 그대로 둔다. 두 구현의 일치는 시험이 본다.
_REPLY_ZIP_RE = re.compile(
    r"(?:^|[^A-Za-z])(?:[A-Z]{2}|Maryland|Washington|California|Texas|Florida|Georgia|Michigan|Pennsylvania|Illinois"
    r"|Colorado),? [0-9]{5}(?![0-9])")
_REPLY_HEAD_RE = re.compile(
    r"^[^.]{0,40}\b(?:[Rr]esponse|[Rr]eply|[Cc]orrespondence)\b[^.]*\b(?:addressed|sent|emailed|mailed|directed|submitted)\b"
    r"|^Please send your (?:reply|response)\b|^[^.]{0,30}(?:회신|답변|답신|서신)")
_REPLY_START_RE = re.compile(r"[.!?:”\")]\s+(?=[A-Z가-힣“])")
_REPLY_FDA_RE = re.compile(r"Food (?:and|&) Drug|@fda\.hhs\.gov")
_REPLY_MORE_RE = re.compile(r"21 CFR|failed to|violat|위반|미흡|실패", re.I)


def hide_reply_address(text: str) -> str:
    """글 끝의 FDA 회신 주소 안내를 뺀 글. 해당 없으면 받은 글 그대로."""
    base = max(0, len(text) - 1000)
    tail = text[base:]
    zips = list(_REPLY_ZIP_RE.finditer(tail))
    if not zips or _REPLY_MORE_RE.search(tail[zips[-1].end():]):
        return text
    z, at = zips[-1].start(), -1
    for m in _REPLY_START_RE.finditer(tail):
        s = m.end()
        if s < z and z - s <= 520 and _REPLY_HEAD_RE.search(tail[s:s + 200]) and _REPLY_FDA_RE.search(tail[s:]):
            at = s
    return text if at < 0 else text[:base + at].strip()


# [다국어 3단계] 지적 본문의 표시 우선순위 — **읽는 언어를 먼저** 고른다.
# 공개 지적 25,079건 중 22,974건(91.6%)은 규제기관이 쓴 영어가 원문(`finding_text`)이고
# 한국어(`finding_text_ko`)가 그 위에 덧씌운 층이다. 그래서 영어판은 새로 번역하는 게
# 아니라 **덧씌운 층을 걷어내면** 된다(설계 문서 §1). 한쪽이 비면 있는 쪽을 쓴다 —
# 빈 화면보다 낫고, 식약처 지적처럼 원문이 한국어인 8.4%가 그 경로로 정상 표시된다.
# `document` 가 없는 실행 맥락(node 하네스)에서도 안전하도록 typeof 로 막는다.
# 원문을 쓰는 자산에 **바이트 그대로** 복사한다(`WebEnTreeTest` 가 사본 일치를 강제).
JS_BODY_SHIM = (
    "  var _isEn = (typeof document !== \"undefined\"\n"
    "    && (document.documentElement.lang || \"ko\") !== \"ko\");\n"
    "  var _HANGUL = /[\uac00-\ud7a3]/;\n"
    "  // [2026-12-23] 지적 끝에 붙은 FDA 회신 주소는 화면에서만 뺀다(저장된 글은 그대로). 정본 = grm_i18n.hide_reply_address.\n"
    "  var _ZIP = /(?:^|[^A-Za-z])(?:[A-Z]{2}|Maryland|Washington|California|Texas|Florida|Georgia|Michigan|Pennsylvania|Illinois|Colorado),? [0-9]{5}(?![0-9])/g;\n"
    "  var _REPLY_HEAD = /^[^.]{0,40}\\b(?:[Rr]esponse|[Rr]eply|[Cc]orrespondence)\\b[^.]*\\b(?:addressed|sent|emailed|mailed|directed|submitted)\\b|^Please send your (?:reply|response)\\b|^[^.]{0,30}(?:회신|답변|답신|서신)/;\n"
    "  var _noAddr = function (text) {\n"
    "    var base = Math.max(0, text.length - 1000), tail = text.slice(base);\n"
    "    var m, z = -1, end = 0, at = -1, start = /[.!?:”\")]\\s+(?=[A-Z가-힣“])/g;\n"
    "    _ZIP.lastIndex = 0;\n"
    "    while ((m = _ZIP.exec(tail))) { z = m.index; end = _ZIP.lastIndex; }\n"
    "    if (z < 0 || /21 CFR|failed to|violat|위반|미흡|실패/i.test(tail.slice(end))) return text;\n"
    "    while ((m = start.exec(tail)) && start.lastIndex < z) {\n"
    "      var s = tail.slice(start.lastIndex);\n"
    "      if (z - start.lastIndex <= 520 && _REPLY_HEAD.test(s.slice(0, 200))\n"
    "        && /Food (?:and|&) Drug|@fda\\.hhs\\.gov/.test(s)) at = start.lastIndex;\n"
    "    }\n"
    "    return at < 0 ? text : text.slice(0, base + at).trim();\n"
    "  };\n"
    "  var _bodyText = function (row) {\n"
    "    var ko = _noAddr(String((row && row.finding_text_ko) || \"\").trim());\n"
    "    var orig = _noAddr(String((row && row.finding_text) || \"\").trim());\n"
    "    return _isEn ? (orig || ko) : (ko || orig);\n"
    "  };\n"
    "  var _altText = function (row) {\n"
    "    var ko = _noAddr(String((row && row.finding_text_ko) || \"\").trim());\n"
    "    var orig = _noAddr(String((row && row.finding_text) || \"\").trim());\n"
    "    if (!ko || !orig) return \"\";\n"
    "    if (_isEn && _HANGUL.test(orig)) return \"\";\n"
    "    return _isEn ? ko : orig;\n"
    "  };\n"
)

# ★[2026-09-06] 영어 화면에서 **원문이 이미 한국어면 대조 토글을 달지 않는다**.
#   식약처 지적(8.4%)은 원문이 한국어라 원문·번역이 둘 다 한국어이고, 그때
#   "국문 번역 보기"는 같은 언어의 글을 번역이라며 한 번 더 펼치는 셈이라 뜻이
#   통하지 않는다(전면 점검에서 업체 프로파일이 실제로 이 상태였다). 본문 자체는
#   그대로 싫고 화면이 한국어인 이유를 밝힌다 — 감추는 대신 밝히는 사이트 규율.
#   타입/소스 목록이 아니라 **값에 한글이 있는가**로 가른다(목록은 낡는다).
# 위 사본을 반드시 가져야 하는 자산 = 지적 본문을 그리는 파일(원문 필드를 만지는 곳).
JS_BODY_MARKER = "finding_text"


# ── [문서 페이지 멤버십 2026-09-18] 정적 문서 페이지로 가는 간선 ────────────────
# 런타임 RPC 화면(지적사항 검색·업체 프로파일·실사관 프로파일)이 `/findings/doc/{id}/`
# 로 링크하려면 **그 페이지가 실제로 있는지** 먼저 알아야 한다. 정적 페이지는 두께
# 임계(문서당 지적 3건)를 넘긴 문서만 있고, 영어 트리에는 원문이 한국어인 문서(식약처
# 135건)의 페이지가 아예 없다 — 확인 없이 링크하면 404 다(실측 16%).
# ★이 계약은 세 자산이 공유한다. 사본이 갈라지면 한 화면만 고쳐지므로 본문 shim
#   (JS_BODY_SHIM)과 같은 규율로 바이트 동일 사본을 강제한다.
# ★멤버십을 못 받아도(네트워크 실패·구버전 자산) 링크만 없고 목록은 그대로 뜬다 —
#   렌더를 막지 않는다.
# ★id → slug **맵**이다. 대부분 둘이 같지만 MHRA 문서 8건은 document_id 에 공백·
#   슬래시가 있어 슬러그가 따로 있다(`Insp GMP 17907/13988-0036` →
#   `Insp-GMP-17907-13988-0036-342281a4`). id 를 그대로 경로에 쓰면 그 8건이 404 다.
# ★루트가 둘이다. 명단(JSON)은 언어 무관 공유 자산이라 **사이트 루트**(asset_root)
#   에서 받고, 문서 페이지 링크는 **언어 트리 루트**(rel_root)로 만든다. 이걸 하나로
#   쓰면 영어 화면이 /en/assets/... 를 받으러 가서 404 다 — 2026-08-31~09-18 동안
#   영어 실사관 프로파일의 문서 링크가 실제로 그렇게 죽어 있었다(라이브 확인).
JS_DOC_PAGES_SHIM = (
    '  var _DOC_PAGES = null;\n'
    '  var _docPagesPromise = null;\n'
    '  function _fetchDocPages(assetRoot) {\n'
    '    if (_docPagesPromise) return _docPagesPromise;\n'
    '    _docPagesPromise = fetch(assetRoot + "assets/doc-pages.json")\n'
    '      .then(function (r) {\n'
    '        if (!r.ok) throw new Error("doc-pages " + r.status);\n'
    '        return r.json();\n'
    '      })\n'
    '      .then(function (data) {\n'
    '        if (!data || data.schema !== "grm-doc-pages/v1" ||\n'
    '            !Array.isArray(data.document_ids)) return null;\n'
    '        var map = {};\n'
    '        data.document_ids.forEach(function (id) { if (id) map[id] = id; });\n'
    '        var odd = data.slug_by_document_id;\n'
    '        if (odd && typeof odd === "object") {\n'
    '          Object.keys(odd).forEach(function (id) { if (odd[id]) map[id] = odd[id]; });\n'
    '        }\n'
    '        if (_isEn && Array.isArray(data.ko_only_document_ids)) {\n'
    '          data.ko_only_document_ids.forEach(function (id) { delete map[id]; });\n'
    '        }\n'
    '        _DOC_PAGES = map;\n'
    '        return map;\n'
    '      })\n'
    '      .catch(function () { return null; });\n'
    '    return _docPagesPromise;\n'
    '  }\n'
    '  function _docPageHref(root, documentId) {\n'
    '    var id = String(documentId || "");\n'
    '    var slug = (id && _DOC_PAGES) ? _DOC_PAGES[id] : "";\n'
    '    if (!slug) return "";\n'
    '    return root + "findings/doc/" + encodeURIComponent(slug) + "/";\n'
    '  }\n'
)

# 위 사본을 반드시 가져야 하는 자산 = 문서 페이지로 링크하는 런타임 화면.
JS_DOC_PAGES_MARKER = "_docPageHref("


def build_js_catalog(catalog: dict[str, str], keys: Iterable[str]) -> str:
    """영어 페이지에 실을 사전 스크립트 — JS 가 실제로 쓰는 키만, 정렬·결정론."""
    subset = {k: catalog[k] for k in sorted(set(keys))}
    return ("window.GRM_I18N=" + json.dumps(subset, ensure_ascii=False, sort_keys=True,
                                              separators=(",", ":")) + ";\n")


# ── 추출 ──────────────────────────────────────────────────────────────────────
def _template_env() -> Environment:
    # 추출 전용 — 렌더 환경과 같은 블록 옵션이어야 AST 줄 번호가 일치한다.
    return Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)


def template_files(web_dir: Path = WEB_DIR) -> list[Path]:
    files = sorted((web_dir / "templates").glob("*.html")) + \
        sorted((web_dir / "partials").glob("**/*.html"))
    return [p for p in files if p.name not in EXCLUDED_TEMPLATES]


def asset_files(web_dir: Path = WEB_DIR) -> list[Path]:
    return [p for p in sorted((web_dir / "assets").glob("*.js"))
            if p.name not in EXCLUDED_ASSETS]


def _template_calls(path: Path):
    """템플릿 AST 의 `_()` 호출 노드 — 추출기·검사기 공용."""
    from jinja2 import nodes  # 지역 import — 추출기 밖에서는 필요 없다
    src = path.read_text(encoding="utf-8")
    tree = _template_env().parse(src, name=path.name, filename=str(path))
    for node in tree.find_all(nodes.Call):
        if isinstance(node.node, nodes.Name) and node.node.name in TEMPLATE_FUNCS:
            yield node


def iter_template_keys(path: Path) -> list[tuple[int, str]]:
    """`_("…")` 의 리터럴 키. 계약: 위치 인자는 문자열 리터럴 하나, 슬롯 값은 키워드로만."""
    from jinja2 import nodes
    out: list[tuple[int, str]] = []
    for node in _template_calls(path):
        if len(node.args) != 1 or node.dyn_args is not None:
            raise ValueError(f"{path.name}:{node.lineno} — `_()` 위치 인자는 하나뿐이어야 한다")
        first = node.args[0]
        if isinstance(first, nodes.Const) and isinstance(first.value, str):
            out.append((node.lineno, first.value))
        # 리터럴이 아닌 첫 인자(`_(it.state)`)는 데이터 키 — N_ 로 등록된 키를 쓴다.
    return out


def find_template_slot_mismatch(path: Path) -> list[tuple[int, str]]:
    """`_("…{n}…")` 의 슬롯과 키워드 인자가 어긋난 호출 — (줄, 설명).

    빌드 시점의 KeyError(`치환 슬롯 값 없음`)를 감싸는 단계에서 잡는다. 슬롯이 있는데
    키워드가 없거나 이름이 다르면 화면에 `{n}` 이 남거나 빌드가 죽는다.
    """
    from jinja2 import nodes
    found: list[tuple[int, str]] = []
    for node in _template_calls(path):
        if not node.args or not isinstance(node.args[0], nodes.Const):
            continue
        key = node.args[0].value
        if not isinstance(key, str):
            continue
        need = slots_of(key)
        given = {kw.key for kw in node.kwargs}
        if node.dyn_kwargs is not None:
            continue                       # `**kw` 는 정적으로 판정 불가
        if need - given:
            found.append((node.lineno, f"슬롯 값 없음 {sorted(need - given)}: {key[:60]!r}"))
        if given - need:
            found.append((node.lineno, f"키에 없는 키워드 {sorted(given - need)}: {key[:60]!r}"))
    return found


# JS 문자열 리터럴 스캐너 — 주석·정규식 리터럴을 건너뛰고 문자열 토큰만 낸다.
_JS_REGEX_PREV = frozenset("(,=:[!&|?{};+-*%<>~^")
_JS_KEYWORD_BEFORE_REGEX = ("return", "typeof", "case", "do", "else", "in", "of",
                            "instanceof", "new", "delete", "void", "throw")


def scan_js_strings(src: str) -> list[tuple[int, int, str, str]]:
    """(start, end, quote, raw_body) 목록. 템플릿 리터럴은 quote='`'."""
    out: list[tuple[int, int, str, str]] = []
    i, n = 0, len(src)
    last_sig = ""            # 직전 의미 문자(공백·주석 제외) — 정규식/나눗셈 판별용
    last_word = ""
    while i < n:
        c = src[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c in "\"'`":
            j = i + 1
            while j < n:
                ch = src[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == c:
                    break
                if c != "`" and ch == "\n":
                    break                      # 닫히지 않은 문자열 — 줄 끝에서 멈춘다
                j += 1
            out.append((i, j + 1, c, src[i + 1:j]))
            i = j + 1
            last_sig, last_word = c, ""
            continue
        if c == "/":
            is_regex = (last_sig == "" or last_sig in _JS_REGEX_PREV
                        or last_word in _JS_KEYWORD_BEFORE_REGEX)
            if is_regex:
                j, in_class = i + 1, False
                while j < n:
                    ch = src[j]
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == "[":
                        in_class = True
                    elif ch == "]":
                        in_class = False
                    elif ch == "/" and not in_class:
                        break
                    elif ch == "\n":
                        break
                    j += 1
                i = j + 1
                last_sig, last_word = ")", ""
                continue
        if c.isalnum() or c == "_" or c == "$":
            j = i
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            last_word = src[i:j]
            last_sig = "w"
            i = j
            continue
        last_sig, last_word = c, ""
        i += 1
    return out


_JS_ALLOWED_ESCAPES = re.compile(r"\\(?![\"\\])")


def _js_unescape(body: str) -> str:
    return body.replace('\\"', '"').replace("\\\\", "\\")


def _line_of(src: str, pos: int) -> int:
    return src.count("\n", 0, pos) + 1


def _ignored_lines(src: str) -> set[int]:
    return {i + 1 for i, ln in enumerate(src.splitlines()) if IGNORE_MARK in ln}


def iter_js_keys(path: Path) -> list[tuple[int, str]]:
    """`_t("…")` 의 키. 계약: 큰따옴표 리터럴 하나, 이스케이프는 `\\"`·`\\\\` 만."""
    src = path.read_text(encoding="utf-8")
    out: list[tuple[int, str]] = []
    for start, end, quote, body in scan_js_strings(src):
        head = src[:start].rstrip()
        if not head.endswith(JS_FUNC + "("):
            continue
        line = _line_of(src, start)
        if quote != '"':
            raise ValueError(f"{path.name}:{line} — `{JS_FUNC}()` 키는 큰따옴표 리터럴이어야 한다")
        if _JS_ALLOWED_ESCAPES.search(body):
            raise ValueError(f"{path.name}:{line} — `{JS_FUNC}()` 키에 허용되지 않은 이스케이프: {body!r}")
        out.append((line, _js_unescape(body)))
    return out


def iter_py_keys(path: Path = RENDER_PY) -> list[tuple[int, str]]:
    """`tr("…")`·`N_("…")` 의 리터럴 키(AST). 첫 인자가 리터럴이 아니면 무시한다(`tr(상수)`)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else (
            func.attr if isinstance(func, ast.Attribute) else "")
        if name not in PY_FUNCS:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            out.append((node.lineno, first.value))
    return out


def collect_keys(web_dir: Path = WEB_DIR) -> dict[str, list[str]]:
    """키 → 쓰인 자리(`file:line`) 목록. 템플릿·JS·render.py 전수."""
    keys: dict[str, list[str]] = {}

    def add(key: str, where: str) -> None:
        keys.setdefault(key, []).append(where)

    for p in template_files(web_dir):
        for line, key in iter_template_keys(p):
            add(key, f"{p.name}:{line}")
    for p in asset_files(web_dir):
        for line, key in iter_js_keys(p):
            add(key, f"{p.name}:{line}")
    for name in ("render.py", "firm_aftermath.py", "doc_aftermath.py"):
        if (web_dir / name).is_file():
            for line, key in iter_py_keys(web_dir / name):
                add(key, f"{name}:{line}")
    return keys


def js_keys(web_dir: Path = WEB_DIR) -> set[str]:
    """JS 가 쓰는 키만(영어 페이지에 실을 사전의 범위)."""
    out: set[str] = set()
    for p in asset_files(web_dir):
        out.update(k for _, k in iter_js_keys(p))
    return out


# ── 검사 ──────────────────────────────────────────────────────────────────────
_JINJA_COMMENT_RE = re.compile(r"\{#.*?#\}", re.S)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_JINJA_TAG_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)


def _blank_keep_lines(text: str) -> str:
    """구간을 지우되 줄 수는 보존한다(줄 번호 보고용)."""
    return "".join(ch if ch == "\n" else " " for ch in text)


_SCRIPT_BODY_RE = re.compile(r"(<script\b[^>]*>)(.*?)(</script>)", re.S | re.I)
_STYLE_BODY_RE = re.compile(r"(<style\b[^>]*>)(.*?)(</style>)", re.S | re.I)
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)


def find_bare_hangul_template(path: Path) -> list[tuple[int, str]]:
    """`_()` 밖에 남은 한글 — (줄, 발췌). 주석은 제외, `i18n-ignore` 줄은 면제.

    순서: Jinja/HTML 주석 → Jinja 태그(한글이 있는데 `_(` 가 없으면 보고) → 인라인
    `<script>` 본문은 JS 스캐너로(주석 제외·문자열 리터럴만) → `<style>` 의 CSS 주석 제거 →
    남은 텍스트·속성값의 한글 전부 보고.
    """
    src = path.read_text(encoding="utf-8")
    ignored = _ignored_lines(src)
    work = _JINJA_COMMENT_RE.sub(lambda m: _blank_keep_lines(m.group(0)), src)
    work = _HTML_COMMENT_RE.sub(lambda m: _blank_keep_lines(m.group(0)), work)
    found: list[tuple[int, str]] = []

    def _tag(m: "re.Match[str]") -> str:
        body = m.group(0)
        if HANGUL_RE.search(body) and "_(" not in body:
            found.append((_line_of(work, m.start()), body.strip()[:80]))
        return _blank_keep_lines(body)
    work = _JINJA_TAG_RE.sub(_tag, work)

    def _script(m: "re.Match[str]") -> str:
        body = m.group(2)
        base = m.start(2)
        for start, _end, quote, s_body in scan_js_strings(body):
            if HANGUL_RE.search(s_body):
                found.append((_line_of(work, base + start), (quote + s_body)[:80]))
        return m.group(1) + _blank_keep_lines(body) + m.group(3)
    work = _SCRIPT_BODY_RE.sub(_script, work)

    def _style(m: "re.Match[str]") -> str:
        body = _CSS_COMMENT_RE.sub(lambda c: _blank_keep_lines(c.group(0)), m.group(2))
        return m.group(1) + body + m.group(3)
    work = _STYLE_BODY_RE.sub(_style, work)

    for i, ln in enumerate(work.splitlines(), start=1):
        m = HANGUL_RE.search(ln)
        if m:
            found.append((i, ln.strip()[max(0, m.start() - 30):][:80]))
    return sorted({(l, s) for l, s in found if l not in ignored})


def find_bare_hangul_js(path: Path) -> list[tuple[int, str]]:
    """`_t()` 밖의 한글 문자열 리터럴(템플릿 리터럴 포함) + 비리터럴 `_t(` 호출."""
    src = path.read_text(encoding="utf-8")
    ignored = _ignored_lines(src)
    found: list[tuple[int, str]] = []
    for start, end, quote, body in scan_js_strings(src):
        line = _line_of(src, start)
        if line in ignored:
            continue
        head = src[:start].rstrip()
        wrapped = head.endswith(JS_FUNC + "(")
        if HANGUL_RE.search(body) and not wrapped:
            found.append((line, (quote + body)[:80]))
    # `_t(` 뒤에 문자열 리터럴이 아닌 것이 오면 키를 추출할 수 없다.
    for m in re.finditer(re.escape(JS_FUNC) + r"\(\s*(?![\"'`])", src):
        line = _line_of(src, m.start())
        if line not in ignored and not src[m.end():m.end() + 1] == ")":
            found.append((line, src[m.start():m.start() + 60].replace("\n", " ")))
    # 슬롯이 있는 키인데 둘째 인자(값 객체)가 없으면 `{n}` 이 화면에 그대로 남는다.
    for start, end, quote, body in scan_js_strings(src):
        if not src[:start].rstrip().endswith(JS_FUNC + "(") or quote != '"':
            continue
        if slots_of(_js_unescape(body)) and not src[end:end + 40].lstrip().startswith(","):
            line = _line_of(src, start)
            if line not in ignored:
                found.append((line, f"슬롯 값 객체 없음: {_js_unescape(body)[:60]!r}"))
    return sorted(set(found))


def check_js_shim(path: Path) -> "str | None":
    src = path.read_text(encoding="utf-8")
    return None if JS_SHIM in src else f"{path.name}: JS shim(JS_SHIM) 사본 없음/불일치"


def check_js_body_shim(path: Path) -> "str | None":
    """지적 본문을 그리는 자산은 언어별 본문 선택 사본(JS_BODY_SHIM)을 가져야 한다."""
    src = path.read_text(encoding="utf-8")
    if JS_BODY_MARKER not in src or JS_BODY_SHIM in src:
        return None
    return f"{path.name}: 본문 shim(JS_BODY_SHIM) 사본 없음/불일치"


def check_js_doc_pages_shim(path: Path) -> "str | None":
    """문서 페이지로 링크하는 자산은 멤버십 사본(JS_DOC_PAGES_SHIM)을 가져야 한다."""
    src = path.read_text(encoding="utf-8")
    if JS_DOC_PAGES_MARKER not in src or JS_DOC_PAGES_SHIM in src:
        return None
    return f"{path.name}: 문서 페이지 shim(JS_DOC_PAGES_SHIM) 사본 없음/불일치"


def check_catalog(catalog: dict[str, str], keys: dict[str, list[str]],
                  lang: str = "en") -> list[str]:
    """결손·고아·슬롯 불일치·빈 값·미번역(한글 잔존)을 문장으로 낸다."""
    problems: list[str] = []
    for key in sorted(keys):
        if key not in catalog:
            problems.append(f"[{lang}] 결손: {key!r} ← {', '.join(keys[key][:3])}")
    for key in sorted(catalog):
        if key not in keys:
            problems.append(f"[{lang}] 고아(소스에 없음): {key!r}")
    for key, val in sorted(catalog.items()):
        if not val.strip():
            problems.append(f"[{lang}] 빈 번역: {key!r}")
        elif HANGUL_RE.search(val):
            problems.append(f"[{lang}] 번역에 한글 잔존: {key!r} → {val!r}")
        # 번역은 키의 슬롯 **일부만** 써도 된다(영어에 조사가 없듯 값을 버릴 수 있다).
        # 키에 없는 슬롯을 쓰는 것은 결손 — 렌더 시 KeyError 로 죽기 전에 여기서 잡는다.
        # 예외 — 복수 표지 `{s}`: 키에 `{n}` 이 있으면 영문 값에만 `{s}` 를 더 쓸 수 있다
        # (`fill()` 이 `n` 값에서 계산해 채운다 — 호출부가 `s=` 를 따로 줄 필요가 없다).
        key_slots = slots_of(key)
        extra = slots_of(val) - key_slots
        if "s" in extra and "n" in key_slots:
            extra = extra - {"s"}
        if extra:
            problems.append(f"[{lang}] 키에 없는 슬롯 {sorted(extra)}: {key!r} → {val!r}")
    return problems


def lint(web_dir: Path = WEB_DIR, langs: Iterable[str] = ("en",),
         require_catalog: bool = True) -> list[str]:
    problems: list[str] = []
    for p in template_files(web_dir):
        for line, snip in find_bare_hangul_template(p):
            problems.append(f"감싸지 않은 한글 {p.name}:{line}: {snip}")
        for line, snip in find_template_slot_mismatch(p):
            problems.append(f"슬롯 불일치 {p.name}:{line}: {snip}")
    for p in asset_files(web_dir):
        for line, snip in find_bare_hangul_js(p):
            problems.append(f"감싸지 않은 한글 {p.name}:{line}: {snip}")
        for shim in (check_js_shim(p), check_js_body_shim(p),
                     check_js_doc_pages_shim(p)):
            if shim:
                problems.append(shim)
    keys = collect_keys(web_dir)
    for lang in langs:
        path = catalog_path(lang, web_dir / "data" / "i18n")
        if not path.is_file():
            if require_catalog:
                problems.append(f"[{lang}] 카탈로그 파일 없음: {path}")
            continue
        problems.extend(check_catalog(load_catalog(lang, web_dir / "data" / "i18n"),
                                      keys, lang))
    return problems


def main(argv: "list[str] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "lint"
    if cmd == "lint":
        problems = lint()
        for p in problems:
            print(p)
        print(f"i18n lint: {len(problems)} problem(s)")
        return 1 if problems else 0
    if cmd == "keys":
        keys = collect_keys()
        print(json.dumps([{"key": k, "where": v} for k, v in sorted(keys.items())],
                         ensure_ascii=False, indent=1))
        return 0
    if cmd == "missing":
        lang = args[1] if len(args) > 1 else "en"
        path = catalog_path(lang)
        catalog = load_catalog(lang) if path.is_file() else {}
        keys = collect_keys()
        missing = [k for k in sorted(keys) if k not in catalog]
        print(json.dumps(missing, ensure_ascii=False, indent=1))
        print(f"missing: {len(missing)} / keys: {len(keys)}", file=sys.stderr)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
