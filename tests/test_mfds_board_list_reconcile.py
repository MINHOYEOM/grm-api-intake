#!/usr/bin/env python3
"""식약처 RSS 원천 대조 — RSS(보드마다 최근 29건)와 독립된 게시판 목록으로 RSS 에서 밀려난 글까지 본다. 네트워크는 전부 목.

재현: 민원인안내서(data0011) RSS 는 29건이 꽉 차 11-30 이후 글만 실었다. 11-25~11-30 에 몰아 올린 글은 RSS 에서
이미 밀려나 대조기가 원천으로 보지 못했다(12-22 실측 19건 — 그때 수집·제외로 모두 설명됨, 놓침 0). 몰아 올린 날
수집기가 놓쳤다면 대조기도 0 으로 보고했을 것이다.
"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import source_reconcile as sr  # noqa: E402

START, END = date(2026, 11, 25), date(2026, 12, 1)


def _li(seq: int, title: str, when: str, *, gosi: bool = False) -> str:
    date_html = (f'<div class="winfo"><p> 고시번호 | 제2026-1호 </p><p> 고시일 | {when} </p></div>' if gosi
                 else f'<div class="winfo"><p>등록번호 | 안내서-1</p><p>조회수 | 3</p></div>'
                      f'<ul class="bbs_file_list"><li>첨부</li></ul></div><div class="right_column">{when}</div>')
    return (f'<li><div class="num">{seq}</div><div class="center_column">'
            f'<a href="./view.do?seq={seq}&amp;srchFr=&amp;page=1" class="title" title="{title} 자세히보기"> {title} </a>'
            f'{date_html}</li>')


def _page(rows: list[str], pinned: list[str] | None = None) -> str:
    notice = ('<ul class="list_notice">' + "".join(pinned) + "</ul>") if pinned else ""
    return f'<html><div class="bbs_list01">{notice}<ul>{"".join(rows)}</ul></div></html>'


PAGE1 = _page(
    [_li(16030, "최근 안내서", "2026-12-01"), _li(16021, "생리대 원료 심사 사례집", "2026-11-30"),
     _li(16013, "동결건조공정 중 작업원 간섭 최소화 관련 고려사항", "2026-11-27")],
    pinned=[_li(15000, "오래된 고정 공지", "2019-08-30"), _li(16019, "집속형초음파 가이드라인", "2026-11-30")])
PAGE2 = _page([_li(16001, "피부감작성 시험법", "2026-11-25"), _li(15990, "창 이전 글", "2026-11-20")])


def _getter(pages: dict[str, str], calls: list[str]):
    def get(url: str) -> str:
        calls.append(url)
        return pages.get(url, "<html></html>")
    return get


class ParseTest(unittest.TestCase):
    def test_rows_dates_and_pinned(self):
        rows = sr.parse_mfds_board_list(PAGE1)
        self.assertEqual([r["seq"] for r in rows], ["15000", "16019", "16030", "16021", "16013"])
        self.assertEqual([r["pinned"] for r in rows], ["1", "1", "", "", ""])
        self.assertEqual(rows[2]["date_iso"], "2026-12-01")
        self.assertEqual(rows[4]["title"], "동결건조공정 중 작업원 간섭 최소화 관련 고려사항")

    def test_gosi_board_uses_gosi_date(self):
        rows = sr.parse_mfds_board_list(_page([_li(15000, "고시 전문", "2026-12-22", gosi=True)]))
        self.assertEqual(rows[0]["date_iso"], "2026-12-22")


class ListDocsTest(unittest.TestCase):
    BASE = "https://www.mfds.go.kr/brd/m_1060/list.do"

    def test_only_rss_absent_in_window_items_added_and_stops_past_window(self):
        calls: list[str] = []
        get = _getter({self.BASE: PAGE1, self.BASE + "?page=2": PAGE2}, calls)
        with patch("time.sleep"):
            docs, partial, notes, undated = sr.mfds_board_list_docs(
                ["data0011"], {"data0011-16021"}, START, END, get_html=get)
        self.assertEqual(sorted(d.document_id for d in docs),
                         ["data0011-16001", "data0011-16013", "data0011-16019", "data0011-16030"])
        self.assertFalse(partial)
        self.assertEqual(undated, 0)
        self.assertEqual(len(calls), 2)            # 2쪽에서 창 이전(11-20)을 봤으니 3쪽은 안 받음
        d = next(x for x in docs if x.document_id == "data0011-16013")
        self.assertEqual(d.url, "https://www.mfds.go.kr/brd/m_1060/view.do?seq=16013")
        self.assertEqual(d.published, "2026-11-27")

    def test_pinned_old_notice_does_not_end_paging(self):
        """고정 공지(2019)는 날짜 순서가 아니다 — 그것만 보고 '창 이전에 닿았다'고 멈추면 2쪽을 놓친다."""
        calls: list[str] = []
        get = _getter({self.BASE: PAGE1, self.BASE + "?page=2": PAGE2}, calls)
        with patch("time.sleep"):
            docs, _, _, _ = sr.mfds_board_list_docs(["data0011"], set(), START, END, get_html=get)
        self.assertIn("data0011-16001", {d.document_id for d in docs})

    def test_failure_is_partial_with_note(self):
        def boom(url):
            raise RuntimeError("proxy down")
        with patch("time.sleep"):
            docs, partial, notes, _ = sr.mfds_board_list_docs(["data0011"], set(), START, END, get_html=boom)
        self.assertEqual(docs, [])
        self.assertTrue(partial)
        self.assertTrue(any("확인 못 함" in n and "data0011" in n for n in notes), notes)

    def test_page_limit_is_partial(self):
        every = _page([_li(16100, "같은 날 글", "2026-11-30")])
        with patch("time.sleep"):
            _, partial, notes, _ = sr.mfds_board_list_docs(
                ["data0011"], set(), START, END, get_html=lambda u: every, max_pages=2)
        self.assertTrue(partial)
        self.assertTrue(any("전수 아님" in n for n in notes), notes)

    def test_every_configured_board_has_list_path(self):
        import collect_mfds as m
        self.assertEqual({b for b, _ in m.MFDS_RSS_BOARDS} - set(sr.MFDS_BOARD_LIST_PATHS), set())


class ZeroReadIsUnverifiedTest(unittest.TestCase):
    def test_structure_change_is_partial_not_zero(self):
        with patch("time.sleep"):
            docs, partial, notes, _ = sr.mfds_board_list_docs(
                ["data0011"], set(), START, END, get_html=lambda u: "<html><table class='new'></table></html>")
        self.assertEqual(docs, [])
        self.assertTrue(partial)
        self.assertTrue(any("확인 못 함" in n and "data0011" in n for n in notes), notes)

class FetchMfdsRssTest(unittest.TestCase):
    RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>생리대 원료 심사 사례집</title><link>https://www.mfds.go.kr/brd/m_1060/view.do?seq=16021</link>
<pubDate>Mon, 30 Nov 2026 07:15:24 GMT</pubDate></item></channel></rss>"""

    def _run(self, flag):
        import xml.etree.ElementTree as ET
        env = {k: v for k, v in os.environ.items()
               if k not in ("ENABLE_MFDS_BOARD_LIST_RECONCILE", "MFDS_RSS_BOARD_IDS", "MFDS_RSS_BOARD_MODE")}
        env["MFDS_RSS_BOARD_IDS"] = "data0011"
        if flag:
            env["ENABLE_MFDS_BOARD_LIST_RECONCILE"] = "true"
        calls: list[str] = []
        with patch.dict(os.environ, env, clear=True), \
                patch("grm_common.http_get_xml", return_value=ET.fromstring(self.RSS)), \
                patch("grm_common.http_get_html", side_effect=lambda url, **kw: {
                    ListDocsTest.BASE: PAGE1, ListDocsTest.BASE + "?page=2": PAGE2}.get(url, "")) as gh, \
                patch("time.sleep"):
            out = sr.fetch_mfds_rss(START, END)
        return out, gh

    def test_flag_on_unions_list_items(self):
        out, _ = self._run(True)
        ids = {d.document_id for d in out.docs}
        self.assertEqual(ids, {"data0011-16021", "data0011-16019", "data0011-16030", "data0011-16013",
                               "data0011-16001"})
        self.assertFalse(out.partial)

    def test_flag_off_rss_only(self):
        out, gh = self._run(False)
        gh.assert_not_called()
        self.assertEqual({d.document_id for d in out.docs}, {"data0011-16021"})


class WorkflowTest(unittest.TestCase):
    def test_reconcile_workflow_turns_it_on(self):
        wf = (ROOT / ".github" / "workflows" / "grm-source-reconcile.yml").read_text(encoding="utf-8")
        self.assertIn("ENABLE_MFDS_BOARD_LIST_RECONCILE: ${{ vars.ENABLE_MFDS_BOARD_LIST_RECONCILE || 'true' }}", wf)


if __name__ == "__main__":
    unittest.main()
