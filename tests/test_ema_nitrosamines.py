"""EMA 니트로사민 허용량 표(239) — 끝까지 읽었을 때만 넣고, 성분 이름 전체로만 잇고, 알림 메일에 나가지 않는다. 오프라인."""
import contextlib
import io
import json
import re
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape

import ema_nitrosamines as ema

ROOT = Path(__file__).resolve().parent.parent
UP = (ROOT / "web/migrations/239_member_signal_ema_nitrosamine.sql").read_text(encoding="utf-8")
DOWN = (ROOT / "web/migrations/rollback/239_member_signal_ema_nitrosamine_down.sql").read_text(encoding="utf-8")
WF = (ROOT / ".github/workflows/grm-ema-nitrosamines.yml").read_text(encoding="utf-8")


def book(edit=None) -> bytes:
    """EMA 엑셀과 같은 꼴. edit(시트 이름 → 줄 목록)으로 한 칸을 바꿔 본다."""
    sheets = {}
    for title, (_k, head, cols) in ema.SHEETS.items():
        last = chr(64 + len(head))
        rows = [["Appendix 1"], ["46296"], ["EMA/CHMP/219920/2026/Rev. 14"], list(head)]
        for i in range(205 if title == "N-nitrosamines" else 3):
            r = {"B": f"N-nitroso-{title[:1]}{i}", "G": "Donepezil", cols["intake"]: "400", cols["day"]: "46296"}
            rows.append([r.get(chr(65 + c), "") for c in range(ord(last) - 64)])
        sheets[title] = rows
    if edit:
        edit(sheets)
    out = io.BytesIO()
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="{rel}"><sheets>' + "".join(
            f'<sheet name="{escape(t)}" sheetId="{i}" r:id="rId{i}"/>' for i, t in enumerate(sheets, 1)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(
            f'<Relationship Id="rId{i}" Type="{rel}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1)) + "</Relationships>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}/>")
        for i, rows in enumerate(sheets.values(), 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", f"<worksheet {ns}><sheetData>" + "".join(
                f'<row r="{n}">' + "".join(f'<c r="{chr(65 + c)}{n}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' for c, v in enumerate(r) if v) + "</row>"
                for n, r in enumerate(rows, 1)) + "</sheetData></worksheet>")
    return out.getvalue()


def put(title, row, col, value):
    def edit(sheets):
        sheets[title][row][ord(col) - 65] = value
    return edit


MAIN = "N-nitrosamines"


