"""다음 쪽이 대문자 새 문장으로 시작하는 관찰을 잇는 규칙(2026-12-24).

저장된 483 상세 1,299행에 다음 쪽 머리말이 섞였고 그 자리의 관찰 글이 빠졌다. 원인은 둘이었다:
  ① 다음 쪽이 `Your firm…` 처럼 시작하면 잇지 않음  ② 제대로 이어도 옛 상세의 앞 80자와 다르면 되돌림.
글 조각은 저장된 FDA 483 전문의 줄 배열을 옮긴 것이다(사람·업체·주소는 예시로 바꿨다).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collect_fda_483 as c  # noqa: E402

HINTS = {"establishment_type": "Biological Drug Manufacturer", "fei_number": "", "firm_name": "Example"}

# fda483-107324 의 쪽 경계 — 머리말 → 서명란 → 본문 순서
HEADER = """
DEPART!\\fi:NT OF HEALTH AND HUMAl"I SERVICES
FOOD AND DRUG ADMINISTRATION
DISTRICT ADDRESS ANO PHONE NUMBER
100 Example ley Place , Sui t e 200
Example City, FL 30000
(400) 555-0100 Fax : (400) 555-0101
NAME ANO TITLE OF INDM OUAL TO WHOM REPORT ISSUED
Al ex Sample
Chi ef Sci ent ific Officer
DATE(S) OF INSPECTION
4/ 10/2017- 5/11/2017*
FEJNUMBER
3000000000
F IRM NAME
STREET ADDRESS
Example Clinic, LLC
CITY. STATE. ZIP CODE. COUITTRY
TYPE ESTABLISHMENT INSPECTED
Example City , FL 30000- 0906
Biological Drug Manufacturer
"""
FOOTER = """EMPLOYEE(S) SIGNATURE
DATE ISSUED
SEE REVERSE
Robin M Sample, I nvest i gat or
5111/2017 5/11/2017
OF THIS PAGE
FORM FDA 483 (09/08)
PREVIOUS EDmON OBSOLEJE
INSPECTIONAL OBSERVATIONS
PAGE 2 OF? PAGES
"""
PAGE = HEADER + FOOTER
JUNK = ("DISTRICT", "INDM", "SIGNATURE", "Sample", "OBSOLEJE", "Example City", "PAGE 2")

T1 = "Each batch of drug product required to be free of objectionable microorganisms is not tested."
T2 = "Clothing of personnel engaged in the processing of drug products is not appropriate."
OBS2 = f"OBSERVATION 2\n{T2}\nSpecifically, gowns are not sterile and are re-used throughout the day.\n"
NEXT = ("Your firm has failed to perform sterility and endotoxin testing on batches of injectable\n"
        "SVF product manufactured between 12/08/2015 and 04/17/2017.\n")


def rows(body: str) -> list[dict[str, str]]:
    return c._extract_483_observations_from_text(body, dict(HINTS))


class NextPageTest(unittest.TestCase):
    def assertClean(self, detail: str) -> None:
        for junk in JUNK:
            self.assertNotIn(junk, detail)

    def test_new_sentence_on_next_page_is_joined(self):
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically,\n{PAGE}{NEXT}{OBS2}")
        self.assertEqual([(o["number"], o["deficiency"]) for o in obs], [("1", T1), ("2", T2)])
        self.assertEqual(obs[0]["detail"],
                         "Specifically, Your firm has failed to perform sterility and endotoxin testing on batches "
                         "of injectable SVF product manufactured between 12/08/2015 and 04/17/2017.")

    def test_detail_that_started_with_header_is_replaced(self):
        # 표제 바로 뒤가 쪽 끝이다 — 옛 상세는 머리말로 시작했다(fda483-100419).
        obs = rows(f"OBSERVATION 1\n{T1}\n{PAGE}{NEXT}{OBS2}")
        self.assertTrue(obs[0]["detail"].startswith("Your firm has failed"), obs[0]["detail"])
        self.assertClean(obs[0]["detail"])

    def test_no_text_is_lost_before_or_after_the_boundary(self):
        first = "Specifically, the media fill was not performed for the filling line in 2016."
        obs = rows(f"OBSERVATION 1\n{T1}\n{first}\n{PAGE}{NEXT}{OBS2}")
        self.assertEqual(obs[0]["detail"], first + " " + " ".join(NEXT.split()))

    def test_open_ended_text_is_continued_in_the_last_observation(self):
        # 뒤에 관찰이 없어도 `Specifically,` 에서 끊긴 글은 이 관찰의 이어짐이다(fda483-107854).
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically,\n{PAGE}{NEXT}")
        self.assertTrue(obs[0]["detail"].startswith("Specifically, Your firm has failed"), obs[0]["detail"])

    def test_two_boundaries(self):
        third = "The records reviewed on 5/1/2017 were not signed by the operator.\n"
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically,\n{PAGE}{NEXT}{PAGE}{third}{OBS2}")
        self.assertIn("04/17/2017. The records reviewed on 5/1/2017", obs[0]["detail"])
        self.assertClean(obs[0]["detail"])

    def test_page_between_footer_and_next_header_is_not_dropped(self):
        # 머리말 → 서명란 → 본문 쪽 뒤에 서명란이 하나 더 있는 쪽 — 사이의 한 쪽 글이 통째로 빠졌다.
        last = "Your firm did not investigate the failing results that were found in 2016.\n"
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically, the first page ends here on 5/1/2017.\n{PAGE}"
                   f"{NEXT}{FOOTER}{HEADER}{last}{OBS2}")
        self.assertEqual(obs[0]["detail"], "Specifically, the first page ends here on 5/1/2017. "
                         + " ".join(NEXT.split()) + " " + last.strip())

    def test_footer_scrap_inside_the_dropped_page_does_not_cut_the_rest(self):
        last = "Your firm did not investigate the failing results that were found in 2016.\n"
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically, the first page ends here on 5/1/2017.\n{PAGE}"
                   f"{NEXT}PREVIOUS EDITION OBSOLETE\n{HEADER}{last}{OBS2}")
        self.assertTrue(obs[0]["detail"].endswith(" ".join(NEXT.split()) + " " + last.strip()), obs[0]["detail"])

    def test_scrap_that_would_cut_the_rest_is_not_inserted(self):
        # fda483-195406 — 서명 스탬프 판독 잔재(`yx bar oge ood oso`)를 끼우면 그 뒤 이름에서 잘려 B~D 항이 빠졌다.
        for scrap in ("yx bar oge ood oso\n", "yx bar oge ood oso ene se ee tt\n"):
            stop = "Robin Sample,\nFDA Center Employee\nor Employee of Other Federal Agencies\n"
            tail = "B. samples are logged into the logbook, but entries are not\nmade when samples are removed.\n"
            obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically, the first page ends here on 5/1/2017.\n{FOOTER}{scrap}"
                       f"{stop}{HEADER}{tail}{OBS2}")
            self.assertIn("B. samples are logged into the logbook, but entries are not made", obs[0]["detail"])

    def test_signer_scraps_between_blocks_are_not_text(self):
        scrap = "ion Robin Sample, FDA Ce nter Empl oye e or Empl oye e of O ther Fed eral Agencies\n"
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically, the first page ends here on 5/1/2017.\n{FOOTER}{scrap}"
                   f"{HEADER}{NEXT}{OBS2}")
        self.assertNotIn("nter Empl", obs[0]["detail"])
        self.assertIn("5/1/2017. Your firm has failed", obs[0]["detail"])

    def test_short_text_left_after_removing_the_header_is_kept(self):
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically, the hood was not certified in 2016.\n{PAGE}{OBS2}")
        self.assertEqual(obs[0]["detail"], "Specifically, the hood was not certified in 2016.")

    def test_footer_only_boundary(self):
        # 서명란만 있고 머리말이 없는 쪽(fda483-91290)
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically, the lot was made on 10/10/2014.\n{FOOTER}{NEXT}{OBS2}")
        self.assertIn("10/10/2014. Your firm has failed", obs[0]["detail"])
        self.assertClean(obs[0]["detail"])


class StopTest(unittest.TestCase):
    """다른 관찰·양식 글을 앞 관찰에 붙이지 않는다."""

    LOST = ("Compliant records are deficient in that they do not include the findings of the investigation.\n"
            "The complaint investigations were not conducted.\n")
    BODY = "Specifically, the root cause analysis did not result in a corrective action."

    def test_lost_heading_when_a_number_is_missing(self):
        # fda483-90268 — 2번 표제가 사라졌다. 1번 뒤에 3번이 오므로 새 문장을 잇지 않는다.
        obs = rows(f"OBSERVATION 1\n{T1}\n{self.BODY}\n{PAGE}{self.LOST}" + OBS2.replace("N 2", "N 3"))
        self.assertEqual(obs[0]["detail"], self.BODY)

    def test_last_observation_does_not_take_a_new_sentence(self):
        obs = rows(f"OBSERVATION 1\n{T1}\n{self.BODY}\n{PAGE}{self.LOST}")
        self.assertEqual(obs[0]["detail"], self.BODY)

    def test_title_followed_by_specifically_is_another_observation(self):
        # fda483-97132·100127 — 번호는 이어져도 `표제. Specifically,` 는 다른 관찰이다.
        lost = "Equipment and utensils are not maintained at appropriate intervals.\nSpecifically, the oven was not qualified.\n"
        obs = rows(f"OBSERVATION 1\n{T1}\n{self.BODY}\n{PAGE}{lost}{OBS2}")
        self.assertEqual(obs[0]["detail"], self.BODY)

    def test_form_notice_is_not_joined(self):
        for notice in ("This doc~menl lists observations made by the FDA representaiivc(s) during the inspection of it.\n",
                       "Use this ;hecK bo' to gei-,erate the recuired ·~83 statement on page\n1 for medical device\n"):
            obs = rows(f"OBSERVATION 1\n{T1}\n{self.BODY}\n{PAGE}{notice}{OBS2}")
            self.assertEqual(obs[0]["detail"], self.BODY)

    def test_broken_form_lines_are_skipped_but_long_prose_is_not(self):
        # 서명란 뒤에 깨진 이름·시설 유형 줄이 한 번 더 온다(fda483-84656·181933).
        broken = "Robin ltrei ter, l nveetigator\nBiological Drug Manu facturer\n"
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically,\n{PAGE}{broken}{NEXT}{OBS2}")
        self.assertTrue(obs[0]["detail"].startswith("Specifically, Your firm has failed"), obs[0]["detail"])
        # 가림 표기 REDACTION 이 여럿인 글줄은 양식 라벨이 아니다(fda483-85600).
        prose = ("SOP QC0900 samples state REDACTION (b)(4) REDACTION (b)(4) and this qualification has never been "
                 "performed for the samples pulled to represent REDACTION (b)(4) glass units.\n")
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically,\n{PAGE}{prose}{OBS2}")
        self.assertTrue(obs[0]["detail"].startswith("Specifically, SOP QC0900 samples"), obs[0]["detail"])


class KeepOldTest(unittest.TestCase):
    def test_prose_dropped_with_a_page_block_is_not_accepted(self):
        # 걷어낸 자리에 긴 글줄이 있으면 머리말이 아니다 — 옛 상세를 지킨다.
        lost = "The operator did not record the results of the media fill that was performed in the hood.\n"
        with mock.patch.object(c, "_join_footer_pages", lambda seg, est, nxt: seg.replace(lost, "")):
            seg = f"{T1}\nSpecifically, the hood was not certified in the year of 2016.\n{lost}"
            old = "Specifically, the hood was not certified in the year of 2016. " + lost.strip()
            self.assertEqual(c._full_observation_detail(seg, T1, old, HINTS), old)

    def test_header_only_detail_becomes_empty(self):
        # 상세가 없는 관찰 — 머리말이 상세 자리를 차지했다(fda483-132286).
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically,\n{PAGE}{OBS2}")
        self.assertEqual(obs[0]["detail"], "")

    def test_old_detail_is_kept_when_observation_words_would_be_lost(self):
        seg = "The title is here.\nSpecifically, the new text.\n"
        old = "Specifically, words that are only in the old detail."
        self.assertEqual(c._full_observation_detail(seg, "The title is here.", old, HINTS), old)

    def test_detail_without_page_break_is_unchanged(self):
        obs = rows(f"OBSERVATION 1\n{T1}\nSpecifically, the hood was not certified.\nYour firm agreed.\n{OBS2}")
        self.assertEqual(obs[0]["detail"], "Specifically, the hood was not certified. Your firm agreed.")


if __name__ == "__main__":
    unittest.main()
