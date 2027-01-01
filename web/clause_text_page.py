"""[기준 조항 원문 2026-11-15] `/clauses/` 트리 — 로더·뷰·근거 조항 해석기(순수 함수).

정본: `web/data/clauses/{mfds_gmp,cfr21,eu_gmp,ich}.json`(clause_text_collect.py · 조항 단위 원문, 무절단).
화면 세 층:
  · `/clauses/`                         — 원천별 문서 목록(색인)
  · `/clauses/{src}/{doc}/`             — 문서 1건의 조항 목차(소제목 포함)
  · `/clauses/{src}/{doc}/{slug}/`      — 조항 1개의 원문 전체 + 공식 원문 링크 + 이 조항을 인용한 용어
본문은 원문 그대로다(해외 기준은 영어, 식약처 고시는 국문) — 해외 기준의 국문 번역은 아직 없고 지어내지 않는다.
`source.lang` 이 "ko" 인 원천(식약처 고시)은 국문 트리에만 싣는다 — 영문 트리는 `for_lang(sources, "en")` 으로 뺀다.
목차의 미리보기만 화면에서 줄인다(데이터는 자르지 않는다).

근거 조항 해석기(`ref_href`)는 용어사전 `reg_refs` 라벨·지적의 `cfr_refs` 를 이 트리의 주소로 잇는다.
규칙은 `_reg_ref_url` 과 같은 규율 — **확실할 때만** 잇고, 애매하면 "" 다(틀린 링크가 무링크보다 나쁘다):
  · 단일 조항(`21 CFR 211.192(a)`·`ICH Q10 §2.7`·`EU GMP Part I Chapter 1 §1.12`) → 그 조항 페이지
  · 여러 조항·구간(`ICH Q7 §§7–11`)·문서만(`EU GMP Part I Chapter 4`) → 그 문서 목차(첫 번호가 있으면 그 자리 앵커)
  · 이번 묶음에 없는 문서(Annex 11·15 …) → ""
"""
from __future__ import annotations

import difflib
import functools
import json
import re
from pathlib import Path
from typing import Any

SCHEMA = "grm-clause-text/v1"
DATA_DIR = Path(__file__).resolve().parent / "data" / "clauses"
ROUTE = "clauses/"
#: 색인 순서 = 국내 고시 → 미국 법령 → EU 기준서 → ICH. 파일이 없으면 그 원천만 빠진다.
SOURCE_ORDER = ("mfds_gmp", "cfr21", "fda_guidance", "eu_gmp", "mhra_guidance", "ich")
SOURCE_SLUG = {"mfds_gmp": "mfds-gmp", "cfr21": "cfr21", "fda_guidance": "fda-guidance", "eu_gmp": "eu-gmp",
               "mhra_guidance": "mhra-guidance", "ich": "ich"}
#: 화면 머리 표지(eyebrow) — 고유명사라 번역하지 않는다.
SOURCE_KICK = {"mfds_gmp": "KR · 식약처 고시", "cfr21": "US · 21 CFR", "fda_guidance": "US · FDA Guidance",
               "eu_gmp": "EU · EudraLex Vol.4", "mhra_guidance": "UK · MHRA Guidance", "ich": "ICH"}
PREVIEW_CHARS = 140
#: [구글 품질 2단계 2026-11-20] 국문 참고 번역 머리 안내(국문 트리 전용 — 영문 트리에는 번역 블록이 없다).
#  ICH 법적 고지: 번역본은 그 사실을 밝히고 ICH 가 승인한 것처럼 보이면 안 된다(SOURCES.md). EC 재이용 결정도 같은 취지.
#  문구는 뷰가 넘긴다 — 국문 전용 블록이라 en.json 키를 만들지 않는다(i18n lint: 템플릿에 감싸지 않은 한글 금지).
KO_LABEL = "국문 참고 번역"
KO_NOTE = {
    "ich": "GRM 이 옮긴 참고 번역입니다. ICH 가 승인한 번역이 아니며, 기준은 영어 원문입니다.",
    "eu_gmp": "GRM 이 옮긴 참고 번역입니다. 유럽연합(EC)의 공식 번역이 아니며, 기준은 영어 원문입니다.",
    "fda_guidance": "GRM 이 옮긴 참고 번역입니다. 미국 FDA 의 공식 번역이 아니며, 기준은 영어 원문입니다.",
    "mhra_guidance": "GRM 이 옮긴 참고 번역입니다. 영국 MHRA 의 공식 번역이 아니며 MHRA 가 보증한 것이 아닙니다. 기준은 영어 원문입니다.",
    "_": "GRM 이 옮긴 참고 번역입니다. 법적 효력은 영어 원문에 있습니다.",
}


def load_sources(data_dir: "Path | None" = None,
                 translations_dir: "Path | None" = None) -> list[dict[str, Any]]:
    """원천 파일들. 없거나 깨졌거나 스키마가 다르면 그 원천만 빠진다(빌드 계속).

    [구글 품질 2단계 2026-11-20] 정본 폴더(data_dir 생략)를 읽을 때는 국문 참고 번역
    (`translations/clause_outbox/*.json`)을 원문 해시가 같은 조항에만 덧씌운다(clause_translation.apply).
    다른 폴더를 읽을 때는 translations_dir 을 줄 때만 덧씌운다."""
    d = DATA_DIR if data_dir is None else data_dir
    out = []
    for key in SOURCE_ORDER:
        p = d / f"{key}.json"
        if not p.is_file():
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if obj.get("schema") != SCHEMA or not obj.get("clauses"):
            continue
        out.append(obj)
    if data_dir is None or translations_dir is not None:
        import clause_translation
        clause_translation.apply(out, clause_translation.load_outbox(translations_dir))
    return out


def source_lang(obj: dict[str, Any]) -> str:
    """원천 본문의 언어(없으면 "en")."""
    return (obj.get("source") or {}).get("lang") or "en"


def pipe_tables(paras: list[str]) -> list[dict[str, Any]]:
    """칸이 ' | ' 로 이어진 문단들(FDA·MHRA 가이던스의 표)을 화면용 표로. 글은 바꾸지 않는다.

    [{"at": 첫 문단, "n": 문단 수, "rows": [[칸]]}] — render.clause_place_tables 가 별표의 표와 같은 틀로 그린다.
    행마다 '머리: 칸' 꼴이면(품질시스템 가이던스) 되풀이되는 머리를 머리 행 하나로 모은다. 둘째 칸이 원문에서 비어
    ' | ' 없이 '머리: 칸' 만 남은 행도 그 표의 행이다. 칸 수가 들쭉날쭉하면 표로 보지 않고 글 그대로 둔다."""
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(paras):
        first = paras[i].split(" | ")
        if len(first) < 2:
            i += 1
            continue
        heads = [c.split(": ", 1)[0] if ": " in c else "" for c in first]
        j = i
        if all(heads):
            rows = [[{"t": h} for h in heads]]
            while j < len(paras):
                cells = paras[j].split(" | ")
                if len(cells) > len(heads) or not all(c.startswith(h + ": ") for c, h in zip(cells, heads)):
                    break
                rows.append([{"t": c[len(h) + 2:]} for c, h in zip(cells, heads)]
                            + [{"t": ""}] * (len(heads) - len(cells)))
                j += 1
        else:
            rows = []
            while j < len(paras) and " | " in paras[j]:
                rows.append([{"t": c} for c in paras[j].split(" | ")])
                j += 1
            if len(rows) < 2 or len({len(r) for r in rows}) > 1:
                i = j
                continue
        out.append({"at": i, "n": j - i, "rows": rows})
        i = j
    return out


def ko_tables(tables: list[dict[str, Any]], cells: list[list[list[str]]],
              ko_paras: list[str]) -> list[dict[str, Any]]:
    """원문 표의 짜임에 국문 칸 글을 끼운다. 칸 수나 본문 글과 하나라도 어긋나면 [] — 번역은 글 그대로 나온다."""
    if len(tables) != len(cells):
        return []
    out = []
    for t, ko in zip(tables, cells):
        flat = "\n".join(" | ".join(r) for r in ko)
        if ([len(r) for r in ko] != [len(r) for r in t["rows"]] or t["at"] >= len(ko_paras)
                or ko_paras[t["at"]] != flat):
            return []
        out.append({**t, "rows": [[{**x, "t": k} for x, k in zip(r, kr)] for r, kr in zip(t["rows"], ko)]})
    return out


def _shape(tables: list[dict[str, Any]]) -> list[tuple[int, int, int]]:
    return [(t["at"], t["n"], len(t["rows"][0])) for t in tables]


def for_lang(sources: list[dict[str, Any]], lang: str) -> list[dict[str, Any]]:
    """그 언어 트리에 싣는 원천. 영문 트리는 국문 본문(식약처 고시)을 싣지 않는다."""
    if lang == "ko":
        return list(sources)
    return [o for o in sources if source_lang(o) != "ko"]


def _preview(text: str, n: int = PREVIEW_CHARS) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _depth(number: str) -> int:
    return number.count(".") if re.fullmatch(r"\d+(\.\d+)*", number) else 0


def _num_ranges(nums: list[int]) -> str:
    """[1,2,3,5] → "1–3, 5" (3개 이상 연속 구간만 줄인다)."""
    out: list[str] = []
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.extend([f"{nums[i]}–{nums[j]}"] if j > i + 1 else [str(n) for n in nums[i:j + 1]])
        i = j + 1
    return ", ".join(out)


def _eu_title(key: str, docs: list[dict[str, Any]]) -> str:
    """[2026-12-18] EU GMP 제목의 장·부속서 목록은 손으로 쓰지 않고 실제 생성되는 조항 문서에서 만든다."""
    if key != "eu_gmp":
        return ""

    def nums(prefix: str) -> list[int]:
        return sorted(int(m.group(1)) for d in docs if d["n_pages"]
                      for m in [re.match(prefix + r"(\d+)$", d["key"])] if m)
    ch, an = nums("ch"), nums("annex")
    parts = []
    if ch:
        parts.append(f"EU GMP Part I (Chapter{'s' if len(ch) > 1 else ''} {_num_ranges(ch)})")
    if an:
        parts.append(f"Annex{'es' if len(an) > 1 else ''} " + ", ".join(map(str, an)))
    return ("EudraLex Volume 4 — " + " and ".join(parts)) if parts else ""


def _ich_ko_urls() -> dict[str, str]:
    """[2026-12-18] 자료실 ICH 항목의 식약처 공식 한글본 주소 — 항목 코드(Q7·Q9(R1)…) 그대로. 없으면 빈 사전."""
    try:
        items = json.loads((Path(__file__).parent / "data/library/ich.json").read_text(encoding="utf-8"))["items"]
    except (OSError, ValueError, KeyError):
        return {}
    out: dict[str, str] = {}
    for it in items:
        url = (it.get("ko_url") or "").strip()
        code = (it.get("code") or "").strip()
        if url.startswith("https://") and code:
            out.setdefault(code, url)
    return out


_REV = re.compile(r"\(R\d+\)$")


def _ich_ko_url(key: str, doc_code: str, urls: dict[str, str]) -> "tuple[str, str]":
    """(주소, 한글본이 더 옛 판일 때 그 판 코드). 조항 문서 코드와 자료실 코드가 같으면 현행, 개정 표기만 다르면 옛 판."""
    if key != "ich":
        return "", ""
    code = re.sub(r"^ICH\s+", "", doc_code).strip()
    if code in urls:
        return urls[code], ""
    base = _REV.sub("", code)
    if base != code and base in urls:
        return urls[base], base
    return "", ""