class Read(unittest.TestCase):
    def test_whole_table(self):
        rows, doc = ema.parse(book())
        self.assertEqual((len(rows), doc["ref"], doc["date"]), (208, "EMA/CHMP/219920/2026/Rev. 14", "2026-10-01"))
        self.assertEqual(rows[0] | {}, {"sheet": "nitrosamine", "impurity": "N-nitroso-N0", "source": "Donepezil", "names": ["donepezil"], "known": False, "intake": "400",
                                        "category": "", "cas": "", "note": "", "listed_on": "2026-10-01", "change": "listed", "listed_raw": "46296"})
        self.assertEqual({r["sheet"] for r in rows}, {"nitrosamine", "other"})

    def test_anything_unread_stops_the_whole_load(self):
        def few(sheets): del sheets[MAIN][100:]
        def renamed(sheets): sheets["Sheet9"] = sheets.pop(MAIN)
        for what, edit, why in (("머리글", put(MAIN, 3, "I", "AI"), "머리글"), ("새 칸", lambda s: s[MAIN][3].append("New"), "머리글"), ("날짜", put(MAIN, 9, "K", "soon"), "날짜"),
                                ("숫자 아님", put(MAIN, 9, "I", "see note"), "허용량"), ("빈 허용량", put(MAIN, 9, "I", ""), "허용량"), ("이름", put(MAIN, 9, "B", ""), "이름"),
                                ("겹침", put(MAIN, 9, "B", "N-nitroso-N0"), "두 번"), ("문서 번호", put(MAIN, 2, "A", "x"), "문서 번호"),
                                ("두 시트가 다른 판", put("Other N-nitroso-structures", 2, "A", "EMA/CHMP/219920/2026/Rev. 13"), "문서 번호"), ("줄 수", few, "뿐이다"), ("시트", renamed, "시트")):
            with self.subTest(what), self.assertRaisesRegex(ema.ReadFail, why):
                ema.parse(book(edit))
        with self.assertRaises(ema.ReadFail):
            ema.parse(b"<html>blocked</html>")

    def test_dates_and_change_words(self):
        for raw, want in (("46296", ("2026-10-01", "listed")), ("01 October 2026 (new)", ("2026-10-01", "listed")), ("01 March 2026 (note updated)", ("2026-03-01", "note")),
                          ("01 July 2023 (update of AI and notes)", ("2023-07-01", "updated")), ("01 July 2026 (withdrawn)", ("2026-07-01", "other"))):
            day, change = ema.when(raw)
            self.assertEqual((day.isoformat(), change), want)

    def test_source_names(self):
        for raw, want in (("Adrenaline", ["epinephrine"]), ("Ritonavir/ Cobicistat", ["cobicistat", "ritonavir"]), ("Meglumine", []), ("", []), ("Escitalopram", ["escitalopram"])):
            self.assertEqual(ema.names(raw), want)
        self.assertFalse(set(ema.ALIAS.values()) & ema.HOLD or ema.ABSENT & ema.HOLD)

    def test_nothing_is_written_unless_the_table_was_read(self):
        env = {"SUPABASE_URL": "https://db.test", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        for data, apply, code, calls in ((book(), True, 0, ["ema_nitrosamine_replace", "ema_nitrosamine_report"]), (book(), False, 0, []), (b"x", True, 1, [])):
            with mock.patch.dict("os.environ", env), mock.patch.object(ema, "fetch", return_value=data), mock.patch.object(ema, "rpc", return_value={}) as rpc, \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(ema.main(["--apply"] if apply else []), code)
            self.assertEqual([c.args[2] for c in rpc.call_args_list], calls)
            if code == 0:
                self.assertEqual(json.loads(out.getvalue())["rows"], 208)

    def test_blocked_site_is_not_worked_around(self):
        with mock.patch.object(ema, "get_with_retry", return_value=mock.Mock(status_code=403)) as get, self.assertRaisesRegex(ema.ReadFail, "403"):
            ema.fetch()
        self.assertEqual(get.call_count, 1)


class Migration(unittest.TestCase):
    def test_everything_made_is_undone_and_closed(self):
        made = set(re.findall(r"create or replace function public\.(\w+)", UP))
        self.assertEqual(made, set(re.findall(r"drop function if exists public\.(\w+)", DOWN)))
        shut = re.search(r"revoke all on function ([^;]*?) from public, anon, authenticated, service_role;", UP).group(1)
        self.assertEqual(set(re.findall(r"public\.(\w+)\(", shut)), made)
        self.assertNotRegex(UP, r"grant [^;]*\bto\b[^;]*\b(anon|authenticated)\b")
        for t in ("ema_nitrosamine_limit", "ema_nitrosamine_name"):
            self.assertIn(f"alter table public.{t} enable row level security", UP)
            self.assertIn(f"drop table if exists public.{t};", DOWN)

    def test_screen_words(self):
        code = re.sub(r"--[^\n]*", "", UP)
        for w in ("해당", "초과", "조치", "affected", "exceed"):
            self.assertNotIn(w, code)
        self.assertIn("출처: European Medicines Agency", code)       # EMA 재사용 조건
        self.assertNotIn("'added_at'", code)                         # 알림 메일의 새 소식이 되지 않는다


class Workflow(unittest.TestCase):
    def test_off_by_default_weekly_and_read_only_by_hand(self):
        self.assertIn("vars.ENABLE_EMA_NITROSAMINE == 'true'", WF)
        self.assertRegex(WF, r"cron: '\d+ 2 \* \* 3'")
        self.assertRegex(WF, r"apply:\n(?:.*\n){2}\s+default: false")
        self.assertIn("grm-schedule-failure-issue.yml", WF)


if __name__ == "__main__":
    unittest.main()
