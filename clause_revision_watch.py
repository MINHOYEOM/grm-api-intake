"""조항 원문 개정 감시 — 조항 페이지로 보여주는 공식 문서가 개정되면 운영자가 자동으로 알게 한다.

왜: 조항 원문(`web/data/clauses/*.json`)은 정적 데이터라 공식 문서가 개정돼도 사람이 우연히 보기 전에는
모른다. 국문 참고 번역은 원문 해시(`sha`)가 바뀌면 버려지지만(web/clause_translation.py), 그건 원문이 먼저
갱신된 뒤의 일이다. 이 모듈은 그 앞단 — **개정이 있었다는 사실** — 을 잡는다.

두 가지 신호:
  1. 자료실 최신성  자료실 항목(library_guideline_meta.json)이 '대체됨·폐지'로 바뀌었거나 최신성 점검이
     새 판·대체를 발견했을 때, 그 항목이 받치는 조항 문서를 이슈에 이름으로 적는다(`library_impacts`).
  2. 원문 드리프트  공식 원천을 다시 받아 조항 데이터를 만들 때의 값과 비교한다(`run_drift`).
        pdf_sha256   EU GMP·ICH — 공식 PDF 바이트 SHA-256 (기준값은 레지스트리에 기록)
        ecfr_part    21 CFR — eCFR versioner API 의 해당 Part 최신 개정일 vs 조항 데이터의 'up to date as of'
        mfds_admrul  식약처 GMP 고시 — 국가법령정보센터 화면의 행정규칙 일련번호(개정되면 바뀜)
        github_blob  캐나다 C.02 — 법무부 공식 XML 저장소 blob 해시(조항 데이터 source 에 기록됨)
        manual       자동 확인 불가 — 이유를 적는다(조용히 건너뛰지 않는다)
     못 받아온 문서(러너 차단 등)도 '수동 확인 필요'로 보고에 올린다.

★감지·알림만 한다. 조항 데이터는 절대 자동으로 고치지 않는다 — 원문 갱신은 사람이 검토하는 PR 로 한다.
  갱신 PR 에서 `python clause_revision_watch.py --rebaseline <문서 키>` 로 기준값을 새로 적는다.

레지스트리: `web/data/clause_revision_registry.json`
  docs["<원천>/<문서>"] = {"library": ["<source>:<id>", …] 또는 [] + "no_library_reason", "watch": {...}}
  모든 조항 문서가 여기에 있어야 하고(자료실 항목 또는 '없는 이유'), CI(tests/test_clause_revision_watch.py)가 막는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))

CLAUSES_DIR = ROOT / "web" / "data" / "clauses"
REGISTRY_FILE = ROOT / "web" / "data" / "clause_revision_registry.json"
META_FILE = ROOT / "web" / "data" / "library_guideline_meta.json"
LIBRARY_DIR = ROOT / "web" / "data" / "library"
OUTBOX_DIR = ROOT / "translations" / "clause_outbox"

REGISTRY_SCHEMA = "grm-clause-revision-registry/v1"
REPORT_SCHEMA = "grm-clause-revision-report/v1"
USER_AGENT = "GRM-Clause-Revision-Watch/1.0 (+https://github.com/MINHOYEOM/grm-api-intake)"
CLAUSE_SOURCES = ("cfr21", "fda_guidance", "eu_gmp", "mhra_guidance", "ich", "mfds_gmp", "hc_c02")
WATCH_KINDS = ("pdf_sha256", "ecfr_part", "mfds_admrul", "github_blob", "manual")
# 조항 URL 트리의 기관 슬러그(web/data/library_guideline_meta.json 의 clauses 경로와 같은 표기).
PATH_SLUG = {"cfr21": "cfr21", "fda_guidance": "fda-guidance", "eu_gmp": "eu-gmp", "mhra_guidance": "mhra-guidance",
             "ich": "ich", "mfds_gmp": "mfds-gmp"}
LIVE_STATUSES = ("current", "draft")
ECFR_VERSIONS = "https://www.ecfr.gov/api/versioner/v1/versions/title-21.json?part={part}"
GITHUB_CONTENTS = "https://api.github.com/repos/{repo}/contents/{path}"
_AS_OF_RE = re.compile(r"as of (\d{4}-\d{2}-\d{2})")
_ADMRUL_RE = re.compile(r"admRulSeq\s*:\s*[\"'](\d+)")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


# ── 조항 문서 목록(데이터에서 파생 — 레지스트리와 대조되는 정본) ──────────────
def load_clause_docs(clauses_dir: Path = CLAUSES_DIR) -> dict[str, dict[str, Any]]:
    """`<원천>/<문서>` → {code,title,url,version,clauses:[{id,sha,has_ko}], path, source_meta}.
    hc_c02 는 /clauses/ 트리가 아니라 지적사례 페이지 전용이라 문서 하나(`hc_c02/c02`)로 다룬다."""
    out: dict[str, dict[str, Any]] = {}
    for src in CLAUSE_SOURCES:
        if not (clauses_dir / f"{src}.json").is_file():
            continue   # 아직 데이터가 없는 원천(문서별 PR 로 나눠 들어오는 가이던스)
        obj = load_json(clauses_dir / f"{src}.json")
        source = obj.get("source") or {}
        by_doc: dict[str, list[dict[str, Any]]] = {}
        for c in obj.get("clauses") or []:
            by_doc.setdefault(c.get("doc") or "c02", []).append(
                {"id": c["id"], "sha": c.get("sha") or "",
                 "has_ko": bool((c.get("text_ko") or "").strip())})
        docs = obj.get("docs")
        if not docs:   # hc_c02: docs 없음
            docs = [{"key": "c02", "code": source.get("title", ""), "title": source.get("title", ""),
                     "url": source.get("url", ""), "version": f"current to {source.get('current_to', '')}"}]
        for d in docs:
            key = f"{src}/{d['key']}"
            out[key] = {"source": src, "doc": d["key"], "code": d.get("code", ""),
                        "title": d.get("title", ""), "url": d.get("url", ""),
                        "version": d.get("version", ""), "clauses": by_doc.get(d["key"], []),
                        "path": (f"clauses/{PATH_SLUG[src]}/{d['key']}/" if src in PATH_SLUG else ""),
                        "source_meta": source}
    return out


def load_registry(path: Path = REGISTRY_FILE) -> dict[str, Any]:
    return load_json(path)


def library_keys(library_dir: Path = LIBRARY_DIR) -> set[str]:
    """자료실 카탈로그의 `<source>:<id>` 전체."""
    keys: set[str] = set()
    for p in library_dir.glob("*.json"):
        try:
            for it in load_json(p).get("items") or []:
                keys.add(f"{p.stem}:{it['id']}")
        except (ValueError, KeyError, AttributeError):
            continue
    return keys


def registry_problems(registry: dict[str, Any], docs: dict[str, dict[str, Any]],
                      lib_keys: set[str], meta_items: dict[str, Any]) -> list[str]:
    """레지스트리 완전성 검사 — CI 게이트가 이 목록이 비어 있기를 요구한다."""
    problems: list[str] = []
    entries = registry.get("docs") or {}
    for key in sorted(set(docs) - set(entries)):
        problems.append(f"조항 문서 {key} 가 레지스트리에 없음 — 자료실 항목 또는 no_library_reason 필요")
    for key in sorted(set(entries) - set(docs)):
        problems.append(f"레지스트리의 {key} 는 조항 데이터에 없는 문서")
    for key, e in sorted(entries.items()):
        libs = e.get("library") or []
        if libs and e.get("no_library_reason"):
            problems.append(f"{key}: library 와 no_library_reason 을 함께 둘 수 없음")
        if not libs and not str(e.get("no_library_reason") or "").strip():
            problems.append(f"{key}: 자료실 항목도 없고 no_library_reason 도 없음")
        for lk in libs:
            if lk not in lib_keys:
                problems.append(f"{key}: 자료실에 없는 항목 {lk}")
            elif lk not in meta_items:
                problems.append(f"{key}: {lk} 는 최신성 메타(library_guideline_meta.json)에 없음")
        watch = e.get("watch") or {}
        kind = watch.get("kind")
        if kind not in WATCH_KINDS:
            problems.append(f"{key}: watch.kind {kind!r} 는 {WATCH_KINDS} 중 하나여야 함")
        elif kind == "manual" and not str(watch.get("reason") or "").strip():
            problems.append(f"{key}: manual 은 이유(reason)가 필요")
        elif kind == "pdf_sha256" and not (watch.get("baseline") or {}).get("sha256"):
            problems.append(f"{key}: pdf_sha256 기준값(baseline.sha256) 없음")
        elif kind == "ecfr_part" and not watch.get("part"):
            problems.append(f"{key}: ecfr_part 에 part 없음")
        elif kind == "mfds_admrul" and not watch.get("baseline"):
            problems.append(f"{key}: mfds_admrul 기준 일련번호 없음")
    return problems


# ── 영향 범위(조항 수·국문 참고 번역 수) ──────────────────────────────────
def translation_overlay(outbox_dir: Path = OUTBOX_DIR) -> dict[str, str]:
    """조항 id → 번역한 원문 해시(translations/clause_outbox, 이름순 뒤 파일이 이긴다)."""
    out: dict[str, str] = {}
    if not outbox_dir.is_dir():
        return out
    for p in sorted(outbox_dir.glob("*.json")):
        try:
            items = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for it in items if isinstance(items, list) else []:
            if isinstance(it, dict) and it.get("id") and it.get("sha") and (
                    (it.get("text_ko") or "").strip() or (it.get("title_ko") or "").strip()):
                out[it["id"]] = it["sha"]
    return out


def impact_of(doc: dict[str, Any], overlay: dict[str, str]) -> dict[str, int]:
    """이 문서가 바뀌면 영향받는 조항 페이지 수와, 그중 국문 참고 번역이 있어 다시 번역해야 하는 수."""
    clauses = doc["clauses"]
    translated = sum(1 for c in clauses if c["has_ko"] or overlay.get(c["id"]) == c["sha"])
    return {"clauses": len(clauses), "translated": translated}


def _impact_text(key: str, doc: dict[str, Any], overlay: dict[str, str]) -> str:
    imp = impact_of(doc, overlay)
    where = f"조항 페이지 `/{doc['path']}`" if doc["path"] else "지적사례 페이지의 '조항 내용'(/clauses/ 트리 아님)"
    return (f"{where} — 조항 {imp['clauses']}장, 국문 참고 번역 {imp['translated']}장은 "
            f"원문이 바뀌면 재번역 대상")


# ── 신호 1: 자료실 최신성 → 조항 문서 ─────────────────────────────────────
def library_impacts(registry: dict[str, Any], docs: dict[str, dict[str, Any]],
                    meta_items: dict[str, Any], flagged: dict[str, str] | None = None,
                    overlay: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """받치는 자료실 항목이 대체됨·폐지이거나(메타 상태) 이번 최신성 점검에 걸렸으면(`flagged`: 키→문제)
    그 항목이 받치는 조항 문서를 이름으로 돌려준다. 초안(draft) 표시도 알린다 — 초안을 정본처럼 싣고 있다는 뜻."""
    overlay = overlay if overlay is not None else {}
    flagged = flagged or {}
    out: list[dict[str, Any]] = []
    for key, entry in sorted((registry.get("docs") or {}).items()):
        doc = docs.get(key)
        if not doc:
            continue
        for lk in entry.get("library") or []:
            status = (meta_items.get(lk) or {}).get("status") or ""
            reasons = []
            if status in ("superseded", "withdrawn"):
                reasons.append("대체된 판" if status == "superseded" else "폐지된 판")
            elif status == "draft":
                reasons.append("초안 상태")
            if lk in flagged:
                reasons.append(f"최신성 점검: {flagged[lk]}")
            if reasons:
                out.append({"doc": key, "library": lk, "reason": "; ".join(reasons),
                            "path": doc["path"], "text": _impact_text(key, doc, overlay)})
    return out


def format_library_impacts(impacts: list[dict[str, Any]]) -> list[str]:
    if not impacts:
        return []
    lines = ["### 조항 문서 영향 — 받치는 자료실 항목이 달라졌습니다", ""]
    for i in impacts:
        lines.append(f"- `{i['doc']}` ← 자료실 `{i['library']}`: {i['reason']}. {i['text']}")
    lines += ["", "조항 원문은 자동으로 고치지 않습니다. 새 판으로 원문을 갱신하는 PR 을 따로 만들고, "
              "그 PR 에서 `python clause_revision_watch.py --rebaseline <문서 키>` 로 기준값을 새로 적습니다.", ""]
    return lines


# ── 신호 2: 원문 드리프트 ─────────────────────────────────────────────────
Fetchers = dict[str, Callable[..., Any]]


class FetchError(RuntimeError):
    """_get 의 최종 실패. 429 였다면 서버가 알려준 Retry-After(초)를 들고 있다."""

    def __init__(self, msg: str, retry_after: float = 0.0):
        super().__init__(msg)
        self.retry_after = retry_after


def _retry_after_seconds(resp: Any) -> float:
    try:
        return max(0.0, float((getattr(resp, "headers", None) or {}).get("Retry-After", 0)))
    except (TypeError, ValueError):   # HTTP-date 형식 등 — 기본 휴지로 대신한다
        return 0.0


# [2026-12-23] 호스트별 시간 상한 — 12-23 실행이 비교 단계에서 30분 제한에 걸려 취소됐다(진행 줄 없음).
# 원인: 받아오기 한 번이 timeout 90초 × 최대 6회 + 429 휴지를 문서마다 쌓고, EC 사이트(문서 25개)는 연달아 치면
# 429 를 준다. 그래서 호스트마다 상한을 두고, 넘으면 그 호스트의 남은 문서만 '이번에 확인 못 함'으로 둔다.
# _get 은 지금 스레드에 걸린 상한(_TLS.deadline)을 넘겨 기다리지 않는다 — 넘을 것 같으면 바로 실패로 돌려준다.
_TLS = threading.local()


def _remaining() -> float | None:
    """지금 스레드에 걸린 상한(호스트 줄 상한 · 문서 하나 상한) 중 가까운 쪽까지 남은 초."""
    ends = [d for d in (getattr(_TLS, "deadline", None), getattr(_TLS, "doc_deadline", None)) if d is not None]
    return None if not ends else min(ends) - time.monotonic()


def _budget_sleep(seconds: float) -> None:
    rem = _remaining()
    if rem is not None and seconds >= rem:
        raise FetchError("시간 상한(문서·호스트)에 닿아 더 기다리지 않음")
    time.sleep(seconds)


# 같은 줄(lane)의 요청 사이 최소 간격(초). 차단을 피해 가는 것이 아니라 처음부터 천천히 받는다.
# EC(health.ec.europa.eu·ec.europa.eu)는 로컬 측정에서 3초 간격 두 번째 요청에 429 를 줬다(2026-12-23).
# 간격은 직전 요청 시작부터 잰다(받는 시간이 간격 안에 든다). EC 문서 26개 → 간격 25번 × 15초 ≈ 375초
# + 2차 휴지 60초 + 재시도 몇 건 — 상한 600초 안(tests 가 레지스트리로 계산해 막는다).
PACE_DEFAULT = 2.0
PACE_BY_LANE = {"europa.eu": 15.0}
# [2026-12-23 2차] 15초 간격에서도 EC 가 429 를 줬다(run 51192221366: annex21 142.5초 · annex9 65.3초 ·
# annex14 40.4초 — 예전 _get 이 429 를 문서 안에서 8·16·24·32·40초 쉬며 거듭 친 몫). 그래서 감시 실행에서는
# 429 를 받으면 그 문서를 더 치지 않고 2차 시도로 미루며, 그 줄의 간격을 잠시 두 배로(상한 PACE_MAX) 늘린다.
# 성공하면 간격은 절반씩 기본값으로 돌아온다. 문서 하나는 DOC_BUDGET 초를 넘겨 쓰지 않는다.
PACE_MAX = 60.0
DOC_BUDGET = 100.0


def lane_of(host: str) -> str:
    """속도 제한을 함께 받는 호스트를 한 줄로 묶는다 — EC 의 두 호스트는 같은 줄."""
    return "europa.eu" if host == "europa.eu" or host.endswith(".europa.eu") else host


def pace_for(lane: str) -> float:
    return PACE_BY_LANE.get(lane, PACE_DEFAULT)


def _lane_gap(url: str) -> float:
    from urllib.parse import urlparse
    return max(pace_for(lane_of(urlparse(url).netloc)), getattr(_TLS, "pace_boost", 0.0) or 0.0)


def _pace(url: str) -> None:
    gap = _lane_gap(url)
    last = getattr(_TLS, "last_hit", None)
    if last is not None:
        wait = gap - (time.monotonic() - last)
        if wait > 0:
            _budget_sleep(wait)


def _host(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).netloc


def _get(url: str, *, timeout: int = 90, retries: int = 5, kr: bool = False, headers: dict | None = None):
    import requests

    last: Exception | None = None
    retry_after = 0.0
    _pace(url)
    for attempt in range(retries + 1):
        rem = _remaining()
        if rem is not None and rem <= 1:
            raise FetchError(f"호스트 시간 상한에 닿음(마지막 오류: {last.__class__.__name__ if last else '없음'}: {last})",
                             retry_after)
        req_timeout = timeout if rem is None else max(1.0, min(float(timeout), rem))
        _TLS.last_hit = time.monotonic()
        try:
            hdr = {"User-Agent": USER_AGENT, **(headers or {})}
            if kr:
                from grm_common import kr_egress_get
                resp = kr_egress_get(url, headers=hdr, timeout=req_timeout)
            else:
                resp = requests.get(url, headers=hdr, timeout=req_timeout)
            if resp.status_code == 200:
                if getattr(_TLS, "pace_boost", 0.0):
                    base = pace_for(lane_of(_host(url)))
                    _TLS.pace_boost = 0.0 if _TLS.pace_boost / 2 <= base else _TLS.pace_boost / 2
                return resp
            last = RuntimeError(f"HTTP {resp.status_code}")
            if resp.status_code == 429:   # 공식 사이트 속도 제한
                retry_after = max(retry_after, _retry_after_seconds(resp))
                if getattr(_TLS, "defer_429", False):   # 감시 실행: 이 문서는 2차로 미루고 줄 간격을 늘린다
                    _TLS.pace_boost = min(PACE_MAX, 2 * _lane_gap(url))
                    raise FetchError("HTTP 429 — 2차 시도로 미룸", retry_after)
                _budget_sleep(6 * (attempt + 1))   # 그 밖(기준값 갱신 등): 길게 쉬고 다시
        except FetchError:
            raise
        except Exception as exc:  # noqa: BLE001 - 보고서로 표면화
            last = exc
        _budget_sleep(2 * (attempt + 1))
    raise FetchError(f"{last.__class__.__name__}: {last}", retry_after)


def default_fetchers() -> Fetchers:
    def pdf(url: str) -> dict[str, Any]:
        body = _get(url).content
        if not body.startswith(b"%PDF"):
            raise RuntimeError("PDF 가 아닌 응답(차단·오류 페이지 의심)")
        return {"sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)}

    def ecfr(part: str) -> list[dict[str, Any]]:
        return _get(ECFR_VERSIONS.format(part=part)).json()["content_versions"]

    def mfds(url: str) -> str:
        m = _ADMRUL_RE.search(_get(url, kr=True).text)
        if not m:
            raise RuntimeError("화면에서 행정규칙 일련번호를 읽지 못함(페이지 구조 변경 또는 차단 의심)")
        return m.group(1)

    def github_blob(repo: str, path: str) -> str:
        import os
        hdr = {"Accept": "application/vnd.github+json"}
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if token:
            hdr["Authorization"] = f"Bearer {token}"
        return _get(GITHUB_CONTENTS.format(repo=repo, path=path), headers=hdr).json()["sha"]

    return {"pdf": pdf, "ecfr": ecfr, "mfds": mfds, "github_blob": github_blob}


def _result(key: str, state: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {"doc": key, "state": state, "detail": detail, **extra}


def check_doc(key: str, entry: dict[str, Any], doc: dict[str, Any], fetchers: Fetchers) -> dict[str, Any]:
    """한 문서의 원문 드리프트 판정. state: ok · drift · manual(수동 확인 필요)."""
    watch = entry["watch"]
    kind = watch["kind"]
    if kind == "manual":
        return _result(key, "manual", f"수동 확인 — {watch['reason']}", standing=True)
    try:
        if kind == "pdf_sha256":
            base = watch["baseline"]
            if doc["url"] != base.get("url", doc["url"]):
                return _result(key, "drift", f"조항 데이터의 원문 주소가 기준값 이후 바뀜({base['url']} → {doc['url']}) — 기준값 갱신 필요")
            got = fetchers["pdf"](doc["url"])
            if got["sha256"] != base["sha256"]:
                return _result(key, "drift",
                               f"공식 PDF 해시 {base['sha256'][:12]}… → {got['sha256'][:12]}… "
                               f"(기준일 {base.get('fetched', '?')}, {base.get('bytes', '?')}→{got['bytes']} bytes)")
            return _result(key, "ok", "PDF 해시 동일")
        if kind == "ecfr_part":
            m = _AS_OF_RE.search(doc["version"])
            if not m:
                return _result(key, "manual", f"조항 데이터에서 'as of' 날짜를 읽지 못함({doc['version']!r}) — 수동 확인")
            as_of = m.group(1)
            changed = [v for v in fetchers["ecfr"](str(watch["part"]))
                       if max(v.get("amendment_date") or "", v.get("date") or "") > as_of]
            if changed:
                latest = max(max(v.get("amendment_date") or "", v.get("date") or "") for v in changed)
                names = ", ".join(sorted({str(v.get("identifier")) for v in changed})[:6])
                return _result(key, "drift", f"eCFR 에 조항 데이터({as_of}) 이후 개정 {len(changed)}건, 최신 {latest} — {names}")
            return _result(key, "ok", f"eCFR 개정 없음(기준 {as_of})")
        if kind == "mfds_admrul":
            seq = fetchers["mfds"](doc["source_meta"]["url"])
            if seq != str(watch["baseline"]):
                return _result(key, "drift", f"행정규칙 일련번호 {watch['baseline']} → {seq} (고시 개정 의심)")
            return _result(key, "ok", "행정규칙 일련번호 동일")
        if kind == "github_blob":
            rf = doc["source_meta"].get("retrieved_from") or {}
            repo = watch.get("repo") or rf.get("repository", "").replace("https://github.com/", "")
            blob = fetchers["github_blob"](repo, watch.get("path") or rf.get("path", ""))
            base = rf.get("blob_sha", "")
            if blob != base:
                return _result(key, "drift", f"공식 XML 저장소 blob {base[:10]}… → {blob[:10]}…")
            return _result(key, "ok", "공식 XML blob 동일")
    except Exception as exc:  # noqa: BLE001 - 조용히 건너뛰지 않는다
        return _result(key, "manual", f"자동 확인 실패({exc}) — 수동 확인 필요",
                       fetch_failed=True, retry_after=getattr(exc, "retry_after", 0.0))
    return _result(key, "manual", f"알 수 없는 watch.kind {kind}")


RETRY_PAUSE = 60.0       # 2차 시도 전 기본 휴지(초) — 서버가 Retry-After 를 주면 그 값(상한 RETRY_PAUSE_MAX)
RETRY_PAUSE_MAX = 180.0
RETRY_PACE = 5.0         # 2차 시도에서 문서 사이 간격(초) — 같은 호스트에 연달아 치지 않는다
HOST_BUDGET = 600.0      # 호스트 하나에 쓰는 최대 시간(초). 서로 다른 호스트는 동시에 돈다 → 비교 단계 ≈ 가장 긴 상한 + 여유
# EC 줄만 넉넉히: 문서 26개 × 15초 간격 + 429 로 미룬 문서의 2차 시도까지(12-23 재실행은 600초에 닿아 ch9 을 못 봤다).
# 비교 단계 ≈ 900 + 60초 = 16분 — 워크플로 제한 30분 안.
HOST_BUDGET_BY_LANE = {"europa.eu": 900.0}


def budget_for(lane: str) -> float:
    return HOST_BUDGET_BY_LANE.get(lane, HOST_BUDGET)
HOST_GRACE = 60.0        # 상한 뒤 응답 중인 요청을 기다려 주는 여유(초). 그래도 안 끝나면 그 호스트를 두고 나머지로 진행


def fetch_host(entry: dict[str, Any], doc: dict[str, Any] | None) -> str:
    """문서를 받아 오는 호스트 — 같은 호스트는 한 줄로(속도 제한), 다른 호스트는 동시에."""
    from urllib.parse import urlparse
    kind = entry["watch"]["kind"]
    if kind == "manual" or not doc:
        return ""
    if kind == "pdf_sha256":
        return lane_of(urlparse(doc["url"]).netloc)
    if kind == "mfds_admrul":
        return lane_of(urlparse(doc["source_meta"]["url"]).netloc)
    if kind == "ecfr_part":
        return lane_of(urlparse(ECFR_VERSIONS).netloc)
    if kind == "github_blob":
        return lane_of(urlparse(GITHUB_CONTENTS).netloc)
    return ""


def _memo_fetchers(fetchers: Fetchers, memo: dict[tuple, tuple[bool, Any]]) -> Fetchers:
    """같은 URL·같은 행정규칙은 한 번만 받는다(식약처 별표 20개가 같은 화면 하나를 본다).
    실패도 같은 차례 안에서는 기억한다 — 2차 시도 전에 실패분만 지운다."""
    def wrap(name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any) -> Any:
            k = (name, *args)
            if k not in memo:
                try:
                    memo[k] = (True, fn(*args))
                except Exception as exc:  # noqa: BLE001 - check_doc 이 보고서로 표면화
                    memo[k] = (False, exc)
            ok, val = memo[k]
            if not ok:
                raise val
            return val
        return call
    return {name: wrap(name, fn) for name, fn in fetchers.items()}


def _log_line(msg: str) -> None:
    print(f"[감시] {msg}", flush=True)


def _not_checked(key: str, host: str, budget: float) -> dict[str, Any]:
    return _result(key, "manual",
                   f"이번에 확인 못 함 — {host} 시간 상한 {budget:.0f}초 안에 끝나지 않음, 다음 점검에서 다시 확인",
                   fetch_failed=True, timed_out=True)


def _run_host(host: str, items: list[tuple[str, dict[str, Any], dict[str, Any]]], fetchers: Fetchers,
              sleep: Callable[[float], Any], deadline: float, out: dict[str, dict[str, Any]],
              lock: threading.Lock, log: Callable[[str], Any]) -> None:
    """호스트 하나의 문서를 차례로 확인한다. 1차에 실패한 문서는 휴지 뒤 한 번 더(상한 안에서만)."""
    _TLS.deadline = deadline
    _TLS.last_hit = None
    _TLS.pace_boost = 0.0
    _TLS.defer_429 = True
    memo: dict[tuple, tuple[bool, Any]] = {}
    f = _memo_fetchers(fetchers, memo)
    started = time.monotonic()

    def one(key: str, entry: dict[str, Any], doc: dict[str, Any], retried: bool = False) -> None:
        t0 = time.monotonic()
        log(f"시작 {key} ({host}){' 재시도' if retried else ''}")
        _TLS.doc_deadline = t0 + DOC_BUDGET
        try:
            res = check_doc(key, entry, doc, f)
        finally:
            _TLS.doc_deadline = None
        if retried:
            res = dict(res, retried=True)
        log(f"끝 {key} {res['state']} {time.monotonic() - t0:.1f}초")
        with lock:
            out[key] = res

    for key, entry, doc in items:
        if time.monotonic() >= deadline:
            break
        one(key, entry, doc)
    with lock:
        failed = [(k, e, d) for k, e, d in items if (out.get(k) or {}).get("fetch_failed")]
    if failed:
        wait = min(RETRY_PAUSE_MAX, max([RETRY_PAUSE] + [float(out[k].get("retry_after") or 0) for k, _e, _d in failed]))
        if time.monotonic() + wait < deadline:
            sleep(wait)
            for k in [k for k, (ok, _v) in memo.items() if not ok]:
                del memo[k]
            for i, (key, entry, doc) in enumerate(failed):
                if time.monotonic() >= deadline:
                    break
                if i:
                    sleep(RETRY_PACE)   # 실제 받기 간격은 _get 의 줄 간격(pace_for)이 따로 지킨다
                one(key, entry, doc, retried=True)
        else:
            log(f"{host} 재시도 생략 — 상한까지 {max(0.0, deadline - time.monotonic()):.0f}초, 휴지 {wait:.0f}초")
    log(f"호스트 {host} 문서 {len(items)}개 {time.monotonic() - started:.1f}초")


def run_drift(registry: dict[str, Any], docs: dict[str, dict[str, Any]], fetchers: Fetchers,
              overlay: dict[str, str] | None = None,
              sleep: Callable[[float], Any] = time.sleep,
              host_budget: float | None = None, host_grace: float = HOST_GRACE,
              log: Callable[[str], Any] = _log_line,
              last_matched: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """호스트별로 나눠 동시에 확인한다(같은 호스트는 한 줄로). 각 호스트 안에서 1차: 전 문서, 2차: 받아오기에
    실패한 문서만 휴지 뒤 한 번 더. 끝내 실패하면 그대로 '수동 확인 필요' — 진짜 실패는 숨기지 않는다.
    호스트 시간 상한을 넘겨 확인하지 못한 문서는 '이번에 확인 못 함'(fetch_failed·timed_out)으로 두고
    나머지 결과로 진행한다 — 대조 기록은 앞당기지 않는다(update_status).
    host_budget 를 주면 모든 줄에 같은 상한, 비우면 줄마다 budget_for(줄).
    줄 안의 순서: 마지막 일치 확인이 오래된 문서(기록 없음이 맨 앞)부터 — 같은 문서가 매주 밀리지 않게."""
    overlay = overlay or {}
    lm = last_matched or {}
    entries = registry.get("docs") or {}
    raw: dict[str, dict[str, Any]] = {}
    by_host: dict[str, list[tuple[str, dict[str, Any], dict[str, Any]]]] = {}
    for key, entry in sorted(entries.items()):
        doc = docs.get(key)
        if not doc:
            raw[key] = _result(key, "manual", "조항 데이터에 없는 문서 — 레지스트리 정리 필요")
            continue
        host = fetch_host(entry, doc)
        if not host:   # manual — 받아 오지 않는다
            raw[key] = check_doc(key, entry, doc, fetchers)
            continue
        by_host.setdefault(host, []).append((key, entry, doc))
    out: dict[str, dict[str, Any]] = {}
    lock = threading.Lock()
    start = time.monotonic()
    budgets = {h: (host_budget if host_budget is not None else budget_for(h)) for h in by_host}
    threads = []
    for host, items in sorted(by_host.items()):
        items = sorted(items, key=lambda it: (lm.get(it[0]) or "", it[0]))
        t = threading.Thread(target=_run_host, name=f"watch-{host}", daemon=True,
                             args=(host, items, fetchers, sleep, start + budgets[host], out, lock, log))
        t.start()
        threads.append((host, t))
    for host, t in threads:
        t.join(timeout=max(0.0, start + budgets[host] + host_grace - time.monotonic()))
        if t.is_alive():   # 응답 없는 요청에 묶여 있다 — 기다리지 않고 나머지로 진행(데몬 스레드)
            log(f"호스트 {host} 상한+여유 {budgets[host] + host_grace:.0f}초 안에 끝나지 않음 — 남은 문서는 이번에 확인 못 함")
    with lock:
        done = dict(out)
    for host, items in by_host.items():
        for key, _entry, _doc in items:
            raw[key] = done.get(key) or _not_checked(key, host, budgets[host])
    results = []
    for key in sorted(raw):
        doc = docs.get(key)
        res = raw[key]
        if doc:
            res = dict(res, impact=impact_of(doc, overlay), path=doc["path"])
        results.append(res)
    return results


STALE_DAYS = 14   # 마지막 일치 확인이 이보다 오래되면 이슈에서 따로 드러낸다(주 1회 점검 = 2주 연속 미확인)


RECENT_MATCH_DAYS = 6   # 이 안에 일치를 확인했으면 이번 주 대조는 끝난 문서다(지난주 정기 점검 = 7일 전은 제외)


def recently_matched(result: dict[str, Any], last_matched: dict[str, str] | None, run_date: date | None) -> bool:
    """이번 실행은 못 받아왔지만 같은 주의 앞선 실행이 일치를 확인한 문서인가.
    하루에 여러 번 돌면 공식 사이트가 429 로 막는다(2026-12-23 EC 문서 10개, 몇 시간 전 일치 확인)."""
    matched = (last_matched or {}).get(result["doc"])
    if run_date is None or not matched or result["state"] != "manual" or not result.get("fetch_failed"):
        return False
    return 0 <= (run_date - date.fromisoformat(matched)).days <= RECENT_MATCH_DAYS


def _last_match_note(key: str, last_matched: dict[str, str], run_date: date | None) -> str:
    d = last_matched.get(key)
    if not d:
        return " — 일치 확인 기록 없음"
    if run_date is None:
        return f" — 마지막 일치 확인 {d}"
    days = (run_date - date.fromisoformat(d)).days
    mark = f" ★{STALE_DAYS}일 넘게 대조 못 함" if days > STALE_DAYS else ""
    return f" — 마지막 일치 확인 {d}({days}일 전){mark}"


def format_drift(results: list[dict[str, Any]], docs: dict[str, dict[str, Any]],
                 overlay: dict[str, str], last_matched: dict[str, str] | None = None,
                 run_date: date | None = None) -> list[str]:
    drift = [r for r in results if r["state"] == "drift"]
    recent = [r for r in results if recently_matched(r, last_matched, run_date)]
    manual_now = [r for r in results if r["state"] == "manual" and not r.get("standing") and r not in recent]
    standing = [r for r in results if r.get("standing")]
    lines: list[str] = []
    if drift:
        pages = sum(r["impact"]["clauses"] for r in drift)
        tr = sum(r["impact"]["translated"] for r in drift)
        lines += [f"### 원문 개정 의심 — 문서 {len(drift)}개 · 조항 페이지 {pages}장 · 재번역 대상 최대 {tr}장", ""]
        for r in drift:
            doc = docs[r["doc"]]
            where = f"`/{doc['path']}`" if doc["path"] else "(지적사례 페이지 전용)"
            lines.append(f"- `{r['doc']}` {where} — {r['detail']}. "
                         f"조항 {r['impact']['clauses']}장 · 국문 참고 번역 {r['impact']['translated']}장")
        lines += ["", "확인 방법: 공식 원문을 열어 실제 개정인지 보고(PDF 해시는 서식만 바뀌어도 달라집니다), "
                  "개정이 맞으면 원문 갱신 PR(수집기 재실행 → 번역 큐 자동 재등록)을 만들고, 그 PR 에서 "
                  "`python clause_revision_watch.py --rebaseline <문서 키>` 로 기준값을 새로 적습니다.", ""]
    if manual_now:
        lm = last_matched or {}
        stale = [r for r in manual_now if "★" in _last_match_note(r["doc"], lm, run_date)]
        lines += [f"### 수동 확인 필요 — 이번 주 자동 확인에 실패한 문서 {len(manual_now)}개"
                  + (f" (그중 {STALE_DAYS}일 넘게 대조 못 함 {len(stale)}개)" if stale else ""), ""]
        lines += [f"- `{r['doc']}` — {r['detail']}{_last_match_note(r['doc'], lm, run_date)}" for r in manual_now]
        lines.append("")
    if recent:
        lines += [f"### 이번 실행은 못 받아왔지만 최근 {RECENT_MATCH_DAYS}일 안에 일치를 확인한 문서 {len(recent)}개 (경보 아님)", ""]
        lines += [f"- `{r['doc']}` — {r['detail']}{_last_match_note(r['doc'], last_matched or {}, run_date)}" for r in recent]
        lines.append("")
    if standing:
        lines += ["### 상시 수동 확인 문서", ""]
        lines += [f"- `{r['doc']}` — {r['detail']}" for r in standing]
        lines.append("")
    return lines


def build_report(run_date: date, registry: dict[str, Any], docs: dict[str, dict[str, Any]],
                 meta_items: dict[str, Any], fetchers: Fetchers,
                 overlay: dict[str, str] | None = None,
                 sleep: Callable[[float], Any] = time.sleep, last_matched: dict[str, str] | None = None,
                 **run_opts: Any) -> dict[str, Any]:
    """last_matched: 문서별 마지막 일치 확인일(지난 대조 기록) — 확인 못 한 문서가 몇 주째인지 이슈에 드러낸다."""
    overlay = overlay if overlay is not None else {}
    results = run_drift(registry, docs, fetchers, overlay, sleep, last_matched=last_matched, **run_opts)
    impacts = library_impacts(registry, docs, meta_items, overlay=overlay)
    body_lines = format_library_impacts(impacts) + format_drift(results, docs, overlay, last_matched, run_date)
    alerts = (len(impacts) + sum(1 for r in results if r["state"] == "drift")
              + sum(1 for r in results if r["state"] == "manual" and not r.get("standing")
                    and not recently_matched(r, last_matched, run_date)))
    return {"schema": REPORT_SCHEMA, "run_date": run_date.isoformat(),
            "counts": {s: sum(1 for r in results if r["state"] == s) for s in ("ok", "drift", "manual")},
            "alerts": alerts, "library_impacts": impacts, "results": results,
            "body": "\n".join(body_lines)}


# ── 화면용 대조 기록(조항 페이지 "공식 원문과 대조: 날짜") ─────────────────
# 정본 web/data/clause_revision_status.json — 워크플로가 `--status-file` 로 갱신해 `clause(check):` PR 로 올린다.
# 화면 판정은 web/clause_check_status.py. ★날짜를 지어내거나 앞당기지 않는다:
#   ok      checked=matched=이번 실행일
#   drift   checked=이번 실행일, matched=지난번 일치 확인일 그대로(없으면 비움)
#   받아오기 실패·판정 불가(fetch_failed 또는 standing 아닌 manual)  지난 기록을 그대로 둔다(새 날짜 없음)
#   상시 수동(standing)  날짜 없이 state=manual
STATUS_FILE = ROOT / "web" / "data" / "clause_revision_status.json"
STATUS_SCHEMA = "grm-clause-revision-status/v1"


def update_status(prev: dict[str, Any] | None, results: list[dict[str, Any]], run_date: date,
                  keep_unlisted: bool = False) -> dict[str, Any]:
    """keep_unlisted: 일부 문서만 확인한 실행(--only) — 이번에 다루지 않은 문서의 지난 기록을 그대로 둔다."""
    prev_docs = ((prev or {}).get("docs") or {}) if (prev or {}).get("schema") == STATUS_SCHEMA else {}
    today = run_date.isoformat()
    docs: dict[str, dict[str, Any]] = {}
    if keep_unlisted:
        listed = {r["doc"] for r in results}
        docs = {k: dict(v) for k, v in prev_docs.items() if k not in listed and isinstance(v, dict)}
    for r in sorted(results, key=lambda r: r["doc"]):
        key = r["doc"]
        old = prev_docs.get(key) if isinstance(prev_docs.get(key), dict) else None
        if r["state"] == "ok":
            docs[key] = {"state": "ok", "checked": today, "matched": today}
        elif r["state"] == "drift":
            e = {"state": "drift", "checked": today}
            if old and old.get("matched"):
                e["matched"] = old["matched"]
            docs[key] = e
        elif r.get("standing"):
            docs[key] = {"state": "manual"}
        elif old:
            docs[key] = dict(old)
    return {"schema": STATUS_SCHEMA, "docs": dict(sorted(docs.items()))}


# ── 기준값 갱신(사람이 원문 갱신 PR 에서 쓴다) ────────────────────────────
def rebaseline(registry: dict[str, Any], docs: dict[str, dict[str, Any]], keys: list[str],
               fetchers: Fetchers, run_date: date) -> list[str]:
    done = []
    for key in keys:
        entry = (registry.get("docs") or {}).get(key)
        doc = docs.get(key)
        if not entry or not doc:
            raise SystemExit(f"알 수 없는 문서 키: {key}")
        kind = entry["watch"]["kind"]
        if kind == "pdf_sha256":
            try:
                got = fetchers["pdf"](doc["url"])
            except RuntimeError as exc:   # 공식 사이트 간헐 429 — 나머지는 계속 적고, 실패한 문서는 다시 돌린다
                print(f"  FAILED {key}: {exc}")
                continue
            entry["watch"]["baseline"] = {"url": doc["url"], "sha256": got["sha256"],
                                          "bytes": got["bytes"], "fetched": run_date.isoformat()}
        elif kind == "mfds_admrul":
            entry["watch"]["baseline"] = fetchers["mfds"](doc["source_meta"]["url"])
        elif kind in ("ecfr_part", "github_blob", "manual"):
            continue   # 기준값이 조항 데이터 자체(as-of·blob)에 있다 — 수집기가 데이터를 갱신하면 따라온다
        done.append(key)
    return done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report-out", default="", help="보고서 JSON 을 쓸 경로(리포지토리 밖 권장)")
    ap.add_argument("--rebaseline", nargs="+", metavar="DOC", help="기준값을 지금 공식 원천 값으로 갱신('all' 가능)")
    ap.add_argument("--run-date", default="")
    ap.add_argument("--status-file", default="",
                    help="화면용 대조 기록을 갱신할 경로(정본: web/data/clause_revision_status.json)")
    ap.add_argument("--only", nargs="+", metavar="DOC",
                    help="이 문서만 확인(문서 키 또는 'mfds_gmp/' 같은 접두어). 다른 문서의 대조 기록은 그대로 둔다")
    ap.add_argument("--host-budget", type=float, default=None,
                    help=f"모든 줄에 같은 상한(초). 비우면 줄마다 기본 {HOST_BUDGET:.0f}초, EC {HOST_BUDGET_BY_LANE['europa.eu']:.0f}초. "
                         "넘으면 남은 문서는 '이번에 확인 못 함'")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    run_date = date.fromisoformat(args.run_date) if args.run_date else date.today()
    registry, docs = load_registry(), load_clause_docs()
    fetchers = default_fetchers()
    if args.rebaseline:
        keys = sorted(registry["docs"]) if args.rebaseline == ["all"] else args.rebaseline
        done = rebaseline(registry, docs, keys, fetchers, run_date)
        write_json(REGISTRY_FILE, registry)
        print(f"rebaselined {len(done)}")
        return 0
    meta_items = load_json(META_FILE)["items"]
    if args.only:
        picked = {k: e for k, e in registry["docs"].items()
                  if any(k == o or (o.endswith("/") and k.startswith(o)) for o in args.only)}
        if not picked:
            raise SystemExit(f"--only 에 맞는 문서가 없음: {args.only}")
        registry = dict(registry, docs=picked)
    sp = Path(args.status_file) if args.status_file else STATUS_FILE
    prev = load_json(sp) if sp.is_file() else None
    prev_docs = ((prev or {}).get("docs") or {}) if (prev or {}).get("schema") == STATUS_SCHEMA else {}
    last_matched = {k: v["matched"] for k, v in prev_docs.items() if isinstance(v, dict) and v.get("matched")}
    report = build_report(run_date, registry, docs, meta_items, fetchers, translation_overlay(),
                          last_matched=last_matched, host_budget=args.host_budget)
    if args.report_out:
        write_json(Path(args.report_out), report)
    if args.status_file:
        write_json(sp, update_status(prev, report["results"], run_date, keep_unlisted=bool(args.only)))
    print(f"ok {report['counts']['ok']} drift {report['counts']['drift']} manual {report['counts']['manual']} "
          f"library_impacts {len(report['library_impacts'])}")
    for r in report["results"]:
        if r["state"] != "ok":
            print(f"  [{r['state']}] {r['doc']} — {r['detail']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
