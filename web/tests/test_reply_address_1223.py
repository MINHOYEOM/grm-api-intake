"""지적 끝의 FDA 회신 주소를 화면에서만 뺀다 — 화면(JS)과 정적 페이지(파이썬)가 같은 결과를 낸다."""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB))
import grm_i18n  # noqa: E402
import render  # noqa: E402

EN = "Your products are misbranded under section 502 of the FD&C Act. If you have questions, email FDA at X@fda.hhs.gov."
EN_ADDR = (" Your written response and any pertinent documentation should be addressed to: A. Reviewer, Pharm.D., M.S. Branch "
           "Chief Center for Drug Evaluation and Research U.S. Food and Drug Administration Building 51, Room 5219 "
           "10903 New Hampshire Avenue Silver Spring, MD 20993")
KO = "귀사의 제품은 허위표시 의약품이다. 회신에는 재발 방지 방법을 적어라."
KO_ADDR = (" 귀하의 서면 회신과 관련 문서는 다음 앞으로 보내야 한다. A. Reviewer, Pharm.D. Branch Chief U.S. Food and Drug "
           "Administration Building 51 10903 New Hampshire Avenue Silver Spring, MD 20993")
CUT = [(EN + EN_ADDR, EN), (KO + KO_ADDR, KO), (EN + EN_ADDR + " U.S.A.", EN), (EN + EN_ADDR + "-0002…", EN),
       (EN + " Your response should be sent to the following address: B. Officer, U.S. Food & Drug Administration, 300 River "
        "Place Drive, Detroit, MI 48207 or emailed to B@fda.hhs.gov. If you have any questions, please contact B. Officer.", EN),
       (KO + " 회신은 다음 주소로 보내거나 이메일로 보내라. B, U.S. Food and Drug Administration, 300 River Place Drive, "
        "Detroit, MI 48207. 질문이 있으면 연락하라.", KO),
       (KO + " 귀사의 답변은 다음 주소로 보내십시오. U.S. Food and Drug Administration, Silver Spring, MD 20993", KO)]
KEEP = [EN, KO, "", EN + EN_ADDR + " You also failed to test each batch before release.",       # 주소 뒤에 지적이 이어진다
        KO + KO_ADDR + " 또한 출하 전 시험이 미흡했다.",
        "Your response was sent late. You manufacture drugs at your facility, 1 Main Street, Newark, NJ 07102.",   # 업체 주소
        EN + " Your response states samples were sent to Contract Lab, 5 Main Street, Newark, NJ 07102.",          # FDA 가 아니다
        "In your response, you stated records were sent to the Food and Drug Administration. Lot AB 12345 failed.",
        EN + EN_ADDR + " Additional findings follow." + " The firm did not clean equipment." * 40]                # 주소가 글 중간


def in_js(texts):
    script = ("var document={documentElement:{lang:'ko'}};\n" + grm_i18n.JS_BODY_SHIM
              + "\nprocess.stdout.write(JSON.stringify(" + json.dumps(texts) + ".map(function(t){"
              "return [_noAddr(t), _bodyText({finding_text_ko:t}), _altText({finding_text_ko:'가', finding_text:t})];})));")
    return json.loads(subprocess.run([shutil.which("node"), "-"], input=script.encode("utf-8"), capture_output=True,
                                     check=True).stdout.decode("utf-8"))


class ReplyAddressTest(unittest.TestCase):
    def test_address_block_is_left_out(self):
        for text, want in CUT:
            self.assertEqual(grm_i18n.hide_reply_address(text), want)

    def test_text_stays_when_it_is_not_the_reply_address_or_findings_follow(self):
        for text in KEEP:
            self.assertEqual(grm_i18n.hide_reply_address(text), text)

    @unittest.skipUnless(shutil.which("node"), "node 필요")
    def test_screens_give_the_same_text(self):
        texts = [t for t, _ in CUT] + KEEP
        for text, (cut, body, alt) in zip(texts, in_js(texts)):
            want = grm_i18n.hide_reply_address(text)
            self.assertEqual([cut, body, alt], [want] * 3)

    def test_static_pages_use_it_in_both_languages(self):
        row = {"text_ko": KO + KO_ADDR, "text_orig": EN + EN_ADDR}
        self.assertEqual(render.finding_body(row), KO)
        self.assertEqual(render.finding_body(row, "en"), EN)
        self.assertEqual(row["text_ko"], KO + KO_ADDR)      # 저장된 글은 그대로


if __name__ == "__main__":
    unittest.main()
