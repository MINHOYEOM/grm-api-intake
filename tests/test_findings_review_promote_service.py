#!/usr/bin/env python3
"""grm-finding-review-promote 검수 자동승격 서비스 테스트.

모든 HTTP 는 목킹한다 — 실 네트워크·실 Supabase 없음. GET 페이지네이션은
findings_supabase_backfill.requests.get 로, PATCH 는 findings_review_promote_service.
requests.patch 로 목킹한다. 순수 판정 계약(승격/유지/opt-in 반려)·멱등(0 계획→0 PATCH)·
경합 안전(matched_zero)·가드·키 비노출을 검증한다.
"""

from __future__ import annotations

import unittest
from unittest import mock

import findings_review_promote_service as svc


_BASE_URL = "https://example.supabase.co"
_SERVICE_KEY = "service-role-secret-token"

# 조항 인용 + 위반 신호 + 충분한 길이 → 승격 대상.
_PROMOTABLE_TEXT = (
    "Your firm failed to establish adequate written procedures for cleaning and "
    "maintenance of equipment as required by the regulation."
)
_LABEL_TEXT = "Use thick amount of the cream on the treatment area."  # 신호 없음, 초단문


def _row(
    finding_id: str,
    text: str,
    cfr_refs,
    source: str = "FDA Warning Letter",
    mfds_refs=None,
) -> dict:
    return {
        "finding_id": finding_id,
        "finding_text": text,
        "cfr_refs": cfr_refs,
        "mfds_refs": [] if mfds_refs is None else mfds_refs,
        "source": source,
        "review_status": "needs_review",
    }


class _FakeGetResponse:
    def __init__(self, status_code: int, payload=None, headers: dict | None = None):
        self.status_code = status_code
        self._payload = [] if payload is None else payload
        self.headers = headers or {}

    def json(self):
        return self._payload


class _FakePatchResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _mock_get_all(rows: list[dict]):
    resp = _FakeGetResponse(
        200, rows, headers={"Content-Range": f"0-{max(len(rows) - 1, 0)}/{len(rows)}"}
    )
    return mock.patch("findings_supabase_backfill.requests.get", return_value=resp)


