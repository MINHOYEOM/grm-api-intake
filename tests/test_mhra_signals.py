"""영국 MHRA 안전성 안내(243) — 사람이 확인한 글만 싣고, 새 글·고친 글은 이슈로만, 목록을 못 읽으면 확인 시각을 올리지 않는다. 오프라인."""
import contextlib
import datetime as dt
import io
import json
import re
import unittest
from pathlib import Path
from unittest import mock

import mhra_signals as m

ROOT = Path(__file__).resolve().parent.parent
UP = (ROOT / "web/migrations/243_member_signal_mhra.sql").read_text(encoding="utf-8")
DOWN = (ROOT / "web/migrations/rollback/243_member_signal_mhra_down.sql").read_text(encoding="utf-8")
WF = (ROOT / ".github/workflows/grm-mhra-signals.yml").read_text(encoding="utf-8")
TODAY = dt.date(2027, 1, 6)


def listing(*new, drop=()):
    """지금 싣는 글 + new + 옛 글로 채운 목록."""
    rows = [{"link": m.PATH + r["link"], "title": r["title"], "public_timestamp": r["published"] + "T10:00:00Z"} for k, r in m.RULES.items() if k not in drop]
    rows += [{"link": m.PATH + a, "title": t, "public_timestamp": on + "T10:00:00Z"} for a, t, on in new]
    return {"results": rows + [{"link": f"{m.PATH}old-{i}", "title": "Old", "public_timestamp": "2024-01-01T00:00:00Z"} for i in range(100)]}


class Rules(unittest.TestCase):
    def test_every_rule_is_whole(self):
        self.assertEqual(len(m.RULES), 7)
        self.assertNotIn("isotretinoin", json.dumps(m.RULES).lower())           # 영국의 처방 제도 이야기라 뺐다
        for k, r in m.RULES.items():
            with self.subTest(k):
                self.assertRegex(k, r"^[a-z0-9-]+$")
                self.assertRegex(r["link"], r"^[a-z0-9-]+$")
                self.assertTrue(k.endswith(r["published"][:7]) and r["title"] and r["ko"] and r["en"] and r["names"])
                self.assertEqual(bool(r["lines"]), not r.get("joins"))
                self.assertNotRegex(r["en"], "[가-힣]")
                for line in r["lines"]:
                    self.assertEqual(len(line), 4)
                    self.assertRegex(line[0] + line[2], "[가-힣]")
                    self.assertNotRegex(line[1] + line[3], "[가-힣]")
                    self.assertNotRegex(line[0] + line[2], "우리|해당|바꿔야|변경허가")

    def fits(self, key, atc, name, eng, chart=""):
        return bool(re.search(m.RULES[key]["only"], f"{atc}|{name}|{chart}|{eng}", re.I | re.S))

    def test_nasal_only(self):
        k = "nasal-decongestants-2026-04"
        self.assertTrue(self.fits(k, "R01AA07", "가상액", "Xylometazoline Hydrochloride"))
        self.assertTrue(self.fits(k, "", "가상큐액", "Chlorpheniramine Maleate/Xylometazoline Hydrochloride", "무색 투명한 점비액제"))
        self.assertFalse(self.fits(k, "S01GA04", "가상점안액", "Oxymetazoline Hydrochloride", "무색의 점안제"))
        self.assertFalse(self.fits(k, "D11AX27", "가상크림", "Oxymetazoline Hydrochloride"))

    def test_finasteride_and_dutasteride_as_the_article_names_them(self):
        k = "finasteride-dutasteride-2026-05"
        for name, eng in (("가상정1밀리그램", "Finasteride"), ("가상정", "Finasteride"), ("가상정5밀리그램", "Finasteride"), ("가상연질캡슐0.5밀리그램", "Dutasteride"),
                          ("가상캡슐", "Dutasteride/Tamsulosin Hydrochloride"), ("가상캡슐", "Tamsulosin Hydrochloride/Dutasteride")):
            self.assertTrue(self.fits(k, "G04CB01", name, eng), name + eng)
        for name, eng in (("가상스프레이", "Finasteride"), ("가상정 0.2mg", "Finasteride"), ("가상정1.3밀리그램", "Finasteride"), ("가상정1.5밀리그램", "Finasteride"),
                          ("가상정", "Finasteride/Minoxidil"), ("가상정0.5/5밀리그램", "Dutasteride/Tadalafil")):
            self.assertFalse(self.fits(k, "", name, eng), name + eng)

    def test_same_advice_as_the_ema_goes_to_that_row(self):
        import ema_signals
        joined = {k: r["joins"] for k, r in m.RULES.items() if r.get("joins")}
        self.assertEqual(joined, {"progestogens-2026-12": "20167@2026-07"})
        self.assertEqual(ema_signals.RULES["20167@2026-07"]["names"], m.RULES["progestogens-2026-12"]["names"])
        # 세마글루티드는 권고가 달라 두 줄이다
        self.assertEqual([k for k, r in m.RULES.items() if "semaglutide" in r["names"]], ["glp1-pancreatitis-2026-01", "semaglutide-naion-2026-02"])


