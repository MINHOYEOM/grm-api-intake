"""식약처 첨부·법령 본문 채우기(mfds_attachment) — 자르지 않고, 못 읽으면 까닭을 남긴다."""
from __future__ import annotations

import io
import json
import struct
import sys
import unittest
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import card_scaffold  # noqa: E402
import content_completeness as cc  # noqa: E402
import mfds_attachment as ma  # noqa: E402

VIEW = "https://www.mfds.go.kr/brd/m_211/view.do?seq=15000"


def hwpx(*paras: str) -> bytes:
    ns = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section"'
    body = "".join(f"<hp:p><hp:run><hp:t>{p}</hp:t></hp:run></hp:p>" for p in paras)
    return zipped({"mimetype": "application/hwp+zip", "Contents/section0.xml": f"<hs:sec {ns}>{body}</hs:sec>"})


def zipped(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


def pdf(text: str = "") -> bytes:
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    if text:
        page.insert_text((50, 50), text)
    return doc.tobytes()


def hwp(paras: list[bytes], flags: int = 1, header: bytes = b"HWP Document File") -> bytes:
    """구형 한글 파일 — 헤더·디렉터리·FAT 한 칸짜리 복합 파일(작은 스트림 표 없이 cutoff 0)."""
    recs = b""
    for p in paras:
        head = 67 | (min(len(p), 0xFFF) << 20)
        recs += struct.pack("<I", head) + (struct.pack("<I", len(p)) if len(p) >= 0xFFF else b"") + p
    if flags & 1:
        c = zlib.compressobj(9, zlib.DEFLATED, -15)
        recs = c.compress(recs) + c.flush()
    fh = header.ljust(32, b"\0") + struct.pack("<II", 0x05010000, flags) + b"\0" * 216
    none, eoc = 0xFFFFFFFF, 0xFFFFFFFE

    def pad(b: bytes) -> bytes:
        return b + b"\0" * (-len(b) % 512)

    def entry(name: str, kind: int, left=none, right=none, child=none, start=0, size=0) -> bytes:
        n = name.encode("utf-16-le") + b"\0\0"
        return (n.ljust(64, b"\0") + struct.pack("<HBB", len(n), kind, 1) + struct.pack("<III", left, right, child)
                + b"\0" * 36 + struct.pack("<II", start, size) + b"\0" * 4)

    sec = pad(recs)
    n_sec = len(sec) // 512
    # 섹터: 0=FAT, 1=디렉터리, 2=FileHeader, 3..=Section0
    directory = (entry("Root Entry", 5, child=1, start=eoc) + entry("FileHeader", 2, right=2, start=2, size=len(fh))
                 + entry("BodyText", 1, child=3) + entry("Section0", 2, start=3, size=len(recs)))
    fat = [0xFFFFFFFD, eoc, eoc] + [i + 4 for i in range(n_sec - 1)] + [eoc]
    fat_b = struct.pack(f"<{len(fat)}I", *fat).ljust(512, b"\xff")
    head = (bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 16 + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 10
            + struct.pack("<IIIIIIIII", 1, 1, 0, 0, eoc, 0, eoc, 0, 0) + b"\xff" * (109 * 4 - 4))
    head = head[:76] + struct.pack("<I", 0) + b"\xff" * (108 * 4)
    return head + fat_b + directory + pad(fh) + sec


def u16(text: str) -> bytes:
    return text.encode("utf-16-le")


def page(files: list[tuple[str, int]], text: str = "") -> bytes:
    lis = "".join(
        f'<li><strong>{n}</strong>\n<a href="./down.do?brd_id=data0005&amp;seq=15000&amp;data_tp=A&amp;file_seq={i}"'
        f' class="bbs_icon_filedown">다운받기</a></li>' for n, i in files)
    return (f'<div class="x">메뉴</div><div class="bv_cont"><div><p>{text}</p></div></div>'
            f'<div class="bv_file_box"><strong>첨부파일</strong><ul>{lis}</ul></div>').encode()


def item(doc="data0005-15000", url=VIEW, headline="고시 전문", **raw):
    return SimpleNamespace(source="MFDS", document_id=doc, official_url=url, headline=headline, raw_payload=dict(raw))


class Site:
    def __init__(self, pages: dict) -> None:
        self.pages, self.calls = pages, []

    def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        for key, body in self.pages.items():
            if key in url:
                if isinstance(body, Exception):
                    raise body
                return body
        raise AssertionError(url)


class BoardTest(unittest.TestCase):
    def test_same_document_reads_hwpx_once_and_keeps_spacing(self):
        site = Site({"view.do": page([("고시 전문(제1호).pdf", 1), ("고시 전문(제1호).hwpx", 2)], "고시 전문"),
                     "file_seq=2": hwpx("1. 개정이유", "띄어쓰기가 있는 본문")})
        it = item()
        health = ma.enrich_items([it], get=site)
        raw = it.raw_payload
        self.assertEqual(raw[ma.STATUS_KEY], "ok")
        self.assertEqual(raw[ma.TEXT_KEY], "[첨부] 고시 전문(제1호).hwpx\n1. 개정이유\n띄어쓰기가 있는 본문")
        self.assertEqual(len(site.calls), 2)                       # 짝 PDF 는 받지 않는다
        self.assertNotIn(ma.PAGE_KEY, raw)                         # 제목을 되풀이한 글은 본문이 아니다
        self.assertEqual((health["ok"], health["failed"]), (1, 0))

    def test_falls_back_to_pdf_when_hwpx_is_broken(self):
        site = Site({"view.do": page([("a.hwpx", 1), ("a.pdf", 2)]),
                     "file_seq=1": b"PK\x03\x04broken", "file_seq=2": pdf("pdf body")})
        it = item()
        ma.enrich_items([it], get=site)
        self.assertEqual(it.raw_payload[ma.STATUS_KEY], "ok")
        self.assertIn("pdf body", it.raw_payload[ma.TEXT_KEY])

    def test_different_documents_are_all_stored_and_partial_is_marked(self):
        site = Site({"view.do": page([("고시.hwpx", 1), ("별표.hwp", 2)]),
                     "file_seq=1": hwpx("본문"), "file_seq=2": hwp([u16("x")], flags=3)})
        it = item()
        health = ma.enrich_items([it], get=site)
        self.assertEqual(it.raw_payload[ma.STATUS_KEY], "partial:hwp-encrypted")
        self.assertEqual([f["status"] for f in it.raw_payload[ma.FILES_KEY]], ["hwpx-ok", "hwp-encrypted"])
        self.assertEqual(health["reasons"], {"partial:hwp-encrypted": 1})

    def test_long_text_is_split_not_cut(self):
        long = "가나다라 " * 500 + "끝"
        site = Site({"view.do": page([("a.hwpx", 1)]), "file_seq=1": hwpx(long)})
        it = item()
        with patch.object(ma, "PART_CHARS", 700):
            ma.enrich_items([it], get=site)
        raw = it.raw_payload
        self.assertGreater(len(raw[ma.PARTS_KEY]), 2)
        self.assertEqual(ma.fulltext(raw), f"[첨부] a.hwpx\n{long}")

    def test_unreadable_attachment_is_counted_even_with_notice_line(self):
        site = Site({"view.do": page([("a.pdf", 1)], "안내서를 발간하였음을 알려드립니다."), "file_seq=1": pdf()})
        it = item("data0011-1")
        # 서버의 인식 엔진은 영어 전용 — 한글 스캔본이 엉뚱한 글자로 '전문 확보'가 되면 안 된다.
        with patch("collect_fda_483._ocr_483_pdf_text", return_value=("AlS2t OF4", "pdf-ok-ocr")) as ocr:
            health = ma.enrich_items([it], get=site)
        ocr.assert_not_called()
        self.assertEqual(health["failed"], 1)
        self.assertEqual(ma.body_gap("MFDS", "data0011-1", it.raw_payload), "scan-no-text")

    def test_page_text_without_attachment_is_a_body(self):
        it = item()
        health = ma.enrich_items([it], get=Site({"view.do": page([], "본문을 화면에 적었다.")}))
        self.assertEqual(it.raw_payload[ma.PAGE_KEY], "본문을 화면에 적었다.")
        self.assertEqual(health["ok"], 1)

    def test_changed_layout_and_empty_page_are_reported(self):
        a, b = item(), item("data0005-2")
        ma.enrich_items([a], get=Site({"view.do": b"<html>sorry</html>"}))
        ma.enrich_items([b], get=Site({"view.do": page([])}))
        self.assertEqual(a.raw_payload[ma.STATUS_KEY], "page-layout-unknown")
        self.assertEqual(ma.body_gap("MFDS", "data0005-2", b.raw_payload), "no-attachment")

    def test_block_stops_that_host_only(self):
        items = [item(), item("data0005-2"), item("admrul-3", url="")]
        law = "<p>고시</p><p>[시행 2026. 12. 22.]</p>".encode()
        site = Site({"view.do": ma.Blocked("http-403"), "admRulSeq=3": law})
        health = ma.enrich_items(items, get=site)
        self.assertEqual([i.raw_payload[ma.STATUS_KEY] for i in items],
                         ["fetch-fail:http-403", ma.STATUS_BLOCKED, "ok"])
        self.assertEqual(len(site.calls), 2)
        self.assertEqual(health["failed"], 2)

    def test_time_budget_leaves_a_reason(self):
        ticks = iter([0, 9999])
        it = item()
        ma.enrich_items([it], get=Site({}), clock=lambda: next(ticks))
        self.assertEqual(it.raw_payload[ma.STATUS_KEY], ma.STATUS_BUDGET)

    def test_other_sources_are_not_touched(self):
        others = [item("recall-1"), item("admin-1"), item("gmpinspect-1")]
        others.append(SimpleNamespace(source="EMA", document_id="data0005-1", official_url="", headline="",
                                      raw_payload={}))
        self.assertEqual(ma.enrich_items(others, get=Site({}))["attempted"], 0)
        self.assertTrue(all(o.raw_payload == {} for o in others))


class ZipBundleTest(unittest.TestCase):
    def test_bundle_is_read_but_not_twice(self):
        bundle = zipped({"전문/고시.hwpx": hwpx("고시 본문"), "전문/별표 1.hwpx": hwpx("별표 본문")})
        site = Site({"view.do": page([("전문.zip", 1), ("고시.hwpx", 2)]),
                     "file_seq=1": bundle, "file_seq=2": hwpx("고시 본문")})
        it = item()
        ma.enrich_items([it], get=site)
        text = it.raw_payload[ma.TEXT_KEY]
        self.assertEqual((text.count("고시 본문"), text.count("별표 본문")), (1, 1))

    def test_too_large_bundle_is_refused(self):
        with patch.object(ma, "MAX_ZIP_BYTES", 3):
            got = ma.read_file("a.zip", zipped({"a.txt": "12345"}))
        self.assertEqual(got[0]["status"], "zip-parse-fail:ValueError")


class HwpTest(unittest.TestCase):
    def test_text_controls_and_long_record(self):
        ctrl = struct.pack("<H", 11) + b"\x41\x00" * 6 + struct.pack("<H", 11)      # 표 자리(여덟 글자)
        tab = struct.pack("<H", 9) + b"\0" * 12 + struct.pack("<H", 9)
        long = "긴 문단 " * 1000
        text, status = ma.extract_hwp_text(hwp([ctrl + u16("제1조") + tab + u16("목적\r"), u16(long)]))
        self.assertEqual(status, "hwp-ok")
        self.assertTrue(text.startswith("제1조 목적\n긴 문단"))
        self.assertEqual(text.count("긴 문단"), 1000)

    def test_uncompressed_and_failures(self):
        self.assertEqual(ma.extract_hwp_text(hwp([u16("본문")], flags=0)), ("본문", "hwp-ok"))
        self.assertEqual(ma.extract_hwp_text(hwp([u16("x")], flags=5))[1], "hwp-distribution-only")
        self.assertEqual(ma.extract_hwp_text(hwp([u16("x")], header=b"Word"))[1], "ole-not-hwp")
        self.assertEqual(ma.extract_hwp_text(hwp([]))[1], "hwp-no-text")
        self.assertTrue(ma.extract_hwp_text(hwp([u16("본문")])[:1500])[1].startswith("hwp-parse-fail"))


LAW_HTML = """<html><script>var a = "[시행 x]";</script><h2>규정</h2><p>[시행 2026. 12. 22.]</p>
<input value="1" alt="a > b" /><p>제1조(목적) 이 규정은</p>
<a class="blu"><img alt="펼침"> [별표 1] 기준 </a><a href="flDownload.do?flSeq=1&amp;x=1">H</a>
<a href="flDownload.do?flSeq=2">P</a><a class="blu">[별지 1] 서식</a><a href="flDownload.do?flSeq=3">H</a></html>"""


class LawTest(unittest.TestCase):
    def test_body_and_annex_without_user_id(self):
        site = Site({"admRulSeq=210": LAW_HTML.encode(), "flSeq=1&": hwpx("별표 내용")})
        it = item("admrul-210", url="https://www.law.go.kr/DRF/lawService.do?target=admrul&ID=210",
                  law_go_kr_body_error="XML parse failed")
        ma.enrich_items([it], get=site)
        raw = it.raw_payload
        self.assertIn("제1조(목적) 이 규정은", raw[ma.LAW_TEXT_KEY])
        self.assertNotIn("a > b", raw[ma.LAW_TEXT_KEY])
        self.assertIn("별표 내용", raw[ma.TEXT_KEY])
        self.assertNotIn("law_go_kr_body_error", raw)
        self.assertEqual(len(site.calls), 2)                       # 짝 PDF·빈 서식은 받지 않는다
        self.assertFalse(any("OC=" in u for u in site.calls))

    def test_law_url_keeps_effective_date(self):
        it = item("law-293003", url="https://www.law.go.kr/x?MST=293003&efYd=20261221")
        self.assertEqual(ma.law_page_url(it), "https://www.law.go.kr/LSW/lsInfoR.do?lsiSeq=293003&efYd=20261221")

    def test_error_page_is_a_gap(self):
        it = item("law-1", url="")
        ma.enrich_items([it], get=Site({"lsiSeq=1": '<script>alert("기본정보 조회 실패")</script>'.encode()}))
        self.assertEqual(it.raw_payload[ma.STATUS_KEY], "law-page-empty")

    def test_annex_failure_is_partial(self):
        it = item("admrul-210", url="")
        ma.enrich_items([it], get=Site({"admRulSeq": LAW_HTML.encode(), "flSeq": ma.FetchError("http-500")}))
        self.assertEqual(it.raw_payload[ma.STATUS_KEY], "partial:fetch-fail:http-500")


class FetchTest(unittest.TestCase):
    def test_403_and_429_are_not_retried(self):
        for code in (403, 429):
            with patch.object(ma, "kr_egress_get", return_value=SimpleNamespace(status_code=code)) as g, \
                    patch.object(ma.time, "sleep"), self.assertRaises(ma.Blocked):
                ma.fetch("https://www.mfds.go.kr/x")
            self.assertEqual(g.call_count, 1)


    def test_temporary_error_page_with_200_is_retried_then_reported(self):
        err = SimpleNamespace(status_code=200, content=b'<div class="error_page">')
        ok = SimpleNamespace(status_code=200, content=b"%PDF-ok")
        with patch.object(ma, "kr_egress_get", side_effect=[err, ok, err, err]), patch.object(ma.time, "sleep"):
            self.assertEqual(ma.fetch("https://www.mfds.go.kr/x"), b"%PDF-ok")
            with self.assertRaisesRegex(ma.FetchError, "page-unavailable"):
                ma.fetch("https://www.mfds.go.kr/x")


class DownstreamTest(unittest.TestCase):
    TEXT = ("[첨부] a.pdf\n안내서 표지\n점검표\n차 례\n1. 배경 및 목적 ····· 3\n본론 ···· 9\n"
            "1. 개정이유\n" + "치료적 확증 임상시험 자료 제출을 간소화한다. " * 6)

    def test_lead_skips_cover_and_contents(self):
        self.assertTrue(ma.lead_text({ma.TEXT_KEY: self.TEXT}).startswith("치료적 확증"))
        self.assertEqual(ma.lead_text({ma.TEXT_KEY: "[첨부] a.pdf\n짧은 글"}), "짧은 글")

    def test_card_input_gets_body_and_reason(self):
        ok = card_scaffold._prose_input("mfds-notice", {}, {ma.TEXT_KEY: self.TEXT}, "A", "", "KO")
        self.assertTrue(ok["body_excerpt"].startswith("치료적 확증"))
        self.assertTrue(ok["source_body_captured"])
        self.assertLess(len(json.dumps(ok, ensure_ascii=False)), 2000)     # 전문이 카드 입력으로 새지 않는다
        bad = card_scaffold._prose_input("mfds-notice", {}, {ma.STATUS_KEY: "hwp-encrypted"}, "A", "", "KO")
        self.assertIn("암호", bad["source_body_absent_reason"])

    def test_daily_watch_counts_by_reason(self):
        def row(doc, **raw):
            return {"source": "MFDS", "document_id": doc, "raw_json": json.dumps(raw)}
        got = cc.mfds_body_gaps([row("data0005-1", **{ma.TEXT_KEY: "x"}), row("data0005-2"),
                                 row("data0011-3", **{ma.STATUS_KEY: "scan-no-text"}), row("recall-1")])
        self.assertEqual(got, {"blank": 1, "before_fill": 1, "by_reason": {"scan-no-text": 1}, "docs": ["data0011-3"]})


class TestPdfReadingOrder(unittest.TestCase):
    """글꼴이 다른 숫자·괄호를 쪽 끝에 몰아 적은 PDF — 붙어 있던 자리로 되돌린다."""

    def _pdf(self, pieces) -> bytes:
        import fitz
        doc = fitz.open()
        page = doc.new_page()
        for x, y, text in pieces:
            page.insert_text((x, y), text, fontsize=10, fontname="korea")
        return doc.tobytes()

    def _shifted(self) -> bytes:
        body = [p for n in range(4) for p in ((50, 60 + 30 * n, "약사법 제"), (106, 60 + 30 * n, "조에 따른다"))]
        return self._pdf(body + [(97, 60 + 30 * n, str(n + 5)) for n in range(4)])

    def test_stray_digits_return_to_their_line(self):
        data = self._shifted()
        from collect_mfds_gmp_inspection import _extract_pdf_text
        self.assertNotIn("제5", _extract_pdf_text(data)[0].replace(" ", ""))     # 자료가 정말 밀려 있다
        text, status, pages = ma._pdf_text(data)
        self.assertEqual((status, pages), ("pdf-ok", 1))
        for n in range(4):
            self.assertIn(f"약사법제{n + 5}조에따른다", text.replace(" ", ""))

    def test_no_character_is_lost(self):
        from collect_mfds_gmp_inspection import _extract_pdf_text
        data = self._shifted()
        self.assertEqual(sorted("".join(ma._pdf_text(data)[0].split())),
                         sorted("".join(_extract_pdf_text(data)[0].split())))

    def test_table_cells_and_normal_pages_are_unchanged(self):
        from collect_mfds_gmp_inspection import _extract_pdf_text
        cells = [p for n in range(5) for p in ((50, 60 + 20 * n, f"시험 항목 {n}"), (200, 60 + 20 * n, str(n)),
                                               (300, 60 + 20 * n, "적합"))]
        for pieces in (cells, [(50, 60, "본문 한 줄"), (50, 80, "제5조(목적) 둘째 줄")]):
            data = self._pdf(pieces)
            self.assertEqual(ma._reordered_pdf_text(data), "")
            self.assertEqual(ma._pdf_text(data)[0], _extract_pdf_text(data)[0])

    def test_failure_keeps_original_text(self):
        with patch.object(ma, "_page_chars", side_effect=RuntimeError):
            self.assertIn("약사법", ma._pdf_text(self._shifted())[0])


if __name__ == "__main__":
    unittest.main()