class ReviewVerdictTest(unittest.TestCase):
    def test_ref_and_signal_and_length_promotes(self):
        row = _row("f-1", _PROMOTABLE_TEXT, ["21 CFR 211.67"])
        self.assertEqual(svc.review_verdict(row, enable_reject=False), "accepted")

    def test_ref_without_signal_is_kept(self):
        # 조항만 있고 위반/조건 신호 없음(순수 조항 나열) → 유지(보수적).
        row = _row("f-2", "See 21 CFR 211.67 and 211.100 for the applicable sections here.", ["21 CFR 211.67"])
        self.assertIsNone(svc.review_verdict(row, enable_reject=False))

    def test_signal_without_ref_is_kept(self):
        # 신호만 있고 조항 없음(환경형 위반) → 유지(사람/LLM 검수 몫).
        row = _row("f-3", "Your aseptic areas had difficult to clean and visibly dirty surfaces present.", [])
        self.assertIsNone(svc.review_verdict(row, enable_reject=False))

    def test_wl_strong_heading_without_cfr_ref_promotes(self):
        row = _row(
            "f-pb",
            "Failure to establish adequate written procedures for cleaning and maintenance of equipment.",
            [],
        )
        self.assertEqual(svc.review_verdict(row, enable_reject=False), "accepted")

    def test_unanchored_wl_failure_without_cfr_ref_is_kept(self):
        row = _row(
            "f-pb-negative",
            "We observed a failure to establish adequate written procedures for cleaning equipment.",
            [],
        )
        self.assertIsNone(svc.review_verdict(row, enable_reject=False))

    def test_mfds_ref_and_korean_signal_promotes(self):
        row = _row(
            "f-pc",
            "\ud3c9\uac00 \uacb0\uacfc: \uc9c0\uc801(\ubcf4\uc644)\uc0ac\ud56d — "
            "\uc81c\uc870\uc2dc\uc124\uacfc \uc791\uc5c5\uc7a5\uc744 \uc801\uc808\ud788 \uad00\ub9ac\ud560 \uac83 "
            "\ubc0f \uad00\ub828 \uc808\ucc28\ub97c \ubcf4\uc644\ud560 \uac83. Supporting inspection detail.",
            [],
            source="MFDS",
            mfds_refs=["mfds-ref"],
        )
        self.assertEqual(svc.review_verdict(row, enable_reject=False), "accepted")

    def test_mfds_legal_reference_without_korean_signal_is_kept(self):
        row = _row(
            "f-pc-negative",
            "\uc801\uc6a9 \ubc95\ub839\uc740 [\ubcc4\ud45c 1] \uc81c9\ud638\uc774\uba70, "
            "\ud574\ub2f9 \uae30\uc900\uc758 \uc801\uc6a9 \ubc94\uc704\uc640 \uc815\uc758\ub97c \uc548\ub0b4\ud569\ub2c8\ub2e4.",
            [],
            source="MFDS",
            mfds_refs=["mfds-ref"],
        )
        self.assertIsNone(svc.review_verdict(row, enable_reject=True))

    def test_short_promotable_text_is_kept(self):
        row = _row("f-4", "Failed. 21 CFR 211.", ["21 CFR 211.67"])  # < _PROMOTE_MIN_LEN
        self.assertIsNone(svc.review_verdict(row, enable_reject=False))

    def test_label_quote_kept_when_reject_disabled(self):
        row = _row("f-5", _LABEL_TEXT, [])
        self.assertIsNone(svc.review_verdict(row, enable_reject=False))

    def test_label_quote_rejected_when_reject_enabled(self):
        row = _row("f-5", _LABEL_TEXT, [])
        self.assertEqual(svc.review_verdict(row, enable_reject=True), "rejected")

    def test_cfr_refs_as_json_string_is_handled(self):
        row = _row("f-6", _PROMOTABLE_TEXT, '["21 CFR 211.67"]')
        self.assertEqual(svc.review_verdict(row, enable_reject=False), "accepted")


class PlanReviewTest(unittest.TestCase):
    def test_plan_selects_only_verdicts(self):
        rows = [
            _row("f-1", _PROMOTABLE_TEXT, ["21 CFR 211.67"]),          # promote
            _row("f-2", "See 21 CFR 211.67 for the sections here now.", ["21 CFR 211.67"]),  # keep
            _row("f-3", _LABEL_TEXT, []),                              # keep (reject off)
        ]
        plan = svc.plan_review(rows, enable_reject=False)
        self.assertEqual([p["finding_id"] for p in plan], ["f-1"])
        self.assertEqual(plan[0]["new_status"], "accepted")


class RunPromoteDryRunTest(unittest.TestCase):
    def test_dry_run_plans_but_issues_no_patch(self):
        rows = [
            _row("f-1", _PROMOTABLE_TEXT, ["21 CFR 211.67"]),
            _row("f-2", _LABEL_TEXT, []),
        ]
        with _mock_get_all(rows), mock.patch.object(svc.requests, "patch") as patched:
            report = svc.run_promote(_BASE_URL, _SERVICE_KEY, dry_run=True)
        patched.assert_not_called()
        self.assertEqual(report["mode"], "dry_run")
        self.assertEqual(report["rows_scanned"], 2)
        self.assertEqual(report["promotions_planned"], 1)
        self.assertEqual(report["kept_needs_review"], 1)


