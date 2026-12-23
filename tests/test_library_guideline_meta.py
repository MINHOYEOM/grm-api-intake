"""[자료실 가이드라인 2026-12-16] 판 정보·공식 URL·덧붙임 연결 게이트.

지키는 것:
  1. 가이드라인 카탈로그(ICH·FDA·EU GMP·PIC/S·식약처) 전 항목 — 공식 URL 이 https 이고 그
     기관의 공식 도메인이다(링크 대상이 남의 사이트로 새지 않는다).
  2. 같은 카탈로그 — 판 정보가 빠지지 않는다: 발행일(published_date) 또는 문서번호(code) 중
     하나는 있어야 하고, 발행일 빈 항목 수는 기준선(BASELINE_NO_DATE_MAX)을 넘을 수 없다
     — 새 항목은 사실상 발행일이 필수다.
  3. 덧붙임 파일(library_guideline_meta.json) — 키가 실제 카탈로그 항목을 가리키고, 상태·
     분야 어휘가 정해진 값이며, 대체 문서·용어 카드·조항 원문 문서가 실제로 존재한다.
  4. 최신성(대표 지시 2026-12-16 "지난 판이 최신인 것처럼 열리면 안 된다") — 가이드라인
     카탈로그의 모든 항목이 상태(현행·초안·대체됨·폐지)를 갖고, 마지막 확인일이 45일을
     넘지 않으며, 대체됨 항목은 현행판을 가리킨다. 확인일은 주간 최신성 점검
     (library_currency_check.py)이 공식 출처와 대조해 갱신한다 — 점검이 멈추면 이 시험이
     45일 뒤 빨갛게 된다.
  5. 죽은 링크 — 주간 링크 점검 스냅샷(library_health.json)에 이 카탈로그들의 URL 이
     `broken`(404/410)으로 찍혀 있으면 실패한다. 점검은 주간 워크플로가 네트워크로 하고,
     이 시험은 그 결과를 CI 에서 읽어 막는다(CI 는 외부 사이트에 요청하지 않는다).
"""

from __future__ import annotations

import json
import sys
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "web" / "data" / "library"
META = ROOT / "web" / "data" / "library_guideline_meta.json"
HEALTH = ROOT / "web" / "data" / "library_health.json"
GLOSSARY = ROOT / "web" / "data" / "glossary.json"

# 카탈로그 파일 stem → 허용 공식 도메인(접미 일치).
OFFICIAL_HOSTS = {
    "ich": ("ich.org",),
    "fda_guidance": ("fda.gov",),
    "eu_gmp": ("health.ec.europa.eu", "ec.europa.eu", "eur-lex.europa.eu", "ema.europa.eu"),
    "pics": ("picscheme.org",),
    "mfds": ("mfds.go.kr", "nifds.go.kr", "lawmaking.go.kr", "law.go.kr"),
}
# 발행일이 비어 있어도 되는 기존 항목 수(2026-12-16 실측). 새 항목은 발행일 필수 — 이 수는
# 늘어날 수 없다(채우면 줄인다).
BASELINE_NO_DATE_MAX = {"ich": 7, "eu_gmp": 11, "fda_guidance": 0, "pics": 0, "mfds": 0}
STATUS = {"current", "draft", "superseded", "withdrawn"}
STALE_DAYS = 45   # library_currency_check.STALE_DAYS 와 같아야 한다(시험이 대조)
TOPICS = {
    "gmp-general", "pqs", "qrm", "validation", "data-integrity", "computerised", "sterile",
    "stability", "impurities", "specifications", "analytical", "api", "biologics", "lifecycle",
    "deviation-oos", "contamination", "outsourcing", "distribution", "inspection",
    "continuous-mfg", "clinical-supply", "packaging", "development",
}
META_KEYS = {"status", "superseded_by", "topics", "glossary", "clauses", "note",
             "checked", "page_url", "basis", "ko_edition"}


def _items(stem: str) -> list[dict]:
    return json.loads((LIB / f"{stem}.json").read_text(encoding="utf-8"))["items"]


def _all_keys() -> dict[str, dict]:
    out = {}
    for path in sorted(LIB.glob("*.json")):
        for it in json.loads(path.read_text(encoding="utf-8"))["items"]:
            out[f"{path.stem}:{it['id']}"] = it
    return out


