#!/usr/bin/env python3
"""findings_docs_refresh.py — 문서 단위 페이지 정본 생성기.

무네트워크. 이 스크립트가 만드는 것은 **실명 업체의 규제 기록 페이지 3천 장**이라, 조용히
틀리면 피해가 우리 사이트에 그치지 않는다. 그래서 게이트를 값으로 고정한다:

  · 발행일 없는 문서는 페이지를 만들지 않는다(언제인지 모르는 지적은 현재 상태로 오독된다).
  · 원문 링크 없는 문서는 만들지 않는다(원문으로 못 보내면 우리 주장만 남는다).
  · 본문을 자르지 않는다(원문 절단은 이미 두 번 데인 자리다).
  · 제외 사유를 센다(침묵하면 "전부 다뤘다"로 읽힌다).
"""
from __future__ import annotations

import io
import collections
import json
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import findings_docs_refresh as fdr  # noqa: E402


def _finding(fid="f1", text_ko="지적 본문입니다.", label="일탈/CAPA/조사",
            inspector_names=None, cfr_refs=None):
    d = {"finding_id": fid, "finding_text_ko": text_ko,
        "category_code": "deviation_capa", "category_label_ko": label}
    # 실 RPC(036 마이그레이션)는 이 키를 finding 마다 싣는다 — 실측처럼 기본은 부재(키
    # 자체가 없는 것)로 두고, 검사가 필요할 때만 명시로 채운다(빈 배열과 부재를 구분).
    if inspector_names is not None:
        d["inspector_names"] = inspector_names
    # findings_search 는 cfr_refs 도 finding 마다 싣는다(실 RPC 정의 확인 2026-09-03).
    # 실측 보유율 11.7% 라 기본은 부재로 둔다.
    if cfr_refs is not None:
        d["cfr_refs"] = cfr_refs
    return d


def _doc(doc_id="abc123", n=3, **kw):
    base = {
        "document_id": doc_id,
        "agency": "FDA",
        "source": "FDA 483",
        "firm_name": "Acme Pharma",
        "published_date": "2026-01-15",
        "evidence_url": "https://www.fda.gov/x",
        "findings": [_finding(f"f{i}") for i in range(n)],
    }
    base.update(kw)
    return base


class KoreanOriginalWithoutKoTest(unittest.TestCase):
    """[2026-12-30] 원문이 국문인 지적은 국문 칸이 비어도 공개다 — 문서 화면에서 빠지면 안 된다."""

    KO = "제조 기타 [별표 1] 8.1 반제품 보관 시에 품질이 변하지 않도록 관리할 것"

    def _row(self, fid, ko="", orig=KO, **kw):
        return {**_finding(fid, text_ko=ko), "finding_text": orig, **kw}

    def _view(self, *rows):
        self.reject: Counter = Counter()
        return fdr.document_view(_doc(agency="MFDS", source="MFDS", findings=list(rows)),
                                 min_findings=3, reject=self.reject)

    def test_original_fills_empty_ko_and_is_not_written_twice(self):
        view = self._view(self._row("f1", ko="다듬은 국문."), self._row("f2"), self._row("f3", ko=None))
        self.assertEqual([f["text_ko"] for f in view["findings"]], ["다듬은 국문.", self.KO, self.KO])
        self.assertEqual(view["findings"][0]["text_orig"], self.KO)
        self.assertNotIn("text_orig", view["findings"][1])

    def test_document_with_only_empty_ko_gets_a_view(self):
        self.assertEqual(len(self._view(*[self._row(f"f{i}") for i in range(3)])["findings"]), 3)

    def test_english_original_waiting_for_translation_stays_out(self):
        view = self._view(self._row("f1", ko="국문."), self._row("f2", orig="Failure to establish procedures."))
        self.assertEqual([f["finding_id"] for f in view["findings"]], ["f1"])
        self.assertIsNone(self._view(self._row("f2", orig="Failure to establish procedures.")))
        self.assertEqual(self.reject["국문 지적 0건"], 1)

    def test_language_column_wins_when_present(self):
        """영문 글에 한글 이름이 섞여 있어도 EN 이면 번역을 기다린다."""
        self.assertIsNone(self._view(self._row("f1", orig="Your firm (주식회사) failed to", finding_language="EN")))
        self.assertIsNotNone(self._view(self._row("f1", finding_language="KO")))

    def test_firm_record_gist_uses_korean_original(self):
        doc = _doc(agency="MFDS", source="MFDS", firm_key="acme", findings=[self._row("f1")])
        self.assertEqual(fdr.firm_record_view(doc)["gist"], self.KO)
        doc["findings"] = [self._row("f1", orig="Failure to establish procedures.")]
        self.assertNotIn("gist", fdr.firm_record_view(doc))

    def test_english_page_never_shows_the_korean_original(self):
        """영문 화면이 쓰는 두 판정(원문 우선 본문 · 한글이면 뺌)이 원문이 국문인 글을 그대로 거른다."""
        sys.path.insert(0, str(ROOT / "web"))
        import render
        view = self._view(*[self._row(f"f{i}") for i in range(3)])
        self.assertTrue(all(render._HANGUL_RE.search(render.finding_body(f, "en")) for f in view["findings"]))
        self.assertFalse(render.doc_is_english(view))


