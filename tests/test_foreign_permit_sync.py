#!/usr/bin/env python3
"""해외 허가 제품 받기(foreign_permit_sync) 표적 시험. 오프라인."""
from __future__ import annotations

import collections
import itertools
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import foreign_firm_link as fl  # noqa: E402
import foreign_maker_sync as fm  # noqa: E402
import foreign_permit_sync as fp  # noqa: E402

NDC = {"product_ndc": "1-1", "generic_name": "X", "labeler_name": "Acme, Inc.", "brand_name": "Alpha", "finished": True,
       "active_ingredients": [{"name": "X SODIUM", "strength": "1 mg/1"}], "product_type": "HUMAN PRESCRIPTION DRUG",
       "openfda": {"unii": ["U1"], "is_original_packager": [True], "spl_set_id": ["s"]}, "route": ["ORAL"],
       "marketing_start_date": "20200101", "application_number": "NDA000001"}


class HolderKey(unittest.TestCase):
    def test_only_case_punctuation_and_legal_spelling_are_equal(self):
        same = [("Hanmi Pharm. Co.,Ltd.", "HANMI PHARM CO., LTD"), ("Acme Corporation", "ACME CORP"),
                ("Acme S.A.", "ACME SA"), ("Acme B.V.", "acme bv"), ("MYUNG IN PHARM.CO.,LTD.", "Myung In Pharm Co., Ltd.")]
        for a, b in same:
            self.assertEqual(fp.holder_key(a), fp.holder_key(b), (a, b))
        differ = [("Celltrion, Inc.", "Celltrion USA, Inc."), ("Celltrion, Inc.", "Celltrion"),
                  ("Hanmi Pharm. Co., Ltd.", "Hanmi Pharmaceutical Co., Ltd."), ("Acme Inc", "Acme Ltd")]
        for a, b in differ:
            self.assertNotEqual(fp.holder_key(a), fp.holder_key(b), (a, b))