def build(sources: list[dict[str, Any]]) -> dict[str, Any]:
    """원천 → 화면 뷰. 같은 입력이면 같은 출력(순서는 데이터 순서 그대로)."""
    views = []
    index: dict[tuple[str, str], dict[str, Any]] = {}   # (src, doc) → doc view
    total = 0
    ko_urls = _ich_ko_urls()
    for obj in sources:
        src = obj["source"]
        key = src["key"]
        sslug = SOURCE_SLUG.get(key, key.replace("_", "-"))
        docs = []
        for d in obj["docs"]:
            dpath = f"{ROUTE}{sslug}/{d['key']}/"
            rows = [c for c in obj["clauses"] if c["doc"] == d["key"] and not c.get("reserved")]
            clauses = []
            for c in rows:
                has_text = bool(c.get("text"))
                clauses.append({
                    "id": c["id"], "number": c["number"], "slug": c["slug"], "code": c["code"],
                    "title": c.get("title") or "", "path": c.get("path") or [],
                    "paras": [p for p in (c.get("text") or "").split("\n\n") if p.strip()],
                    "notes": c.get("notes") or [],
                    # 별표 본문 속 표: {"at": 문단 번호, "rows": [[칸]], "foot": 표 아래 글의 문단 번호}
                    "tables": c.get("tables") or [], "ko_tables": [], "tables_ko": c.get("tables_ko") or [],
                    "url": c.get("url") or d["url"],
                    "href": f"{dpath}{c['slug']}/" if has_text else "",
                    "anchor": f"c-{c['slug']}",
                    "preview": "" if c.get("title") else _preview(c.get("text") or ""),
                    "depth": _depth(c["number"]),
                    "chars": c.get("chars") or 0,
                    # [구글 품질 1단계 2026-11-19] 국문 번역(2단계가 채운다). 있으면 국문 페이지가 구글에 돌아온다.
                    "text_ko": c.get("text_ko") or "",
                    # [구글 품질 2단계 2026-11-20] 국문 참고 번역의 화면 몫 — 국문 트리 템플릿만 쓴다.
                    "title_ko": c.get("title_ko") or "",
                    "ko_paras": [p for p in (c.get("text_ko") or "").split("\n\n") if p.strip()],
                    # [2026-12-25] 국문 목차의 미리보기 — 번역이 있으면 번역 첫머리(없으면 원문 미리보기 그대로)
                    "preview_ko": "" if c.get("title") else _preview(c.get("text_ko") or ""),
                })
            for c in clauses:
                cells = c.pop("tables_ko")
                if c["tables"]:
                    c["ko_tables"] = ko_tables(c["tables"], cells, c["ko_paras"])
                else:
                    c["tables"], ko = pipe_tables(c["paras"]), pipe_tables(c["ko_paras"])
                    # 국문 번역의 표가 원문과 같은 자리·같은 칸일 때만 표로 — 어긋나면 번역은 글 그대로 둔다.
                    c["ko_tables"] = ko if _shape(ko) == _shape(c["tables"]) else []
            pages = [c for c in clauses if c["href"]]
            for i, c in enumerate(pages):
                c["prev"] = pages[i - 1] if i else None
                c["next"] = pages[i + 1] if i + 1 < len(pages) else None
            dv = {"key": d["key"], "code": d["code"], "title": d.get("title") or "",
                  "url": d["url"], "version": d.get("version") or "",
                  "front_matter": [p for p in (d.get("front_matter") or "").split("\n\n") if p.strip()],
                  "front_tables": d.get("front_tables") or [],
                  "path": dpath, "clauses": clauses, "n_pages": len(pages),
                  "source_key": key, "ko_official_url": _ich_ko_url(key, d["code"], ko_urls)[0],
                  "ko_official_older": _ich_ko_url(key, d["code"], ko_urls)[1],
                  "ko_official_rev": (_REV.search(d["code"]).group(0)[1:-1] if _REV.search(d["code"]) else "")}
            docs.append(dv)
            index[(key, d["key"])] = dv
            total += len(pages)
        views.append({"key": key, "slug": sslug, "lang": source_lang(obj), "kick": SOURCE_KICK.get(key, ""),
                      "title": _eu_title(key, docs) or src.get("title") or "", "publisher": src.get("publisher") or "",
                      "url": src.get("url") or "", "license": src.get("license") or "",
                      "license_url": src.get("license_url") or "",
                      "retrieved": src.get("retrieved") or "", "docs": docs,
                      "ko_label": KO_LABEL, "ko_note": KO_NOTE.get(key, KO_NOTE["_"])})
    for sv in views:
        for d in sv["docs"]:
            d["source"] = sv
            d.setdefault("pending", [])
            for c in d["clauses"]:
                c.setdefault("pending", None)
    _attach_pending(index)
    return {"sources": views, "index": index, "total": total}


#: [식약처 별표 11 7.6 2026-12-23] 부칙 단서로 시행이 늦춰진 조항 — 부칙 문구 그대로와 이전 판 본문.
#: 데이터: web/data/clause_pending_provisions.json. 적용례가 있는 항목은 시행일이 지나도 지우지 않는다.
PENDING_FILE = Path(__file__).resolve().parent / "data" / "clause_pending_provisions.json"


def load_pending(path: "Path | None" = None) -> list[dict[str, Any]]:
    path = path or PENDING_FILE
    if not path.is_file():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")).get("items") or [])


def _attach_pending(index: dict[tuple[str, str], dict[str, Any]], items: "list[dict[str, Any]] | None" = None) -> None:
    """조항 뷰에 `pending`(그 조항의 부칙 단서), 문서 뷰에 `pending`(목록)을 붙인다. 그 트리에 없는 원천은 건너뛴다."""
    for it in (load_pending() if items is None else items):
        d = index.get((it["source"], it["doc"]))
        if not d:
            continue
        c = next((c for c in d["clauses"] if c["number"] == it["number"]), None)
        if c is None:
            raise ValueError(f"부칙 단서 대상 조항이 데이터에 없음: {it['source']}/{it['doc']} {it['number']}")
        view = dict(it, href=c["href"], code=c["code"], title=c["title"],
                    prior_paras=[x for x in (it.get("prior") or {}).get("text", "").split("\n\n") if x.strip()])
        c["pending"] = view
        d["pending"].append(view)


def tree_paths(view: dict[str, Any]) -> set[str]:
    """이 트리가 실제로 내는 경로(색인 + 문서 + 본문 있는 조항). sitemap·en_paths 가 이것만 본다."""
    if not view.get("sources"):
        return set()
    out = {ROUTE}
    for sv in view["sources"]:
        for d in sv["docs"]:
            out.add(d["path"])
            out |= {c["href"] for c in d["clauses"] if c["href"]}
    return out


# [구글 품질 1단계 2026-11-19] 구글에서만 뺄 조항 페이지(googlebot noindex + sitemap.xml 제외).
#   D. 국문 트리인데 본문이 외국어 원문뿐(국문 번역 `text_ko` 없음) — 같은 영어 본문이 ko·en 두 주소에 선다.
#   E. 그 언어 페이지에 실리는 본문이 GOOGLE_MIN_CHARS 자 미만 — 원문 한 줄에 이전/다음 링크뿐인 페이지.
# 판정은 정본 데이터만 보므로, 2단계에서 `text_ko` 가 채워지면 다음 빌드에서 자동으로 돌아온다.
GOOGLE_MIN_CHARS = 300
#: [구글 회복 2026-12-11 · 조치 2] 국문 페이지는 한 단계 위(300→600). 국문 본문은 번역 또는 식약처 고시 원문이고,
#: 600자 미만이면 인용 지적이 3건 미만인 한 원문 한두 문단짜리다. 영문은 EN_VERBATIM(G)이 전부 맡아 이 값을 쓰지 않는다.
GOOGLE_MIN_CHARS_KO = 600
#: [구글 품질 2단계 2026-11-20] 짧은 원문(E)이라도 이 조항을 인용한 공개 문서가 이만큼 있으면 페이지에
#: "이 조항을 인용한 지적" 블록이 서서 원문 한 줄짜리가 아니다 → E 에서 풀린다. 값은 `/findings/clause/`
#: 조항 페이지 임계(render.CLAUSE_MIN_DOCUMENTS = 3)와 같다. D(국문 미번역)는 풀지 않는다 — 국문 페이지의
#: 영어 원문 중복은 인용 블록으로 해소되지 않고, 국문 착지는 `/findings/clause/` 가 이미 맡는다.
GOOGLE_MIN_CITED_DOCS = 3


#: [구글 유입 2026-11-27] F. 공식 원문 그대로이고 GRM 이 덧붙인 것이 하나도 없는 조항 — 인용 지적·관련 용어·
#: 사례 모음 링크가 모두 없다. 구글 스팸 정책의 "원문을 그대로 옮긴 페이지"에 해당한다. 11-27 실측: 영문 조항
#: 1,230장 중 626장(EU GMP 320·ICH 151·21 CFR 155), 국문 식약처 고시 260장. 구글봇에만 noindex 라 빙·네이버는
#: 그대로다. 덧붙일 것이 생기면(인용 지적·용어 연결) 다음 빌드에서 저절로 돌아온다.
def has_grm_addition(cited_docs: int, terms: "list | None", cases_href: str,
                     key_terms: "list | None" = None, topic_cases: "list | None" = None,
                     counterparts: "list | None" = None) -> bool:
    """조항 페이지에 GRM 고유 블록(인용 지적·관련 용어·사례 모음 링크·다른 기관 대응 조항)이 하나라도 서는가."""
    return (cited_docs > 0 or bool(terms) or bool(cases_href)
            or bool(key_terms) or bool(topic_cases) or bool(counterparts))


#: [구글 회복 2026-12-11 · 조치 1] G. 영문 조항 페이지는 공식 원문(eCFR·EU GMP·ICH) 재게시라 구글봇에만 noindex 한다.
#: 문서·업체 페이지도 같은 상수를 본다(render.en_verbatim_noindex) — 한 줄(False)로 세 유형이 함께 복귀한다.
#: 예외: GRM 이 쓴 영문 산문('핵심 용어' = 용어사전 easy_en 풀이)이 실린 조항은 색인 대상으로 남는다(`grm_prose`).
EN_VERBATIM_GOOGLE_NOINDEX = True


def google_noindex_reason(doc: dict[str, Any], clause: dict[str, Any], lang: str,
                          cited_docs: int = 0, bare: bool = False,
                          grm_prose: bool = False) -> str:
    """"" 이면 구글 색인 대상. 아니면 "untranslated"(D)·"short"(E)·"bare"(F)·"en_verbatim"(G).

    `grm_prose` = 이 페이지에 GRM 이 쓴 영문 산문이 있다('핵심 용어' key_terms). G 에서만 쓰인다.

    `cited_docs` = 그 언어 트리에서 이 조항을 인용한 공개 문서 수(`citing_findings` 의 documents).
    `bare` = `has_grm_addition` 이 거짓(원문뿐). 기본 False 라 종전 호출은 판정이 바뀌지 않는다."""
    foreign = (doc.get("source") or {}).get("lang", "en") != "ko"
    if lang == "ko" and foreign:
        if not clause.get("text_ko"):
            return "untranslated"
        n = len(clause["text_ko"])
    else:
        n = clause.get("chars") or 0
    if n < (GOOGLE_MIN_CHARS_KO if lang == "ko" else GOOGLE_MIN_CHARS) and cited_docs < GOOGLE_MIN_CITED_DOCS:
        return "short"
    if bare:
        return "bare"
    if EN_VERBATIM_GOOGLE_NOINDEX and lang != "ko" and not grm_prose:
        return "en_verbatim"
    return ""


# ── [구글 품질 2단계 2026-11-20] 이 조항을 인용한 지적 ──────────────────────────
# 21 CFR 조항 페이지는 공식 원문 한 문단 + 이전/다음 링크뿐이라 eCFR 사본과 다를 게 없었다.
# 우리 문서(483·경고서한)의 지적 `cfr_refs` 가 그 조항을 가리키면, 몇 건이 인용했는지와 최근 사례를
# 조항 원문 바로 아래에 싣는다 — 원문과 실제 지적을 한 화면에서 잇는 것이 이 페이지의 GRM 몫이다.
# 하위항 `(a)(1)` 은 섹션으로 접는다(조항 페이지가 섹션 단위다). 1271.x 처럼 네 자리 Part 도 받는다.
# ★`cfr_refs` 만 믿으면 안 된다(11-20 실측): 경고서한 지적의 `cfr_refs` 에는 그 단락 뒤의 권고문
# ("211.34 에 따라 컨설턴트를…")이나 다른 위반의 조항까지 섞여, 211.34 는 225건으로 세지는데 정작 그 조항을
# 지적한 문장은 0건이었다. 그래서 **본문 머리의 첫 인용**("…하지 않았다(21 CFR 211.192).")에 그 섹션이 있는
# 지적만 센다 — 지적 문장이 스스로 근거로 든 조항이다. 211.192 143→114, 211.84 194→184, 211.34 225→0.
CITE_SAMPLES = 3
_CITE_SEC = re.compile(r"^21 CFR (\d{1,4})\.(\d+)")
HEAD_MAX_CHARS = 600
_HEAD_END = re.compile(r"\)\.|\.\s|\n|$")
_SEC_NUM = re.compile(r"(?<![\d.])(\d{1,4}\.\d+)")


