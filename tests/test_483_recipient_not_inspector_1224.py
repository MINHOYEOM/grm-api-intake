"""[12-24] 수신인란(업체 사람) 이름이 실사관으로 들어간 6건 — 서명란 밖 이름은 넣지 않는다.

앞 쪽 꼬리의 `SEE REVERSE`·`DATE ISSUED` 가 다음 쪽 머리말 수신인 이름에 서명 마커 확증을 줘서 학위 후보로 들어갔다."""
from __future__ import annotations

import unittest

import collect_fda_483 as c

FOOT = "SEE REVERSE\nOF THIS PAGE\nEMPLOYEE(S) SIGNATURE\nStephanie A Slater, Investigator\nDATE ISSUED\n9/27/2018\n"
HEAD = "FEI NUMBER\n3013316698\n"


def page2(recipient: str, label="NAME AND TITLE OF INDIVIDUAL TO WHOM REPORT ISSUED", sep=" ", rest="FIRM NAME\nX Inc\nSTREET ADDRESS 1 Main St\nCITY, STATE\n"):
    return FOOT + HEAD + label + sep + recipient + "\n" + rest


class RecipientNotInspectorTest(unittest.TestCase):
    def names(self, body):
        return c._extract_483_inspectors(body)

    def check(self, recipient, **kw):
        self.assertEqual(self.names(page2(recipient, **kw)), ["Stephanie A Slater"], recipient)

    def test_pharmacist_in_charge_120705(self):
        self.check("Amy L. Summers , Pharm.D ., Pharmacist In Charge")

    def test_owner_98830(self):
        self.check("Raymond P. Jajeh, Pharm.D. , Owner", label="NAME AND TITLE OF INDVIDUAL TO WHOM REPORT ISSUED", sep="\n")

    def test_director_133066(self):
        self.check("Nancy J. Costlow, PharmD, RPh, Director", label="NAME AND TITLE OF INDIVIDUAL TO Whom Report ISSUED")

    def test_pharmacist_in_charge_91384(self):
        self.check("TO: Curtis M. Boxley, Pharm. D, Pharmacist In Charge.")

    def test_general_manager_with_garbled_label_186633(self):
        self.check("Hongwei Wang, Ph. D., General Manager", label="NAME AN> TTn.liOF l~\nTO WHOM RE.POAT \u259691.50", sep="\n")

    def test_label_garbled_beyond_recognition_186633(self):
        # 라벨이 알아볼 수 없게 깨져도 업체 직함(General Manager)이 붙은 학위 이름은 넣지 않는다
        self.check("Hongwei Wang, Ph. D., Eeneral Manager", label="NAME A.fG 1TT\\.E OF ll'CXYI~ TOYt'HON REPORT IIS.aUCO", sep="\n")

    def test_degree_only_name_inside_recipient_zone_without_company_title(self):
        # 직함이 쪽 끝에서 잘려도 수신인 칸 안이면 넣지 않는다
        self.check("Garry Morefield, Ph.D.")

    def test_system_notification_letter_addressee_107407(self):
        body = ("EMPLOYEE(S) SIGNATURE James M Mason, Investigator\nDATE ISSUED\n8/29/2017\n\n \n\nDate: September 14, 2017\n\n"
                "Garry Morefield, Ph.D.\nUS Specialty Formulations LLC\n116 Research Dr\nBethlehem, PA 18015-4731\n\n"
                "Subject: System Notification\n\nDear Garry Morefield, Ph.D.,\n\nWe are notifying you that due to a technical error\n")
        self.assertEqual(self.names(body), ["James M Mason"])

    def test_fda_staff_with_degree_and_fda_title_is_kept(self):                   # 회귀 방지
        body = ("SEE REVERSE\nEMPLOYEE(S) SIGNATURE\nMadushini Dharmasena, Ph.D., Senior\nPharmaceutical Quality Assessor\n"
                "Yetao Jin, Ph.D., Chemist\nCynthia Jim, Consumer Safety Officer\nDATE ISSUED\n03/22/2022\n")
        self.assertEqual(self.names(body), ["Madushini Dharmasena", "Yetao Jin", "Cynthia Jim"])

    def test_degree_only_signer_outside_recipient_zone_is_still_kept(self):       # 서명란 밖 학위 이름 규칙은 그대로
        body = "SEE REVERSE\nOF THIS PAGE\nEMPLOYEE(S) SIGNATURE\nMadushini Dharmasena, Ph.D.,\nDATE ISSUED\n03/22/2022\n"
        self.assertEqual(self.names(body), ["Madushini Dharmasena"])


if __name__ == "__main__":
    unittest.main()