def _clause_doc_paths() -> set[str]:
    sys.path.insert(0, str(ROOT / "web"))
    try:   # load_sources 가 안에서 clause_translation 을 늦게 import 한다 — 호출까지 경로 유지
        import clause_text_page
        view = clause_text_page.build(clause_text_page.load_sources())
    finally:
        sys.path.pop(0)
    return {d["path"] for sv in view["sources"] for d in sv["docs"]}


def check_catalog(stem: str, items: list[dict]) -> list[str]:
    """카탈로그 1개의 공식 URL·판 정보 위반 목록(빈 리스트 = 통과)."""
    errors = []
    hosts = OFFICIAL_HOSTS[stem]
    no_date = 0
    seen = set()
    for it in items:
        key = f"{stem}:{it.get('id')}"
        if key in seen:
            errors.append(f"{key}: id 중복")
        seen.add(key)
        for field in ("official_url", "pdf_url", "ko_url"):
            url = it.get(field) or ""
            if not url:
                if field == "official_url":
                    errors.append(f"{key}: official_url 없음")
                continue
            u = urlparse(url)
            host = (u.hostname or "").lower()
            if u.scheme != "https":
                errors.append(f"{key}: {field} 가 https 가 아님")
            if field != "ko_url" and not any(host == h or host.endswith("." + h) for h in hosts):
                errors.append(f"{key}: {field} 가 공식 도메인이 아님({host})")
        date = it.get("published_date") or ""
        if date and not (len(date) == 10 and date[4] == "-" and date[7] == "-"):
            errors.append(f"{key}: published_date 형식 오류 {date!r}")
        if not date:
            no_date += 1
            if not it.get("code"):
                errors.append(f"{key}: 판 정보 없음(발행일·문서번호 둘 다 빈칸)")
    if no_date > BASELINE_NO_DATE_MAX[stem]:
        errors.append(f"{stem}: 발행일 빈 항목 {no_date}건 > 기준선 {BASELINE_NO_DATE_MAX[stem]}건")
    return errors


def check_meta(meta: dict, catalog: dict[str, dict], glossary_ids: set[str],
               clause_paths: set[str]) -> list[str]:
    errors = []
    for key, m in meta.items():
        if key not in catalog:
            errors.append(f"{key}: 카탈로그에 없는 키")
            continue
        extra = set(m) - META_KEYS
        if extra:
            errors.append(f"{key}: 모르는 필드 {sorted(extra)}")
        st = m.get("status")
        if st is not None and st not in STATUS:
            errors.append(f"{key}: status {st!r}")
        sb = m.get("superseded_by")
        if sb:
            if sb not in catalog or sb.split(":")[0] != key.split(":")[0]:
                errors.append(f"{key}: superseded_by {sb!r} 가 같은 카탈로그에 없음")
            if st not in ("superseded", "withdrawn"):
                errors.append(f"{key}: superseded_by 가 있는데 status 가 대체됨·폐지가 아님")
        if st == "superseded" and not sb:
            errors.append(f"{key}: 대체됨인데 현행판 링크(superseded_by)가 없음")
        if sb and (meta.get(sb) or {}).get("status") in ("superseded", "withdrawn"):
            errors.append(f"{key}: 현행판으로 가리킨 {sb} 가 현행이 아님")
        page = m.get("page_url")
        if page is not None:
            u = urlparse(page)
            hosts = OFFICIAL_HOSTS.get(key.split(":")[0], ())
            if u.scheme != "https" or not any((u.hostname or "") == h or (u.hostname or "").endswith("." + h)
                                               for h in hosts):
                errors.append(f"{key}: page_url 이 공식 도메인 https 가 아님")
        for t in m.get("topics") or []:
            if t not in TOPICS:
                errors.append(f"{key}: 분야 {t!r}")
        for g in m.get("glossary") or []:
            if g not in glossary_ids:
                errors.append(f"{key}: 용어 카드 {g!r} 없음")
        for c in m.get("clauses") or []:
            if c not in clause_paths:
                errors.append(f"{key}: 조항 원문 문서 {c!r} 없음")
    return errors