class Rows(unittest.TestCase):
    def test_ndc_selection(self):
        t = "2026-12-31"
        self.assertIsNone(fp.ndc_skip(NDC, t))
        for patch, why in (({"finished": False}, "unfinished"), ({"product_type": "BULK INGREDIENT"}, "not_human_rx_otc"),
                           ({"marketing_end_date": "20261230"}, "marketing_ended"),
                           ({"listing_expiration_date": "20251231"}, "listing_expired"),
                           ({"marketing_start_date": "20270101"}, "not_started"), ({"labeler_name": ""}, "no_key_or_firm")):
            self.assertEqual(fp.ndc_skip({**NDC, **patch}, t), why)
        self.assertIsNone(fp.ndc_skip({**NDC, "marketing_end_date": "20270101"}, t))

    def test_homeopathic_is_left_out_by_the_source_category(self):
        self.assertEqual(fp.ndc_skip({**NDC, "marketing_category": "UNAPPROVED HOMEOPATHIC"}, "2026-12-31"), "homeopathic")

    def test_same_ndc_is_merged_when_only_packages_differ(self):
        a = {**NDC, "product_id": "a", "listing_expiration_date": "20271231", "packaging": [{"description": "10 VIAL (1-1-1)"}]}
        b = {**a, "product_id": "b", "marketing_start_date": "20190101", "packaging": [{"description": "1 VIAL (1-1-2)"}],
             "openfda": {"spl_set_id": ["t"]}}
        for order in ([a, b], [b, a]):
            (row,) = fp.ndc_merge(order, {})
            self.assertEqual((row["product_key"], row["packages"], row["permit_date"], row["is_original_packager"],
                              row["source_ref"], row["label_ids"]),
                             ("1-1", ["1 VIAL (1-1-2)", "10 VIAL (1-1-1)"], "2019-01-01", True, "t", ["s"]))

    def test_same_ndc_stays_apart_when_permit_firm_or_ingredient_differs(self):
        for patch in ({"application_number": "NDA2"}, {"labeler_name": "Other"}, {"active_ingredients": [{"name": "Y"}]}):
            keys = [r["product_key"] for r in fp.ndc_merge([NDC, {**NDC, **patch}], {})]
            self.assertEqual(len(set(keys)), 2)
            self.assertTrue(all(k.startswith("1-1#") for k in keys))

    def test_firm_counts_one_line_per_permit(self):
        def row(src, key, permit, flag, country="US"):
            return {"source": src, "product_key": key, "country": country, "holder_key": "acme", "permit_no": permit,
                    "is_active": True, "is_original_packager": flag}
        rows = {"us_ndc": [row("us_ndc", "1", "NDA1", True), row("us_ndc", "2", "NDA1", False), row("us_ndc", "3", "M012", True),
                           row("us_ndc", "4", "ANDA9", False)],
                "us_drugsfda": [row("us_drugsfda", "NDA1-001", "NDA1", None)], "eu_ema": [row("eu_ema", "E", "EMEA/1", None, "EU")]}
        self.assertEqual(fp.firm_bases(rows), [["EU", "acme", ["EMEA/1"], 0, 0], ["US", "acme", ["NDA1"], 1, 1]])

    def test_repackager_is_read_from_the_source_flag_only(self):
        self.assertIs(fp.ndc_row(NDC, {})["is_original_packager"], True)
        self.assertIs(fp.ndc_row({**NDC, "openfda": {"unii": ["U1"]}}, {})["is_original_packager"], False)
        self.assertIsNone(fp.ndc_row({**NDC, "labeler_name": "RemedyRepack Inc.", "openfda": {}}, {})["is_original_packager"])

    def test_unii_only_when_unambiguous(self):
        two = {**NDC, "active_ingredients": [{"name": "X SODIUM"}, {"name": "Y"}], "openfda": {"unii": ["U1", "U2"]}}
        ids = fp.unii_names([NDC, two])
        self.assertEqual(ids, {"x sodium": "U1"})
        self.assertEqual(fp.ndc_row(two, ids)["ingr_ids"], ["U1", ""])
        self.assertEqual(fp.unii_names([NDC, {**NDC, "openfda": {"unii": ["U9"]}}]), {})

    def test_drugsfda_keeps_marketed_products(self):
        app = {"application_number": "ANDA012345", "sponsor_name": "ACME", "submissions": [
            {"submission_type": "SUPPL", "submission_status": "AP", "submission_status_date": "19990101"},
            {"submission_type": "ORIG", "submission_status": "AP", "submission_status_date": "20010203"}],
            "products": [{"product_number": "001", "brand_name": "A", "marketing_status": "Prescription", "route": "ORAL"},
                         {"product_number": "002", "brand_name": "A", "marketing_status": "Discontinued"}]}
        skipped = collections.Counter()
        rows = fp.drugsfda_rows(app, {}, skipped)
        self.assertEqual([r["product_key"] for r in rows], ["ANDA012345-001"])
        self.assertEqual((rows[0]["permit_date"], rows[0]["permit_kind"], dict(skipped)), ("2001-02-03", "ANDA", {"Discontinued": 1}))

    def test_idle_products_keep_their_own_status(self):
        app = {"application_number": "ANDA012345", "sponsor_name": "ACME", "products": [
            {"product_number": "001", "brand_name": "A", "marketing_status": "Discontinued"},
            {"product_number": "002", "brand_name": "A", "marketing_status": "None (Tentative Approval)"},
            {"product_number": "003", "brand_name": "A", "marketing_status": "Prescription"}]}
        rows = fp.drugsfda_rows(app, {}, collections.Counter(), idle=True)
        self.assertEqual([(r["product_key"][-3:], r["status_raw"], r["is_active"]) for r in rows],
                         [("001", "Discontinued", False), ("002", "None (Tentative Approval)", False)])

    def test_ema(self):
        r = {"category": "Human", "name_of_medicine": "G", "ema_product_number": "EMEA/H/C/1", "medicine_status": "Withdrawn",
             "active_substance": "a; b", "marketing_authorisation_developer_applicant_holder": "Acme B.V.",
             "marketing_authorisation_date": "05/02/2020"}
        row = fp.ema_row(r)
        self.assertEqual((row["ingr_names"], row["is_active"], row["permit_date"]), (["a", "b"], False, "2020-02-05"))
        self.assertIsNone(fp.ema_row({**r, "category": "Veterinary"}))


class Plan(unittest.TestCase):
    def test_sends_changed_and_marks_gone(self):
        new = [{"product_key": k, "content_sha": s} for k, s in (("a", "1"), ("b", "9"), ("c", "3"))]
        send, gone = fp.plan(new, {"a": "1", "b": "2", "d": "4"})
        self.assertEqual(([r["product_key"] for r in send], gone), (["b", "c"], ["d"]))

    def test_shrunken_source_stops_before_any_write(self):
        calls = []

        class S:
            def shas(self, s):
                return {str(i): "x" for i in range(100)} if s == "eu_ema" else {}

            def rpc(self, fn, body):
                calls.append(fn)
        rows = {s: [{"product_key": "1", "content_sha": "x"}] for s in fp.SOURCES}
        with self.assertRaises(fp.SourceIncomplete):
            fp.save(S(), rows, {"source_updated": {}}, "2026-12-31")
        self.assertEqual(calls, [])


