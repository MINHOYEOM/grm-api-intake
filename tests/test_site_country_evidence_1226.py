"""원문 주소에서 제조소 나라를 읽는다(site_country_evidence) — 경고서한·483·식약처 행정처분.

실제 문서의 주소 표기를 옮기되 수신인 이름은 넣지 않는다.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import collect_intake as ci  # noqa: E402
import collect_mfds_admin_action as admin  # noqa: E402
import raw_body_followup as rbf  # noqa: E402
import site_country_evidence as sce  # noqa: E402

_ISSUED = " Issuing Office: Center for Drug Evaluation and Research (CDER) United States WARNING LETTER Dear Sir or Madam: "


def _letter(recipient: str, body: str) -> str:
    return f"Recipient: {recipient}{_ISSUED}{body}"


_DE_TO_US = _letter(
    "Foo AG Else-Kroner-Str. 1 61352 Bad Homburg Germany",
    "The U.S. Food and Drug Administration inspected your drug manufacturing facility, Foo USA, LLC, FEI 1000000001, "
    "at 2085 N Hawthorne Ave, Melrose Park, IL, from June 4 to 9, 2025. This warning letter summarizes")
_US_TO_IN = _letter(
    "Foo Inc. 1 Main St. Bridgewater, NJ 08807 United States",
    "The U.S. Food and Drug Administration (FDA) inspected your drug manufacturing facility, Bar Ltd., FEI 3000000001, "
    "at 54/1 Budihal Village, Nelamangala, Bengaluru, Karnataka, India, from May 5 to 9, 2025. This warning letter")
_NO_COUNTRY_OTHER_PLACE = _letter(
    "Foo NV Broekstraat 31 1000 Brussels Belgium",
    "The U.S. Food and Drug Administration (FDA) inspected your drug manufacturing facility, Foo SA, FEI 3000000002, "
    "at Calle 14 No. 229 Parque Industrial Pilar, Lote 13, Pilar, Buenos Aires, from May 5 to 9, 2025. This warning")
_NO_COUNTRY_SAME_PLACE = _letter(
    "Foo Pharmaceutical No. 24 Tongjiaxing Road Nanjing 210009 China",
    "The U.S. Food and Drug Administration (FDA) inspected your drug manufacturing facility, Foo Pharmaceutical, "
    "FEI 3000000003, at No. 24 Tongjiaxing Road, Nanjing, Jiangsu, from May 5 to 9, 2025. This warning letter")
_NO_FACILITY = _letter("Foo Lab 1 Main St. United States",
                       "This is to advise you that FDA reviewed your website at www.example.com in June 2025.")


class AddressCountryTest(unittest.TestCase):

    def test_addresses(self):
        for address, want in (
            ("2085 N Hawthorne Ave, Melrose Park, IL", sce.US),
            ("20 Dan Rd, Canton, MA 02021", sce.US),
            ("400 Campus Drive, Somerset, New Jersey", sce.US),
            ("1300 South Patterson Drive, Bloomington, Indiana, U.S.", sce.US),
            ("1 Main St, Albuquerque, New Mexico", sce.US),
            ("No. 16 Street No. 5, Thuan Giao Ward, Ho Chi Minh, Vietnam", "Vietnam"),
            ("9258 South Prosperity Road, West Jordan", ""),   # 유타주 도시
            ("Road 357, Km 0.8, Maricao, PR 00606", sce.PUERTO_RICO),
            ("Road 127, Km. 12.7, Guayanilla, Puerto Rico", sce.PUERTO_RICO),
            ("Pithampur, District Dhar, Madhya Pradesh 454775, India", "India"),
            ("399 Woodall Way, Woodstock, N4T 0K9, Ontario, Canada", "Canada"),
            ("Km 19 No. 03, Santo Domingo, 11606, Dominican Republic", "Dominican Republic (the)"),
            # 나라가 안 적힌 주소는 도시 이름으로 짐작하지 않는다.
            ("Calle 14 No. 229, Pilar, Buenos Aires", ""),
            ("", ""),
        ):
            with self.subTest(address=address):
                self.assertEqual(sce.address_country(address), want)


class WarningLetterFacilityTest(unittest.TestCase):

    def test_facility_address_beats_recipient(self):
        self.assertEqual(ci.wl_recipient_country(_DE_TO_US), "Germany")
        self.assertEqual(ci.wl_facility_country(_DE_TO_US), sce.US)
        self.assertEqual(ci.wl_facility_country(_US_TO_IN), "India")

    def test_facility_without_country(self):
        self.assertEqual(ci.wl_facility_country(_NO_COUNTRY_OTHER_PLACE), "")
        self.assertEqual(ci.wl_facility_country(_NO_COUNTRY_SAME_PLACE), "China")

    def test_us_town_named_like_a_country(self):
        self.assertEqual(sce.wl_site_country("1 Main St, Lebanon", "Foo 1 Main St Lebanon, NJ United States",
                                             sce.US), sce.US)
        self.assertEqual(sce.wl_site_country("1 Main St, Lebanon", "Foo Dallas, TX United States", sce.US), "")
        self.assertEqual(sce.wl_site_country("12 Hamra St, Beirut, Lebanon", "Foo Beirut Lebanon", "Lebanon"), "Lebanon")

    def test_letter_without_facility_keeps_recipient(self):
        self.assertIsNone(ci.wl_facility_country(_NO_FACILITY))

    def _item(self, **kw):
        return ci.build_wl_item(
            firm="Foo", posted_raw="03/05/2025", letter_date_raw="03/05/2025", issuing_office="CDER",
            subject="CGMP", wl_href="https://www.fda.gov/x-1", office_verdict="keep",
            excerpt=None, full=None, record_tier=False, recipient_country="Germany", **kw)

    def test_item_and_rebuild(self):
        self.assertEqual(self._item().site_country, "Germany")
        self.assertNotIn("facility_country", self._item().raw_payload)
        for value in (sce.US, ""):
            with self.subTest(value=value):
                item = self._item(facility_country=value)
                self.assertEqual(item.site_country, value)
                self.assertEqual(item.raw_payload["recipient_country"], "Germany")
                again = rbf.rebuild_wl_item(dict(item.raw_payload), record_tier=False)
                self.assertEqual(again.site_country, value)


_FORM = ("DISTRICT ADDRESS AND PHONE NUMBER\n22201 23rd Drive SE\nBothell, WA 98021\nFEI NUMBER\n3000000000\n"
         "FIRM NAME\nFoo\nSTREET ADDRESS\n{addr}\nTYPE ESTABLISHMENT INSPECTED\nProducer\n"
         "This document lists observations made by the FDA")


class Form483CountryTest(unittest.TestCase):

    def test_form_address_box(self):
        for addr, want in (
            ("6007 244th St. SW\nCITY, STATE AND ZIP CODE\nMountlake Terrace, WA 98043", sce.US),
            ("40400 Harts Lake\nRoy, WA\n98580-9182", sce.US),
            ("Tp 86, Ring Road\nTYPE\nAhmedabad, Gujarat, 382210, India", "India"),
            ("A-239\nNavi Mumbai-400710, India", "India"),
            ("129 Oxford Road,\nCorner Northwold Rd", ""),
            ("Silver Spring, MD 20993\n129 Oxford Road", ""),
            ("Roy, WA 98580\nAhmedabad, India", ""),
        ):
            with self.subTest(addr=addr):
                self.assertEqual(sce.form_483_country(_FORM.format(addr=addr)), want)

    def test_district_office_is_not_the_firm(self):
        self.assertEqual(sce.form_483_country("Bothell, WA 98021\nFEI NUMBER\nThis document lists"), "")
        self.assertEqual(sce.form_483_country(""), "")


class MfdsAdminCountryTest(unittest.TestCase):

    def _raw(self, **kw):
        return {"ADDR": "경기도 용인시 처인구 예시로 1", "ADM_DISPS_NAME": "해당품목 제조업무정지 3개월",
                "EXPOSE_CONT": "기준서 미준수", "BEF_APPLY_LAW": "약사법 제38조", **kw}

    def test_domestic_manufacturer(self):
        self.assertEqual(admin._site_country(self._raw()), "대한민국")
        self.assertEqual(admin._site_country(self._raw(
            BEF_APPLY_LAW="의약품등의 제조업 및 수입자의 시설기준령 제3조")), "대한민국")

    def test_import_or_no_address_stays_empty(self):
        for kw in ({"ADM_DISPS_NAME": "해당품목 수입업무정지 3개월"},
                   {"ADM_DISPS_NAME": "해당품목 제조·수입업무정지 1개월"},
                   {"EXPOSE_CONT": "수입한 의약품의 품질검사 미실시"},
                   {"ADDR": ""}, {"ADM_DISPS_NAME": "과태료"}):
            with self.subTest(kw=kw):
                self.assertEqual(admin._site_country(self._raw(**kw)), "")


if __name__ == "__main__":
    unittest.main()