def check_currency(meta: dict, catalog: dict[str, dict], today: date) -> list[str]:
    """가이드라인 카탈로그 전 항목 — 상태·마지막 확인일(45일 이내)."""
    errors = []
    for key in catalog:
        if key.split(":")[0] not in OFFICIAL_HOSTS:
            continue
        m = meta.get(key) or {}
        if m.get("status") not in STATUS:
            errors.append(f"{key}: 상태 없음")
        checked = m.get("checked") or ""
        try:
            age = (today - date.fromisoformat(checked)).days
        except ValueError:
            errors.append(f"{key}: 마지막 확인일 없음")
            continue
        if age < 0:
            errors.append(f"{key}: 마지막 확인일 {checked} 가 미래")
        elif age > STALE_DAYS:
            errors.append(f"{key}: 마지막 확인일 {checked} 가 {STALE_DAYS}일 초과(주간 최신성 점검 확인)")
    return errors


class LibraryGuidelineCatalogTest(unittest.TestCase):
    def test_official_url_and_edition(self):
        for stem in OFFICIAL_HOSTS:
            with self.subTest(stem=stem):
                self.assertEqual(check_catalog(stem, _items(stem)), [])

    def test_mutation_catalog_gate_bites(self):
        """게이트가 실제로 무는지 — 판 정보·URL 을 일부러 망가뜨리면 걸려야 한다."""
        good = {"id": "x-1", "code": "", "title_en": "t", "doc_type": "d",
                "published_date": "2026-01-01", "official_url": "https://www.ich.org/page/quality-guidelines"}
        self.assertEqual(check_catalog("ich", [good]), [])
        cases = [
            dict(good, published_date=""),                       # 판 정보 빠짐
            dict(good, published_date="2026/01/01"),             # 날짜 형식
            dict(good, official_url="http://www.ich.org/x"),     # https 아님
            dict(good, official_url="https://example.com/q1"),   # 공식 도메인 아님
            dict(good, official_url=""),                         # URL 없음
            dict(good, pdf_url="https://mirror.example/q1.pdf"),  # PDF 가 남의 사이트
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                self.assertNotEqual(check_catalog("ich", [bad]), [])
        self.assertNotEqual(check_catalog("ich", [good, dict(good)]), [])   # id 중복


class LibraryGuidelineMetaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meta = json.loads(META.read_text(encoding="utf-8"))["items"]
        cls.catalog = _all_keys()
        cls.glossary = {t["id"] for t in json.loads(GLOSSARY.read_text(encoding="utf-8"))
                        if isinstance(t, dict) and t.get("id")}
        cls.clauses = _clause_doc_paths()

    def test_meta_points_to_real_things(self):
        self.assertTrue(self.meta)
        self.assertEqual(check_meta(self.meta, self.catalog, self.glossary, self.clauses), [])

    def test_mutation_meta_gate_bites(self):
        key = next(iter(self.meta))
        cases = [
            {"ich:no-such-id": {}},
            {key: {"status": "obsolete"}},
            {key: {"status": "superseded"}},
            {key: {"status": "superseded", "superseded_by": "ich:no-such-id"}},
            {key: {"topics": ["cooking"]}},
            {key: {"glossary": ["no-such-term-xyz"]}},
            {key: {"clauses": ["clauses/ich/q99/"]}},
            {key: {"colour": "red"}},
            {key: {"page_url": "http://ich.org/guidelines/q1a/"}},
            {key: {"page_url": "https://example.com/q1a/"}},
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                self.assertNotEqual(check_meta(bad, self.catalog, self.glossary, self.clauses), [])

    def test_supersession_is_not_circular(self):
        for key, m in self.meta.items():
            seen, cur = {key}, m.get("superseded_by")
            while cur:
                self.assertNotIn(cur, seen, f"대체 관계 순환: {key}")
                seen.add(cur)
                cur = (self.meta.get(cur) or {}).get("superseded_by")


class LibraryGuidelineCurrencyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meta = json.loads(META.read_text(encoding="utf-8"))["items"]
        cls.catalog = _all_keys()

    def test_every_guideline_has_status_and_recent_check(self):
        self.assertEqual(check_currency(self.meta, self.catalog, date.today()), [])

    def test_threshold_matches_weekly_checker(self):
        sys.path.insert(0, str(ROOT))
        try:
            import library_currency_check as cc
        finally:
            sys.path.pop(0)
        self.assertEqual(cc.STALE_DAYS, STALE_DAYS)
        self.assertEqual(set(cc.GUIDELINE_SOURCES), set(OFFICIAL_HOSTS))
        self.assertEqual(set(cc.STATUSES), STATUS)

    def test_mutation_currency_gate_bites(self):
        key = next(k for k in self.catalog if k.startswith("ich:"))
        today = date(2026, 12, 16)
        ok = {key: {"status": "current", "checked": "2026-12-01"}}
        cat = {key: self.catalog[key]}
        self.assertEqual(check_currency(ok, cat, today), [])
        cases = [
            {},                                                   # 메타 없음
            {key: {"checked": "2026-12-01"}},                      # 상태 없음
            {key: {"status": "current"}},                          # 확인일 없음
            {key: {"status": "current", "checked": "2026-10-01"}},  # 45일 초과
            {key: {"status": "current", "checked": "2027-01-01"}},  # 미래
            {key: {"status": "obsolete", "checked": "2026-12-01"}},
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                self.assertNotEqual(check_currency(bad, cat, today), [])
        # 대체됐는데 현행판 링크가 없거나, 가리킨 판도 지난 판이면 실패.
        other = next(k for k in self.catalog if k.startswith("ich:") and k != key)
        self.assertNotEqual(check_meta({key: {"status": "superseded"}}, self.catalog, set(), set()), [])
        self.assertNotEqual(check_meta({key: {"status": "superseded", "superseded_by": other},
                                        other: {"status": "superseded", "superseded_by": key}},
                                       self.catalog, set(), set()), [])


class LibraryKoreanEditionTest(unittest.TestCase):
    """국문본이 이전 판이면 화면이 그 사실을 말한다(2026-12-23, Q8/Q9/Q10 질의응답 R5 ↔ 국문본 R4)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "web"))
        try:
            import render
        finally:
            sys.path.pop(0)
        cls.render = render
        cls.meta = json.loads(META.read_text(encoding="utf-8"))["items"]

    def _older(self, item: dict, meta: dict) -> str:
        view = self.render._library_item_view(item)
        self.render._apply_library_meta("ich", [view], {f"ich:{item['id']}": meta}, ({}, {}), self.render._KO)
        return view["ko_older"]

    def test_every_korean_link_records_its_edition(self):
        bad = [it["id"] for stem in OFFICIAL_HOSTS for it in _items(stem) if it.get("ko_url")
               and not isinstance((self.meta.get(f"{stem}:{it['id']}") or {}).get("ko_edition"), str)]
        self.assertEqual(bad, [], "국문본 제목에서 판(R 번호, 없으면 빈칸)을 확인해 ko_edition 에 적는다")

    def test_only_mismatched_edition_is_marked(self):
        marked = {it["id"]: self._older(it, self.meta[f"ich:{it['id']}"])
                  for it in _items("ich") if it.get("ko_url")}
        self.assertEqual({k: v for k, v in marked.items() if v}, {"ich-doc-q8-q9-q10-qas-r5": "이전 판 R4"})

    def test_edition_is_read_from_an_encoded_file_name(self):
        for url in ("https://x/Q8_Q9_Q10%20Q%26As%20R5%20Step4.pdf", "https://x/Q9%28R5%29_Guideline.pdf"):
            self.assertEqual(self.render.library_edition("Q&As", url), "R5")

    def test_revision_bump_marks_the_old_translation(self):
        it = {"id": "x", "title_en": "Q1A(R2) Stability", "ko_url": "https://k", "official_url": "https://o"}
        self.assertEqual(self._older(it, {"ko_edition": "R2"}), "")
        self.assertEqual(self._older(dict(it, title_en="Q1A(R3) Stability"), {"ko_edition": "R2"}), "이전 판 R2")
        self.assertEqual(self._older(it, {"ko_edition": ""}), "이전 판")
        self.assertEqual(self._older(dict(it, ko_url=""), {"ko_edition": "R1"}), "")


class LibraryGuidelineDeadLinkTest(unittest.TestCase):
    def test_no_broken_url_in_weekly_snapshot(self):
        if not HEALTH.is_file():
            self.skipTest("링크 점검 스냅샷 없음")
        urls = json.loads(HEALTH.read_text(encoding="utf-8")).get("urls") or {}
        wanted = {it.get(f) for stem in OFFICIAL_HOSTS for it in _items(stem)
                  for f in ("official_url", "pdf_url", "ko_url") if it.get(f)}
        broken = sorted(u for u, v in urls.items()
                        if u in wanted and isinstance(v, dict) and v.get("status") == "broken")
        self.assertEqual(broken, [], "주간 링크 점검에서 죽은 링크로 확인된 공식 URL")


if __name__ == "__main__":
    unittest.main()