class Links(unittest.TestCase):
    def _go(self, dom, firms):
        return {(r["entp_key"], r["holder_key"]): (r["status"], r["basis"], r["relation"])
                for r in fl.propose(dom, [(c, fp.holder_key(n), n, 1) for c, n in firms])}

    def test_only_the_same_legal_name_is_automatic(self):
        got = self._go([("셀트리온", "CELLTRION, INC."), ("셀트리온제약", "Celltrion Pharm, Inc.")],
                       [("US", "CELLTRION INC"), ("US", "CELLTRION"), ("US", "CELLTRION USA, Inc."),
                        ("EU", "Celltrion Healthcare Hungary Kft."), ("US", "Cellect Inc")])
        self.assertEqual({k for k, v in got.items() if v[0] == "auto"}, {("셀트리온", "celltrion inc")})
        self.assertEqual(got[("셀트리온", "celltrion usa inc")], ("candidate", "same_name_other_form", "affiliate"))
        self.assertEqual(got[("셀트리온", "celltrion healthcare hungary kft")][0], "candidate")
        self.assertNotIn(("셀트리온", "cellect inc"), got)

    def test_korean_arm_and_bare_or_shared_names_are_not_automatic(self):
        got = self._go([("암젠코리아", "Amgen Inc"), ("머크", "Merck"), ("가", "Twin Co., Ltd."), ("나", "TWIN CO LTD")],
                       [("US", "AMGEN INC"), ("US", "MERCK"), ("US", "Twin Co., Ltd.")])
        self.assertEqual({v[0] for v in got.values()}, {"candidate"})
        self.assertEqual(got[("암젠코리아", "amgen inc")][2], "parent_group")


def _spl(sites: str, text: str = "", version: str = "1", set_id: str = "AB") -> bytes:
    def prod(code, appl):
        return (f'<subject><manufacturedProduct><manufacturedProduct><code code="{code}"/><name>P{code}</name></manufacturedProduct>'
                f'<subjectOf><approval><id extension="{appl}"/></approval></subjectOf></manufacturedProduct></subject>')
    return (f'<document xmlns="urn:hl7-org:v3"><setId root="{set_id}"/><versionNumber value="{version}"/><effectiveTime value="20260102"/><author><assignedEntity>'
            f'<representedOrganization><name>Seller Inc</name>{sites}</representedOrganization></assignedEntity></author>'
            f'{prod("1-1", "NDA1")}{prod("1-2", "NDA2")}<text>{text}</text></document>').encode()


def _site(name: str, duns: str, op: str, code: str) -> str:
    return (f'<assignedEntity><assignedOrganization><assignedEntity><assignedOrganization><id extension="{duns}"/><name>{name}</name>'
            f'</assignedOrganization><performance><actDefinition><code displayName="{op}"/><product><manufacturedProduct>'
            f'<manufacturedMaterialKind><code code="{code}"/></manufacturedMaterialKind></manufacturedProduct></product>'
            f'</actDefinition></performance></assignedEntity></assignedOrganization></assignedEntity>')


