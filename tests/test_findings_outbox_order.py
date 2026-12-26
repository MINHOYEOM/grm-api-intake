"""`translations/outbox` 묶음의 이름 순서 시험.

적용 도구(findings_translate_apply_service)는 이름이 뒤인 파일을 최신으로 보고 먼저 처리하며, 같은 글이 든 앞 이름의
파일은 말없이 건너뛴다. 그래서 앞 묶음이 바꿔 놓은 글을 다시 고치는 묶음이 이름순으로 앞에 있으면 영영 적용되지
않는다(2026-12-26 회신 안내 4건). 지문이 이어지는 두 묶음의 이름 순서가 거꾸로면 여기서 막는다.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import findings_translate_apply_service as svc

OUTBOX = Path(__file__).resolve().parent.parent / svc.DEFAULT_OUTBOX_DIR


def _follows(item: dict, other: dict) -> bool:
    """item 이 other 가 적용된 글을 바탕으로 만든 것인가. 둘은 같은 글(finding_id)의 항목이다."""
    restore = item.get("kind") == svc.RESTORE_KIND
    base = item.get("finding_text_old_md5") if restore else svc._md5_text(item["finding_text"])
    if base != svc._md5_text(other["finding_text"]):
        return False
    if item["finding_text"] != other["finding_text"]:
        return True
    return (item["finding_text_ko"] != other["finding_text_ko"]
            and item.get("expected_ko_md5") == svc._md5_text(other["finding_text_ko"]))


def out_of_order(outbox: Path) -> dict[tuple[str, str], list[str]]:
    """{(건너뛰어질 파일, 그보다 먼저 처리되는 앞 묶음): [글 번호]}. 서로가 서로의 바탕이면 순서를 정할 수 없어 뺀다."""
    newer: dict[str, list[tuple[str, dict]]] = {}
    bad: dict[tuple[str, str], list[str]] = {}
    for path in svc._load_outbox_files(outbox)[0]:   # 처리 순서(이름 역순) 그대로
        items = svc._parse_outbox_file(path)[0]
        for item in items:
            for name, other in newer.get(item["finding_id"], []):
                if _follows(item, other) and not _follows(other, item):
                    bad.setdefault((path.name, name), []).append(item["finding_id"])
        for item in items:
            newer.setdefault(item["finding_id"], []).append((path.name, item))
    return bad


def _item(text: str, ko: str, **extra) -> dict:
    return {"finding_id": "finding-a", "finding_text": text, "finding_text_ko": ko, "translation_method": "llm_assisted", **extra}


def _restore(old: dict, text: str, ko: str) -> dict:
    return _item(text, ko, kind=svc.RESTORE_KIND, finding_text_old_md5=svc._md5_text(old["finding_text"]),
                 expected_ko_md5=svc._md5_text(old["finding_text_ko"]))


class OutboxOrderTest(unittest.TestCase):
    def check(self, **files: list[dict]) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            for name, items in files.items():
                (Path(tmp) / f"{name}.json").write_text(json.dumps(items), encoding="utf-8")
            return out_of_order(Path(tmp))

    def test_queued_batches_are_in_order(self):
        lines = [f"{late} 는 {base} 가 바꾼 글을 다시 고치는데 이름이 앞이라 적용되지 않는다: {', '.join(ids)}"
                 for (late, base), ids in out_of_order(OUTBOX).items()]
        self.assertEqual(lines, [], "\n파일 이름을 앞 묶음보다 사전순으로 뒤에 오게 바꾼다.\n" + "\n".join(lines))

    def test_follow_up_named_before_its_base_is_reported(self):
        base = _item("B", "나")
        for follow in (_restore(base, "C", "다"), _restore(base, "B", "다"),
                       _item("B", "다", expected_ko_md5=svc._md5_text("나"))):
            with self.subTest(follow=follow):
                self.assertEqual(self.check(a=[follow], b=[base]), {("a.json", "b.json"): ["finding-a"]})
                self.assertEqual(self.check(b=[base], c=[follow]), {})

    def test_base_is_found_behind_another_batch(self):
        one, two = _item("B", "나"), _restore(_item("B", "나"), "C", "다")
        self.assertEqual(self.check(a=[two], b=[one], c=[_restore(two, "D", "라")]), {("a.json", "b.json"): ["finding-a"]})

    def test_unrelated_or_undecidable_batches_pass(self):
        base = _item("B", "나")
        self.assertEqual(self.check(a=[_restore(_item("X", "가"), "C", "다")], b=[base]), {})   # 바탕이 다른 글
        self.assertEqual(self.check(a=[base], b=[dict(base)]), {})                              # 같은 내용
        self.assertEqual(self.check(a=[_item("B", "다")], b=[base]), {})                        # 바탕을 적지 않은 번역
        self.assertEqual(self.check(a=[_restore(base, "C", "다")], b=[_restore(_item("C", "다"), "B", "나")]), {})  # 되돌리기


if __name__ == "__main__":
    unittest.main()
