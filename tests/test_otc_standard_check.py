"""표준제조기준 측정 도구. 오프라인."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import otc_standard_check as o  # noqa: E402


class Otc(unittest.TestCase):
    def test_caution_wording(self):
        ibu, pse = {"이부프로펜"}, {"슈도에페드린염산염"}
        new = "호산구 증가 및 전신 증상 동반 약물 반응(DRESS): 열, 발진, 림프절 병증"
        for text, want in ((new, "있음"), ("전신 증상을 동반한 호산구 증가증(드레스증후군)", "다른 말로 있음"), ("발진, 가려움", "없음")):
            self.assertEqual(o.cautions(text, 3, ibu), {"DRESS": want}, text)
        for text, want in (("중증[심한 증상] 급성 또는 만성 신장(콩팥)질환/신부전 환자", "있음"), ("심한 고혈압 환자", "없음")):
            self.assertEqual(o.cautions(text, 3, pse), {"신장질환": want}, text)
        old = "피부를 통하여 흡수될 경우 중독증상이 나타날 수 있으므로 넓은 부위"
        self.assertEqual(o.cautions(old, 13, {"살리실산메틸"}), {"넓은 부위": "옛 문장"})
        self.assertEqual(o.cautions("", 4, ibu), {})

    def test_cold_symptom_needs_its_ingredient(self):
        got = {"ok": True, "short": []}
        self.assertEqual(o.unsupported({"ok": False, "short": []}, set()), [])
        self.assertNotIn("기침", o.unsupported(got, {"덱스트로메토르판브롬화수소산염수화물"}))
        self.assertIn("기침", o.unsupported(got, {"이부프로펜"}))

    def test_runs_only_by_hand_and_writes_nothing(self):
        wf = (ROOT / ".github/workflows/grm-mfds-permit-sync.yml").read_text(encoding="utf-8")
        self.assertEqual(wf.count("otc_standard_check.py"), 1)
        for line in wf.splitlines():
            if "schedule" in line:
                self.assertNotIn("otc", line)
        src = (ROOT / "otc_standard_check.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"requests\.(?:post|patch|delete)|SUPABASE|apply")
        for p in (ROOT / ".github/workflows").glob("*.yml"):
            if p.name != "grm-mfds-permit-sync.yml":
                self.assertNotIn("otc_standard_check", p.read_text(encoding="utf-8"), p.name)

    def test_targets(self):
        t = json.loads(o.TARGETS.read_text(encoding="utf-8"))
        seqs = [s for items in t.values() for s in items]
        self.assertEqual((len(t), len(seqs), len(set(seqs))), (57, 250, 250))
        self.assertTrue(all(re.fullmatch(r"\d{9}", s) for s in seqs))


if __name__ == "__main__":
    unittest.main()
