"""워크플로 액션 고정값(SHA) 오타 게이트.

2026-12-08 구글 품질 주간 지표 워크플로가 upload-artifact 고정값에 글자 하나가 더 붙은 채(41자)
머지돼 첫 실행부터 "Unable to resolve action" 으로 실패했다. 각 워크플로 전용 시험은 자기 파일만
봐서 못 잡았다. 이 시험은 저장소 전체 워크플로를 본다.

- 16진수로 된 고정값은 정확히 40자여야 한다.
- 같은 액션·같은 버전 주석(# vX.Y.Z)이면 모든 파일에서 같은 SHA 여야 한다(한 글자 오타 차단).
"""

from collections import defaultdict
from pathlib import Path
import re
import unittest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*([\w.-]+/[\w./-]+)@([^\s#]+)\s*(?:#\s*(\S+))?", re.M)
HEXISH = re.compile(r"^[0-9a-fA-F]{7,}$")
SHA = re.compile(r"^[0-9a-f]{40}$")


def scan(texts):
    """texts: {파일명: 본문} → (길이 오류 목록, 버전 불일치 목록)."""
    bad_len = []
    pins = defaultdict(set)
    where = defaultdict(list)
    for name, text in sorted(texts.items()):
        for m in USES.finditer(text):
            action, ref, tag = m.group(1), m.group(2), m.group(3)
            if not HEXISH.match(ref):
                continue
            line = text.count("\n", 0, m.start()) + 1
            if not SHA.match(ref):
                bad_len.append(f"{name}:{line} {action}@{ref} ({len(ref)}자)")
                continue
            if tag:
                pins[(action, tag)].add(ref)
                where[(action, tag)].append(f"{name}:{line}")
    mismatch = [
        f"{action} {tag}: {sorted(shas)} ({', '.join(where[(action, tag)][:4])})"
        for (action, tag), shas in sorted(pins.items())
        if len(shas) > 1
    ]
    return bad_len, mismatch


def _repo_texts():
    paths = sorted((*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")))
    return {p.name: p.read_text(encoding="utf-8") for p in paths}


class WorkflowActionPinTest(unittest.TestCase):
    def test_repository_pins_are_full_and_consistent(self):
        texts = _repo_texts()
        self.assertTrue(texts, f"워크플로 없음 ({WORKFLOWS})")
        bad_len, mismatch = scan(texts)
        self.assertFalse(bad_len, "\nSHA 길이 오류:\n" + "\n".join(bad_len))
        self.assertFalse(mismatch, "\n같은 버전인데 SHA 가 다름:\n" + "\n".join(mismatch))

    def test_mutation_extra_char_is_caught(self):
        good = "ea165f8d65b6e75b540449e92b4886f43607fa02"
        text = f"      - uses: actions/upload-artifact@{good}a # v4.6.2\n"
        bad_len, _ = scan({"x.yml": text})
        self.assertEqual(len(bad_len), 1)

    def test_mutation_one_char_typo_is_caught(self):
        good = "ea165f8d65b6e75b540449e92b4886f43607fa02"
        typo = "ea165f8d65b6e75b540449e92b4886f43607fa03"
        texts = {
            "a.yml": f"      - uses: actions/upload-artifact@{good} # v4.6.2\n",
            "b.yml": f"      - uses: actions/upload-artifact@{typo} # v4.6.2\n",
        }
        _, mismatch = scan(texts)
        self.assertEqual(len(mismatch), 1)

    def test_tags_and_branches_are_ignored(self):
        text = "      - uses: actions/github-script@v7\n      - uses: org/x@main\n"
        self.assertEqual(scan({"x.yml": text}), ([], []))


if __name__ == "__main__":
    unittest.main()
