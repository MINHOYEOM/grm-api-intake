"""식약처 행정처분 글의 개인 이름은 '○○○' 로 나가고, 실사·회수는 읽을 문서의 건수만 알린다(2026-12-29).

이 파일의 이름은 모두 지어낸 것이다. 뮤테이션: findings_extractors·card_scaffold 의 mask_admin_raw 호출, _without_stored_twins 의
행정처분 갈래, _is_plain_word 를 각각 지우면 아래 시험이 깨진다.
"""
from __future__ import annotations

import copy
import inspect
import json
import unittest
from unittest import mock

import card_scaffold
import collect_intake as ci
import findings_extractors as fe
import findings_store
import findings_supabase_append as fsa
import grm_health
import mfds_person_names as m

NAME = "홍길동"
BODY = f"의약품 도매상 대표자 {NAME}은 허가 없이 의약품을 판매함. 이후 {NAME}이 기록을 고침"
MASKED = "의약품 도매상 대표자 ○○○은 허가 없이 의약품을 판매함. 이후 ○○○이 기록을 고침"


def _admin_item(text: str = BODY) -> ci.IntakeItem:
    return ci.IntakeItem(
        source="MFDS", document_id="admin-1", date_iso="2026-12-29", headline="[행정처분] 가나제약",
        official_url="https://www.data.go.kr/data/15058457/openapi.do", type_or_class="admin-action", firm="가나제약", body=text,
        qa_relevance="Likely", osd_relevance="Direct", signal_tier="Tier 2",
        raw_payload={"ADM_DISPS_SEQ": "1", "ENTP_NAME": "가나제약", "ADM_DISPS_NAME": "업무정지 1개월", "EXPOSE_CONT": text,
                     "BEF_APPLY_LAW": "약사법 제47조", "admin_body_full": text + "\n처분명: 업무정지 1개월"})


def _signal(item: ci.IntakeItem) -> dict:
    return findings_store.raw_signal_from_intake_item(item, collected_at="2026-12-29T00:00:00+00:00")


class MaskTextTest(unittest.TestCase):
    def test_name_after_role_and_every_repeat(self) -> None:
        self.assertEqual(m.mask_admin_text(BODY), MASKED)
        for role in ("종사자", "대표이사", "영업사원", "약사", "의사", "제조관리자", "안전관리책임자"):
            self.assertEqual(m.mask_admin_text(f"{role} {NAME}에게 돈을 줌"), f"{role} ○○○에게 돈을 줌")
        self.assertEqual(m.mask_admin_text(f"대표자({NAME})"), "대표자(○○○)")

    def test_plain_words_stay_and_go_to_a_person(self) -> None:
        for text in ("대표자 변경을 신고하지 않음", "종사자 전원이 교육을 받지 않음", "책임자 권한을 나누지 않음", "관리자 선임을 하지 않음",
                     "의사 지시에 따르지 않음"):
            with self.subTest(text=text):
                self.assertEqual(m.mask_admin_text(text), text)
        self.assertTrue(m.needs_review("대표자 변경을 신고하지 않음"))

    def test_ordinary_text_is_untouched_and_not_listed(self) -> None:
        for text in ("제조기록서 및 시험성적서 거짓 작성", "대표자 변경신고를 하지 않음", "종사자 ○○○이 기록을 고침", "", MASKED):
            with self.subTest(text=text):
                self.assertEqual(m.mask_admin_text(text), text)
                self.assertFalse(m.needs_review(text))

    def test_unsure_shapes_are_listed_not_changed(self) -> None:
        for text in ("대표자 홍길", "대표자 남궁가나", "홍길동 씨가 기록을 고침", "홍길동 약사가 조제함", "성명: 홍길동",
                     "종사자 ○○○, 김가나는 기록을 고침"):
            with self.subTest(text=text):
                self.assertEqual(m.mask_admin_text(text), text)
                self.assertTrue(m.needs_review(text))