class Read(unittest.TestCase):
    def test_new_and_edited_articles_are_told(self):
        rows = listing(("new-one", "New one", "2027-01-05"), ("seen", "Seen", "2026-12-29"))
        dom = m.RULES["domperidone-2026-07"]["link"]
        next(x for x in rows["results"] if x["link"].endswith(dom))["public_timestamp"] = "2027-01-04T09:00:00Z"
        got = {x["id"]: x["why"] for x in m.to_check(m.articles(rows), TODAY)}
        self.assertEqual(set(got), {"mhra:new-one@2027-01-05", f"mhra:{dom}@2027-01-04"})
        self.assertIn("RULES", got["mhra:new-one@2027-01-05"])
        self.assertIn("고쳤다", got[f"mhra:{dom}@2027-01-04"])

    def test_a_missing_article_is_told_for_a_year(self):
        found = m.articles(listing(drop=("domperidone-2026-07",)))
        self.assertEqual([x["id"] for x in m.to_check(found, TODAY)], ["mhra-gone:domperidone-2026-07"])
        self.assertEqual(m.to_check(found, dt.date(2027, 8, 1)), [])

    def test_a_changed_layout_stops(self):
        for bad in ({}, [], {"results": []}, {"results": [{"link": "/x", "title": "t", "public_timestamp": "2026-01-01"}] * 100},
                    {"results": [{"link": m.PATH + "x", "title": "t", "public_timestamp": "soon"}] * 100}):
            with self.assertRaises(m.ReadFail):
                m.articles(bad)


class Run(unittest.TestCase):
    def go(self, code, body, *args):
        get, rpc, out = mock.Mock(return_value=mock.Mock(status_code=code, json=lambda: body)), mock.Mock(return_value={}), io.StringIO()
        today = mock.Mock(wraps=dt.date)
        today.today.return_value = TODAY
        with mock.patch.dict("os.environ", {"SUPABASE_URL": "https://db.test", "SUPABASE_SERVICE_ROLE_KEY": "k"}), mock.patch.object(m, "get_with_retry", get), mock.patch.object(m, "rpc", rpc), \
                mock.patch.object(m.dt, "date", today), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = m.main(list(args))
        return rc, get, rpc, json.loads(out.getvalue())

    def test_one_request_and_only_confirmed_rows(self):
        rc, get, rpc, out = self.go(200, listing(("new-one", "New one", "2027-01-05")), "--apply")
        self.assertEqual((rc, get.call_count, rpc.call_count, out["issues"]), (0, 1, 1, ["mhra:new-one@2027-01-05"]))
        body = rpc.call_args.args[3]
        self.assertTrue(body["p_complete"])
        self.assertEqual([x["id"] for x in body["p_rows"]], ["mhra:" + k for k in m.RULES])
        self.assertNotIn("new-one", json.dumps(body))
        self.assertTrue(all(x["facts"]["url"].startswith("https://www.gov.uk/drug-safety-update/") for x in body["p_rows"]))

    def test_an_unread_list_leaves_the_check_time(self):
        for code, body in ((429, None), (200, {"results": []})):
            rc, get, rpc, out = self.go(code, body, "--apply")
            self.assertEqual((rc, get.call_count, rpc.call_args.args[3]["p_complete"]), (1, 1, False))
            self.assertTrue(out["stopped"])

    def test_read_only_by_default(self):
        rc, _g, rpc, _o = self.go(200, listing(("new-one", "New one", "2027-01-05")))
        self.assertEqual((rc, rpc.call_count), (0, 0))

    def test_the_ema_job_leaves_uk_rows_alone(self):
        import ema_signals
        self.assertIn('if not x["id"].startswith("mhra:")', (ROOT / "ema_signals.py").read_text(encoding="utf-8"))
        self.assertNotIn("mhra", json.dumps(list(ema_signals.RULES)))


class Migration(unittest.TestCase):
    def test_everything_made_is_undone_and_closed(self):
        made = set(re.findall(r"create or replace function public\.(\w+)", UP))
        self.assertEqual(made, set(re.findall(r"drop function if exists public\.(\w+)", DOWN)))
        shut = re.search(r"revoke all on function ([^;]*?)\s+from public, anon, authenticated, service_role;", UP).group(1)
        self.assertEqual(set(re.findall(r"public\.(\w+)\(", shut)), made)
        self.assertNotRegex(UP, r"grant [^;]*\bto\b[^;]*\b(anon|authenticated)\b")

    def test_screen_words(self):
        code = re.sub(r"--[^\n]*", "", UP)
        for w in ("해당", "우리", "바꿔야", "반영", "'added_at'", "'due'", "'stages'"):
            self.assertNotIn(w, code)
        # 이용 조건: 출처와 OGL 문구가 국문·영문 모두에 있다
        self.assertEqual(code.count("Contains public sector information licensed under the Open Government Licence v3.0."), 2)


class Workflow(unittest.TestCase):
    def test_off_by_default_weekly_and_read_only_by_hand(self):
        self.assertIn("vars.ENABLE_MHRA_SIGNALS == 'true'", WF)
        self.assertRegex(WF, r"cron: '\d+ 3 \* \* 3'")
        self.assertRegex(WF, r"apply:\n(?:.*\n){2}\s+default: false")
        self.assertIn("grm-schedule-failure-issue.yml", WF)
        self.assertRegex(WF, r'if \[ "\$APPLY" = "true" \] && \[ -s new\.md \]')


if __name__ == "__main__":
    unittest.main()