class RunPromoteApplyTest(unittest.TestCase):
    def test_apply_patches_promotions_with_guard(self):
        rows = [_row("f-1", _PROMOTABLE_TEXT, ["21 CFR 211.67"])]
        patch_resp = _FakePatchResponse(200, [{"finding_id": "f-1"}])
        with _mock_get_all(rows), mock.patch.object(
            svc.requests, "patch", return_value=patch_resp
        ) as patched:
            report = svc.run_promote(_BASE_URL, _SERVICE_KEY, dry_run=False)
        self.assertEqual(report["patched"], 1)
        self.assertEqual(report["errors"], [])
        _args, kwargs = patched.call_args
        self.assertEqual(kwargs["params"]["review_status"], "eq.needs_review")  # 가드
        self.assertEqual(kwargs["json"], {"review_status": "accepted"})

    def test_idempotent_no_pending_issues_no_patch(self):
        # 모두 유지 대상 → 0건 PATCH(구성상 멱등).
        rows = [_row("f-2", "See 21 CFR 211.67 for the sections here now.", ["21 CFR 211.67"])]
        with _mock_get_all(rows), mock.patch.object(svc.requests, "patch") as patched:
            report = svc.run_promote(_BASE_URL, _SERVICE_KEY, dry_run=False)
        patched.assert_not_called()
        self.assertEqual(report["patched"], 0)
        self.assertEqual(report["promotions_planned"], 0)

    def test_matched_zero_is_race_safe_noop(self):
        rows = [_row("f-1", _PROMOTABLE_TEXT, ["21 CFR 211.67"])]
        patch_resp = _FakePatchResponse(200, [])  # 이미 승격됨 — 가드가 0행 매칭
        with _mock_get_all(rows), mock.patch.object(
            svc.requests, "patch", return_value=patch_resp
        ):
            report = svc.run_promote(_BASE_URL, _SERVICE_KEY, dry_run=False)
        self.assertEqual(report["matched_zero"], 1)
        self.assertEqual(report["patched"], 0)
        self.assertEqual(report["errors"], [])

    def test_http_error_surfaces_status_not_key(self):
        rows = [_row("f-1", _PROMOTABLE_TEXT, ["21 CFR 211.67"])]
        patch_resp = _FakePatchResponse(403, None)
        with _mock_get_all(rows), mock.patch.object(
            svc.requests, "patch", return_value=patch_resp
        ):
            report = svc.run_promote(_BASE_URL, _SERVICE_KEY, dry_run=False)
        blob = repr(report)
        self.assertIn("http_403", blob)
        self.assertNotIn(_SERVICE_KEY, blob)

    def test_bad_base_url_is_error(self):
        report = svc.run_promote("http://insecure", _SERVICE_KEY, dry_run=False)
        self.assertTrue(report["errors"])


class SourceFilterTest(unittest.TestCase):
    def test_source_filter_quotes_values(self):
        f = svc._source_filter()
        self.assertIn('"FDA Warning Letter"', f)
        self.assertIn('"FDA 483"', f)
        self.assertIn('"MFDS"', f)
        self.assertTrue(f.startswith("in.("))


class FetchFilterParamsTest(unittest.TestCase):
    def test_fetch_sends_scope_review_source_filters(self):
        resp = _FakeGetResponse(200, [], headers={"Content-Range": "*/0"})
        with mock.patch("findings_supabase_backfill.requests.get", return_value=resp) as g:
            svc.fetch_needs_review(_BASE_URL, _SERVICE_KEY)
        _args, kwargs = g.call_args
        params = kwargs["params"]
        self.assertEqual(params["scope_status"], "eq.ok")
        self.assertEqual(params["review_status"], "eq.needs_review")
        self.assertTrue(params["source"].startswith("in.("))
        self.assertEqual(params["select"], svc._SELECT_COLUMNS)



# ---------------------------------------------------------------------------
# P-D (2026-11-08) — 조항이 상위 항목에만 있는 WL 하위 관찰 항목의 형제 상속 승격
# 실측 문구는 11-08 needs_review 18건·과거 rejected 19건에서 가져왔다.
# ---------------------------------------------------------------------------