class DocumentViewGateTest(unittest.TestCase):
    def setUp(self):
        self.reject: Counter = Counter()

    def _view(self, doc, min_findings=3):
        return fdr.document_view(doc, min_findings=min_findings, reject=self.reject)

    def test_accepts_well_formed_document(self):
        view = self._view(_doc())
        self.assertIsNotNone(view)
        self.assertEqual(view["slug"], "abc123")
        self.assertEqual(len(view["findings"]), 3)
        self.assertEqual(view["categories"], ["일탈/CAPA/조사"])

    def test_rejects_missing_published_date(self):
        """언제인지 모르는 지적은 현재 상태로 오독된다."""
        self.assertIsNone(self._view(_doc(published_date="")))
        self.assertEqual(self.reject["발행일 없음"], 1)

    def test_rejects_malformed_date(self):
        self.assertIsNone(self._view(_doc(published_date="2026/01/15")))
        self.assertEqual(self.reject["발행일 없음"], 1)

    def test_rejects_missing_evidence_url(self):
        """원문으로 못 보내는 페이지는 우리 주장만 남는다."""
        self.assertIsNone(self._view(_doc(evidence_url="")))
        self.assertEqual(self.reject["원문 링크 없음"], 1)

    def test_rejects_non_http_evidence_url(self):
        self.assertIsNone(self._view(_doc(evidence_url="javascript:alert(1)")))
        self.assertEqual(self.reject["원문 링크 없음"], 1)

    def test_unsafe_document_id_transforms_instead_of_rejecting(self):
        """[2026-08-27] 기각 → 결정론 변환. 종전 기각 규칙이 MHRA 를 전량 침묵
        소실시켰다(문서 id 가 기관 원문 형식 "Insp GMP/GDP/IMP …" 라 공백·슬래시가
        항상 들어 있다) — id 형식은 기관이 정하므로 기각 규칙이 곧 기관 차별이 된다."""
        import re as _re
        for raw in ("a/b", "a b", "../etc", "한글아이디"):
            self.reject.clear()
            view = self._view(_doc(doc_id=raw))
            self.assertIsNotNone(view, raw)
            self.assertRegex(view["slug"], r"^[A-Za-z0-9._-]{1,120}$")
            self.assertEqual(view["document_id"], raw, "원본 id 는 무변형 보존")
            # 같은 id 는 언제나 같은 슬러그(재실행 안정) — 해시 접미가 그 근거다.
            self.assertEqual(view["slug"], fdr._safe_slug(raw))
        # 빈 id 만 기각으로 남는다.
        self.reject.clear()
        self.assertIsNone(self._view(_doc(doc_id="")))
        self.assertEqual(self.reject["URL 로 쓸 수 없는 문서 id"], 1)

    def test_safe_document_id_slug_is_unchanged(self):
        """안전한 기존 id 는 무변형 — 기존 문서 URL 이 바뀌면 안 된다(링크 파손)."""
        view = self._view(_doc(doc_id="3015467542.20240119"))
        self.assertEqual(view["slug"], "3015467542.20240119")


    def test_rejects_numeric_or_empty_firm_name(self):
        """★누구에 대한 기록인지 말할 수 없는 페이지는 만들지 않는다.

        실측 FDA 2건이 `firm_name` 이 7자리 숫자뿐이라(수집 원천의 결손) 제목이
        "1021343 — FDA 483 지적사항"이 되고 있었다.
        """
        for bad in ("1021343", "  ", ""):
            self.reject.clear()
            self.assertIsNone(self._view(_doc(firm_name=bad)), repr(bad))
            self.assertEqual(self.reject["업체명 없음(숫자뿐이거나 빈 값)"], 1)

    def test_keeps_names_that_merely_contain_digits(self):
        self.assertIsNotNone(self._view(_doc(firm_name="3M Health Care")))

    def test_view_rejects_only_zero_korean_findings(self):
        """[2026-08-27] 두께 판정은 document_view 를 떠났다.

        그 소스가 임계를 넘는 문서를 하나라도 갖는지는 **소스 전체 분포**를 봐야 알 수
        있으므로 수집이 끝난 뒤 apply_thickness_gate 가 판정한다. 여기서는 임계와 무관한
        절대 조건(국문 본문 0건)만 남는다."""
        self.assertIsNone(self._view(_doc(n=0)))
        self.assertEqual(self.reject["국문 지적 0건"], 1)
        # 1~2건 문서도 이 단계는 통과한다(두께는 뒤에서 판정).
        self.assertIsNotNone(self._view(_doc(n=2)))
        self.assertEqual(fdr.DEFAULT_MIN_FINDINGS, 3,
                         "임계는 3 유지 — 소스를 통째로 지우는 경우만 게이트가 면제한다")

    def test_findings_without_korean_text_do_not_count(self):
        doc = _doc(n=0)
        doc["findings"] = [_finding("b", text_ko=""), _finding("c", text_ko="  ")]
        self.assertIsNone(self._view(doc))
        self.assertEqual(self.reject["국문 지적 0건"], 1)

    def test_text_is_verbatim(self):
        long_text = "무균공정 " * 400
        doc = _doc(n=0)
        doc["findings"] = [_finding(str(i), text_ko=long_text) for i in range(3)]
        view = self._view(doc)
        self.assertEqual(view["findings"][0]["text_ko"], long_text.strip())

    def test_categories_are_deduped_in_order(self):
        doc = _doc(n=0)
        doc["findings"] = [_finding("a", label="설비/시설"),
                           _finding("b", label="일탈/CAPA/조사"),
                           _finding("c", label="설비/시설")]
        self.assertEqual(self._view(doc)["categories"], ["설비/시설", "일탈/CAPA/조사"])

    # ── [실사관 표기 · 문서 페이지 2026-08-31] document_view() 배선 ─────────────
    def test_inspector_names_key_present_when_collected(self):
        doc = _doc(n=0)
        doc["findings"] = [_finding("a", inspector_names=["Jose F Velez"])]
        self.assertEqual(self._view(doc)["inspector_names"], ["Jose F Velez"])

    def test_inspector_names_key_absent_when_no_finding_has_any(self):
        """빈 배열을 넣지 않는다 — 기존 레코드(대다수) 바이트가 흔들리면 안 된다."""
        view = self._view(_doc())
        self.assertNotIn("inspector_names", view)

    def test_inspector_names_deduped_across_findings_in_document_view(self):
        doc = _doc(n=0)
        doc["findings"] = [
            _finding("a", inspector_names=["Jose F Velez", "Ivis L Negron Torres"]),
            _finding("b", inspector_names=["Ivis L Negron Torres"]),
        ]
        self.assertEqual(self._view(doc)["inspector_names"],
                         ["Jose F Velez", "Ivis L Negron Torres"])

    # ── [조항 착지 2026-09-03] cfr_refs — inspector_names 와 같은 규율 ─────────
    def test_cfr_refs_kept_per_finding_when_present(self):
        """조항별 정적 페이지의 유일한 렌더 시점 입력 — 문서가 아니라 지적 단위로 싣는다."""
        doc = _doc(n=0)
        doc["findings"] = [_finding("a", cfr_refs=["21 CFR 211.192", "21 CFR 211.22"])]
        self.assertEqual(self._view(doc)["findings"][0]["cfr_refs"],
                         ["21 CFR 211.192", "21 CFR 211.22"])

    def test_cfr_refs_key_absent_when_empty(self):
        """빈 배열을 넣지 않는다 — 조항 없는 88% 레코드의 바이트가 흔들리면 안 된다."""
        doc = _doc(n=0)
        doc["findings"] = [_finding("a")]
        self.assertNotIn("cfr_refs", self._view(doc)["findings"][0])

    def test_cfr_refs_drops_blank_entries(self):
        """공백뿐인 항목은 조항이 아니다 — 실으면 조항 페이지가 빈 이름으로 생긴다."""
        doc = _doc(n=0)
        doc["findings"] = [_finding("a", cfr_refs=["  ", "21 CFR 211.100", ""])]
        self.assertEqual(self._view(doc)["findings"][0]["cfr_refs"], ["21 CFR 211.100"])

    def test_cfr_refs_all_blank_yields_no_key(self):
        doc = _doc(n=0)
        doc["findings"] = [_finding("a", cfr_refs=["", "   "])]
        self.assertNotIn("cfr_refs", self._view(doc)["findings"][0])


class InspectorNamesCollectionTest(unittest.TestCase):
    """_collect_inspector_names() 단위 테스트 — 문서 단위로 순서보존 중복 제거만
    한다. 정제(비문자열 방어·공백/strip·개수 상한)는 표시 직전(web/render.py 의
    doc_inspector_line())에서 한 번만 한다(이 함수 docstring 참조 — 이중 정제 금지)."""

    def test_dedupes_preserving_first_appearance_order(self):
        doc = _doc(n=0)
        doc["findings"] = [
            _finding("a", inspector_names=["Jose F Velez", "Ivis L Negron Torres"]),
            _finding("b", inspector_names=["Ivis L Negron Torres", "Jose F Velez"]),
            _finding("c", inspector_names=["A New Name"]),
        ]
        self.assertEqual(fdr._collect_inspector_names(doc),
                         ["Jose F Velez", "Ivis L Negron Torres", "A New Name"])

    def test_missing_key_on_every_finding_yields_empty_list(self):
        self.assertEqual(fdr._collect_inspector_names(_doc()), [])

    def test_non_string_elements_are_dropped_but_not_stripped(self):
        """정제는 하지 않는다 — 공백뿐인 문자열도 원값 그대로 살아남는다(비문자열만 거른다)."""
        doc = _doc(n=0)
        doc["findings"] = [_finding("a", inspector_names=[None, 7, "  ", "Kept Name"])]
        self.assertEqual(fdr._collect_inspector_names(doc), ["  ", "Kept Name"])

    def test_non_list_value_on_a_finding_is_ignored_not_iterated_as_characters(self):
        """★자료형 방어 — 문자열이 들어오면(배열이 아님) 글자 단위로 순회하지 않는다.

        `f.get("inspector_names") or []` 만 썼다면 진리값이 참인 문자열은 `or` 로
        걸러지지 않고 그대로 순회 대상이 되어 한 글자짜리 "이름"들이 새어 나간다."""
        doc = _doc(n=0)
        doc["findings"] = [_finding("a", inspector_names="Jose F Velez"),
                           _finding("b", inspector_names=["Kept Name"])]
        self.assertEqual(fdr._collect_inspector_names(doc), ["Kept Name"])

    def test_finding_without_the_key_does_not_break_others(self):
        doc = _doc(n=0)
        doc["findings"] = [_finding("a"), _finding("b", inspector_names=["X"])]
        self.assertEqual(fdr._collect_inspector_names(doc), ["X"])


