"""원문 무결성 트랙 회귀 — 2026-07-20 483 전수 점검(70건)에서 드러난 결함들.

점검이 찾아낸 것:
  · 483 8건이 **원문에 관찰이 있는데** "관찰 원문 없음"으로 발행돼 있었다(그중 2건은 당주분).
    수집 시점 추출 실패는 발행물에 흔적을 남기지 않아, 저장소만 봐서는 영영 알 수 없었다.
  · 그 2건을 되살리려 보니 파서에 결함이 둘 더 있었다 — PDF 서브셋 폰트 합자(`iniƟal`)와
    문장 중간에 낀 관찰 참조를 표제로 오인해 만든 가짜 관찰.
  · 되살린 카드의 번역이 조립에서 버려졌다(관찰 번역이 심층분석 게이트 뒤에 묶여 있었다).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assemble_publish_brief as apb  # noqa: E402
import card_scaffold as cs  # noqa: E402
import collect_fda_483 as f483  # noqa: E402
import inject_slots  # noqa: E402
import verify_published_sources as vps  # noqa: E402


class LigatureNormalizationTest(unittest.TestCase):
    """PDF 서브셋 폰트 합자 복원 — `_text_corruption_ratio` 가 못 잡는 침묵 결함."""

    def test_restores_observed_artifacts(self):
        raw = "iniƟal receipt of the informaƟon · wriƩen procedures · Speciﬁcally idenƟﬁed"
        self.assertEqual(
            f483.normalize_pdf_ligatures(raw),
            "initial receipt of the information · written procedures · Specifically identified")

    def test_standard_ligature_block(self):
        self.assertEqual(f483.normalize_pdf_ligatures("eﬀect ﬂow ﬁle"), "effect flow file")

    def test_bullet_artifact_dropped(self):
        self.assertEqual(f483.normalize_pdf_ligatures("aʖb"), "ab")

    def test_clean_text_untouched(self):
        clean = "There is a failure to thoroughly review any unexplained discrepancy."
        self.assertEqual(f483.normalize_pdf_ligatures(clean), clean)

    def test_empty_safe(self):
        self.assertEqual(f483.normalize_pdf_ligatures(""), "")

    def test_corruption_ratio_does_not_see_ligatures(self):
        # 이 테스트가 '왜 별도 복원이 필요한가'를 고정한다 — 깨짐률로는 판별 불가.
        self.assertEqual(f483._text_corruption_ratio("iniƟal informaƟon wriƩen"), 0.0)

    def test_parser_normalizes_committed_source_text(self):
        # 이미 커밋된 낡은 source_text 를 조립에서 재파싱할 때도 복원돼야 한다.
        text = ("WE OBSERVED: OBSERVATION 1 Not all adverse drug experiences that are both "
                "serious and unexpected have been reported to FDA within 15 calendar days of "
                "iniƟal receipt of the informaƟon. Speciﬁcally, the ﬁrm did not report.")
        obs = f483._extract_483_observations_from_text(text)
        self.assertEqual(len(obs), 1)
        self.assertIn("initial receipt of the information", obs[0]["deficiency"])
        self.assertNotIn("Ɵ", obs[0]["deficiency"] + obs[0]["detail"])


class MidSentenceObservationReferenceTest(unittest.TestCase):
    """표제 뒤 첫 문장이 소문자면 문장 중간에 낀 참조다(신호 ③)."""

    def test_lowercase_continuation_is_rejected(self):
        text = ("WE OBSERVED: OBSERVATION 1 An investigation was not conducted in accordance "
                "with the signed statement of investigator. Specifically, subjects were "
                "enrolled despite ineligibility. The findings listed on the Form FDA 483, "
                "OBSERVATION 1 and the Discussion Items, had already been discussed with the "
                "study team throughout the inspection and preceding the final meeting.")
        obs = f483._extract_483_observations_from_text(text)
        self.assertEqual([o["number"] for o in obs], ["1"])
        self.assertTrue(obs[0]["deficiency"].startswith("An investigation was not conducted"))

    def test_real_headings_with_capital_survive(self):
        text = ("WE OBSERVED: OBSERVATION 1 There is a failure to thoroughly review any "
                "unexplained discrepancy. Specifically, the batch was released. "
                "OBSERVATION 3 The quality control unit lacks authority to review production "
                "records. Specifically, no records were reviewed.")
        # 번호가 건너뛰어도(1→3) 정상 관찰은 살아남는다(순차성은 신호가 아니다).
        self.assertEqual([o["number"] for o in f483._extract_483_observations_from_text(text)],
                         ["1", "3"])


class Refresh483CreatesBlockTest(unittest.TestCase):
    """조립 시점 재추출이 **없던 관찰 블록도 만든다** — 디제스트 오접힘의 근원 차단."""

    SOURCE = ("WE OBSERVED: OBSERVATION 1 There is a failure to thoroughly review any "
              "unexplained discrepancy. Specifically, the batch was released without review.")

    def _card(self, **kw):
        base = {"id": "fda483-1", "card_type": "FDA 483 실사 관찰"}
        base.update(kw)
        return {"cards": [base]}

    def test_creates_when_absent(self):
        out = self._card()
        rep = apb.AssembleReport()
        apb._refresh_483_observations(out, {"fda483-1": {"source_text": self.SOURCE}}, rep)
        dd = out["cards"][0]["deterministic_detail"]
        self.assertEqual(dd["type"], "fda_483_observations")
        self.assertEqual(dd["count"], 1)
        self.assertTrue(any("신설" in w for w in rep.warnings))

    def test_ignores_non_483_card_without_block(self):
        out = self._card(id="wl-1", card_type="Warning Letter")
        rep = apb.AssembleReport()
        apb._refresh_483_observations(out, {"wl-1": {"source_text": self.SOURCE}}, rep)
        self.assertNotIn("deterministic_detail", out["cards"][0])

    def test_never_overwrites_other_detail_type(self):
        out = self._card(deterministic_detail={"type": "wl_violations", "count": 2})
        rep = apb.AssembleReport()
        apb._refresh_483_observations(out, {"fda483-1": {"source_text": self.SOURCE}}, rep)
        self.assertEqual(out["cards"][0]["deterministic_detail"]["type"], "wl_violations")

    def test_restored_card_leaves_the_digest_fold(self):
        # 블록이 생기면 `merge_fda483_disclosures` 가 그 카드를 접지 않는다(연쇄 확인).
        cards = [
            {"id": "fda483-1", "type_tag": "483", "facts": [], "headline_target": "A",
             "deterministic_detail": {"type": "fda_483_observations", "count": 1,
                                      "observations": [{"number": "1", "deficiency": "d",
                                                        "detail": ""}]}},
            {"id": "fda483-2", "type_tag": "483", "facts": [], "headline_target": "B"},
            {"id": "fda483-3", "type_tag": "483", "facts": [], "headline_target": "C"},
        ]
        merged = apb.merge_fda483_disclosures(cards)
        ids = [c["id"] for c in merged]
        self.assertIn("fda483-1", ids)                       # 관찰 보유 → 접힘 대상 아님
        self.assertEqual(len(merged), 2)                     # 나머지 2건이 목록 1장으로


class ObservationKoIndependentOfDeepTest(unittest.TestCase):
    """관찰 국문 번역은 심층분석과 독립이다 — deep-ready 아닌 카드도 병합돼야 한다."""

    def _brief(self):
        return {"cards": [{
            "id": "fda483-1",
            "deterministic_detail": {
                "type": "fda_483_observations", "count": 1,
                "observations": [{"number": "1", "deficiency": "d", "detail": "x"}]},
        }]}                                                   # deep_analysis 키 없음(=대상 아님)

    def test_ko_merged_without_deep_analysis_key(self):
        brief = self._brief()
        rep = inject_slots.inject_deep_analysis(brief, {"fda483-1": {
            "source_text": "…", "observations_ko": [
                {"number": "1", "deficiency_ko": "국문", "detail_ko": "국문 상세"}]}})
        obs = brief["cards"][0]["deterministic_detail"]["observations"][0]
        self.assertEqual(obs["deficiency_ko"], "국문")
        self.assertEqual(obs["detail_ko"], "국문 상세")
        self.assertEqual(rep.errors, [])                      # 심층분석 부재는 오류가 아니다

    def test_deep_payload_for_non_ready_card_still_warns(self):
        brief = self._brief()
        rep = inject_slots.inject_deep_analysis(
            brief, {"fda483-1": {"deep_analysis": {"key_violations": []}, "source_text": ""}})
        self.assertTrue(any("대상이 아님" in w for w in rep.warnings))


class Lint483ObservationKoTest(unittest.TestCase):
    """조립 단계 국문 병기 결손 게이트(배포 fail-closed 게이트의 선행 검출)."""

    def _card(self, obs):
        return {"id": "c", "deterministic_detail": {
            "type": "fda_483_observations", "count": len(obs), "observations": obs}}

    def test_missing_deficiency_ko_blocks(self):
        errs = apb._lint_483_observation_ko([self._card([{"number": "1", "deficiency": "d"}])])
        self.assertTrue(errs and "deficiency_ko" in errs[0])

    def test_only_ids_limits_scope(self):
        """소급 검사 금지 — 이번 조립에서 손댄 카드만 본다(병기 요구 이전 발행분 보호)."""
        card = self._card([{"number": "1", "deficiency": "d"}])
        self.assertTrue(apb._lint_483_observation_ko([card], ["c"]))
        self.assertEqual(apb._lint_483_observation_ko([card], []), [])
        self.assertEqual(apb._lint_483_observation_ko([card], ["other"]), [])

    def test_missing_detail_ko_blocks_only_when_detail_present(self):
        with_detail = self._card([{"number": "1", "deficiency": "d", "deficiency_ko": "국",
                                   "detail": "x"}])
        self.assertTrue(apb._lint_483_observation_ko([with_detail]))
        no_detail = self._card([{"number": "1", "deficiency": "d", "deficiency_ko": "국",
                                 "detail": ""}])
        self.assertEqual(apb._lint_483_observation_ko([no_detail]), [])

    def test_other_detail_types_ignored(self):
        card = {"id": "c", "deterministic_detail": {"type": "wl_violations", "count": 1,
                                                    "violations": [{"number": "1"}]}}
        self.assertEqual(apb._lint_483_observation_ko([card]), [])


class SourceBodyCapturedSignalTest(unittest.TestCase):
    """prose_input 의 정직성 신호 — LLM 이 원문 존재를 추측하지 않게 한다."""

    def test_true_when_any_body_key_present(self):
        for key in ("wl_body_full", "fda483_excerpt", "gmp_deficiencies", "article_excerpt"):
            with self.subTest(key=key):
                self.assertTrue(cs._has_source_body({key: "x"}))

    def test_false_for_metadata_only_raw(self):
        self.assertFalse(cs._has_source_body({"firm": "A", "subject": "CGMP", "url": "u"}))
        self.assertFalse(cs._has_source_body({}))

    def test_empty_value_does_not_count(self):
        self.assertFalse(cs._has_source_body({"wl_body_full": ""}))
        self.assertFalse(cs._has_source_body({"fda_483_observations": []}))


class VerifyPublishedSourcesTest(unittest.TestCase):
    """원문 대조 스크립트의 순수 부분(네트워크 없는 판정·보고)."""

    def test_card_kind(self):
        self.assertEqual(vps._card_kind({"id": "fda483-1"}), "483")
        self.assertEqual(vps._card_kind({"id": "x", "card_type": "Warning Letter"}), "wl")
        self.assertEqual(vps._card_kind({"id": "admin-1", "card_type": "행정처분"}), "")

    def test_report_empty(self):
        self.assertIn("불일치 0", vps.format_report([]))

    def test_report_lists_mismatches(self):
        out = vps.format_report([
            {"date": "2026_07_20", "id": "fda483-1", "shown": 0, "found": 2,
             "status": "pdf-ok", "db_total": 2, "db_ok": 2, "verdict": "publish-gap"}])
        self.assertIn("**1건**", out)
        self.assertIn("fda483-1", out)
        self.assertIn("source_text", out)          # 조치 안내가 붙는다

    # ── 원인 분해(2026-08-12, 이슈 #638) ────────────────────────────────────────
    # `원문 > 카드표시` 하나에 처방이 정반대인 세 사건이 섞여 있었다. 아래 픽스처는
    # **라이브 실측값**이다(2026-08-03 발행분).

    def test_scope_excluded_is_not_a_defect(self):
        # fda483-193695 Americord Registry: 원문 15건이 전부 non_pharma(제대혈은행) →
        # 카드가 0 을 보여준 게 맞다. 종전 판정은 이걸 결함 15건으로 보고했다.
        row = {"shown": 0, "found": 15, "db_total": 15, "db_ok": 0}
        self.assertEqual(vps.classify(row), "scope-excluded")

    def test_publish_gap_when_in_scope_findings_not_shown(self):
        # fda483-193663: 원문 5건·전부 scope ok 인데 카드는 0 → 진짜 발행 격차.
        row = {"shown": 0, "found": 5, "db_total": 5, "db_ok": 5}
        self.assertEqual(vps.classify(row), "publish-gap")

    # ── 발행 뒤에 늘어난 지적(2026-12-31, 이슈 #2909 7a424b61205a 실측값) ──────────
    LATE = {"shown": 3, "found": 3, "source_read": True, "db_total": 9, "db_ok": 9, "db_ok_late": 6}

    def test_findings_added_after_publish_are_reported_but_not_a_publish_gap(self):
        row = {**self.LATE, "id": "wl-1", "date": "2026_12_21", "status": "ok"}
        row["verdict"] = vps.classify(row)
        self.assertEqual(row["verdict"], "added-later")
        self.assertIn("`wl-1`(카드 3·원문 3·DB 공개 9, 발행 뒤 6)", vps.format_report([], [row]))

    def test_late_findings_never_hide_a_real_gap(self):
        for change in ({"db_ok_late": 5},                    # 발행 전부터 있던 지적 하나가 카드에 없다
                       {"db_ok_late": 0}, {"db_ok_late": None},
                       {"shown": 2, "db_ok_late": 7},         # 카드가 원문보다 적다
                       {"source_read": False},                # 원문을 못 읽었다
                       {"found": 0}):                         # 원문에서 하나도 못 셌다
            self.assertEqual(vps.classify({**self.LATE, **change}), "publish-gap", change)

    def test_added_after_publish_uses_korean_date_and_needs_a_readable_date(self):
        late = vps._added_after_publish
        self.assertTrue(late("2026-12-27T05:07:56.696651+00:00", "2026_12_21"))
        self.assertTrue(late("2026-12-21T15:00:00+00:00", "2026_12_21"))       # KST 12-22 00:00
        self.assertFalse(late("2026-12-21T14:59:59+00:00", "2026_12_21"))      # 발행 당일
        self.assertFalse(late("2026-12-16T03:17:35Z", "2026_12_21(접힘)"))
        self.assertFalse(late(None, "2026_12_21"))
        self.assertFalse(late("2026-12-27T05:07:56+00:00", ""))

    def test_db_counts_split_findings_added_after_publish(self):
        class Resp:
            def raise_for_status(self): pass
            def json(self):
                return [{"scope_status": "ok", "ingested_at": "2026-12-16T03:17:35+00:00"},
                        {"scope_status": "ok", "ingested_at": "2026-12-27T05:07:56+00:00"},
                        {"scope_status": "superseded", "ingested_at": "2026-12-27T05:07:56+00:00"}]
        state = {"wl-1": {"kind": "wl", "url": "https://x", "date": "2026_12_21"}}
        with patch.object(vps, "_db_creds", return_value=("https://db", "k")), patch("requests.get", return_value=Resp()):
            counts = vps._db_scope_counts(state)["wl-1"]
        self.assertEqual((counts["total"], counts["ok"], counts["ok_late"]), (3, 2, 1))

    def test_wl_audit_counts_visible_rows_even_when_metadata_and_source_disagree(self):
        card = {"id": "wl-1", "card_type": "Warning Letter", "deterministic_detail": {
            "type": "wl_violations", "count": 2,
            "violations": [{"number": "1", "statement": "The quality unit did not review the records."},
                           {"number": "2", "statement": ""}],
        }}
        scope = {"wl-1": {"total": 2, "ok": 2, "non_pharma": 0, "fragment": 0}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "brief_web_2026_11_23.json"
            path.write_text(json.dumps({"cards": [card]}), encoding="utf-8")
            with patch.object(vps, "BRIEF_GLOB", str(path)), patch.object(vps, "DELTA_GLOB", str(path.parent / "delta_*.json")), \
                    patch.object(vps, "_db_scope_counts", return_value=scope), \
                    patch.object(vps, "_found_wl", return_value=(0, "fetch-fail:Timeout")), \
                    patch.object(vps, "REQUEST_DELAY", 0):
                rows, gaps = vps.verify(1)
        self.assertEqual(rows[0]["shown"], 1)
        self.assertEqual([r["verdict"] for r in gaps], ["publish-gap"])
        self.assertIn("| 1 | 2/2 | ? | fetch-fail:Timeout |", vps.format_report(gaps, rows))

    def test_published_out_of_scope_card_is_a_leak_when_ocr_cannot_read(self):
        row = {"kind": "483", "published": True, "oos_483": True,
               "shown": 1, "found": 0, "db_total": 1, "db_ok": 0}
        self.assertEqual(vps.classify(row), "scope-card-leak")
        self.assertEqual(vps.classify({**row, "oos_483": False}), "findings-hidden")

    def test_audit_uses_published_inspection_rows_including_expandable_rows(self):
        items = [{"orig": "The quality unit did not review the records."} for _ in range(6)]
        card = {
            "id": "wl-1", "card_type": "Warning Letter",
            "deterministic_detail": {"type": "wl_violations", "count": 8},
            "inspection": {"items": [*items, {"orig": ""}]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "brief_web_2026_11_23.json"
            path.write_text(json.dumps({"cards": [card]}), encoding="utf-8")
            with patch.object(vps, "BRIEF_GLOB", str(path)), patch.object(vps, "DELTA_GLOB", str(path.parent / "delta_*.json")):
                state, _ = vps._published_state(1)
        self.assertEqual(state["wl-1"]["shown"], 6)

    def test_extraction_gap_when_db_has_nothing(self):
        # fda483-193696 Biograft: findings 자체가 0건 → 수집 시점 추출 실패.
        row = {"shown": 0, "found": 2, "db_total": 0, "db_ok": 0}
        self.assertEqual(vps.classify(row), "extraction-gap")

    def test_count_drift_when_obs_headers_fit_in_db(self):
        # #1214 fda483-195468: 카드 1·DB 1/1·파서 4. 번호 머리는 1개뿐(하위항목 A~C 는 안 센다).
        row = {"shown": 1, "found": 4, "db_total": 1, "db_ok": 1, "obs_headers": 1}
        self.assertEqual(vps.classify(row), "count-drift")

    def test_partial_extraction_stays_extraction_gap(self):
        # 번호 머리 3개인데 DB 1건 → 진짜 부분 누락. 묻히면 안 된다.
        row = {"shown": 1, "found": 3, "db_total": 1, "db_ok": 1, "obs_headers": 3}
        self.assertEqual(vps.classify(row), "extraction-gap")

    def test_uncountable_headers_stay_extraction_gap(self):
        # 번호 머리 없는 양식(195467 형태): 셀 수 없으면 경보 유지.
        row = {"shown": 0, "found": 1, "db_total": 0, "db_ok": 0, "obs_headers": None}
        self.assertEqual(vps.classify(row), "extraction-gap")
        row = {"shown": 1, "found": 4, "db_total": 1, "db_ok": 1, "obs_headers": None}
        self.assertEqual(vps.classify(row), "extraction-gap")

    def test_count_drift_needs_card_to_show_all_ok_findings(self):
        # 머리 수가 DB 이하여도 DB 공개분을 카드가 덜 보였으면 count-drift 가 아니다.
        row = {"shown": 0, "found": 4, "db_total": 1, "db_ok": 1, "obs_headers": 1}
        self.assertEqual(vps.classify(row), "extraction-gap")

    def test_count_drift_is_not_a_mismatch_but_is_reported(self):
        rows = [{"date": "d", "id": "fda483-195468", "shown": 1, "found": 4,
                 "status": "pdf-ok-ocr", "db_total": 1, "db_ok": 1, "obs_headers": 1,
                 "verdict": "count-drift"}]
        out = vps.format_report([], rows)
        self.assertIn("불일치 0", out)
        self.assertIn("fda483-195468", out)
        self.assertIn("추출 실패 아님", out)

    def test_count_obs_headers_ignores_subitems_observed_word_and_xrefs(self):
        text = ("DURING AN INSPECTION OF YOUR FIRM WE OBSERVED:\n"
                "OBSERVATION 1\nProcedures designed to prevent contamination are not followed.\n"
                "Specifically, we observed that:\nA. You do not use sporicidal agents.\n"
                "B. Monitoring lacks support.\nC. Please refer to Observation 1.\n")
        self.assertEqual(vps.count_obs_headers(text), 1)
        two = text + "OBSERVATION 2\nThe quality unit failed to review records.\n"
        self.assertEqual(vps.count_obs_headers(two), 2)

    def test_count_obs_headers_none_without_numbered_headings(self):
        self.assertIsNone(vps.count_obs_headers("Inspectional observations: A. B. C."))
        self.assertIsNone(vps.count_obs_headers(""))

    def test_no_db_credentials_degrades_but_does_not_go_silent(self):
        # DB 를 못 보면 **조용히 통과시키지 않는다** — 판정 불가로 남겨 알림에 싣는다.
        row = {"shown": 0, "found": 2, "db_total": None, "db_ok": None}
        self.assertEqual(vps.classify(row), "unknown-no-db")

    def test_matching_counts_are_ok_regardless_of_db(self):
        self.assertEqual(vps.classify({"shown": 3, "found": 3,
                                       "db_total": None, "db_ok": None}), "ok")

    def test_scope_excluded_rows_are_reported_not_silently_dropped(self):
        # 조용한 축소 금지: 불일치 0 이어도 걸러낸 건수를 보고서에 남긴다.
        rows = [{"date": "d", "id": "fda483-193695", "shown": 0, "found": 15,
                 "status": "pdf-ok", "db_total": 15, "db_ok": 0,
                 "verdict": "scope-excluded"}]
        out = vps.format_report([], rows)
        self.assertIn("불일치 0", out)
        self.assertIn("fda483-193695", out)
        self.assertIn("의도대로 제외", out)

    # ── 카드 발행 + findings 전부 비공개(2026-11-12, 11-02호 Henogen 195517 사례) ─────────
    def test_findings_hidden_when_card_shown_but_no_ok_findings(self):
        # 카드 1·원문 1·DB 1/1 이 전부 non_pharma(과차단) → 건수는 일치하지만 사이트에선 사라졌다.
        row = {"shown": 1, "found": 1, "db_total": 1, "db_ok": 0}
        self.assertEqual(vps.classify(row), "findings-hidden")

    def test_findings_hidden_even_when_counts_exceed(self):
        # 원문이 더 많아도(부분 카드) 공개 findings 가 0 이면 findings-hidden 이 먼저다.
        row = {"shown": 2, "found": 5, "db_total": 5, "db_ok": 0}
        self.assertEqual(vps.classify(row), "findings-hidden")

    def test_findings_hidden_not_raised_when_some_findings_are_public(self):
        row = {"shown": 3, "found": 3, "db_total": 5, "db_ok": 2}
        self.assertEqual(vps.classify(row), "ok")

    def test_findings_hidden_requires_a_shown_card(self):
        # 카드가 0이면 기존 scope-excluded(의도 제외) 경로 그대로다.
        row = {"shown": 0, "found": 15, "db_total": 15, "db_ok": 0}
        self.assertEqual(vps.classify(row), "scope-excluded")

    def test_findings_hidden_needs_db_rows_and_a_db_reading(self):
        # DB 못 봄 → 기존 규칙, findings 가 아예 없음 → 추출 격차 쪽(새 판정이 가리지 않는다).
        self.assertEqual(vps.classify({"shown": 1, "found": 1, "db_total": None, "db_ok": None}), "ok")
        self.assertEqual(vps.classify({"shown": 1, "found": 3, "db_total": 0, "db_ok": 0}),
                         "extraction-gap")

    def test_findings_hidden_is_a_mismatch_and_reports_why(self):
        r = {"date": "2026_11_02", "id": "fda483-195517", "shown": 1, "found": 1, "status": "pdf-ok",
             "db_total": 1, "db_ok": 0, "db_non_pharma": 1, "db_fragment": 0, "verdict": "findings-hidden"}
        out = vps.format_report([r], [r])
        self.assertIn("findings-hidden", out)
        self.assertIn("fda483-195517", out)
        self.assertIn("non_pharma 1건", out)
        self.assertIn("grm_classify_483_scope", out)

    def test_old_judgement_misses_findings_hidden(self):
        # 뮤테이션 확인: 옛 판정(`found <= shown` 이면 ok)은 이 사례를 놓친다. 이 재현이 깨지면
        # 새 가드의 존재 이유가 사라진 것이다.
        def old_classify(row):
            found, shown = row["found"], row["shown"]
            if found <= shown:
                return "ok"
            return "x"
        row = {"shown": 1, "found": 1, "db_total": 1, "db_ok": 0}
        self.assertEqual(old_classify(row), "ok")              # 옛 판정: 놓침
        self.assertEqual(vps.classify(row), "findings-hidden")  # 새 판정: 잡음

    # ── 조립기 범위 판정 재적용(이슈 #1214 오탐 4건) ───────────────────────────────
    _DEVICE_TEXT = "Design controls were not established per 820.30 for the medical device."
    _DRUG_TEXT = "Aseptic processing: media fill failures for the drug product were not investigated."

    def test_oos_483_with_ok_scope_is_scope_excluded(self):
        # DB scope 는 전부 ok 인데 조립기가 기기·생식 시설로 뺀 483 → 발행 격차 아님.
        row = {"shown": 0, "found": 3, "db_total": 3, "db_ok": 3, "oos_483": True}
        self.assertEqual(vps.classify(row), "scope-excluded")

    def test_in_scope_483_with_ok_scope_stays_publish_gap(self):
        # 과도 제외 방지: 범위 안 의약품 483 은 그대로 발행 격차로 남는다.
        row = {"shown": 0, "found": 3, "db_total": 3, "db_ok": 3, "oos_483": False}
        self.assertEqual(vps.classify(row), "publish-gap")
        self.assertEqual(vps.classify({"shown": 0, "found": 3, "db_total": 3, "db_ok": 3}),
                         "publish-gap")

    def test_oos_flag_does_not_hide_extraction_gap(self):
        row = {"shown": 0, "found": 3, "db_total": 0, "db_ok": 0, "oos_483": True}
        self.assertEqual(vps.classify(row), "extraction-gap")

    def test_scope_judgement_matches_assembler(self):
        # 시설 유형(생식)·본문(기기)은 범위 밖, 의약품 본문·유형 불명+빈 본문은 판정 불가=안 숨김.
        self.assertTrue(vps._is_out_of_scope_483("Reproductive Tissue Bank", ""))
        self.assertTrue(vps._is_out_of_scope_483("Manufacturer", self._DEVICE_TEXT))
        self.assertFalse(vps._is_out_of_scope_483("Manufacturer", self._DRUG_TEXT))
        self.assertFalse(vps._is_out_of_scope_483("Drug Manufacturer", self._DEVICE_TEXT))
        self.assertFalse(vps._is_out_of_scope_483("", ""))

    def test_oos_excluded_row_reported_with_reason(self):
        rows = [{"date": "d", "id": "fda483-195246", "shown": 0, "found": 3,
                 "status": "pdf-ok", "db_total": 3, "db_ok": 3, "oos_483": True,
                 "verdict": "scope-excluded"}]
        out = vps.format_report([], rows)
        self.assertIn("불일치 0", out)
        self.assertIn("is_out_of_scope_483", out)
        self.assertIn("fda483-195246", out)

    def test_report_groups_by_verdict(self):
        rows = [
            {"date": "d", "id": "a", "shown": 0, "found": 2, "status": "s",
             "db_total": 0, "db_ok": 0, "verdict": "extraction-gap"},
            {"date": "d", "id": "b", "shown": 0, "found": 5, "status": "s",
             "db_total": 5, "db_ok": 5, "verdict": "publish-gap"},
        ]
        out = vps.format_report(rows, rows)
        self.assertIn("### extraction-gap", out)
        self.assertIn("### publish-gap", out)
        self.assertIn("extraction-gap 1건", out)


class UnverifiedAbsenceLabelTest(unittest.TestCase):
    """게이트 5 — facts 칸 근거 없는 원문 부재 단정(HC 회수 카드 6건 실측 재발 방지)."""

    def test_exact_label_flags_with_card_id_and_label(self):
        card = {"id": "hc-recall-1", "facts": [{"label": "업체", "value": "원문 미기재"}]}
        errs = apb.lint_unverified_absence_labels([card])
        self.assertEqual(len(errs), 1)
        self.assertIn("hc-recall-1", errs[0])
        self.assertIn("업체", errs[0])

    def test_value_unknown_placeholder_passes(self):
        # 코드가 확보 못 한 값의 정직한 표기(VALUE_UNKNOWN)는 걸리지 않는다.
        card = {"id": "c", "facts": [{"label": "업체", "value": "미확인"}]}
        self.assertEqual(apb.lint_unverified_absence_labels([card]), [])

    def test_embedded_within_larger_sentence_passes(self):
        # 업체가 실제로 사유를 기재하지 않았다는 사실 서술 — 코드의 부재 단정이 아니다.
        card = {"id": "c", "facts": [
            {"label": "관찰 요약", "value": "관찰 1: 부적격 사유 미기재"}]}
        self.assertEqual(apb.lint_unverified_absence_labels([card]), [])

    def test_no_facts_or_empty_facts_passes(self):
        self.assertEqual(apb.lint_unverified_absence_labels([{"id": "c"}]), [])
        self.assertEqual(apb.lint_unverified_absence_labels([{"id": "c", "facts": []}]), [])

    def test_variant_wordings_flag(self):
        for value in ("원문에 없음", "원문 미상", "원문 미표기"):
            with self.subTest(value=value):
                card = {"id": "c", "facts": [{"label": "업체", "value": value}]}
                self.assertTrue(apb.lint_unverified_absence_labels([card]))

    def test_legacy_label_is_repaired_not_published(self):
        """낡은 스캐폴드는 **차단이 아니라 교정**된다 — 그 주 브리프를 못 내면 안 되기 때문.

        게이트 5 는 교정 뒤에 도는 사후 조건이라 정상 흐름에선 발화하지 않는다. 그 사실을
        여기서 고정한다(교정이 사라지면 이 테스트가 AssembleError 로 깨진다).
        """
        scaffold = {"brief": {}, "cards": [{
            "id": "hc-recall-1", "card_type": "Health Canada 회수", "render_order": 0,
            "title_issue": "", "summary": "", "implication": "",
            "key_facts": [], "checks": [],
            "facts": [{"label": "업체", "value": "원문 미기재"}],
        }]}
        delta = {"cards": {"hc-recall-1": {
            "title_issue": "t", "implication": "i", "checks": ["c1", "c2"],
            "summary": "s", "key_facts": ["k"],
        }}}
        out, report = apb.assemble_publish_brief(scaffold, delta, strict=True)
        self.assertEqual(out["cards"][0]["facts"][0]["value"], cs.VALUE_UNKNOWN)
        self.assertTrue(any("[표기]" in w for w in report.warnings))

    def test_merged_items_absence_label_is_caught(self):
        """디제스트 목록에 구 어휘가 남으면 잡는다 — 실제로 발행된 적 있는 형태.

        ('원문 미기재 · 실사 02/13/2026' — facts 교정이 접기보다 늦으면 이렇게 샌다.)
        """
        card = {"id": "fda483-1",
                "merged_items": ["원문 미기재 · 실사 02/13/2026", "정상 시설 · 실사 03/01/2026"]}
        errs = apb.lint_unverified_absence_labels([card])
        self.assertEqual(len(errs), 1)
        self.assertIn("merged_items[0]", errs[0])


class ResourceNoteSignalTest(unittest.TestCase):
    """게이트 5 배경과 짝을 이루는 정직성 신호 일반화 — `source_body_captured` 우선·구키 폴백."""

    def _card(self, **extra):
        base = {"id": "eca-1", "agency": "ECA", "type_tag": "GMP News",
                "title_issue": "t", "headline_target": "h", "summary": "s",
                "sources": {}}
        base.update(extra)
        return base

    def test_new_key_includes_summary(self):
        _, resources = apb.extract_resource_notes([self._card(source_body_captured=True)])
        self.assertEqual(len(resources), 1)
        self.assertIn("summary", resources[0])
        self.assertEqual(resources[0]["summary"], "s")

    def test_legacy_key_still_falls_back(self):
        # 구 발행본 재조립 호환 — source_excerpt_present 만 있어도 summary 를 포함해야 한다.
        _, resources = apb.extract_resource_notes([self._card(source_excerpt_present=True)])
        self.assertEqual(len(resources), 1)
        self.assertIn("summary", resources[0])

    def test_neither_key_omits_summary(self):
        _, resources = apb.extract_resource_notes([self._card()])
        self.assertEqual(len(resources), 1)
        self.assertNotIn("summary", resources[0])


if __name__ == "__main__":
    unittest.main()


class LegacyAbsenceLabelNormalizationTest(unittest.TestCase):
    """낡은 스캐폴드의 구 어휘 교정 — 게이트 5 가 과거 스캐폴드를 영영 막지 않게 한다.

    스캐폴드는 수집 시점에 굳는다. 어휘를 고쳐도 이미 만들어진 그 주 스캐폴드는 `"원문 미기재"`
    를 그대로 들고 있어, 교정이 없으면 그 주 브리프를 다시 조립할 수 없다(2026-07-20 실측 HC 4장).
    """

    def test_rewrites_and_reports(self):
        cards = [{"id": "hc-1", "facts": [{"label": "업체", "value": "원문 미기재"},
                                          {"label": "제품", "value": "X 정"}]}]
        rep = apb.AssembleReport()
        apb._normalize_legacy_absence_labels(cards, rep)
        self.assertEqual(cards[0]["facts"][0]["value"], cs.VALUE_UNKNOWN)
        self.assertEqual(cards[0]["facts"][1]["value"], "X 정")   # 실제 값은 불변
        self.assertTrue(any("hc-1" in w and "업체" in w for w in rep.warnings))

    def test_silent_rewrite_is_forbidden(self):
        cards = [{"id": "c", "facts": [{"label": "업체", "value": "원문 미기재"}]}]
        rep = apb.AssembleReport()
        apb._normalize_legacy_absence_labels(cards, rep)
        self.assertEqual(len(rep.warnings), 1)                    # 바꿨으면 반드시 보고

    def test_noop_when_nothing_to_fix(self):
        cards = [{"id": "c", "facts": [{"label": "업체", "value": cs.VALUE_UNKNOWN}]},
                 {"id": "d"}]
        rep = apb.AssembleReport()
        apb._normalize_legacy_absence_labels(cards, rep)
        self.assertEqual(rep.warnings, [])

    def test_normalized_cards_pass_gate5(self):
        cards = [{"id": "c", "facts": [{"label": "업체", "value": "원문 미기재"}]}]
        rep = apb.AssembleReport()
        apb._normalize_legacy_absence_labels(cards, rep)
        self.assertEqual(apb.lint_unverified_absence_labels(cards), [])