def headline_sections(text: str) -> set[str]:
    """지적 본문 **머리**(앞 HEAD_MAX_CHARS 자) 안의 첫 `21 CFR` 인용 구간(그 문장 끝까지)에 적힌 섹션 번호들.

    머리에 인용이 없으면 빈 집합 — 뒤쪽 권고문("consultant qualified as set forth in 21 CFR 211.34",
    실측 위치 698~4,508자)을 머리 인용으로 오독하지 않는다. 머리는 첫 문장이 아니라 글자 수로 끊는다 —
    FDA 는 규정 문구를 한 문장 인용한 뒤 둘째 문장 끝에 조항을 다는 일이 많다(211.84 실측: 첫 문장 끝
    104~217자, 인용 239~458자)."""
    t = text or ""
    i = t.find("21 CFR")
    if i < 0 or i > HEAD_MAX_CHARS:
        return set()
    j = _HEAD_END.search(t, i).start()
    return set(_SEC_NUM.findall(t[i:j]))


# ── [조항 인용 연결 2026-11-27] EU GMP·ICH 조항 표기 → (원천, 문서, 조항 번호) ─────────────────────────
# 정밀도가 우선이다. 지적 본문이 **문서 이름과 조항 번호를 함께** 적은 표기만 잇는다 — "Annex 1 에 부적합"
# 처럼 문서만 말한 것은 어느 조항인지 알 수 없어 잇지 않는다(11-27 실측: EU·ICH 언급 대부분이 문서 단위).
# 번호는 소수점이 있는 `N.M` 꼴만, 그 번호가 실제 조항으로 존재할 때만(citing_findings 의 _find) 센다.
_NUM = r"(\d{1,2}\.\d{1,3})(?!\d|\.\d)"
# 문서 이름과 번호 사이는 쉼표·콜론·§·"paragraph/point/section/clause" 중 하나가 있어야 한다(맨 공백만이면 "Annex 1 5.2 mg" 같은 오독).
_LEAD = r"(?:\s*[,:]\s*(?:paragraphs?|points?|sections?|clauses?|§)?\s*|\s*§\s*|\s+(?:paragraphs?|points?|sections?|clauses?)\s+)"
_EU_CH_REF = re.compile(r"\b(?:EU\s+GMP\s+(?:Part\s+I,?\s+)?|EudraLex\s+Vol(?:ume)?\.?\s*4,?\s+(?:Part\s+I,?\s+)?)Chapter\s+([1-9])\b" + _LEAD + _NUM, re.I)
_EU_AN1_REF = re.compile(r"\bAnnex\s*(?:1|I)\b(?:\s+of\s+(?:the\s+)?(?:EU\s+)?GMP(?:\s+Guidelines?)?)?" + _LEAD + _NUM, re.I)
_ICH_REF = re.compile(r"\bICH\s*Q\s*(7|10)\b" + _LEAD + _NUM, re.I)


def eu_ich_clause_refs(text: str) -> "list[tuple[str, str, str]]":
    """지적 원문 → [(원천, 문서 키, 조항 번호)]. 문서+번호가 함께 적힌 표기만; 애매하면 빈 목록."""
    out: list[tuple[str, str, str]] = []
    t = text or ""
    for m in _EU_CH_REF.finditer(t):
        if m.group(2).split(".")[0] == m.group(1):  # "Chapter 5 … 3.2" 처럼 장과 번호가 어긋나면 버린다
            out.append(("eu_gmp", f"ch{m.group(1)}", m.group(2)))
    for m in _EU_AN1_REF.finditer(t):
        out.append(("eu_gmp", "annex1", m.group(1)))
    for m in _ICH_REF.finditer(t):
        out.append(("ich", f"q{m.group(1)}", m.group(2)))
    return sorted(set(out))


#: [조항 읽기 순서 2026-12-22 · 대표 승인] 인용 지적 카드에 먼저 보일 '구체적인 한 문장'.
#  FDA 경고서한 지적은 첫 문장이 조항 요건을 되풀이하는 인용 문구("…(21 CFR 211.192).")라 세 건이 같아 보였다.
#  원문(읽는 언어의 저장 본문)에서 문장 하나를 **그대로** 고른다 — 요약·재작성 없음, 전문은 같은 카드에 그대로 둔다.
CITE_EXCERPT_MIN = 40
#: 국문 문장은 같은 뜻의 영문보다 짧다(12-23 실측: 지적 23,537쌍의 국/영 글자 수 비 중앙값 0.445).
#  영문 40자 기준이 거르는 영문 문장 비율(5.9%)과 같은 몫을 거르는 국문 길이가 20자(국문 문장 6.0%)다.
#  같은 40자를 쓰면 국문 문장 25%가 빠져 "귀사는 예상치 못한 불일치를 적절히 조사하지 않았다." 같은 핵심 문장이 탈락했다.
CITE_EXCERPT_MIN_KO = 20
CITE_EXCERPT_MAX = 420
#  닫는 따옴표·괄호는 앞 문장에 남긴다(12-23: 'labeled as "sterile."' 이 닫는 따옴표 없이 잘렸다).
_CITE_SENT = re.compile(r"(?<!e\.g\.)(?<!i\.e\.)(?<!\bNo\.)(?<!U\.S\.C\.)(?:(?<=[.!?])|(?<=[.!?][\"”’)]))\s+(?=\S)")
_CITE_PAREN = re.compile(r"\(\s*21\s*CFR\b|\b21\s*CFR\s*\d|U\.S\.C\b|§", re.I)  # 법조문 인용·"[21 U.S.C." 에서 끊긴 조각
_HEADING_LEAD = re.compile(r"^(?:[A-Z]|\d{1,2}|[ivx]{1,4})[.)]\s")
_LIST_INTRO = re.compile(r"(?:다음과 같다|다음을[^.]{0,30}(?:않았다|못했다)|the following|as follows)[.:]?$|:$", re.I)
#: 목록을 여는 정형 문장("… 다음이 포함되며 이에 국한되지 않는다.", "… include, but are not limited to, the following") — 고르지 않는다.
_LIST_OPEN = re.compile(r"이에 국한되지 않|include,? but (?:are |is )?not limited to|including,? but not limited to", re.I)
#: 지적이 아니라 FDA 가 매번 붙이는 안내 문단(가이던스·컨설턴트·회신 요구) — 고르지 않는다.
_BOILER = re.compile(r"guidance|see FDA|For help|consultant|In response to this letter|quality systems are inadequate|executive management|가이던스|참조하|컨설턴트|회신으로|경영진에게 있다", re.I)
#: 모든 서한에 같은 꼴로 붙는 서두("제공한 기록과 정보에 따르면 … 입증하지 못한다") — 세 건이 같아 보인다.
_PREAMBLE = re.compile(r"^(?:Based on (?:the )?records|The records and information you provided)|기록과 정보에 (?:근거|따르)", re.I)
#: 앞 문장을 받아야 뜻이 통하는 시작("예를 들어 귀사의 …", "This …") — 다른 후보가 있으면 고르지 않는다(없을 때만 쓴다).
#  "구체적으로/Specifically" 는 넣지 않는다 — 경고서한에서 그 문장이 구체적 위반 자체이고 홀로 읽혀도 뜻이 선다.
_CITE_DEPENDENT = re.compile(
    r"^(?:예를 들어|예컨대|또한|아울러|게다가|더욱이|더불어|특히|이러한|이런|이와 같은|이와 같이|이는|이것은|이들은"
    r"|그러나|하지만|그러므로|따라서|그 결과|이에 따라|이로 인해|그리고|여기에는|이|그)(?=[\s,])"
    r"|^(?:For example|For instance|In addition|Additionally|Furthermore|Moreover|Also|This|These|That|Those|Such"
    r"|However|Therefore|Thus|Consequently|As a result|In particular|Similarly)\b"
    # 국문 '또한 귀사는 …' 의 영문 짝 — 'also' 가 주어 뒤에 온다(12-23: Guangdong 211.84 국·영이 다른 문장을 골랐다).
    r"|^(?:You|Your firm|Your company) also\b")
#: 업체 소개 문장("귀사는 일반의약품(OTC) 외용 의약품을 제조한다.", "Your firm manufactures …") — 지적이 아니라 배경이다.
#  다른 후보가 있으면 고르지 않는다(위반을 말하는 부정어가 있으면 소개 문장이 아니다).
_CITE_FIRM_INTRO = re.compile(
    r"^귀사(?:는|가) [^.]{0,70}(?:다|니다)\.$"
    r"|^(?:Your firm|Your company|You) (?:manufactures?|produces?|conducts?|performs?|distributes?|operates?|is an?|are an?"
    r"|began|started|initiated|manufactured|produced|distributed|marketed)\b[^.]{0,100}\.[\"”’)]?$")
#: 위반·결함을 말하는 말 — 있으면 업체 소개 문장이 아니다.
_CITE_NEG = re.compile(r"않|못|없|미흡|부적절|불충분|부족|위반|결함|오염|이탈|초과|부적합"
                       r"|\b(?:not|no|fail\w*|without|lack\w*|inadequate\w*|insufficient\w*|contaminat\w*|exceed\w*"
                       r"|deviat\w*|violat\w*|adulterat\w*)\b", re.I)


#: 약한 문장을 건너뛰고 대신 쓸 수 있는 문장 — 업체·조사관을 주어로 한 지적이고 회신·서한 접수 문장이 아니어야 한다.
#  (12-23 전수 판독: 조건 없이 건너뛰면 "우리는 … 서면 회신을 받아 검토했다", "We acknowledge receipt of your letters …",
#   "위에서 언급한 두 기증자 …" 처럼 더 나쁜 문장으로 내려갔다.)
#  회신 평가·요건 재진술("…해야 한다", "must")·책임 안내("책임은 귀사에 있다")도 대신 쓰지 않는다.
_CITE_ACTOR = re.compile(r"귀사|조사관|실사관|실사 중|\b(?:you|your|investigators?|inspection)\b", re.I)
_CITE_REPLY = re.compile(r"회신|회답|서한|주장|밝혔|계획|책임은|해야 |하여야|해야\.|따라 귀사는|우려|약속|시정조치|모든 결함|필수적"
                         r"|\b(?:respon\w*|letters?|acknowledge\w*|receipt|received|plan\w*|must|should|required to|essential"
                         r"|concerns?|commit\w*|all-inclusive|appears?)\b", re.I)


def _cite_strong(s: str) -> bool:
    return not _cite_weak(s) and bool(_CITE_ACTOR.search(s)) and not _CITE_REPLY.search(s)


def _cite_violation(s: str) -> bool:
    """업체·조사관을 주어로 위반을 말하는 문장 — 접속어('그러나 귀사는 … 못하였습니다')로 시작해도 된다.
    업체 소개 문장 바로 뒤에서만 쓴다(12-23 대장 검토: Wuxi 211.167 '제조 및 유통하였습니다' 다음 문장이 지적)."""
    return (bool(_CITE_ACTOR.search(s)) and bool(_CITE_NEG.search(s)) and not _CITE_REPLY.search(s)
            and not _CITE_FIRM_INTRO.match(s))


def _cite_weak(s: str) -> bool:
    """앞 문장을 받는 시작이거나 업체 소개 문장 — 다른 후보가 없을 때만 쓴다."""
    return bool(_CITE_DEPENDENT.match(s) or (_CITE_FIRM_INTRO.match(s) and not _CITE_NEG.search(s)))