class CollectDocumentsTest(unittest.TestCase):
    def setUp(self):
        self._real = fdr.post_search
        # 재시도 백오프는 실제로 자면 스위트가 그만큼 느려진다(영구 실패 한 페이지당
        # 12초). 대기 **여부**가 아니라 재시도 **결과**를 재는 것이 이 클래스의 목적이라
        # 잠은 무력화하고, 호출 횟수만 기록해 둔다.
        self._real_sleep = fdr.time.sleep
        self.slept = []
        fdr.time.sleep = self.slept.append

    def tearDown(self):
        fdr.post_search = self._real
        fdr.time.sleep = self._real_sleep

    def _stub(self, pages, docs_by_page, fail_pages=(), fail_times=None):
        """fail_pages = 영구 실패. fail_times = {페이지: 실패 횟수}(그 뒤엔 성공)."""
        remaining = dict(fail_times or {})
        self.calls = collections.Counter()

        def fake(base_url, anon_key, payload, timeout=120):
            page = payload["p_page"]
            self.calls[page] += 1
            if page in fail_pages:
                raise RuntimeError("boom")
            if remaining.get(page, 0) > 0:
                remaining[page] -= 1
                raise RuntimeError("500 Server Error: statement timeout")
            return {"pages": pages, "documents": docs_by_page.get(page, [])}
        fdr.post_search = fake

    def test_transient_page_failure_is_retried_not_dropped(self):
        """★일시적 실패로 문서 100건이 사라지면 안 된다.

        실측(08-27 실행): `findings_search` 가 statement timeout 으로 62페이지 중 9장을
        토했고, 재시도가 없어 그 페이지들의 문서가 통째로 빠졌다 — 문서 3,301 → 2,718
        (-17.7%). 축소 게이트가 막아 사고는 안 났지만, 직전 08-22 실행은 1페이지만
        실패해 게이트를 안 넘겼고 **문서 약 100건을 흘린 채 그대로 머지됐다**.

        원인은 항구적이지 않다 — 이 호출의 평상시 소요는 약 0.75초로 한계와 여유가 있고,
        62번 연달아 칠 때 부하가 몰리는 구간에서만 넘어간다. 그러니 물러섰다 다시 친다."""
        self._stub(3, {p: [_doc(f"doc{p}")] for p in range(1, 4)},
                   fail_times={2: 2})   # 2페이지가 두 번 실패한 뒤 성공
        docs, reject = fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                             log=lambda m: None)
        self.assertEqual(len(docs), 3, "재시도로 회복된 페이지의 문서가 빠졌다")
        self.assertEqual(self.calls[2], 3, "2페이지를 세 번 쳤어야 한다")
        self.assertEqual([k for k in reject if "페이지 조회 실패" in k], [],
                         "회복된 페이지를 실패로 세면 안 된다")
        self.assertTrue(self.slept, "재시도 사이에 물러서지 않았다")

    def test_first_page_is_retried_too(self):
        """★첫 장도 재시도 대상이다 — 처음엔 2페이지부터만 걸었다가 바로 다음 실행에서
        **첫 장이 500 으로 죽어 런 전체가 중단**됐다(pages 를 못 얻으니 진행 불가).

        실패는 페이지 번호를 가리지 않는다 — 부하성이기 때문이다. 한 곳(fetch_page)으로
        모아 모든 호출이 같은 보호를 받게 했고, 이 검사가 그 사실을 고정한다."""
        self._stub(2, {1: [_doc("doc1")], 2: [_doc("doc2")]}, fail_times={1: 2})
        docs, reject = fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                             log=lambda m: None)
        self.assertEqual(len(docs), 2, "첫 장 재시도로 런이 살아남지 못했다")
        self.assertEqual(self.calls[1], 3)

    def test_first_page_permanent_failure_writes_nothing(self):
        """첫 장이 끝내 안 되면 예외를 올려 **아무것도 쓰지 않는다**.

        빈 정본을 커밋하면 다음 렌더가 문서 페이지 수천 장을 지운다 — 0건 가드와 같은
        취지이고, 여기서는 그 앞단에서 막는다."""
        self._stub(2, {1: [_doc("doc1")], 2: [_doc("doc2")]}, fail_pages={1})
        with self.assertRaises(RuntimeError):
            fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                  log=lambda m: None)
        self.assertEqual(self.calls[1], fdr.PAGE_ATTEMPTS)

    def test_permanent_page_failure_aborts_after_retries(self):
        """★재시도 뒤에도 한 장이 실패하면 스냅샷을 확정하지 않는다.

        11-07 사례: 1/62 장 실패(1.6%)는 축소 게이트(10%)를 통과해 불완전한 스냅샷이
        PR 이 됐다. 실패율이 낮아도 부분 스냅샷은 만들지 않는다."""
        self._stub(6, {p: [_doc(f"doc{p}")] for p in range(1, 7)}, fail_pages={2})
        with self.assertRaises(SystemExit) as cm:
            fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                  log=lambda m: None)
        self.assertIn("불완전", str(cm.exception))
        self.assertEqual(self.calls[2],
                         fdr.PAGE_ATTEMPTS * (1 + len(fdr.DEFERRED_RETRY_COOLDOWNS_SEC)))

    def test_page_failing_past_immediate_retries_recovers_in_deferred_round(self):
        """★즉시 재시도를 다 써도 바로 포기하지 않는다 — 끝에 식힌 뒤 다시 친다.

        [2026-11-15] 52/69 장이 즉시 재시도 4회(3분 남짓) 내내 500 이라 런 전체가 중단됐고,
        나머지 68장은 멀쩡했다. DB 가 바쁜 구간을 지나가게 쉰 뒤 다시 치면 회복된다.
        회복된 장은 실패로 세지 않고, 쉬는 시간이 실제로 들어갔는지도 본다."""
        self._stub(3, {p: [_doc(f"doc{p}")] for p in range(1, 4)},
                   fail_times={2: fdr.PAGE_ATTEMPTS + 1})
        logs = []
        docs, reject = fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                             log=logs.append)
        self.assertEqual(len(docs), 3, "미뤘다 회복한 페이지의 문서가 빠졌다")
        self.assertEqual([k for k in reject if "페이지 조회 실패" in k], [])
        self.assertIn(fdr.DEFERRED_RETRY_COOLDOWNS_SEC[0], self.slept, "식히는 시간 없이 다시 쳤다")
        self.assertTrue(any("재조회 성공" in m for m in logs), "회복이 로그에 남지 않았다")
        self.assertEqual([d["document_id"] for d in docs], sorted(d["document_id"] for d in docs))

    def test_zero_documents_aborts(self):
        """RPC 장애를 '문서가 없다'로 커밋하면 다음 렌더가 페이지 수천 장을 지운다.

        [2026-08-27] 두께 미달로는 0건을 만들 수 없다 — 그 소스가 통째로 지워지는
        상황이면 면제되기 때문이다. 그래서 두께와 무관한 사유(국문 본문 0건)로 0건을
        만든다. 가드가 재는 것은 그대로다."""
        self._stub(1, {1: [_doc(n=0)]})
        with self.assertRaises(SystemExit):
            fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                  log=lambda m: None)

    def test_majority_exemption_aborts(self):
        """면제가 과반이면 소스 성질이 아니라 상류 데이터 모양이 바뀐 것이다.

        이 안전장치가 없으면, 상류가 findings 배열을 잘라 보낼 때 모든 소스가 얇아져
        전량 면제되고 두께 게이트가 사라진 스냅샷이 조용히 커밋된다(주간 축소 게이트는
        **증가**를 못 잡는다)."""
        reject = collections.Counter()
        docs = ([{"agency": "A", "findings": [0]}] * 3
                + [{"agency": "B", "findings": [0]}] * 3
                + [{"agency": "C", "findings": [0] * 5}] * 3)
        with self.assertRaises(SystemExit):
            fdr.apply_thickness_gate(docs, min_findings=3, reject=reject)

    # ── [12-23] 이미 실린 문서 유지 ──────────────────────────────────────────
    # 겹친 지적을 정리하자 3건이던 경고서한 6통이 1~2건이 됐고, 두께 게이트가 라이브 200 인
    # 문서 페이지(11-23호에 실린 LGM Pharma 포함)를 지웠다(#2469). 임계는 새 문서에만 건다.
    def _gate(self, docs, prev=None):
        reject, held = collections.Counter(), []
        kept = fdr.apply_thickness_gate(docs, min_findings=3, reject=reject,
                                        previously_paged=prev, retained=held)
        return [d["document_id"] for d in kept], held, reject

    def test_published_document_below_floor_is_kept_and_counted(self):
        docs = [_doc(f"d{i}", n=5) for i in range(40)] + [_doc("old", n=1)]
        kept, held, reject = self._gate(docs, prev={"old", "d0"})
        self.assertIn("old", kept)
        self.assertEqual(held, ["old"])
        self.assertEqual(reject["국문 지적 3건 미만"], 0)

    def test_new_document_below_floor_is_still_excluded(self):
        """새 문서 기준(3건)은 그대로다 — 얇은 페이지가 늘지 않는다."""
        docs = [_doc(f"d{i}", n=5) for i in range(40)] + [_doc("new", n=2)]
        kept, held, reject = self._gate(docs, prev={"d0"})
        self.assertNotIn("new", kept)
        self.assertEqual(held, [])
        self.assertEqual(reject["국문 지적 3건 미만"], 1)

    def test_without_previous_snapshot_rule_is_unchanged(self):
        docs = [_doc(f"d{i}", n=5) for i in range(40)] + [_doc("old", n=1)]
        kept, held, _ = self._gate(docs, prev=None)
        self.assertNotIn("old", kept)
        self.assertEqual(held, [])

    def test_published_document_with_zero_findings_is_dropped(self):
        """지적이 0건이 된 문서만 빠진다(document_view 의 절대 조건)."""
        self._stub(1, {1: [_doc(f"d{i}", n=5) for i in range(40)] + [_doc("gone", n=0)]})
        held: list = []
        docs, reject = fdr.collect_documents("u", "k", min_findings=3, page_size=100,
                                             log=lambda m: None,
                                             previously_paged={"gone"}, retained=held)
        self.assertNotIn("gone", [d["document_id"] for d in docs])
        self.assertEqual(held, [])
        self.assertEqual(reject["국문 지적 0건"], 1)

    def test_retained_documents_do_not_break_firm_record_parity(self):
        """유지된 문서는 페이지 문서다 — 업체 기록과 겹치지도 빠지지도 않는다."""
        docs_in = [_doc(f"d{i}", n=5, firm_key="acme") for i in range(40)] + [
            _doc("old", n=1, firm_key="acme"), _doc("new", n=1, firm_key="acme")]
        def fake(base_url, anon_key, payload, timeout=120):
            return {"pages": 1, "documents": docs_in, "totals": {"documents": len(docs_in)}}
        fdr.post_search = fake
        rec: dict = {}
        held: list = []
        docs, _ = fdr.collect_documents("u", "k", min_findings=3, page_size=100,
                                        log=lambda m: None, firm_records=rec,
                                        previously_paged={"old"}, retained=held)
        paged = {d["document_id"] for d in docs}
        light = {r["document_id"] for r in rec["rows"]}
        self.assertIn("old", paged)
        self.assertNotIn("old", light)
        self.assertIn("new", light)
        self.assertEqual(held, ["old"])

    def test_exemption_peak_is_unchanged_by_retention(self):
        """면제 판정(peak)은 유지와 무관하게 같은 값이다 — 유지가 면제를 만들지 않는다."""
        docs = ([_doc(f"a{i}", n=5) for i in range(40)]
                + [_doc("w1", n=1, agency="WL")] + [_doc("w2", n=4, agency="WL")])
        kept, held, _ = self._gate(docs, prev={"w1"})
        self.assertIn("w1", kept)
        self.assertEqual(held, ["w1"])   # WL 은 면제가 아니라 유지로 남는다
        kept, held, _ = self._gate(docs, prev=None)
        self.assertNotIn("w1", kept)

    def test_mass_retention_aborts(self):
        """유지가 상한을 넘으면 문서가 얇아진 게 아니라 상류 모양이 바뀐 것이다."""
        docs = [_doc(f"d{i}", n=5) for i in range(10)] + [_doc(f"t{i}", n=1) for i in range(5)]
        with self.assertRaises(SystemExit):
            self._gate(docs, prev={f"t{i}" for i in range(5)})

    def test_previously_paged_ids_reads_committed_snapshot(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        f = tmp / "docs.json"
        logs: list = []
        self.assertEqual(fdr.previously_paged_ids(f, logs.append), set())   # 없으면 경고 + 빈 집합
        self.assertTrue(logs and "::warning::" in logs[0])
        f.write_text(json.dumps({"documents": [{"document_id": "a"}, {"document_id": "b"}]}),
                     encoding="utf-8")
        self.assertEqual(fdr.previously_paged_ids(f), {"a", "b"})

    def test_broken_or_empty_previous_snapshot_stops(self):
        """직전 정본이 깨졌거나 비었으면 멈춘다 — 이미 실린 얇은 문서가 조용히 빠지지 않게."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        f = tmp / "docs.json"
        for bad in ("{broken", json.dumps({"documents": []}), json.dumps([1, 2])):
            f.write_text(bad, encoding="utf-8")
            with self.assertRaises(SystemExit, msg=bad):
                fdr.previously_paged_ids(f)

    def test_retention_survives_consecutive_refreshes(self):
        """갱신을 두 번 이어 돌려도 유지된 문서는 남는다 — 첫 갱신이 쓴 정본이 둘째의 '직전 정본'이다."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        out = tmp / "findings_docs.json"
        # 직전 정본: 'old' 는 지적 3건으로 실려 있었다.
        out.write_text(json.dumps({"documents": [{"document_id": "old"}]
                                   + [{"document_id": f"d{i}"} for i in range(40)]}),
                       encoding="utf-8")
        live = [_doc(f"d{i}", n=5) for i in range(40)] + [_doc("old", n=1), _doc("new", n=1)]
        fdr.post_search = lambda *a, **k: {"pages": 1, "documents": live}
        args = ["--supabase-url", "https://x.supabase.co", "--supabase-anon-key", "k",
                "--out", str(out), "--skip-similar", "--skip-clauses", "--skip-gmp-cert",
                "--skip-detail-en", "--skip-order", "--skip-ncr"]
        with mock.patch.object(fdr, "enrich_mfds_attendees", return_value=0), \
                mock.patch("sys.stdout", io.StringIO()):
            for run in (1, 2):
                self.assertEqual(fdr.main(args), 0)
                data = json.loads(out.read_text(encoding="utf-8"))
                ids = [d["document_id"] for d in data["documents"]]
                self.assertIn("old", ids, f"{run}회차에 유지 문서가 빠졌다")
                self.assertNotIn("new", ids, f"{run}회차에 새 얇은 문서가 실렸다")
                self.assertEqual(data["retained_below_floor"], ["old"])
                self.assertEqual(data["totals"]["retained_below_floor"], 1)
            # 지적이 0건이 되면 그때 빠진다.
            live[-2] = _doc("old", n=0)
            self.assertEqual(fdr.main(args), 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertNotIn("old", [d["document_id"] for d in data["documents"]])
            self.assertEqual(data["retained_below_floor"], [])

    def test_sorted_by_document_id_for_small_diffs(self):
        self._stub(1, {1: [_doc("zzz"), _doc("aaa"), _doc("mmm")]})
        docs, _ = fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                        log=lambda m: None)
        self.assertEqual([d["document_id"] for d in docs], ["aaa", "mmm", "zzz"])

    def test_main_nonzero_and_writes_nothing_on_page_failure(self):
        """재시도 후에도 실패 -> rc 비0, 파일 없음(워크플로가 실패해 이슈로 알린다)."""
        self._stub(6, {p: [_doc(f"doc{p}")] for p in range(1, 7)}, fail_pages={2})
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "docs.json"
            with self.assertRaises(SystemExit) as cm:
                fdr.main(["--supabase-url", "https://x.supabase.co",
                          "--supabase-anon-key", "k", "--out", str(out)])
            self.assertNotEqual(cm.exception.code, 0)
            self.assertFalse(out.exists(), "불완전 스냅샷이 파일로 남았다")

    def test_too_many_page_failures_aborts(self):
        self._stub(4, {p: [_doc(f"doc{p}")] for p in range(1, 5)},
                   fail_pages={2, 3, 4})
        with self.assertRaises(SystemExit):
            fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                  log=lambda m: None)