class Makers(unittest.TestCase):
    NAMES = {"acme pharm inc"}

    def _go(self, raw, duns=frozenset()):
        got, _sites = fm.settle(fm.rows_of(fm.parse_label(raw), "rx", set(duns), self.NAMES), {n: "에이" for n in self.NAMES}, set(duns))
        return [(r["product_code"], r["maker_id"], r["roles"], r["basis"]) for r in got]

    def test_site_field_is_read_per_product(self):
        raw = _spl(_site("Acme Pharm, Inc.", "9", "API MANUFACTURE", "1-1") + _site("ACME PHARM INC", "9", "analysis", "1-1")
                   + _site("Acme Pharma Inc", "8", "manufacture", "1-2"))
        self.assertEqual(self._go(raw), [("1-1", "9", ["analysis", "api_manufacture"], "label_field")])
        self.assertEqual(len(self._go(raw, {"8"})), 2)      # 사람이 확인한 번호

    def test_same_number_joins_other_spellings_but_similar_names_alone_do_not(self):
        raw = _spl(_site("Acme Pharm, Inc.", "9", "manufacture", "1-1") + _site("Acme Pharma. Inc.", "9", "manufacture", "1-2"))
        self.assertEqual([x[0] for x in self._go(raw)], ["1-1", "1-2"])
        self.assertEqual(self._go(_spl(_site("Acme Pharma. Inc.", "9", "manufacture", "1-2"))), [])

    def test_site_without_a_product_is_used_only_when_the_label_has_one_product(self):
        raw = _spl(_site("Acme Pharm, Inc.", "9", "manufacture", "")).replace(b'<code code=""/>', b"")
        self.assertEqual(self._go(raw), [])
        one = raw[:raw.rindex(b"<subject>")] + raw[raw.rindex(b"</subject>") + 10:]
        self.assertEqual([x[0] for x in self._go(one)], ["1-1"])

    def test_text_names_the_site_after_the_license_number(self):
        text = "Manufactured by: Other Co, CA License Number 2070 at: Acme Pharmaceutical Co., Ltd. 1 Road Seoul, Korea"
        self.assertEqual(self._go(_spl("", text)), [])
        self.assertEqual({x[1] for x in self._go(_spl("", text), {"name:acme pharmaceutical co ltd"})}, {"name:acme pharmaceutical co ltd"})

    def test_text_only_when_the_label_has_no_site_field(self):
        text = "Manufactured by: Acme Pharm, Inc. 82, Some-ro, Republic of Korea"
        self.assertEqual(self._go(_spl("", text)), [(c, "name:acme pharm inc", ["manufacture"], "label_text") for c in ("1-1", "1-2")])
        self.assertEqual(self._go(_spl(_site("Other Co", "7", "manufacture", "1-1"), text)), [])
        for t in ("Licensed from Acme Pharm, Inc. Seoul, Korea", "Manufactured by: Acme Pharm, Inc. New Jersey, USA",
                  "Manufactured by: Acme Pharm Incheon Seoul, Korea", "Manufactured by: Other Co for Acme Pharm, Inc. Korea"):
            self.assertEqual(self._go(_spl("", t)), [], t)

    def _latest(self, *raws, stats=None):
        stats = collections.Counter() if stats is None else stats
        rows = fm.latest([("rx", fm.parse_label(r)) for r in raws], set(), self.NAMES, stats)
        rows, sites = fm.settle(rows, {n: "에이" for n in self.NAMES}, set())
        return [(r["label_id"], r["product_code"], r["maker_id"]) for r in rows], [s["maker_id"] for s in sites]

    def test_only_the_highest_version_of_a_label_is_used(self):
        """새 판에서 제조소가 빠지면 옛 판의 줄도, 옛 판에서 얻은 회사 번호도 남지 않는다."""
        text = "Manufactured by: Acme Pharm, Inc. 82, Some-ro, Republic of Korea"
        old = _spl(_site("Acme Pharm, Inc.", "9", "manufacture", "1-1"), text, "9")
        moved = _spl(_site("Other Co", "7", "manufacture", "1-1"), text, "10")      # 칸은 바뀌고 본문에만 남음
        gone = _spl("", "", "11")
        kept = _spl(_site("Acme Pharm, Inc.", "9", "manufacture", "1-2"), "", "12")
        other = _spl("", text, "1", "CD")                                           # 본문에만 적힌 다른 라벨
        for order in itertools.permutations([old, moved]):
            self.assertEqual(self._latest(*order), ([], []))
        for order in itertools.permutations([old, moved, gone]):
            self.assertEqual(self._latest(*order), ([], []))
        for order in itertools.permutations([old, moved, kept, other]):
            stats = collections.Counter()
            rows, sites = self._latest(*order, stats=stats)
            self.assertEqual(rows, [("ab", "1-2", "9"), ("cd", "1-1", "name:acme pharm inc"), ("cd", "1-2", "name:acme pharm inc")])
            self.assertEqual(sites, ["9", "name:acme pharm inc"])
            self.assertEqual((stats["old_versions"], stats["same_version_copies"]), (2, 0))

    def test_copies_are_counted_the_same_in_any_order(self):
        a, b = _spl(_site("Acme Pharm, Inc.", "9", "manufacture", "1-1"), "", "1"), _spl("", "", "2")
        for order in set(itertools.permutations([a, a, b, b])):
            stats = collections.Counter()
            self.assertEqual(self._latest(*order, stats=stats), ([], []))
            self.assertEqual((stats["old_versions"], stats["same_version_copies"]), (2, 1))

    def test_label_without_a_version_is_unreadable(self):
        for raw in (_spl("", "", ""), _spl("", "", "x"), _spl("", "", "1", "")):
            with self.assertRaises(fm.ET.ParseError):
                fm.parse_label(raw)

    def test_only_automatic_names_become_sites(self):
        names = fm.exact_names([("에이", "Acme Pharm, Inc."), ("비코리아", "Beta Inc"), ("씨", "Gamma")])
        self.assertEqual(names, {"acme pharm inc": "에이"})
        rows = [{"maker_id": "9", "maker_name": "ACME PHARM INC"}, {"maker_id": "8", "maker_name": "Other"},
                {"maker_id": "7", "maker_name": "Acme Pharm Inc"}]
        self.assertEqual([x["maker_id"] for x in fm.sites_of(rows, names, {"7"})], ["9"])


class Workflow(unittest.TestCase):
    def test_schedule_is_off_by_default(self):
        for name, var in (("permit", "PERMIT"), ("maker", "MAKER")):
            wf = (ROOT / ".github" / "workflows" / f"grm-foreign-{name}-sync.yml").read_text(encoding="utf-8")
            self.assertIn(f"github.event_name == 'schedule' && vars.ENABLE_FOREIGN_{var}_SYNC == 'true'", wf)
            self.assertNotRegex(wf, r"(?m)^\s+branches:")


if __name__ == "__main__":
    unittest.main()