class WhereItIsUsedTest(unittest.TestCase):
    def test_finding_is_masked_and_raw_is_kept(self) -> None:
        signal = _signal(_admin_item())
        before = copy.deepcopy(signal)
        found = fe.findings_from_raw_signal(signal)
        self.assertEqual([f["finding_text"] for f in found], [MASKED])
        self.assertEqual(signal, before)
        self.assertIn(NAME, signal["raw_json"])

    def test_first_line_path_is_masked_too(self) -> None:
        item = _admin_item()
        item.raw_payload["EXPOSE_CONT"] = ""
        self.assertEqual([f["finding_text"] for f in fe.findings_from_raw_signal(_signal(item))], [MASKED])

    def test_card_and_deep_input_are_masked(self) -> None:
        item = _admin_item()
        row = {"source": "MFDS", "document_id": "admin-1", "type_or_class": "admin-action", "date": "2026-12-29", "firm": "가나제약",
               "headline": item.headline, "evidence_level": "A"}
        card = card_scaffold.build_card_scaffold(row, item.raw_payload)
        self.assertEqual(card.kind, "admin-action")
        out = json.dumps([card.to_dict(), card.to_web_card(None), card.raw], ensure_ascii=False)
        self.assertNotIn(NAME, out)
        self.assertIn("○○○", card.deep_fields()["deep_analysis_input"]["body_full"])
        self.assertIn(NAME, item.raw_payload["EXPOSE_CONT"])

    def test_inspection_and_recall_text_is_not_changed(self) -> None:
        text = f"책임자 {NAME}이 기록을 확인하지 않음"
        item = ci.IntakeItem(source="MFDS", document_id="recall-1", date_iso="2026-12-29", headline="회수", official_url="https://example.com",
                             type_or_class="recall-quality", firm="가나제약", raw_payload={"PRDUCT": "가나정", "ENTRPS": "가나제약", "RTRVL_RESN": text})
        found = fe.findings_from_raw_signal(_signal(item))
        self.assertEqual([f["finding_text"] for f in found], [f"가나정: {text}"])
        self.assertEqual(m.review_document_ids(found), ["recall-1"])


def _health_args() -> dict:
    """켜고 끄는 인자는 모두 끔, 글 인자는 빈 글 — 이 경고만 본다."""
    kw = {n: False if n not in ("event_name", "handoff_error_msg") else ""
          for n, p in inspect.signature(grm_health._evaluate_health).parameters.items() if p.default is inspect.Parameter.empty}
    return {**kw, "stats": ci.CollectionStats(), "active": set()}


class _Resp:
    status_code = 201

    def __init__(self, rows):
        self._rows = rows

    def json(self):
        return self._rows


class AppendTest(unittest.TestCase):
    def setUp(self) -> None:
        m.reset_noted()
        self.addCleanup(m.reset_noted)

    def _append(self, stored_text: str, new_text: str):
        found = fe.findings_from_raw_signal(_signal(_admin_item(new_text)))
        stored = [{"finding_id": "finding-old", "raw_signal_id": found[0]["raw_signal_id"], "finding_text": stored_text}]
        with mock.patch("findings_supabase_backfill._fetch_all_pages", return_value=stored), \
                mock.patch.object(fsa.requests, "post", return_value=_Resp([{"finding_id": "x"}])) as post:
            return fsa._append_findings_batch("https://example.supabase.co", "k", found), post

    def test_same_text_apart_from_the_name_is_not_added_again(self) -> None:
        for stored in (BODY, MASKED):       # 표기가 달라도 같은 글
            with self.subTest(stored=stored == BODY):
                result, post = self._append(stored, BODY)
                post.assert_not_called()
                self.assertEqual(result, (0, 1, False, []))

    def test_different_text_is_added(self) -> None:
        result, post = self._append("기준서를 지키지 않음", BODY)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(result[0], 1)

    def test_public_notice_carries_a_count_only(self) -> None:
        text = f"{NAME} 약사가 조제함"
        with mock.patch.object(fsa, "log") as log:
            self._append("다른 글", text)
        said = " ".join(str(c) for c in log.call_args_list)
        self.assertIn("식약처 문서 1건은 사람이 읽어 봐야 함", said)
        health = grm_health._evaluate_health(**_health_args())
        lines = [w for w in health.warnings if w.code == "mfds-text-needs-reading"]
        self.assertEqual([(w.message, w.detail) for w in lines], [("식약처 문서 1건은 사람이 읽어 봐야 함", "")])
        for public in (said, json.dumps(health.to_dict(), ensure_ascii=False)):
            for word in (NAME, "admin-1", "개인", "이름"):
                self.assertNotIn(word, public)

    def test_nothing_to_read_makes_no_warning(self) -> None:
        self._append("다른 글", BODY)
        self.assertEqual(m.noted_count(), 0)
        self.assertNotIn("mfds-text-needs-reading", [w.code for w in grm_health._evaluate_health(**_health_args()).warnings])


if __name__ == "__main__":
    unittest.main()