class SnapshotDriftTest(unittest.TestCase):
    """[12-24] 읽는 사이 DB 가 바뀌어 날짜순 페이지 경계가 밀릴 때.

    12-24 08:13 실행이 같은 시각의 수집(Daily)과 겹쳐 3건을 두 번씩 담았다(3,827 = 실제 3,824).
    `seen` 이 집합이라 총계 대조는 통과했고, graph_export 의 노드 id 중복이 렌더 시험에서 잡았다.
    여기서는 가짜 DB 를 페이지를 내주는 도중에 바꾼다."""

    def setUp(self):
        self._real = fdr.post_search
        self._real_sleep = fdr.time.sleep
        self.slept = []
        fdr.time.sleep = self.slept.append

    def tearDown(self):
        fdr.post_search = self._real
        fdr.time.sleep = self._real_sleep

    def _db(self, docs, per, mutate_after=None, mutate=None, times=1):
        """docs = 날짜 내림차순 목록. mutate_after 장을 내준 직후 mutate(docs) — times 번의 읽기까지."""
        state = {"docs": list(docs), "reads": 0, "served": 0}
        self.state = state

        def fake(base_url, anon_key, payload, timeout=120):
            page = payload["p_page"]
            if page == 1:
                state["served"] = 0
            cur = state["docs"]
            n = len(cur)
            resp = {"pages": max(1, -(-n // per)), "totals": {"documents": n},
                    "documents": [dict(d) for d in cur[(page - 1) * per: page * per]]}
            state["served"] += 1
            if (mutate and page == mutate_after and state["reads"] < times):
                state["reads"] += 1
                mutate(cur)
            return resp
        fdr.post_search = fake

    def _docs(self, n):
        return [_doc(f"d{i:02d}", n=3, published_date=f"2026-01-{30 - i:02d}") for i in range(n)]

    def test_insert_mid_read_rereads_and_keeps_each_document_once(self):
        """새 문서가 들어와 뒤 장이 밀리면 경계 문서가 두 번 온다 → 처음부터 다시 읽고, 결과엔 한 번씩."""
        base = self._docs(9)
        new = _doc("new", n=3, published_date="2026-02-01")
        self._db(base, 3, mutate_after=1, mutate=lambda cur: cur.insert(0, new))
        logs = []
        rec: dict = {}
        docs, reject = fdr.collect_documents("u", "k", min_findings=3, page_size=3,
                                             log=logs.append, firm_records=rec)
        ids = [d["document_id"] for d in docs]
        self.assertEqual(len(ids), len(set(ids)), "같은 문서가 두 번 담겼다")
        self.assertEqual(sorted(ids), sorted(["new"] + [d["document_id"] for d in base]),
                         "다시 읽은 스냅샷이 새 문서를 포함한 현재 상태가 아니다")
        self.assertTrue(any("두 번 옴" in m for m in logs), logs)
        self.assertIn(fdr.SNAPSHOT_REREAD_COOLDOWNS_SEC[0], self.slept)

    def test_hidden_mid_read_skip_is_caught_and_reread(self):
        """읽는 도중 문서가 숨겨지면 뒤 장이 당겨져 경계 문서 하나를 건너뛴다 — 총계 대조로 잡고 다시 읽는다."""
        base = self._docs(9)
        self._db(base, 3, mutate_after=1, mutate=lambda cur: cur.pop(0))
        logs = []
        docs, _ = fdr.collect_documents("u", "k", min_findings=3, page_size=3,
                                        log=logs.append, firm_records={})
        self.assertEqual(sorted(d["document_id"] for d in docs),
                         [d["document_id"] for d in base[1:]],
                         "건너뛴 문서가 빠졌거나 숨긴 문서가 남았다")
        self.assertTrue(any("총계가 읽는 사이" in m or "≠ 공개 문서" in m for m in logs), logs)

    def test_hide_without_reread_would_lose_a_document(self):
        """(위 시험의 전제 고정) 다시 읽기가 없으면 숨김 한 번에 숨기지 않은 문서 하나가 빠진다."""
        base = self._docs(9)
        self._db(base, 3, mutate_after=1, mutate=lambda cur: cur.pop(0))
        snap = fdr.read_snapshot("u", "k", page_size=3, log=lambda m: None)
        lost = {d["document_id"] for d in base[1:]} - set(snap["raw"])
        self.assertEqual(len(lost), 1, "가짜 DB 가 경계 밀림을 재현하지 못했다")
        self.assertIsNotNone(fdr.snapshot_drift(snap))

    def test_drift_that_never_settles_writes_nothing(self):
        """다시 읽어도 계속 바뀌면 멈춘다 — 두 시점이 섞인 스냅샷은 확정하지 않는다."""
        base = self._docs(9)
        counter = iter(range(100))
        self._db(base, 3, mutate_after=1,
                 mutate=lambda cur: cur.insert(0, _doc(f"new{next(counter)}", n=3,
                                                       published_date="2026-02-01")),
                 times=99)
        with self.assertRaises(SystemExit) as cm:
            fdr.collect_documents("u", "k", min_findings=3, page_size=3,
                                  log=lambda m: None, firm_records={})
        self.assertIn("안정되지 않음", str(cm.exception))

    def test_duplicate_is_counted_once_in_rejects_and_firm_records(self):
        """겹쳐 온 문서는 사유 집계·업체 기록에서도 한 번만 센다(얇은 문서·업체 기록 쪽)."""
        thin = _doc("thin", n=1, firm_key="acme", source="FDA Warning Letter")
        nofirm = _doc("nofirm", n=3, firm_name="")
        thick = [_doc(f"t{i}", n=3, firm_key="acme") for i in range(3)]
        # 첫 읽기: 경계가 밀려 thin 이 1·2장에 다 나오고 마지막 문서가 3장으로 넘어간다(읽지 않은 장).
        # 다시 읽기: 정상. 결과는 한 번씩만 센 것이어야 한다.
        shifted = {1: thick[:2] + [thin], 2: [thin, nofirm, thick[2]]}
        settled = {1: thick[:2] + [thin], 2: [nofirm, thick[2]]}
        reads = {"n": 0}
        def fake(base_url, anon_key, payload, timeout=120):
            page = payload["p_page"]
            src = shifted if reads["n"] < 2 else settled   # 첫 읽기(1장·2장·끝 확인) 뒤부터 정상
            reads["n"] += 1
            return {"pages": 2, "totals": {"documents": 5}, "documents": [dict(d) for d in src[page]]}
        fdr.post_search = fake
        rec: dict = {}
        logs = []
        docs, reject = fdr.collect_documents("u", "k", min_findings=3, page_size=3,
                                             log=logs.append, firm_records=rec)
        ids = [d["document_id"] for d in docs]
        self.assertEqual(ids, ["t0", "t1", "t2"])
        self.assertEqual([r["document_id"] for r in rec["rows"]], ["thin"])
        self.assertEqual(dict(reject), {"국문 지적 3건 미만": 1, "업체명 없음(숫자뿐이거나 빈 값)": 1}, reject)
        self.assertTrue(any("두 번 옴" in m for m in logs), logs)

    def test_duplicate_that_persists_writes_nothing(self):
        """겹침이 다시 읽어도 그대로면(같은 문서가 늘 두 장에 나온다) 멈춘다 — 건수가 맞지 않는 스냅샷이다."""
        pages = {1: [_doc("a", n=3), _doc("b", n=3)], 2: [_doc("b", n=3)]}
        fdr.post_search = lambda u, k, payload, timeout=120: {
            "pages": 2, "totals": {"documents": 3}, "documents": pages[payload["p_page"]]}
        with self.assertRaises(SystemExit) as cm:
            fdr.collect_documents("u", "k", min_findings=3, page_size=2, log=lambda m: None)
        self.assertIn("두 번 옴", str(cm.exception))

    def test_later_read_wins_when_content_differs(self):
        """같은 id 의 내용이 다르면 나중에 읽은 쪽(더 늦은 DB 상태)을 남긴다."""
        a = _doc("x", n=3); b = _doc("x", n=4)
        pages = {1: [a, _doc("y", n=3)], 2: [b]}
        fdr.post_search = lambda u, k, payload, timeout=120: {"pages": 2, "documents": pages[payload["p_page"]]}
        snap = fdr.read_snapshot("u", "k", page_size=2, log=lambda m: None)
        self.assertEqual(len(snap["raw"]["x"]["findings"]), 4)
        self.assertEqual(snap["dup"], {"n": 1, "differ": 1, "ids": ["x"]})

    def test_moved_list_is_caught_without_firm_records_too(self):
        """(해밀턴 4cba39ec 시험 이식) 업체 기록을 넘기지 않아도 밀림을 잡는다 — 판정이 업체 기록 대조에 기대지 않는다."""
        base = self._docs(9)
        self._db(base, 3, mutate_after=1,
                 mutate=lambda cur: cur.insert(0, _doc("new", n=3, published_date="2026-02-01")))
        docs, _ = fdr.collect_documents("u", "k", min_findings=3, page_size=3, log=lambda m: None)
        self.assertEqual(len(docs), 10)
        self.assertEqual(len({d["document_id"] for d in docs}), 10)

    def test_retained_is_not_counted_twice_after_a_second_read(self):
        """(해밀턴 4cba39ec 시험 이식) 버린 첫 읽기의 '이미 실린 문서 유지' 명단이 결과에 섞이지 않는다."""
        state = {"starts": 0}
        big = [_doc(f"big{i}", n=3) for i in range(30)]
        thin = _doc("thin", n=1)
        def fake(base_url, anon_key, payload, timeout=120):
            state["starts"] += 1
            # 첫 읽기(첫 장 + 끝 확인)는 총계가 어긋난다 → 버려지고 다시 읽는다.
            total = 32 if state["starts"] <= 2 else 31
            return {"pages": 1, "totals": {"documents": total}, "documents": big + [thin]}
        fdr.post_search = fake
        held: list = []
        fdr.collect_documents("u", "k", min_findings=3, page_size=100, log=lambda m: None,
                              firm_records={}, previously_paged={"thin"}, retained=held)
        self.assertGreater(state["starts"], 2, "다시 읽지 않았다")
        self.assertEqual(held, ["thin"])

    def test_stable_read_is_read_once(self):
        """바뀌지 않으면 다시 읽지 않는다 — 끝에 총계 확인용 첫 장 한 번만 더 친다."""
        self._db(self._docs(9), 3)
        calls = collections.Counter()
        inner = fdr.post_search
        def counting(u, k, payload, timeout=120):
            calls[payload["p_page"]] += 1
            return inner(u, k, payload, timeout)
        fdr.post_search = counting
        docs, _ = fdr.collect_documents("u", "k", min_findings=3, page_size=3,
                                        log=lambda m: None, firm_records={})
        self.assertEqual(len(docs), 9)
        self.assertEqual(dict(calls), {1: 2, 2: 1, 3: 1})
        self.assertNotIn(fdr.SNAPSHOT_REREAD_COOLDOWNS_SEC[0], self.slept)


class CommittedDataTest(unittest.TestCase):
    """커밋된 정본이 게이트를 실제로 지키는지 — 손으로 고친 데이터가 섞이면 잡힌다."""

    @classmethod
    def setUpClass(cls):
        path = ROOT / "web" / "data" / "findings_docs.json"
        if not path.exists():
            raise unittest.SkipTest("findings_docs.json 미존재")
        cls.data = json.loads(path.read_text(encoding="utf-8"))

    def test_schema_and_totals(self):
        self.assertEqual(self.data["schema_version"], fdr.SCHEMA_VERSION)
        self.assertEqual(self.data["totals"]["documents"], len(self.data["documents"]))
        self.assertEqual(self.data["totals"]["findings"],
                         sum(len(d["findings"]) for d in self.data["documents"]))

    def test_every_document_meets_the_gates(self):
        floor = self.data["min_findings"]
        # [2026-08-27] 임계가 통째로 지우는 소스는 면제된다 — 그 소스는 최대 지적 수가
        # 임계 미만이라는 사실 자체가 면제 근거다(파일 상단 docstring). 여기서도 같은
        # 규칙으로 판정한다: 손열거를 두면 새 소스가 들어올 때 이 가드가 먼저 낡는다.
        peak = collections.Counter()
        for d in self.data["documents"]:
            peak[d["agency"]] = max(peak[d["agency"]], len(d["findings"]))
        exempt = {a for a, mx in peak.items() if mx < floor}
        self.assertLess(len(exempt) * 2, len(peak),
                        f"면제가 과반이다({exempt}) — 데이터 모양이 바뀌었을 수 있다")
        # [12-23] 임계 아래인데도 실린 문서는 정본이 이름을 댄 것뿐이다(이미 공개돼 있어 남긴 문서,
        # apply_thickness_gate). 명단에 없는 얇은 문서는 종전대로 실패하고, 명단의 문서는 정말
        # 임계 아래·1건 이상이어야 하며, 명단 크기는 스크립트 상한을 넘지 못한다.
        held = set(self.data.get("retained_below_floor") or [])
        self.assertEqual(len(held), (self.data["totals"].get("retained_below_floor") or 0))
        self.assertLessEqual(len(held), len(self.data["documents"]) * fdr.RETAINED_MAX_FRACTION)
        by_id = {d["document_id"]: d for d in self.data["documents"]}
        for did in held:
            self.assertIn(did, by_id, f"유지 명단의 문서가 정본에 없다: {did}")
            self.assertTrue(1 <= len(by_id[did]["findings"]) < floor, did)
        for d in self.data["documents"]:
            self.assertFalse(d["firm_name"].strip().isdigit(),
                             f'업체명이 숫자뿐: {d["slug"]}')
            self.assertRegex(d["slug"], r"^[A-Za-z0-9._-]{1,120}$")
            self.assertRegex(d["published_date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertTrue(d["evidence_url"].startswith(("http://", "https://")))
            if d["agency"] not in exempt and d["document_id"] not in held:
                self.assertGreaterEqual(len(d["findings"]), floor, d["slug"])
            self.assertTrue(d["firm_name"].strip(), d["slug"])

    def test_slugs_unique_and_sorted(self):
        slugs = [d["slug"] for d in self.data["documents"]]
        self.assertEqual(len(slugs), len(set(slugs)), "문서 슬러그 중복")
        self.assertEqual(slugs, sorted(slugs), "정렬이 흐트러지면 주간 diff 가 전 파일이 된다")

    def test_exclusions_are_recorded(self):
        """제외를 침묵시키지 않는다 — 사유별 건수가 남아 있어야 한다."""
        self.assertTrue(self.data["excluded"], "제외 기록이 비어 있다")
        for ex in self.data["excluded"]:
            self.assertTrue(ex["reason"].strip())
            self.assertGreater(ex["documents"], 0)

    # ★상류(수집·번역 단계)에 남아 있는 480자 절단의 잔존분 기준선.
    #
    # 이 스크립트는 본문을 자르지 않는다(위 test_text_is_verbatim 이 그것을 고정한다).
    # 그런데 커밋 데이터에는 말줄임표로 끝나는 본문이 1,337건 있고, 전수 확인 결과 **전부
    # FDA 경고서한**이며 영문 원문 길이가 470~485자에 몰려 문장 중간에서 끊긴다 — 즉
    # `grm-wl-fragment-truncation`(#653)에서 고친 그 결함의 **소급되지 않은 잔존분**이다
    # (#653 은 소급을 26건에만 적용했다). 483 은 10,162건 중 4건뿐이라 사실상 깨끗하다.
    #
    # 여기서 0 을 요구하면 이 PR 이 남의 결함에 발목 잡히고, 검사를 지우면 그 결함이 다시
    # 조용해진다. 그래서 **기준선으로 고정해 표면화**한다 — 늘면 실패하고, 상류가 고쳐지면
    # 이 숫자를 내리라고 알려준다.
    # [2026-08-27] 1337 → 1338. EU·영국 GMP 비준수 86건이 면제로 편입되며 1건 늘었다
    # (모집단 정의가 넓어진 만큼의 정직한 증가 — 상류 절단 자체는 그대로다).
    # [2026-09-03] 1338 → 1340. 이번 갱신에 문서 4건·지적 16건이 새로 들어왔고 그 중
    # 2건이 절단본이다(finding-6701ef9d…·finding-b9a60f9a…, 둘 다 FDA 경고서한
    # 2026-09-01). **기존 건이 새로 잘린 것은 아니다** — 사라진 절단 0건, 순증 2건뿐.
    # 우리 상한에 걸린 것도 아니다: 절단 군집은 473~480 자(알려진 경고서한 480 절단,
    # #653)인데 이 둘은 5,985·5,551 자로 군집 밖이고, 1,000 자 넘는 절단은 2021-08-17
    # 부터 있어 온 18 건짜리 기존 계열이다(전부 경고서한 한 소스). 원문(finding_text)
    # 자체가 말줄임표로 끝나므로 번역층 결함도 아니다.
    # [2026-10-20] 1340 → 1354. 09-03 이후 주간 갱신이 문서를 더하며 14건 순증했고(사라진 절단 0건)
    # 전부 FDA 경고서한이다(483 12건은 불변). 기존 건이 새로 잘린 것이 아니라 모집단이 늘어난
    # 몫이다. 기준선이 09-03 에 멈춰 있어 10-20 갱신 후보(#1181)가 이 가드에서 1354 > 1340 으로 막혔다.
    # [2026-10-26] 1354 → 1288, 세는 대상을 바꿨다. 말줄임표는 결함의 대리 지표일 뿐이다 —
    # 경고서한 표시 상한(findings_extractors._WL_BLOCK_CHAR_CAP = 6000, 문장 경계 절단)도
    # 설계대로 "…" 를 붙인다. 09-03 이후 순증분(1338→1361)은 전부 그쪽이었다(원문 4,504~5,986자,
    # 10-20 경고서한 3통의 7건 등). 그래서 매주 신규 경고서한이 늘 때마다 이 가드가 주간 갱신을
    # 막았고(#1085·#1127·#1149·#1169·#1198 미머지), 손으로 기준선을 올리는 일이 반복됐다.
    # 이제 원문 길이 ≤485 자(480 절단 군집 473~485 + 그 아래 짧은 꼬리)만 센다 — 10-26 실측
    # 1,288건, 10-20 대비 증감 0, 08-05 이후 발행분은 1건뿐. 480 상한이 되살아나면 이 숫자가 다시 는다.
    BASELINE_UPSTREAM_TRUNCATED = 1288
    LEGACY_CAP_MAX_ORIG_CHARS = 485

    def test_upstream_truncation_does_not_grow(self):
        bad = [f["finding_id"] for d in self.data["documents"] for f in d["findings"]
               if f["text_ko"].rstrip().endswith(("…", "..."))
               and len(f["text_orig"]) <= self.LEGACY_CAP_MAX_ORIG_CHARS]
        self.assertLessEqual(
            len(bad), self.BASELINE_UPSTREAM_TRUNCATED,
            f"상류 절단이 늘었다({len(bad)} > {self.BASELINE_UPSTREAM_TRUNCATED}): {bad[:5]}")
        if len(bad) < self.BASELINE_UPSTREAM_TRUNCATED:
            print(f"\n[NOTICE] 상류 절단 {len(bad)}건 — 기준선"
                  f"({self.BASELINE_UPSTREAM_TRUNCATED})을 내리세요.")


class NarrowConsoleEncodingTest(unittest.TestCase):
    """요약 출력이 죽어도 수천 건을 긁은 산출물을 잃지 않는다.

    findings_facets_refresh.py 와 같은 계열의 결함(제외 요약의 em-dash + 뒤에 오는
    파일 쓰기)이 이 파일에도 그대로 있었다. 형제 스크립트는 함께 고치고 함께 잠근다.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.out = Path(self.tmp) / "sub" / "findings_docs.json"
        # 제외 사유에 em-dash 가 붙어 나가는 경로를 그대로 태운다.
        self.enterContext(mock.patch.object(
            fdr, "collect_documents", return_value=([_doc(n=3)], Counter({"발행일 없음": 2}))))
        self.enterContext(mock.patch.object(fdr, "fetch_similar_edges", return_value=[]))
        self.enterContext(mock.patch.object(fdr, "fetch_clause_edges", return_value=[]))
        self.enterContext(mock.patch.object(fdr, "fetch_gmp_certs", return_value=[{"firm_key": "acme"}]))
        self.enterContext(mock.patch.object(fdr, "fetch_gmp_new_firms", return_value=[]))
        self.enterContext(mock.patch.object(fdr, "fetch_details_en", return_value={"f1": "Detail."}))
        self.enterContext(mock.patch.object(fdr, "fetch_ncr_documents", return_value=[]))
        self.enterContext(mock.patch.object(fdr, "fetch_raw_ids", return_value={"x": "r"}))

    def _run(self, stream, extra=()):
        real = sys.stdout
        sys.stdout = stream
        try:
            return fdr.main(["--supabase-url", "https://x.supabase.co",
                             "--supabase-anon-key", "k", "--out", str(self.out),
                             "--similar-out", str(self.out.with_name("similar.json")),
                             "--clauses-out", str(self.out.with_name("clauses.json")),
                             "--gmp-cert-out", str(self.out.with_name("gmp_certs.json")),
                             "--detail-en-out", str(self.out.with_name("detail_en.json")),
                             "--ncr-out", str(self.out.with_name("ncr.json")),
                             "--order-out", str(self.out.with_name("order.json")),
                             *extra])
        finally:
            sys.stdout = real

    def test_summary_survives_cp949_stdout_and_file_is_written(self):
        buf = io.BytesIO()
        rc = self._run(io.TextIOWrapper(buf, encoding="cp949", errors="strict"))
        self.assertEqual(rc, 0)
        self.assertTrue(self.out.exists(), "요약 출력이 죽어 산출물이 유실됐다")

    def test_file_is_written_before_the_summary_log(self):
        class Exploding(io.StringIO):
            def write(self, s):                      # noqa: D102
                if "제외" in s:
                    raise RuntimeError("요약 출력 실패")
                return super().write(s)

        with self.assertRaises(RuntimeError):
            self._run(Exploding())
        self.assertTrue(self.out.exists(),
                        "요약이 죽자 산출물이 함께 사라졌다 — 쓰기가 로그보다 뒤에 있다")

    def test_dry_run_still_writes_nothing(self):
        rc = self._run(io.StringIO(), extra=["--dry-run"])
        self.assertEqual(rc, 0)
        self.assertFalse(self.out.exists(), "dry-run 인데 파일을 썼다")


if __name__ == "__main__":                                       # pragma: no cover
    unittest.main()


class FirmRecordsTest(unittest.TestCase):
    """[업체 축 2026-12-16 게이트] 업체 페이지가 그 업체의 **공개 문서 전부**를 싣는가 — DB 숫자와 대조.

    findings_search 가 말한 공개 문서 수(totals.documents) = 받은 문서 수 = 개별 페이지 문서 +
    업체 기록 행. 어긋나면 아무것도 쓰지 않는다(업체 이력이 다시 조용히 가벼워지는 것을 막는다)."""

    def setUp(self):
        self._real = fdr.post_search
        self._real_sleep = fdr.time.sleep
        fdr.time.sleep = lambda s: None

    def tearDown(self):
        fdr.post_search = self._real
        fdr.time.sleep = self._real_sleep

    def _stub(self, docs, reported):
        def fake(base_url, anon_key, payload, timeout=120):
            return {"pages": 1, "totals": {"documents": reported}, "documents": docs}
        fdr.post_search = fake

    def _docs(self):
        return [
            _doc("thick", n=3, firm_key="acme"),
            _doc("thin1", n=1, firm_key="acme", source="FDA Warning Letter"),
            _doc("recall-1", n=1, firm_key="acme", agency="MFDS", source="MFDS",
                 evidence_url="https://nedrug.mfds.go.kr/x"),
            # 식약처에도 3건짜리 문서가 있어야 두께 면제(소스 최대치 < 임계)가 걸리지 않는다.
            _doc("gmpinspect-1", n=3, firm_key="other", agency="MFDS", source="MFDS",
                 evidence_url="https://nedrug.mfds.go.kr/y"),
        ]

    def test_every_public_document_lands_on_the_firm(self):
        self._stub(self._docs(), 4)
        out: dict = {}
        docs, _ = fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                        log=lambda m: None, firm_records=out)
        self.assertEqual([d["document_id"] for d in docs], ["gmpinspect-1", "thick"])
        self.assertEqual([r["document_id"] for r in out["rows"]], ["recall-1", "thin1"])
        for r in out["rows"]:
            self.assertEqual(r["firm_key"], "acme")
            self.assertTrue(r["evidence_url"].startswith("https://"))
            self.assertEqual(r["n_findings"], 1)
            self.assertTrue(r["gist"])

    def test_reported_total_mismatch_writes_nothing(self):
        self._stub(self._docs(), 5)   # DB 는 5건이라는데 4건만 받았다
        with self.assertRaises(SystemExit):
            fdr.collect_documents("u", "k", min_findings=3, page_size=10,
                                  log=lambda m: None, firm_records={})

    def test_a_dropped_record_fails_the_parity_gate(self):
        """업체 기록에서 문서 하나라도 빠지면 실패한다(뮤테이션: split 이 행을 흘리는 경우)."""
        docs = self._docs()
        records = {d["document_id"]: fdr.firm_record_view(d) for d in docs}
        paged = [{"document_id": "thick"}, {"document_id": "gmpinspect-1"}]
        light = fdr.split_firm_records(records, paged)
        fdr.check_firm_record_parity(4, set(records), records, paged, light)   # 정상
        with self.assertRaises(SystemExit):
            fdr.check_firm_record_parity(4, set(records), records, paged, light[:-1])
        with self.assertRaises(SystemExit):
            fdr.check_firm_record_parity(4, set(records), records, paged,
                                         light + [{"document_id": "thick"}])

    def test_record_needs_firm_date_and_source(self):
        self.assertIsNone(fdr.firm_record_view(_doc("x", n=1)))                     # 업체 키 없음
        self.assertIsNone(fdr.firm_record_view(_doc("x", n=1, firm_key="a", evidence_url="")))
        self.assertIsNone(fdr.firm_record_view(_doc("x", n=1, firm_key="a", published_date="")))
        self.assertIsNotNone(fdr.firm_record_view(_doc("x", n=1, firm_key="a")))