_PD_DEFICIENT = [
    "Your firm did not disinfect materials during transfer from the ISO 7 cleanroom into the ISO 5 hood.",
    "Your facility lacked routine and rigorous certification of the ISO 5 areas, including airflow visualization studies performed under dynamic conditions.",
    "Your component control is not adequately designed or maintained to prevent contamination of product contact surfaces.",
    "Your compounding technicians and aseptic assistants employ poor practices which introduce risk of microbial contamination.",
    "The final study report did not include all the abnormal cageside clinical observations for all 48 animals.",
]
# 회사의 시정 조치 서술·회신 인정 문단(과거 전부 rejected) — 일반 위반 신호는 맞지만 결함 문형은 아니다.
_PD_NOT_DEFICIENT = [
    "Your firm revised your SOP to reflect the new process for sterilization and marking of goggles used in sterile production.",
    "Your firm performed smoke studies of its ISO 5 areas under appropriate dynamic conditions.",
    "Your firm has performed media fills that reflect the largest batch size produced by your firm.",
    "Regarding your disinfectant efficacy studies, your response indicated a study; the study did not include all isolates.",
    "In response to Form FDA 483 Observation 1A, we acknowledge that you have initiated CAPA-2 but did not finish it.",
]


def _pd_row(fid: str, text: str, doc: str = "doc-1", cfr=None) -> dict:
    r = _row(fid, text, [] if cfr is None else cfr)
    r["document_id"] = doc
    return r


class DeficiencySignalTest(unittest.TestCase):
    def test_deficient_wordings_match(self):
        for text in _PD_DEFICIENT:
            self.assertTrue(svc.fx.wl_deficiency_signal_present(text), text)

    def test_corrective_action_and_ack_paragraphs_do_not_match(self):
        for text in _PD_NOT_DEFICIENT:
            self.assertFalse(svc.fx.wl_deficiency_signal_present(text), text)
            # 일반 위반 신호는 이 문장들에도 맞는다 — 그래서 P-D 에 일반 신호를 못 쓴다.
        self.assertTrue(svc.fx.wl_violation_signal_present(_PD_NOT_DEFICIENT[0]))


class SiblingRuleVerdictTest(unittest.TestCase):
    def test_promotes_when_document_has_cited_accepted_sibling(self):
        for text in _PD_DEFICIENT:
            row = _pd_row("f-pd", text)
            self.assertEqual(
                svc.review_verdict(row, enable_reject=False, cited_sibling_docs={"doc-1"}),
                "accepted", text,
            )

    def test_kept_without_cited_sibling(self):
        row = _pd_row("f-pd", _PD_DEFICIENT[0])
        self.assertIsNone(svc.review_verdict(row, enable_reject=False))
        self.assertIsNone(svc.review_verdict(row, enable_reject=False, cited_sibling_docs={"other"}))

    def test_corrective_action_kept_even_with_sibling(self):
        for text in _PD_NOT_DEFICIENT:
            row = _pd_row("f-pd", text)
            self.assertIsNone(
                svc.review_verdict(row, enable_reject=False, cited_sibling_docs={"doc-1"}), text,
            )

    def test_only_wl_source_uses_sibling_rule(self):
        row = _pd_row("f-pd", _PD_DEFICIENT[0])
        row["source"] = "FDA 483"
        self.assertIsNone(svc.review_verdict(row, enable_reject=False, cited_sibling_docs={"doc-1"}))

    def test_short_fragment_kept(self):
        row = _pd_row("f-pd", "Your firm did not clean.")
        self.assertIsNone(svc.review_verdict(row, enable_reject=False, cited_sibling_docs={"doc-1"}))


