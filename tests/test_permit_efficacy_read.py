import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import permit_efficacy_read as e  # noqa: E402


def item(seq, main, doc, state="정상"):
    return {"ITEM_SEQ": seq, "ITEM_NAME": f"품목{seq}", "CANCEL_NAME": state, "MAIN_ITEM_INGR": main,
            "EE_DOC_DATA": f'<DOC title="효능효과"><SECTION title=""><ARTICLE title="{doc[0]}"><PARAGRAPH><![CDATA[{doc[1]}]]></PARAGRAPH></ARTICLE></SECTION></DOC>'}


ITEMS = [item("1", "[M1]나다라", ("만성 체중 관리", "비만 환자")), item("2", "[M1]나다라|[M2]인슐린", ("제2형 당뇨병", "혈당조절")),
         item("3", "[M3]나다라마", ("비만", "비만")), item("4", "[M1]나다라", ("비만", "비만"), "취하")]


class Efficacy(unittest.TestCase):
    def go(self, complete=True):
        def fetch(_key, *, extra, on_page, **_kw):
            self.assertEqual(extra, {"entp_name": "가회사"})
            on_page(1, ITEMS, len(ITEMS))
            return {"complete": complete}
        return e.run("가회사", ["나다라"], ["체중", "비만", "당뇨"], "k", fetch=fetch)

    def test_same_ingredient_name_and_active_only(self):
        got = self.go()
        self.assertEqual((sorted(got["items"]), got["failed"]), (["1", "2"], ""))
        self.assertEqual(got["items"]["1"]["found"], {"체중": ["만성 체중 관리"], "비만": ["비만 환자"], "당뇨": []})
        self.assertEqual(got["items"]["2"]["found"]["당뇨"], ["제2형 당뇨병"])

    def test_cut_short_is_a_failure(self):
        self.assertTrue(self.go(complete=False)["failed"])

    def test_by_seq_reads_efficacy_and_dosage_of_that_item_only(self):
        asked, slept = [], []

        def fetch(_key, _page, *, extra):
            asked.append(extra["item_seq"])
            it = {**item(extra["item_seq"], "[M1]나다라", ("영양 공급", "유아")), "ENTP_NAME": "가회사",
                  "UD_DOC_DATA": '<DOC title="용법용량"><PARAGRAPH>성인 1회 1정</PARAGRAPH><PARAGRAPH>12세 미만은 복용하지 않는다</PARAGRAPH></DOC>'}
            return ([it] if extra["item_seq"] != "200000003" else [it, it]), 1
        got = e.by_seq(["200000001", "200000003", "200000002"], ["12세"], "k", fetch=fetch, sleep=slept.append)
        self.assertEqual((asked, slept), (["200000001", "200000003", "200000002"], [2, 2]))
        self.assertEqual(sorted(got["items"]), ["200000001", "200000002"])
        self.assertIn("200000003", got["failed"])                       # 한 줄로 오지 않으면 읽은 것으로 치지 않는다
        one = got["items"]["200000001"]
        self.assertEqual((one["state"], one["efficacy"], one["dosage"]), ("정상", ["효능효과", "영양 공급", "유아"], ["용법용량", "성인 1회 1정", "12세 미만은 복용하지 않는다"]))
        self.assertEqual((one["found"], one["found_dosage"]), ({"12세": []}, {"12세": ["12세 미만은 복용하지 않는다"]}))

    def test_by_seq_stops_at_the_first_refusal(self):
        asked = []

        def fetch(_key, _page, *, extra):
            asked.append(extra["item_seq"])
            raise e.permit.PermitApiError("막힘")
        self.assertTrue(e.by_seq(["200000001", "200000002"], [], "k", fetch=fetch, sleep=lambda _s: None)["failed"])
        self.assertEqual(len(asked), 1)

    def test_runs_only_by_hand_and_writes_nothing(self):
        wf = (ROOT / ".github/workflows/grm-mfds-permit-sync.yml").read_text(encoding="utf-8")
        self.assertEqual(wf.count("permit_efficacy_read.py"), 1)
        self.assertFalse([x for x in wf.splitlines() if "schedule" in x and "efficacy" in x])
        self.assertNotRegex((ROOT / "permit_efficacy_read.py").read_text(encoding="utf-8"), r"requests\.|SUPABASE")


if __name__ == "__main__":
    unittest.main()