#: 서한의 소제목이 마침표 없이 위반 문장 앞에 붙은 꼴("Deficient investigations … You failed …",
#: "… 부적절한 조사 귀사는 …") — 사람이 확인한 소제목 문구 목록(web/data/clause_cite_headings.json)과
#: **정확히 같은 글자로** 시작하고 바로 뒤가 You/Your/귀사 일 때만 소제목을 뗀다. 목록에 없으면 그대로 둔다
#: (문장 모양으로 추측하지 않는다 — 번역문에서 문장 앞부분이 잘렸다). 저장된 원문은 바꾸지 않는다(화면 발췌만).
CITE_HEADINGS_FILE = Path(__file__).resolve().parent / "data" / "clause_cite_headings.json"
_HEAD_NEXT = re.compile(r"(?:You|Your)\b|귀사(?:는|가|의|에서|에)\s")


@functools.cache     # 모듈 전역을 바꾸지 않는다 — 바꾸면 시험이 첫 공유 사이트를 버린다(tests/test_shared_site_build.py)
def cite_headings() -> "list[str]":
    """확인된 소제목 문구(영·국) — 긴 것부터(짧은 문구가 긴 소제목의 앞부분만 떼지 않게)."""
    try:
        raw = json.loads(CITE_HEADINGS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    return sorted({h for k in ("en", "ko") for h in raw.get(k) or [] if h},
                  key=lambda h: (-len(h), h))


def strip_lead_heading(s: str) -> str:
    """목록의 소제목으로 시작하고 바로 뒤가 위반 문장(You/Your/귀사)이면 소제목만 뗀 문장, 아니면 그대로."""
    for h in cite_headings():
        if s.startswith(h + " ") and _HEAD_NEXT.match(s, len(h) + 1):
            return s[len(h) + 1:]
    return s


#: 가림 표시가 앞 문장 끝에 붙어야 하는데 다음 문장 머리에 남은 꼴("… 의존했다. (b)(4) 귀사의 …") —
#  뒤가 새 문장의 시작(귀사·실사관·FDA, Your/You/The …)일 때만 앞 문장 끝으로 옮긴다.
#  "(b)(4) samples were …" 처럼 가림 표시가 주어인 문장은 그대로 둔다.
_LONE_REDACTION = re.compile(r"^(\(b\)\(4\))\s+(?=귀사|실사관|조사관|FDA|우리는|(?:Your|You|The|During|In|Our|We|FDA)\b)")
#: 법률 조문 인용 문장(FDCA 위반 안내 "… [21 U.S.C. § 331(a)] …") — 여기서부터는 조항 지적이 아니라 서한의 다른 절
#  (불량·미승인 신약·허위표시)이다. 첫 문장 뒤에서 처음 나오면 거기서 끊는다(12-23 대장 검토: Advanced Nutriceuticals
#  211.87 카드에 '미승인 신약' 문단 문장이 실렸다).
_CITE_LAW = re.compile(r"U\.S\.C\b|§")


def _cite_sentences(text: str) -> "list[str]":
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    sents: list[str] = []
    for raw in _CITE_SENT.split(text):
        s = raw.strip()
        if not s:
            continue
        m = _LONE_REDACTION.match(s)
        if m and sents:
            sents[-1] = sents[-1] + " " + m.group(1)
            s = s[m.end():]
        sents.append(strip_lead_heading(s))
    cut = next((i for i, s in enumerate(sents) if i >= 1 and _CITE_LAW.search(s)), len(sents))
    return sents[:cut] if cut >= 2 else sents[:1]


def cite_candidates(text: str) -> "list[str]":
    """지적 본문에서 조항 인용 문구·서두·안내 문단이 아닌 문장들(원문 그대로, 본문 순서).
    법률 조문 인용 문장이 나오면 그 앞까지만 본다(뒤는 서한의 다른 절)."""
    sents = _cite_sentences(text)
    if len(sents) < 2:
        return []
    return [s for s in sents
            if (CITE_EXCERPT_MIN_KO if _HANGUL.search(s) else CITE_EXCERPT_MIN) <= len(s) <= CITE_EXCERPT_MAX
            and not (_CITE_PAREN.search(s) or _HEADING_LEAD.match(s) or _LIST_INTRO.search(s) or _LIST_OPEN.search(s)
                     or _BOILER.search(s) or _PREAMBLE.search(s))]


def _near(a: str, b: str) -> bool:
    """같은 문단으로 볼 만큼 비슷한가 — 서한마다 번역 표현만 조금 다른 정형 문단을 겹침으로 본다."""
    a, b = (re.sub(r"[\W_]+", "", x or "") for x in (a, b))
    return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.75


def cite_excerpt(text: str, used: "list[str] | None" = None) -> str:
    """구체적인 한 문장 — 본문에서 가장 앞선 후보. `used`(같은 화면의 앞 카드가 고른 문장)와 비슷하면 건너뛴다.
    가장 앞선 후보가 약한 문장(_cite_weak)이면 뒤의 '홀로 서는 지적 문장'(_cite_strong)을 대신 쓰고, 없으면 그대로 쓴다.
    못 고르면 ""(화면은 종전 표시)."""
    used = used or []
    cands = [s for s in cite_candidates(text) if not any(_near(s, u) for u in used)]
    if not cands:
        return ""
    # 12-23 전수 판독: '예를 들어/For example' 문장을 건너뛰고 멀리 내려가면 서한 뒷부분(회신 평가·우려·목록 안내)이
    #  걸려 더 나빠졌다 — 앞 문장을 받는 시작은 **바로 다음 후보**가 홀로 서는 지적일 때만 바꾼다.
    #  업체 소개 문장은 뒤 세 후보 안에서 홀로 서는 지적을 찾는다(소개 다음 문장이 대개 지적이다).
    if _CITE_DEPENDENT.match(cands[0]):
        return cands[1] if len(cands) > 1 and _cite_strong(cands[1]) else cands[0]
    if _cite_weak(cands[0]):
        win = cands[1:4]
        return next((s for s in win if _cite_strong(s)), None) or next((s for s in win if _cite_violation(s)), cands[0])
    return cands[0]


def citing_findings(docs: "list[dict[str, Any]] | None", view: dict[str, Any], body,
                    *, doc_ok=None, max_samples: int = CITE_SAMPLES) -> dict[str, dict[str, Any]]:
    """조항 페이지 주소 → {"documents", "findings", "samples"}. 순수 함수(입력은 커밋 정본뿐).

    `body(finding)` 는 읽는 언어의 지적 본문("" 이면 그 지적은 이 언어 트리에서 세지 않는다).
    `doc_ok(doc)` 가 거짓인 문서는 세지 않는다(그 언어 트리에 문서 페이지가 없으면 링크가 깨진다).
    사례는 공개일 내림차순 → 문서 id → 지적 id 로 완전 결정론이고, 본문은 자르지 않는다."""
    rows: dict[str, list[dict[str, Any]]] = {}
    doc_ids: dict[str, set] = {}
    for d in docs or []:
        if doc_ok is not None and not doc_ok(d):
            continue
        for f in d.get("findings") or []:
            head = None
            secs = set()
            for r in f.get("cfr_refs") or []:
                m = _CITE_SEC.match(str(r or "").strip())
                if not m:
                    continue
                if head is None:  # 판정은 원문(없으면 국문) 기준 — 읽는 언어와 무관하게 같은 집합이다
                    head = headline_sections(f.get("text_orig") or f.get("text_ko") or "")
                sec = f"{m.group(1)}.{m.group(2)}"
                if sec in head:
                    secs.add((m.group(1), sec))
            targets = [("cfr21", part, sec) for part, sec in sorted(secs)]
            targets += eu_ich_clause_refs(f.get("text_orig") or "")
            if not targets:
                continue
            text = (body(f) or "").strip()
            if not text:
                continue
            for src, part, sec in targets:
                c = _find(view, src, part, sec)
                if not c or not c.get("href"):
                    continue
                rows.setdefault(c["href"], []).append({
                    "agency": d.get("agency") or "",
                    "firm_name": d.get("firm_name") or "",
                    "published_date": d.get("published_date") or "",
                    "doc_slug": d.get("slug") or "",
                    "document_id": d.get("document_id") or "",
                    "finding_id": f.get("finding_id") or "",
                    "body": text,
                })
                doc_ids.setdefault(c["href"], set()).add(d.get("document_id") or d.get("slug") or "")
    out = {}
    for href, rs in rows.items():
        rs.sort(key=lambda r: (r["published_date"], r["document_id"], r["finding_id"]), reverse=True)
        samples, used = [], []
        for r in rs[:max_samples]:
            ex = cite_excerpt(r["body"], used)
            used.append(ex)
            samples.append(dict(r, excerpt=ex))
        out[href] = {"documents": len(doc_ids[href]), "findings": len(rs), "samples": samples}
    return out


def pages(view: dict[str, Any]):
    """(문서 뷰, 조항 뷰) — 본문이 있는 조항만(소제목뿐인 번호는 목차에만 선다)."""
    for sv in view.get("sources") or []:
        for d in sv["docs"]:
            for c in d["clauses"]:
                if c["href"]:
                    yield d, c


# ── [조항 덧붙임 2026-11-27] 핵심 용어 + 같은 주제의 실제 지적 ────────────────────────────────
# 구글이 원문 그대로 옮긴 페이지로 본 조항에 GRM 고유의 덧붙임을 만든다. 둘 다 독자가 이 조항을 읽을 때
# 실제로 쓸모가 있어야 한다 — 억지 블록 금지.
#  ① 핵심 용어: 조항 본문에 용어사전 용어가 **정확 일치**로 KEY_TERMS_MIN 개 이상 나올 때만(1~2개는 비운다).
#     흔한 용어(COMMON_TERMS 고정 목록 — 영문 quality·batch·risk·production)는 센 값에서 뺀다.
#  ② 같은 주제의 실제 지적: 조항 → 지적 분류 대응은 사람이 읽어 맞춘 아래 고정 표(장·Annex 단위)뿐이다.
#     표에 없으면 비운다. 조항을 직접 인용한 지적이 아니라 "같은 주제로 분류된 지적"임을 화면에 밝힌다.
KEY_TERMS_MIN = 3
KEY_TERMS_MAX = 6
#: [12-21] 흔한 용어는 **고정 목록**이다. 종전엔 "그 언어 트리 조항의 12% 넘게 나오는 용어"를 매번 셌는데, 원천을
#: 하나 더하면 비율이 움직여(FDA 가이던스 3건 추가로 영문 트리의 'contamination' 이 11.8%→13.3% 로 12% 를 넘음)
#: 기존 영문 조항 27장이 핵심 용어 3개 미만이 돼 구글 sitemap 에서 빠졌다. 원천별로 나눠 세면 원천 안의 주제어
#: (무균 원천의 sterile 등)가 흔한 용어가 돼 더 많이 빠진다. 그래서 목록을 고정하고, 목록 밖 용어가
#: COMMON_TERM_GUARD_RATIO 를 넘으면 시험이 멈춰 사람이 목록에 넣을지 정하게 한다(common_term_overflow).
#: 목록은 FDA 3건 추가 **직전** 영문 트리(MFDS 원천을 뺀 for_lang 뷰)의 12% 초과 용어 그대로다 — 그때 색인되던
#: 조항 판정을 바꾸지 않으려는 것이다. 2배 띠 안의 출렁임은 판정을 바꾸지 않는다.
COMMON_TERMS: dict[str, frozenset[str]] = {
    # 12-21 영문 트리 2,148장 기준 quality 28.6%·batch 17.4%·risk 14.3%·production 13.6%
    # (contamination 13.3% 는 일부러 넣지 않는다 — 넣으면 그 27장이 계속 빠진다)
    "en": frozenset({"quality", "batch", "risk", "production"}),
    "ko": frozenset(),                       # 국문 트리는 12% 를 넘는 용어가 없다(최고 validation 9.8%)
}
COMMON_TERM_GUARD_RATIO = 0.24
TOPIC_CASES_N = 3
TOPIC_BODY_MAX = 700  # 이 길이까지는 본문을 그대로 보인다. 넘으면 화면에서만 발췌한다(저장값은 자르지 않는다)
#: [시안 1 2026-12-20 · 대표 승인] 기관별로 한 건씩, 이 순서로 앞에 둔다(EU 조항이니 EU 실사 지적이 맨 앞).
#  표에 없는 기관은 이름순으로 뒤에. 후보가 없는 기관은 줄을 만들지 않는다.
TOPIC_AGENCY_ORDER = ("EMA", "MHRA", "HC", "MFDS", "FDA")
TOPIC_EXCERPT_MAX = 320  # 발췌 창 길이(화면 전용)

_QMS = ["기타 품질시스템", "일탈/CAPA/조사"]
_ANNEX1_SECS = {
    "3": ["기타 품질시스템", "무균보증/무균공정"], "4": ["설비/시설", "무균보증/무균공정"],
    "5": ["설비/시설"], "6": ["설비/시설"], "7": ["교육/작업자"],
    "8": ["무균보증/무균공정", "오염/교차오염 관리"], "9": ["환경모니터링"],
    "10": ["시험실/품질관리", "무균보증/무균공정"],
}
_API_SECS = {
    "2": ["기타 품질시스템", "품질부서 관리감독"], "3": ["교육/작업자"], "4": ["설비/시설"],
    "5": ["설비/시설"], "6": ["문서화/기록관리"], "7": ["원자재/공급업체 관리"], "9": ["표시/포장"],
    "10": ["안정성/보관"], "11": ["시험실/품질관리"], "12": ["공정밸리데이션", "밸리데이션/적격성평가"],
    "13": ["규제보고/변경관리"],
}
_FPP_SECS = {
    "1": _QMS, "2": ["교육/작업자"], "3": ["설비/시설"], "4": ["문서화/기록관리"],
    "6": ["시험실/품질관리"], "7": ["원자재/공급업체 관리"], "8": ["불만/회수"],
}
#: (원천, 문서 키) → {최상위 번호 | "*": [지적 분류(category_label_ko)]}
TOPIC_TABLE: dict[tuple[str, str], dict[str, list[str]]] = {
    ("eu_gmp", "ch1"): {"*": _QMS},
    ("eu_gmp", "ch2"): {"*": ["교육/작업자"]},
    ("eu_gmp", "ch3"): {"*": ["설비/시설", "오염/교차오염 관리"]},
    ("eu_gmp", "ch4"): {"*": ["문서화/기록관리", "데이터 완전성"]},
    ("eu_gmp", "ch5"): {"*": ["오염/교차오염 관리", "원자재/공급업체 관리"]},
    ("eu_gmp", "ch6"): {"*": ["시험실/품질관리"]},
    ("eu_gmp", "ch7"): {"*": ["원자재/공급업체 관리"]},
    ("eu_gmp", "ch8"): {"*": ["불만/회수"]},
    ("eu_gmp", "annex1"): _ANNEX1_SECS,
    ("ich", "q7"): {**_API_SECS, "15": ["불만/회수"], "16": ["원자재/공급업체 관리"]},
    ("ich", "q10"): {"2": _QMS, "3": _QMS},
    ("mfds_gmp", "byl1"): _ANNEX1_SECS,
    ("mfds_gmp", "byl9"): {"*": ["컴퓨터화시스템", "데이터 완전성"]},
    ("mfds_gmp", "byl13"): {"5": ["밸리데이션/적격성평가"], "6": ["밸리데이션/적격성평가"],
                            "7": ["공정밸리데이션"], "9": ["공정밸리데이션"], "11": ["시험실/품질관리"],
                            "12": ["세척밸리데이션"], "13": ["규제보고/변경관리"]},
    ("mfds_gmp", "byl15"): _API_SECS,
    ("mfds_gmp", "byl17"): _FPP_SECS,
}
_HANGUL = re.compile(r"[가-힣]")


def topic_labels(src: str, doc: str, number: str) -> list[str]:
    """조항 → 같은 주제 지적 분류(고정 표). 표에 없으면 []."""
    t = TOPIC_TABLE.get((src, doc))
    if not t:
        return []
    top = str(number).split(".")[0]
    return list(t.get(top) or t.get("*") or [])


#: 이름의 괄호를 떼어 만든 토막 가운데 조항 본문에서 다른 뜻으로 읽히는 것(2026-12-26 본문 전수 확인).
#: 값 None = 쓰지 않는다. 문자열 = 그 꼴(정규식)일 때만 쓴다. 이름 전체와 별칭은 그대로 잇는다.
FRAGMENT_RULES: dict[tuple[str, str], "str | None"] = {
    ("recall-classification", "iii"): None,            # 항 번호 (iii)
    ("linearity", "response"): None, ("linearity", "analytical"): None, ("reproducibility", "analytical"): None,
    ("assay", "content"): None,                        # content of the record · water content
    ("yield", "theoretical"): None, ("yield", "actual"): None,   # 'theoretical yield' 는 yield 로 이어진다
    ("impurity-qualification", "of impurities"): None,
    ("business-operator-recall", "korea"): None,
    ("records-request-704a4", "section 704"): None,    # 704(a)(4) 의 앞 토막
    ("field-alert", "far"): "(?-i:FAR)",               # as far as possible
    ("responsible-person", "책임자"): r"책임자(?=\(Responsible person\))",   # 공정 책임자 · 유럽 혈액원 책임자(RP)
    ("study-director", "시험책임자"): None,             # 임상시험의 Principal Investigator
    ("process-design", "1단계"): None, ("process-qualification", "2단계"): None,
    ("periodic-skip-testing", "주기적 시험"): None,
    ("continuous-manufacturing", "연속 공정"): "연속 공정(?! 확인)",   # 연속 공정 확인 = continuous process verification
    ("retesting", "재시험"): "재시험(?! ?(?:일자|예정일|기간|이전|전까지))",   # retest date
}


def _term_names(t: dict[str, Any], lang: str) -> set[str]:
    """용어의 온전한 이름(소문자) — 제목·별칭과 ' / ' 로 나란히 적은 이름. 괄호는 떼지 않는다."""
    names = [t.get("term_ko") if lang == "ko" else t.get("term_en")]
    names += [a for a in t.get("aliases") or [] if bool(_HANGUL.search(a)) == (lang == "ko")]
    return {y.strip().lower() for n in names if n for y in (n, *re.split(r"\s/\s", n))} - {""}


def _clause_surfaces(terms: "list[dict[str, Any]]", lang: str) -> dict[str, dict[str, str]]:
    """용어 id → {표기: 정규식}. 이름의 괄호를 떼어 만든 토막은 다른 용어의 이름이면 그 용어에 넘기고,
    두 용어 이상이 나눠 가지면 이름이 그 말로 시작하는 용어만 갖는다. 나머지 예외는 FRAGMENT_RULES."""
    owner: dict[str, set[str]] = {}
    frag: dict[str, set[str]] = {}
    names = {t.get("id") or "": _term_names(t, lang) for t in terms}
    found = {t.get("id") or "": _term_surfaces(t, lang) for t in terms}
    for tid, ss in found.items():
        for n in names[tid]:
            owner.setdefault(n, set()).add(tid)
        for x in ss:
            if x.lower() not in names[tid]:
                frag.setdefault(x.lower(), set()).add(tid)
    out: dict[str, dict[str, str]] = {}
    for tid, ss in found.items():
        keep = {}
        for x in ss:
            low, rx = x.lower(), re.escape(x)
            if low not in names[tid]:
                if owner.get(low) or (len(frag[low]) > 1 and not any(n.startswith(low) for n in names[tid])):
                    continue
                rx = FRAGMENT_RULES.get((tid, low), rx)
            if rx:
                keep[x] = rx
        out[tid] = keep
    return out


def _term_surfaces(t: dict[str, Any], lang: str) -> set[str]:
    names = [t.get("term_ko") if lang == "ko" else t.get("term_en")]
    names += [a for a in t.get("aliases") or [] if bool(_HANGUL.search(a)) == (lang == "ko")]
    out: set[str] = set()
    for n in names:
        n = (n or "").strip()
        if not n:
            continue
        base = re.sub(r"\s*\([^)]*\)", "", n).strip()
        for inner in re.findall(r"\(([^)]*)\)", n):
            out.update(y.strip() for y in re.split(r",|\bor\b|/", inner))
        out.update(y.strip() for y in re.split(r"\s/\s", base))
        out.add(n)
    return {s for s in out if len(s) >= 3 and not re.fullmatch(r"[\d\W]+", s)}


def _clause_plain(d: dict[str, Any], c: dict[str, Any], lang: str) -> str:
    """그 언어 트리에서 독자가 실제로 읽는 본문."""
    foreign = (d.get("source") or {}).get("lang", "en") != "ko"
    if lang == "ko" and foreign:
        return " ".join(c.get("ko_paras") or [])
    return " ".join(c.get("paras") or [])


_KO_ENTRY_HEAD = re.compile(r"(?:[^.:()]|\([^()]*\))+[.:](?= )")
_KO_ENTRY_HEAD_MAX = 40


def entry_head_lengths(source_key: str, doc_key: str, c: dict[str, Any]) -> tuple[list[int], list[int]]:
    """용어 정의 조항의 (원문, 국문) 문단별 표제 글자 수. 0 = 표제 없음. 다른 조항은 ([], []).

    원문 표제는 수집기가 문단을 나눌 때 쓴 머리말 그대로다(clause_text_collect.EU_ENTRY_HEADS). 국문은 짝 문단의
    첫 마침표·쌍점까지 — 문장("…다.")이거나 길면 표제로 보지 않는다."""
    if source_key != "eu_gmp":
        return [], []
    import sys
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    from clause_text_collect import EU_ENTRY_HEADS
    number, heads = EU_ENTRY_HEADS.get(doc_key, ("", ()))
    if c.get("number") != number:
        return [], []
    src = [next((len(h) for h in heads if p.startswith(h + " ")), 0) for p in c.get("paras") or []]
    kos = c.get("ko_paras") or []
    if len(kos) != len(src):
        return src, []
    ko = []
    for n, p in zip(src, kos):
        m = _KO_ENTRY_HEAD.match(p) if n else None
        ko.append(m.end() if m and m.end() <= _KO_ENTRY_HEAD_MAX and p[m.end() - 2] != "다" else 0)
    return src, ko


def _gist(t: dict[str, Any], lang: str) -> str:
    s = ((t.get("easy_ko") if lang == "ko" else t.get("easy_en")) or "").strip()
    if len(s) <= 160:
        return s
    cut = re.search(r"(?<!\be\.g)(?<!\bi\.e)(?<!\bvs)[.。]\s", s)     # "(e.g. " 에서 끊지 않는다
    return s[:cut.start() + 1] if cut else s


# re.I 가 ASCII 글자와 같다고 보는 비ASCII 글자 — 이런 글자가 든 본문은 소문자 비교로 거르지 않는다.
_CASEFOLD_ODD = re.compile("[\u0130\u0131\u017f\u212a]")


# '작업 시'(청정실 운영 상태)는 "포장 작업 시"처럼 보통 말로도 쓴다. 따옴표로 묶였거나, 뒤에 '상태'가 오거나,
# 같은 글에 짝말 '비 작업 시'가 있을 때만 용어로 본다(2026-12-23 별표 11 의 7.5 오연결).
_STATE_PAIR = re.compile(r"비 ?작업 ?(?:시|상태)|동적 조건")
# '추출물'(용기·설비에서 옮겨 오는 물질)은 "알러젠 추출물"·"생약 추출물"처럼 원료 이름으로도 쓴다. 짝말 '침출물'이나
# 영문 병기가 같은 글에 있을 때만 용어로 본다(2026-12-23 별표 2 의 1·4.2 오연결).
_EXTRACTABLE_PAIR = re.compile(r"침출물|extractable", re.I)


def common_phrase_reject(text: str, start: int, end: int) -> bool:
    """용어 표기와 글자는 같지만 보통 말로 쓰인 자리인가. 핵심 용어와 본문 밑줄이 함께 본다."""
    if text[start:end] == "추출물":
        return not _EXTRACTABLE_PAIR.search(text)
    if text[start:end] != "작업 시":
        return False
    return not (text[max(0, start - 1):start] in ("\"", "“", "'", "‘")
                or text[end:].lstrip("\"”'’ ").startswith("상태") or _STATE_PAIR.search(text))


def _key_term_hits(view: dict[str, Any], glossary_terms: "list[dict[str, Any]] | None", lang: str,
                   term_ids: "set[str] | None" = None) -> "list[tuple[str, dict[str, tuple[int, dict]]]]":
    """(조항 주소, {용어 id: (본문 첫 등장 위치, 용어)}) — 그 언어 본문이 있는 조항마다. 정확 일치만.

    표기가 본문에 글자로도 없으면 정규식을 돌리지 않는다(결과는 같고, 사이트 빌드의 1/3 을 쓰던 자리다)."""
    pats = []
    surfaces = _clause_surfaces(glossary_terms or [], lang)
    for t in glossary_terms or []:
        tid = t.get("id") or ""
        if not tid or (term_ids is not None and tid not in term_ids):
            continue
        ss = surfaces[tid]
        if not ss or not (t.get("easy_ko") if lang == "ko" else t.get("easy_en")):
            continue
        rx = re.compile("|".join(r"(?<![A-Za-z0-9가-힣])" + ss[s] + r"(?![A-Za-z0-9가-힣])"
                                 for s in sorted(ss, key=len, reverse=True)), 0 if lang == "ko" else re.I)
        # 거르기용 표기. None = 거르지 않고 늘 정규식(영문 트리의 비ASCII 표기는 대소문자 규칙이 단순하지 않다).
        need = tuple(ss) if lang == "ko" else tuple(x.lower() for x in ss) if all(map(str.isascii, ss)) else None
        pats.append((t, rx, need))
    rows = []
    for d, c in pages(view):
        txt = _clause_plain(d, c, lang)
        if not txt:
            continue
        found = {}
        hay = txt if lang == "ko" else None if _CASEFOLD_ODD.search(txt) else txt.lower()
        for t, rx, need in pats:
            if hay is not None and need is not None and not any(x in hay for x in need):
                continue
            m = next((m for m in rx.finditer(txt) if not common_phrase_reject(txt, m.start(), m.end())), None)
            if m:
                found[t["id"]] = (m.start(), t)
        rows.append((c["href"], found))
    return rows


def common_term_overflow(view: dict[str, Any], glossary_terms: "list[dict[str, Any]] | None",
                         lang: str) -> list[tuple[str, float]]:
    """COMMON_TERMS 밖인데 그 언어 조항의 COMMON_TERM_GUARD_RATIO 넘게 나오는 용어 — (id, 비율), 비율 내림차순.

    비어 있어야 정상. 차면 그 용어를 COMMON_TERMS 에 넣을지(흔한 낱말) 사람이 정한다."""
    rows = _key_term_hits(view, glossary_terms, lang)
    n = max(len(rows), 1)
    df: dict[str, int] = {}
    for _, found in rows:
        for tid in found:
            df[tid] = df.get(tid, 0) + 1
    common = COMMON_TERMS.get(lang, frozenset())
    return sorted(((tid, k / n) for tid, k in df.items() if tid not in common and k / n > COMMON_TERM_GUARD_RATIO),
                  key=lambda x: (-x[1], x[0]))


def key_terms_by_href(view: dict[str, Any], glossary_terms: "list[dict[str, Any]] | None", lang: str,
                      term_ids: "set[str] | None" = None) -> dict[str, list[dict[str, str]]]:
    """조항 페이지 주소 → 본문에 정확 일치로 나온 핵심 용어(KEY_TERMS_MIN 이상일 때만). 순수·결정론.

    용어 순서는 조항 본문 속 첫 등장 위치. `term_ids` 가 있으면 용어 페이지가 있는 용어만 쓴다(링크 깨짐 방지)."""
    rows = _key_term_hits(view, glossary_terms, lang, term_ids)
    common = COMMON_TERMS.get(lang, frozenset())
    out: dict[str, list[dict[str, str]]] = {}
    for href, found in rows:
        keep = sorted(((pos, t) for tid, (pos, t) in found.items() if tid not in common),
                      key=lambda x: (x[0], x[1]["id"]))
        if len(keep) < KEY_TERMS_MIN:
            continue
        out[href] = [{"id": t["id"],
                      "label": (t.get("term_ko") if lang == "ko" else t.get("term_en")) or t["id"],
                      "gist": _gist(t, lang)} for _, t in keep[:KEY_TERMS_MAX]]
    return out


_TOPIC_RX: dict[str, "re.Pattern[str] | None"] = {}


def _topic_rx(label: str) -> "re.Pattern[str] | None":
    """분류 라벨(category_label_ko) → 그 분류를 정한 키워드·패턴(grm_findings.FINDING_TAXONOMY) 하나의 정규식.

    발췌 위치를 고를 때만 쓴다 — 분류 근거와 같은 말이 나온 문장을 보여 준다. 분류는 다시 하지 않는다."""
    if label in _TOPIC_RX:
        return _TOPIC_RX[label]
    import sys
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    import grm_findings as _gf
    rx = None
    for cat in _gf.FINDING_TAXONOMY:
        if cat.label_ko != label:
            continue
        parts = [(_gf._ascii_keyword_pattern(k).pattern if k.isascii() else re.escape(k))
                 for k in cat.keywords]
        parts += list(cat.patterns)
        if parts:
            rx = re.compile("|".join(f"(?:{x})" for x in parts), re.I)
        break
    _TOPIC_RX[label] = rx
    return rx


_SENT_END = re.compile(r"(?<=[.!?。])\s+|\n+|\s+-\s+(?=[A-Z가-힣])")


def topic_excerpt(text: str, label: str, max_len: int = TOPIC_EXCERPT_MAX) -> "dict[str, str] | None":
    """긴 지적 본문에서 분류 키워드가 처음 나온 문장을 화면용으로 발췌한다. 키워드가 없으면 None(억지 발췌 금지).

    반환: {"pre": "…"|"", "before", "hit", "after", "post": "…"|""} — 이으면 원문의 연속 구간이다(글자 무변형).
    저장값은 건드리지 않는다(저장 단계 무절단 원칙). 순수·결정론."""
    rx = _topic_rx(label)
    m = rx.search(text) if rx else None
    if not m:
        return None
    return _excerpt_window(text, m.start(), m.end(), max_len)


def _excerpt_window(text: str, hs: int, he: int, max_len: int) -> dict[str, str]:
    """text[hs:he] 를 품은 문장(길면 max_len 창)을 화면용으로 자른다. 이으면 원문의 연속 구간이다."""
    s, e = 0, len(text)
    for b in _SENT_END.finditer(text):
        if b.end() <= hs:
            s = b.end()
        elif b.start() >= he:
            e = b.start()
            break
    if e - s > max_len:
        half = max(0, (max_len - (he - hs)) // 2)
        ns = max(s, hs - half)
        ne = min(e, max(ns + max_len, he))
        ns = max(s, min(ns, ne - max_len))
        if ns > s:
            sp = text.find(" ", ns, hs)
            ns = sp + 1 if sp != -1 else ns
        if ne < e:
            sp = text.rfind(" ", he, ne)
            ne = sp if sp != -1 else ne
        s, e = ns, ne
    before, after = text[s:hs], text[he:e]
    return {"pre": "…" if text[:s].strip() else "", "before": before.lstrip(),
            "hit": text[hs:he], "after": after.rstrip(),
            "post": "…" if text[e:].strip() else ""}


# ── [조항별 사례 고르기 2026-12-25] 사람이 읽어 고른 사례 + 다른 기관의 같은 요구 ──────────────────────
# 위 고정 표(TOPIC_TABLE)는 장·절 단위 분류라, 같은 절의 다른 요구를 다룬 지적이 걸렸다(예: Annex 1 9.30
# 부유균 처치 기준에 "췌장효소 900 kg 추적 불가 …" 보고서). 그래서 조항마다 같은 요구를 다룬 지적을 사람이 읽어
# 골라 둔 표를 먼저 본다. 표에 오른 조항은 고른 것만 보이고(0건이면 블록을 비운다), 표에 없는 조항은 종전 규칙.
# 고른 근거 구절(quote)은 지적 본문에 글자 그대로 있어야 한다(시험이 대조한다). 화면은 그 구절을 품은 문장만 보인다.
PICKS_FILE = Path(__file__).resolve().parent / "data" / "clause_case_picks.json"
COUNTERPARTS_FILE = Path(__file__).resolve().parent / "data" / "clause_counterparts.json"


def load_picks(path: "Path | None" = None) -> dict[str, list[dict[str, Any]]]:
    """조항 id → 고른 사례(순서 = 화면 순서). 검토한 조항은 빈 목록으로도 들어 있다."""
    path = path or PICKS_FILE
    if not path.exists():
        return {}
    return {k: list(v.get("picks") or []) for k, v in
            (json.loads(path.read_text(encoding="utf-8")).get("clauses") or {}).items()}


def pick_fingerprint(f: dict[str, Any], lang: str) -> str:
    """[2026-12-25] 고른 때의 지적 본문 지문 — 읽는 언어 본문(국문: text_ko 우선, 영문: text_orig 우선)의 sha1 앞 12자.

    고른 표(clause_case_picks.json)는 사례마다 `fp`(영문)·`fp_ko`(국문)를 적어 둔다. 지문이 같으면 근거 구절을
    글자 그대로 대조하고(시험), 다르면 본문이 고친 뒤라는 뜻이라 `picks_drift` 가 사람이 고칠 목록에 올린다."""
    import hashlib
    ko = (f.get("text_ko") or "").strip()
    orig = (f.get("text_orig") or "").strip()
    text = (ko or orig) if lang == "ko" else (orig or ko)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def picks_drift(docs: "list[dict[str, Any]]", picks: "dict[str, list[dict[str, Any]]] | None" = None) -> list[dict[str, Any]]:
    """고른 사례 가운데 본문이 고른 때와 달라졌거나(지문 불일치) 공개 스냅샷에서 빠진 것.

    행: {"clause", "finding_id", "lang", "reason"("missing"|"changed"), "shown", "kept", "quote"}. `shown` 은 화면이 여전히 그
    사례를 싣는가(구절이 새 본문에 있거나 본문이 짧아 통째로 보임) — False 면 그 사례는 조용히 빠진 것이다.
    국문 구절은 `pick_quote_ko` 가 고른 것(지금 구절, 없으면 `quote_ko_next`)으로 본다.
    `kept` 는 근거 구절이 새 본문에 글자 그대로 남아 있는가 — 짧은 글은 구절이 사라져도 화면에 통째로 보이므로 따로 본다.
    화면은 이 목록과 상관없이 안전하다(구절을 못 찾는 긴 글은 싣지 않는다 · 빠진 지적은 링크를 만들지 않는다)."""
    picks = load_picks() if picks is None else picks
    by = {f.get("finding_id") or "": f for d in docs or [] for f in d.get("findings") or []}
    out: list[dict[str, Any]] = []
    for cid, rows in sorted(picks.items()):
        for p in rows:
            f = by.get(p.get("finding_id") or "")
            if f is None:
                out.append({"clause": cid, "finding_id": p.get("finding_id") or "", "lang": "", "reason": "missing",
                            "shown": False, "kept": False, "quote": p.get("quote") or ""})
                continue
            kept = _quotes_kept(p, f)
            for lang, key in (("en", "fp"), ("ko", "fp_ko")):
                if not p.get(key) or pick_fingerprint(f, lang) == p[key]:
                    continue
                ko = (f.get("text_ko") or "").strip()
                orig = (f.get("text_orig") or "").strip()
                text = (ko or orig) if lang == "ko" else (orig or ko)
                q = (pick_quote_ko(p, text) if _HANGUL.search(text) else p.get("quote")) or ""
                shown = bool(q and quote_excerpt(text, q) is not None) or len(text) <= TOPIC_BODY_MAX
                out.append({"clause": cid, "finding_id": p.get("finding_id") or "", "lang": lang, "reason": "changed",
                            "shown": shown, "kept": kept, "quote": q or p.get("quote") or ""})
    return out


def pick_quote_ko(p: dict[str, Any], text: str) -> str:
    """[2026-12-30] 이 본문에 쓸 국문 구절. 곧 바뀔 본문의 구절을 `quote_ko_next` 에 미리 적어 두면, 본문이 바뀌기 전에는
    `quote_ko`, 바뀐 뒤에는 `quote_ko_next` 가 쓰여 그사이 사례가 화면에서 빠지지 않는다. 둘 다 없으면 `quote_ko`."""
    q, nxt = (p.get("quote_ko") or "").strip(), (p.get("quote_ko_next") or "").strip()
    return nxt if nxt and nxt in text and q not in text else q


def _quotes_kept(p: dict[str, Any], f: dict[str, Any]) -> bool:
    """근거 구절이 지금 본문에 글자 그대로 있는가(영문이나 국문에 quote, 있으면 국문에 quote_ko)."""
    ko = (f.get("text_ko") or "").strip()
    orig = (f.get("text_orig") or "").strip()
    q, q_ko = (p.get("quote") or "").strip(), pick_quote_ko(p, ko or orig)
    return bool(q) and (q in orig or q in ko) and (not q_ko or q_ko in (ko or orig))


def restamp_picks(docs: "list[dict[str, Any]]", path: "Path | None" = None) -> int:
    """[2026-12-30] 본문이 바뀌었어도 근거 구절이 글자 그대로 남은 사례의 지문(fp·fp_ko)을 새로 적는다. 고친 사례 수를 돌려준다.

    새 본문에 `quote_ko_next` 만 있으면 그것을 `quote_ko` 로 옮기고 칸을 지운다.
    구절이 하나라도 사라졌거나 화면에서 빠지는 사례는 건드리지 않는다 — picks_drift 에 남아 사람이 구절을 고친다."""
    path = path or PICKS_FILE
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for d in picks_drift(docs, {k: v.get("picks") or [] for k, v in raw["clauses"].items()}):
        rows.setdefault((d["clause"], d["finding_id"]), []).append(d)
    ok = {k for k, v in rows.items() if all(d["kept"] and d["shown"] for d in v)}
    if not ok:
        return 0
    by = {f.get("finding_id") or "": f for d in docs for f in d.get("findings") or []}
    for cid, v in raw["clauses"].items():
        for p in v.get("picks") or []:
            if (cid, p["finding_id"]) in ok:
                f = by[p["finding_id"]]
                q_ko = pick_quote_ko(p, f.get("text_ko") or f.get("text_orig") or "")
                if q_ko and q_ko != (p.get("quote_ko") or "").strip():
                    p["quote_ko"] = q_ko
                    del p["quote_ko_next"]
                p.update(fp=pick_fingerprint(f, "en"), fp_ko=pick_fingerprint(f, "ko"))
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return len(ok)


def load_counterparts(path: "Path | None" = None) -> dict[str, Any]:
    path = path or COUNTERPARTS_FILE
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def quote_excerpt(text: str, quote: str, max_len: int = TOPIC_EXCERPT_MAX) -> "dict[str, str] | None":
    """고른 근거 구절이 본문에 그대로 있으면 그 문장을 발췌한다. 없으면 None(다른 곳을 대신 보이지 않는다)."""
    q = (quote or "").strip()
    i = text.find(q) if q else -1
    if i < 0:
        return None
    return _excerpt_window(text, i, i + len(q), max_len)


_SENT_TAIL = re.compile(r"[.!?。]['\"”’)]*\s*$")


def _tidy_picked_excerpt(text: str, ex: dict[str, str]) -> dict[str, Any]:
    """[2026-12-25] 고른 사례 발췌의 겉모양 — '…' 는 문장 가운데를 실제로 자른 곳에만, 구절이 보이는 글 전체이면
    칠하지 않는다(`mark` 거짓). 보이는 글자는 바꾸지 않는다(원문 연속 구간 그대로)."""
    shown = ex["before"] + ex["hit"] + ex["after"]
    at = text.find(shown)
    head = text[:at].rstrip() if at >= 0 else ""
    out = dict(ex)
    if out["pre"] and (not head or _SENT_TAIL.search(head) or text[at - 1:at] == "\n"):
        out["pre"] = ""                   # 앞 문장이 끝난 자리에서 시작 — 자른 곳이 아니다
    if out["post"] and _SENT_TAIL.search(shown):
        out["post"] = ""                  # 문장 끝에서 멈춤 — 자른 곳이 아니다
    out["mark"] = bool(ex["before"].strip() or ex["after"].strip())
    return out


def _picked_cases(picks: list[dict[str, Any]], findings: dict[str, tuple[dict, dict]], body, doc_ok,
                  n: int) -> list[dict[str, Any]]:
    out = []
    for p in picks:
        hit = findings.get(p.get("finding_id") or "")
        if not hit:
            continue
        d, f = hit
        if doc_ok is not None and not doc_ok(d):
            continue
        text = (body(f) or "").strip()
        if not text:
            continue
        ko = bool(_HANGUL.search(text))
        q = pick_quote_ko(p, text) if ko else p.get("quote")
        ex = quote_excerpt(text, q or "") if q else None
        if ex is None and len(text) > TOPIC_BODY_MAX:
            continue                      # 긴 보고서에서 맞는 문장을 못 찾으면 싣지 않는다(엉뚱한 곳 발췌 금지)
        if ex is not None and not ex["pre"] and not ex["post"]:
            ex = None                     # 본문 전체가 한 문장이면 그대로 보인다
        if ex is not None:
            ex = _tidy_picked_excerpt(text, ex)
        out.append({"agency": d.get("agency") or "", "firm_name": d.get("firm_name") or "",
                    "published_date": d.get("published_date") or "", "doc_slug": d.get("slug") or "",
                    "document_id": d.get("document_id") or "", "finding_id": f.get("finding_id") or "",
                    "body": text, "excerpt": ex})
        if len(out) >= n:
            break
    return out


def counterparts_by_href(view: dict[str, Any], data: "dict[str, Any] | None") -> dict[str, list[dict[str, Any]]]:
    """조항 페이지 주소 → 다른 기관의 같은 요구(이 언어 트리에 있는 조항만 링크, 문서 단위 외부 링크는 뒤에).

    행: {"agency", "code", "number", "title", "item", "href"} 또는 {"agency", "code", "url"}(외부)."""
    data = data or {}
    by_id: dict[str, tuple[dict, dict]] = {}
    for dv, c in pages(view):
        by_id[c["id"]] = (dv, c)
    out: dict[str, list[dict[str, Any]]] = {}
    rows_by_id = data.get("clauses") or {}
    doc_links = data.get("doc_links") or {}
    for cid, (dv, c) in by_id.items():
        rows = []
        for r in rows_by_id.get(cid) or []:
            t = by_id.get(r.get("target") or "")
            if not t:
                continue                  # 이 언어 트리에 없는 조항(예: 영문 트리의 식약처 고시)은 잇지 않는다
            td, tc = t
            rows.append({"agency": r.get("agency") or "", "code": td["code"], "number": tc["number"],
                         "title": tc.get("title") or "", "item": r.get("item") or "", "href": tc["href"],
                         # 근거가 절 안의 표에 있으면 표 이름(원문 표제) — 절 제목 대신 위치로 보인다
                         "part": r.get("part") or "",
                         # 식약처 별표의 목(가·나·다…) — 국문 트리에만 선다(식약처 고시는 영문 트리에 없다)
                         "item_label": f"{r['item']}목" if r.get("item") else ""})
        for r in doc_links.get(f"{dv['source_key']}/{dv['key']}") or []:
            rows.append({"agency": r.get("agency") or "", "code": r.get("code") or "", "url": r.get("url") or ""})
        if any(r.get("href") for r in rows):  # 문서 단위 외부 링크만으로는 블록을 세우지 않는다
            out[c["href"]] = rows
    return out


def _agency_rank(agency: str) -> tuple[int, str]:
    return (TOPIC_AGENCY_ORDER.index(agency) if agency in TOPIC_AGENCY_ORDER else len(TOPIC_AGENCY_ORDER), agency)


#: [2026-12-25] 사례를 사람이 읽어 고르는 출처 — 고른 표(clause_case_picks.json)에 없는 조항은 사례 블록을 두지 않는다.
PICKED_ONLY_SOURCES = ("eu_gmp",)


def topic_cases_by_href(docs: "list[dict[str, Any]] | None", view: dict[str, Any], body,
                        *, doc_ok=None, n: int = TOPIC_CASES_N,
                        picks: "dict[str, list[dict[str, Any]]] | None" = None) -> dict[str, list[dict[str, Any]]]:
    """조항 페이지 주소 → 같은 주제로 분류된 지적 사례(고정 표 TOPIC_TABLE 에 있는 조항만).

    후보 = 표가 가리키는 분류의 공개 지적 가운데 읽는 언어 본문이 있는 것. 연결 근거는 분류(표) 하나뿐이다.
    [시안 1 2026-12-20] 기관마다 한 건(TOPIC_AGENCY_ORDER 순서)을 먼저 고르고, n건에 못 미치면 남은 후보에서
    서로 다른 업체로 채운다. 서로 다른 업체 n건이 안 되면 비운다(종전 규칙).
    본문이 TOPIC_BODY_MAX 자를 넘으면(EU·MHRA 비준수 보고) 분류 키워드가 나온 문장을 화면에서만 발췌한다
    (`excerpt`). 키워드가 본문에 없으면 그 지적은 후보에서 뺀다. `body` 는 저장값 그대로다.
    고르는 순서는 sha1(주소+지적 id) — 결정론이면서 조항마다 다른 사례가 선다.
    [2026-12-25] `picks`(조항 id → 사람이 고른 사례)에 오른 조항은 위 규칙 대신 고른 사례만 쓴다(`picked=True`).
    PICKED_ONLY_SOURCES 의 조항은 표에 없으면 블록을 두지 않는다(분류 표 자동 채움 없음)."""
    import hashlib
    pool: dict[str, list[dict[str, Any]]] = {}
    for d in docs or []:
        if doc_ok is not None and not doc_ok(d):
            continue
        for f in d.get("findings") or []:
            lab = f.get("category_label_ko") or ""
            text = (body(f) or "").strip()
            if not lab or not text:
                continue
            ex = None
            if len(text) > TOPIC_BODY_MAX:
                ex = topic_excerpt(text, lab)
                if ex is None:
                    continue
            pool.setdefault(lab, []).append({
                "agency": d.get("agency") or "", "firm_name": d.get("firm_name") or "",
                "published_date": d.get("published_date") or "", "doc_slug": d.get("slug") or "",
                "document_id": d.get("document_id") or "", "finding_id": f.get("finding_id") or "",
                "body": text, "excerpt": ex})
    out: dict[str, list[dict[str, Any]]] = {}
    by_fid: dict[str, tuple[dict, dict]] = {}
    if picks:
        for d in docs or []:
            for f in d.get("findings") or []:
                by_fid[f.get("finding_id") or ""] = (d, f)
    for dv, c in pages(view):
        if picks is not None and c["id"] in picks:   # 사람이 고른 조항 — 고른 것만(0건이면 비운다)
            got = _picked_cases(picks[c["id"]], by_fid, body, doc_ok, n)
            if got:
                out[c["href"]] = [dict(r, picked=True) for r in got]
            continue
        if picks is not None and dv["source_key"] in PICKED_ONLY_SOURCES:
            continue                                 # 사람이 고르는 출처 — 고르지 않은 조항은 분류 표로 채우지 않는다
        labs = topic_labels(dv["source_key"], dv["key"], c["number"])
        cand = [r for lab in labs for r in pool.get(lab, [])]
        if not cand:
            continue
        cand.sort(key=lambda r: hashlib.sha1((c["href"] + "|" + r["finding_id"]).encode()).hexdigest())
        picked, firms, agencies = [], set(), set()
        for r in cand:                                   # 1) 기관마다 한 건
            fk = r["firm_name"] or r["finding_id"]
            if r["agency"] in agencies or fk in firms:
                continue
            agencies.add(r["agency"])
            firms.add(fk)
            picked.append(r)
        for r in cand:                                   # 2) n건에 못 미치면 다른 업체로 채운다
            if len(picked) >= n:
                break
            fk = r["firm_name"] or r["finding_id"]
            if fk in firms:
                continue
            firms.add(fk)
            picked.append(r)
        if len(picked) >= n:
            picked.sort(key=lambda r: (r["published_date"], r["finding_id"]), reverse=True)
            out[c["href"]] = sorted(picked, key=lambda r: _agency_rank(r["agency"]))
    return out


# ── 근거 조항 해석기 ─────────────────────────────────────────────────────────


def _find(view: dict[str, Any], src: str, doc: str, number: str) -> "dict[str, Any] | None":
    d = view.get("index", {}).get((src, doc))
    if not d:
        return None
    for c in d["clauses"]:
        if c["number"] == number:
            return c
    return None


def _doc_or_clause(view: dict[str, Any], src: str, doc: str, tail: str) -> str:
    """문서 + 꼬리('§1.12'·'§§7–11'·'Glossary'·'') → 주소."""
    d = view.get("index", {}).get((src, doc))
    if not d:
        return ""
    tail = tail.strip()
    if not tail:
        return d["path"]
    if re.fullmatch(r"Glossary", tail, re.I):
        for c in d["clauses"]:
            if c["number"] == "Glossary" or c["title"].strip().upper() == "GLOSSARY":
                return c["href"] or f"{d['path']}#{c['anchor']}"
        return d["path"]
    named = [c for c in d["clauses"] if c["number"].lower() == tail.lower() and not c["number"][:1].isdigit()]
    if named:  # 번호 대신 이름이 붙은 절(Annex 16 'Scope'·'General principles')
        return named[0]["href"] or f"{d['path']}#{named[0]['anchor']}"
    m = re.fullmatch(r"§\s*(\d+(?:\.\d+)*)", tail)
    if m:  # 단일 조항
        c = _find(view, src, doc, m.group(1))
        if c:
            return c["href"] or f"{d['path']}#{c['anchor']}"
        return d["path"]
    m = re.match(r"§§?\s*(\d+(?:\.\d+)*)", tail)
    if m:  # 여러 조항 — 문서 목차, 첫 번호 자리로
        c = _find(view, src, doc, m.group(1))
        return f"{d['path']}#{c['anchor']}" if c else d["path"]
    return d["path"]


_CFR_SEC = re.compile(r"^21 CFR (\d{1,4}\.\d+)(?:\([A-Za-z0-9]+\))*$")
_CFR_PART = re.compile(r"^21 CFR Part (\d{1,4})$")
_EU_CH = re.compile(r"^EU GMP Part I,? Chapter (\d)\b(.*)$")
#: 부속서는 손으로 고른 목록이 아니라 실제 생성되는 조항 문서(view["index"])로 정한다 —
#: 페이지가 생기면 라벨이 자동으로 따라가고, 없으면 "" 이다.
_EU_AN = re.compile(r"^EU GMP Annex (\d{1,2})\b(?!\d)(.*)$")
_MFDS_RULE = "의약품 제조 및 품질관리에 관한 규정"
_MFDS_BYL = re.compile(r"^" + _MFDS_RULE + r" \[별표 (\d+)(?:의(\d+))?\]")
_MFDS_ART = re.compile(r"^" + _MFDS_RULE + r" 제(\d+)조(?:의(\d+))?(?![\d의])")
_ICH = re.compile(r"^ICH (Q7|Q9(?:\(R1\))?|Q10)(?=\s|$)(.*)$")
#: FDA 가이던스 근거 라벨 — 카드의 출처 문장이 그 질문·절을 실제로 인용할 때만 이 라벨을 reg_refs 에 둔다.
_FDA_DI = re.compile(r"^FDA Data Integrity Q&A (Q\d{1,2}(?:\.[a-f])?)$")
#: 공정 밸리데이션·OOS 가이던스는 절 번호(`§IV.C.1`)나 `Glossary` 로 인용한다.
#: MHRA 가이던스는 `§6.8` · `§§6.2, 6.11.1` 로 인용한다 — 카드 출처 문장이 그 절을 실제로 든 것만 연결한다(아래 ref_hrefs).
_MHRA_GXP = re.compile(r"^MHRA GxP Data Integrity Guidance §§?\s*(\d+(?:\.\d+)*(?:\s*,\s*\d+(?:\.\d+)*)*)$")
_FDA_PV = re.compile(r"^FDA Process Validation (Glossary|§[IVX]+(?:\.[A-Z](?:\.\d)?)?)$")
_FDA_OOS = re.compile(r"^FDA OOS Guidance (§[IVX]+(?:\.[A-Z](?:\.\d)?)?)$")
#: 추가 3건(품질시스템·무균공정·품질협약서)도 같은 꼴(예: "FDA Aseptic Processing Guidance §IX.A.7") — 그 조항 원문에 용어가 나오는 것만.
_FDA_GD = re.compile(r"^FDA (Quality Systems|Aseptic Processing|Quality Agreements) Guidance "
                     r"((?:Appendix \d(?:\.[A-Z](?:\.\d{1,2})?)?)|§[IVX]{1,4}(?:\.[A-Z](?:\.\d{1,2})?)?|Glossary|References)$")
_FDA_GD_DOC = {"Quality Systems": "quality-systems", "Aseptic Processing": "aseptic-processing",
               "Quality Agreements": "quality-agreements"}


def ref_href(view: dict[str, Any], label: str) -> str:
    """근거 조항 라벨 → `/clauses/` 안의 주소(사이트 루트 기준 상대경로). 모르면 ""."""
    label = (label or "").strip()
    if not label or not view.get("index"):
        return ""
    m = _CFR_SEC.match(label)
    if m:
        sec = m.group(1)
        c = _find(view, "cfr21", sec.split(".")[0], sec)
        return (c or {}).get("href") or ""
    m = _CFR_PART.match(label)
    if m:
        d = view["index"].get(("cfr21", m.group(1)))
        return d["path"] if d else ""
    m = _EU_CH.match(label)
    if m:
        return _doc_or_clause(view, "eu_gmp", f"ch{m.group(1)}", m.group(2))
    m = _EU_AN.match(label)
    if m:
        return _doc_or_clause(view, "eu_gmp", f"annex{m.group(1)}", m.group(2))
    m = _MFDS_BYL.match(label)
    if m:  # 별표는 문서 목차로(별표 안 번호는 라벨에 거의 없고, 있어도 표기가 제각각이다)
        doc = f"byl{m.group(1)}" + (f"-{m.group(2)}" if m.group(2) else "")
        d = view["index"].get(("mfds_gmp", doc))
        return d["path"] if d else ""
    m = _MFDS_ART.match(label)
    if m:
        num = f"제{m.group(1)}조" + (f"의{m.group(2)}" if m.group(2) else "")
        c = _find(view, "mfds_gmp", "rule", num)
        return (c or {}).get("href") or ""
    m = _FDA_DI.match(label)
    if m:
        c = _find(view, "fda_guidance", "data-integrity-qa", m.group(1))
        return (c or {}).get("href") or ""
    for rx, doc in ((_FDA_PV, "process-validation"), (_FDA_OOS, "oos-investigation")):
        m = rx.match(label)
        if m:
            c = _find(view, "fda_guidance", doc, m.group(1).lstrip("§"))
            return (c or {}).get("href") or ""
    m = _FDA_GD.match(label)
    if m:
        c = _find(view, "fda_guidance", _FDA_GD_DOC[m.group(1)], m.group(2).lstrip("§"))
        return (c or {}).get("href") or ""
    m = _ICH.match(label)
    if m:
        doc = {"Q7": "q7", "Q9": "q9", "Q9(R1)": "q9", "Q10": "q10"}[m.group(1)]
        tail = m.group(2).strip()
        if tail.lower().startswith("glossary"):
            tail = "Glossary"
        return _doc_or_clause(view, "ich", doc, tail)
    return ""


def _mhra_cited_sections(source: str) -> "set[str]":
    """카드 definition_source 의 MHRA 구간이 든 절 번호('6.11.1' 꼴)."""
    out: set[str] = set()
    for seg in (source or "").split(";"):
        if "MHRA GxP Data Integrity Guidance" in seg:
            out.update(re.findall(r"(?<![\d.])\d+(?:\.\d+)+", seg))
    return out


def ref_hrefs(view: dict[str, Any], label: str, cited_source: "str | None" = None) -> "list[str]":
    """`ref_href` 의 복수형 — 라벨 하나가 여러 조항을 가리키는 MHRA(`§§6.2, 6.11.1`)를 푼다.

    `cited_source`(카드의 definition_source)가 주어지면 그 문장이 실제로 인용한 절만 남긴다. 그 밖의 라벨은
    `ref_href` 한 건."""
    m = _MHRA_GXP.match((label or "").strip())
    if not m:
        h = ref_href(view, label)
        return [h] if h else []
    cited = _mhra_cited_sections(cited_source) if cited_source is not None else None
    out: list[str] = []
    for num in re.findall(r"\d+(?:\.\d+)*", m.group(1)):
        if cited is not None and num not in cited:
            continue
        c = _find(view, "mhra_guidance", "gxp-data-integrity", num)
        if c and c.get("href") and c["href"] not in out:
            out.append(c["href"])
    return out


def cfr_href(view: dict[str, Any], section: str) -> str:
    """`211.192` → 그 조항 원문 페이지(없으면 "")."""
    return ref_href(view, f"21 CFR {section}")


def href_labels(view: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """주소 → (코드, 제목). 문서 목차 주소와 조항 페이지 주소 모두(문서 페이지 '인용한 기준 원문' 표시용)."""
    out: dict[str, tuple[str, str]] = {}
    for d in (view.get("index") or {}).values():
        out.setdefault(d["path"], (d["code"], d["title"]))
        for c in d["clauses"]:
            if c["href"]:
                out[c["href"]] = (c["code"], c["title"])
    return out


_ANNEX1_RE = re.compile(r"\bAnnex\s+1(?!\d)")
_GMP_RE = re.compile(r"\b(?:EU\s+)?GMP\b|EudraLex", re.I)
_ICH_TEXT_RE = re.compile(r"\bICH\s+(Q7|Q9|Q10)\b(?!\s*\(R1\)\s*§)")
_CFR_TEXT_RE = re.compile(r"\b21\s*CFR\s*(?:§\s*)?(\d{1,4}\.\d+)")
_CFR_LABEL_RE =re.compile(r"^(21 CFR \d{1,4}\.\d+)(?:\([A-Za-z0-9]+\))*$")


def cited_standard_labels(doc: dict[str, Any]) -> list[str]:
    """문서의 지적 본문이 **글자 그대로 적은** 기준 라벨(정규화). 추측하지 않는다.
    · 21 CFR 섹션: 지적의 cfr_refs
    · ICH Q7/Q9/Q10, EU GMP Annex 1: 영문 원문에 이름이 적힌 것(Annex 1 은 같은 지적에 GMP 가 함께 있을 때만)
    식약처 '[별표 N] 제X호' 는 일부러 뺀다 — 점검 평가표의 번호이지 고시 별표 번호가 아니다."""
    out: list[str] = []
    seen: set[str] = set()

    def add(label: str) -> None:
        if label not in seen:
            seen.add(label)
            out.append(label)

    for f in doc.get("findings") or []:
        for r in f.get("cfr_refs") or []:
            m = _CFR_LABEL_RE.match((r or "").strip())
            if m:
                add(m.group(1))
        text = f.get("text_orig") or ""
        for m in _CFR_TEXT_RE.finditer(text):
            add(f"21 CFR {m.group(1)}")
        for m in _ICH_TEXT_RE.finditer(text):
            add(f"ICH {m.group(1)}")
        if _ANNEX1_RE.search(text) and _GMP_RE.search(text):
            add("EU GMP Annex 1")
    return out


def terms_by_href(view: dict[str, Any], glossary_terms: "list[dict[str, Any]] | None",
                  lang: str) -> dict[str, list[dict[str, str]]]:
    """조항 페이지 주소 → 그 조항을 근거로 든 용어(상호 진입 간선). 문서 목차·앵커로 가는 라벨은 세지 않는다
    (조항 하나를 콕 집은 용어만 그 조항 페이지에 싣는다)."""
    out: dict[str, list[dict[str, str]]] = {}
    for t in glossary_terms or []:
        tid, tko = t.get("id") or "", t.get("term_ko") or ""
        if not tid or not tko:
            continue
        label = tko if lang == "ko" else (t.get("term_en") or tko)
        seen = set()
        for r in t.get("reg_refs") or []:
            lab = r if isinstance(r, str) else (r.get("label") or "")
            for h in ref_hrefs(view, lab, t.get("definition_source") or ""):
                if h and "#" not in h and h.count("/") >= 4 and h not in seen:
                    seen.add(h)
                    out.setdefault(h, []).append({"id": tid, "label": label})
    return out