class SiblingRuleRunTest(unittest.TestCase):
    def test_run_promote_looks_up_siblings_and_promotes(self):
        queue = [_pd_row("f-pd", _PD_DEFICIENT[0], doc="doc-1"),
                 _pd_row("f-keep", _PD_NOT_DEFICIENT[0], doc="doc-1")]
        siblings = [{"document_id": "doc-1", "cfr_refs": ["21 CFR 211.113(b)"], "review_status": "accepted"}]

        def fake_get(url, params=None, headers=None, timeout=None):
            payload = siblings if params.get("review_status") == "eq.accepted" else queue
            return _FakeGetResponse(200, payload, headers={"Content-Range": f"0-{len(payload) - 1}/{len(payload)}"})

        with mock.patch("findings_supabase_backfill.requests.get", side_effect=fake_get) as g, \
             mock.patch.object(svc.requests, "patch") as patched:
            report = svc.run_promote(_BASE_URL, _SERVICE_KEY, dry_run=True)
        patched.assert_not_called()
        self.assertEqual(report["promotions_planned"], 1)
        self.assertEqual(report["sibling_rule_promotions"], 1)
        self.assertEqual(report["kept_needs_review"], 1)
        sib_params = g.call_args_list[-1].kwargs["params"]
        self.assertEqual(sib_params["review_status"], "eq.accepted")
        self.assertEqual(sib_params["document_id"], 'in.("doc-1")')
        self.assertNotIn("finding_text", sib_params["select"])

    def test_needs_review_or_uncited_sibling_rows_do_not_count(self):
        with _mock_get_all([
            {"document_id": "doc-1", "cfr_refs": ["21 CFR 211"], "review_status": "needs_review"},
            {"document_id": "doc-1", "cfr_refs": [], "review_status": "accepted"},
        ]):
            self.assertEqual(svc.fetch_cited_sibling_docs(_BASE_URL, _SERVICE_KEY, ["doc-1"]), set())

    def test_no_candidates_means_no_sibling_query(self):
        rows = [_row("f-1", _PROMOTABLE_TEXT, ["21 CFR 211.67"])]
        with _mock_get_all(rows) as g, mock.patch.object(svc.requests, "patch"):
            svc.run_promote(_BASE_URL, _SERVICE_KEY, dry_run=True)
        self.assertEqual(g.call_count, 1)


# P-E (2026-12-03) — 임상시험 연구자(BIMO) 서한: 조항은 서한 머리에만 있고 항목 행엔 없다.
_PE_INVESTIGATOR = [
    "The investigational plan for Protocol (b)(4) required every SAE to be reported to the sponsor within 24 hours. Specifically, Subject (b)(6) was consented on July 6, 2020 and the SAEs were not reported.",
    "Subject (b)(6) ’s central CEC density measurement was not completed at Visit 1 (Screening) as required by the protocol. However, this subject was enrolled and received study drug.",
    "Protocol (b)(4) required subjects to have e-Diary documentation. You failed to adhere to this requirement; Subject (b)(6) was randomized with 12 days.",
]
# 시험계획서 문맥이 없는 광고 서한·회신 인정 문단은 P-E 로 승격하지 않는다.
_PE_NOT = [
    "FDA has determined that this DTC TV ad overstates the effectiveness and minimizes the information about the safety of the drug under the FD&C Act.",
    "Regarding the protocol deviations, your response indicated that you did not intend to enroll the subject but the records were not corrected.",
]


class InvestigatorRuleTest(unittest.TestCase):
    def test_investigator_protocol_deficiency_promoted_without_cfr(self):
        for text in _PE_INVESTIGATOR:
            self.assertEqual(svc.review_verdict(_row("f-pe", text, []), enable_reject=False), "accepted", text)

    def test_ad_letter_and_ack_paragraph_kept(self):
        for text in _PE_NOT:
            self.assertIsNone(svc.review_verdict(_row("f-pe", text, []), enable_reject=False), text)

    def test_only_warning_letter_source(self):
        row = _row("f-pe", _PE_INVESTIGATOR[0], [], source="FDA 483")
        self.assertIsNone(svc.review_verdict(row, enable_reject=False))

    def test_short_fragment_kept(self):
        self.assertIsNone(svc.review_verdict(_row("f-pe", "Protocol was not followed.", []), enable_reject=False))


if __name__ == "__main__":
    unittest.main()
