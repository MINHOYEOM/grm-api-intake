"""원료·첨가제 이야기가 있는 글 가르기와 확인 기록 — 제목은 2026년에 실제로 올라온 글이다."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mfds_reeval  # noqa: E402
import product_change_candidates as pc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FR = "Federal Register"
RED3 = ("The Food and Drug Administration received objections on the order granting a color additive petition requesting "
        "that we repeal specified regulations to no longer provide for the safe use of FD&C Red No. 3 in food "
        "(including dietary supplements) and ingested drugs.")


class Judge(unittest.TestCase):
    def test_ingredient_only_in_abstract_is_found(self):
        title = "Micro-Tracers, Inc.; Response to Objections and Requests for a Public Hearing"
        self.assertIsNone(pc.judge(FR, "Rule", title))
        self.assertEqual(pc.judge(FR, "Rule", title, RED3)["topics"], ["색소"])

    def test_picks(self):
        for s, k, t in (
            ("MFDS", "notice-final", "「대한민국약전」 전부개정고시 (제2026-44호, 2026.6.29.)"),
            ("MFDS", "notice-final", "생물학적제제 기준 및 시험방법"),
            ("MFDS", "regulation-final", "「의약품 표준제조기준」 일부개정고시 (제2026-57호, 2026. 8. 6.)"),
            ("MFDS", "guidance-industry", "한약(생약)제제 벤조피렌 안전성 평가 및 자료작성 방법"),
            ("WHO", "who-news", "Updated nitrosamines contamination policy"),
            ("ECA Academy", "GMP News", "New USP Requirements for Asbestos Testing in Pharmaceutical Talc"),
        ):
            with self.subTest(t):
                self.assertEqual(pc.judge(s, k, t)["branch"], "ingredient")

    def test_leaves_out(self):
        for s, k, t in (
            ("MFDS", "public-notice", "생물학적동등성 인정품목 공고(2026년 9월)"),
            ("MFDS", "public-notice", "생물학적동등성 인정품목 공고(2026년 8월)"),
            ("MFDS", "public-notice", "임시마약류 지정 공고"),
            ("MFDS", "public-notice", "의료기기 재평가 실시 공고"),
            ("MFDS", "guidance-industry", "의약외품 반창고의 기준 및 시험방법 작성을 위한 가이드라인"),
            ("MFDS", "notice-final", "비보존제약 기준 변경"),
            ("MFDS", "admin-action", "[행정처분] 글리세린 제한"),
            (FR, "Proposed Rule", "GNT USA, LLC.; Filing of Color Additive Petition"),
            (FR, "Rule", "Revocation of the Color Additive Listing for Use of Orange B on Casings or Surfaces of "
                         "Frankfurters and Sausages"),
            ("ECA Academy", "GMP News",
             "Several FDA Warning Letters and Untitled Letters on Asbestos Testing of Talc in OTC Drug Products"),
            ("WHO", "who-news", "Active Pharmaceutical Ingredient (API) Prequalified"),
        ):
            with self.subTest(t):
                self.assertIsNone(pc.judge(s, k, t))

    def test_reevaluation_and_amendment(self):
        a = pc.judge("MFDS", "public-notice", "의약품 재평가 실시 공고")
        b = pc.judge("MFDS", "public-notice", "2026년도 의약품동등성 재평가 실시 변경 공고")
        self.assertEqual((a["branch"], a["topics"], b["topics"]),
                         ("reevaluation", ["재평가 공고"], ["재평가 변경 공고"]))


class Reviews(unittest.TestCase):
    def setUp(self):
        self.doc = pc.load_reviews()

    def test_ready_signals_fit_the_member_table(self):
        n = 0
        for it in self.doc["items"]:
            if "signal" in it:
                n += 1
                sig = mfds_reeval._signal_row(it["signal"])
                self.assertEqual((sig["id"], sig["due"]), (it["id"], it["due"]))
                self.assertTrue(it["status"] == "ready")
        self.assertGreaterEqual(n, 1)

    def test_nothing_unreviewed_reaches_members(self):
        """사람이 적는 회원 자료(정본)에는 live 만 있다. 저절로 이은 것은 product_change_auto 가 따로 넣는다."""
        live = {i["id"] for i in self.doc["items"] if i["status"] == "live"}
        self.assertEqual({s["id"] for s in mfds_reeval.load_ingredients()["signals"]}, live)
        source = (ROOT / "mfds_reeval.py").read_text(encoding="utf-8")
        self.assertNotIn("product_change", source)

    def test_pharmacopoeia_notices_already_read(self):
        got = {i["id"]: i for i in self.doc["items"] if i.get("notices")}
        self.assertEqual({k: (v["status"], v["notices"]) for k, v in got.items()},
                         {"kp-2026-44-monographs": ("table", ["대한민국약전 제2026-44호"]),
                          "kp-herbal-2026-68": ("dismissed", ["대한민국약전외한약(생약)규격집 제2026-68호"])})
        self.assertTrue(all(v["note"] for v in got.values()))

    def test_bad_reviews_are_refused(self):
        base = {"id": "x", "status": "ready", "due": None, "docs": [], "refs": [{"read": True}]}
        for change in ({"status": "maybe"}, {"refs": []}, {"refs": [{"read": False}]}, {"due": "2027-01-01"}):
            with self.subTest(change), tempfile.TemporaryDirectory() as d:
                p = Path(d) / "r.json"
                p.write_text(json.dumps({"items": [{**base, **change}]}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    pc.load_reviews(p)


    def test_a_link_names_the_notice_or_the_title(self):
        link = {"doc": "d", "quotes": [{"at": "x", "text": "x"}], "targets": [{"seq": "300000000", "name": "x", "ingredient": "x", "notes": ["x"]}]}
        for add, ok in (({"notice": "2026-1"}, True), ({"title": "x"}, True), ({}, False), ({"notice": "2026-1", "title": "x"}, False)):
            with self.subTest(add), tempfile.TemporaryDirectory() as d:
                p = Path(d) / "r.json"
                p.write_text(json.dumps({"items": [{"id": "x", "status": "ready", "docs": ["d"], "refs": [{"read": True}], "link": {**link, **add}}]}), encoding="utf-8")
                if ok:
                    pc.load_reviews(p)
                else:
                    self.assertRaises(ValueError, pc.load_reviews, p)


class Fetch(unittest.TestCase):
    def test_fetch_reads_every_page_and_never_writes(self):
        http = mock.Mock(spec=["get"])
        pages = [[{"document_id": str(i)} for i in range(pc.PAGE)], [{"document_id": "last"}]]
        http.get.side_effect = [mock.Mock(status_code=200, json=mock.Mock(return_value=p)) for p in pages + [[]] * len(pc.KINDS)]
        rows = pc.fetch_signals("https://db.example/", "k", "2026-12-01", http=http)
        self.assertEqual((len(rows), http.get.call_count), (pc.PAGE + 1, len(pc.KINDS) + 1))


if __name__ == "__main__":
    unittest.main()
