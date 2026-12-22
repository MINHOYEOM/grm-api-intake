#!/usr/bin/env python3
"""기관을 명시한 수집 실행(--sources ...)은 명시한 기관만 돈다. 정기 실행(미지정)은 종전 그대로.

2026-12-22: ECA 채우기(sources=eca)에 env 플래그로 켜진 기관(식약처·ICH·WHO·HC·483·ISPE)이 함께 돌아
승인 범위 밖 식약처 고시가 저장됐다. 원인은 RunConfig 의 `env_flag(...) or "<token>" in active`.
"""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import collect_intake as ci  # noqa: E402

EXT = {  # RunConfig 칸 → (env 플래그, 토큰)
    "enable_ich": ("ENABLE_ICH", "ich"),
    "enable_who": ("ENABLE_WHO", "who"),
    "enable_hc": ("ENABLE_HC", "hc"),
    "enable_fda483": ("ENABLE_FDA_483", "fda483"),
    "enable_ispe": ("ENABLE_ISPE", "ispe"),
    "enable_eu_gmp_ncr": ("ENABLE_EU_GMP_NCR", "eu_gmp_ncr"),
    "enable_mhra_gmp_ncr": ("ENABLE_MHRA_GMP_NCR", "mhra_gmp_ncr"),
}
MFDS = {
    "enable_mfds": "ENABLE_MFDS",
    "enable_mfds_law": "ENABLE_MFDS_LAW",
    "enable_mfds_recall": "ENABLE_MFDS_RECALL",
    "enable_mfds_admin": "ENABLE_MFDS_ADMIN",
    "enable_mfds_gmp_cert": "ENABLE_MFDS_GMP_CERT",
    "enable_mfds_safety_letter": "ENABLE_MFDS_SAFETY_LETTER",
    "enable_mfds_gmp_inspection": "ENABLE_MFDS_GMP_INSPECTION",
}
ALL_ON = {flag: "true" for flag, _t in EXT.values()} | {flag: "true" for flag in MFDS.values()}
ALL_OFF = {k: "false" for k in ALL_ON}


def _cfg(sources, env):
    args = SimpleNamespace(sources=sources, dry_run=True, window_days=7, handoff_window_days=None)
    with patch.dict(os.environ, env, clear=False):
        return ci.RunConfig.from_env(args)


class ExplicitSourcesOnlyTest(unittest.TestCase):
    def test_eca_only_runs_nothing_else(self):
        cfg = _cfg(["eca"], ALL_ON)
        self.assertEqual(cfg.active, frozenset({"eca"}))
        for field in list(EXT) + list(MFDS):
            self.assertFalse(getattr(cfg, field), field)

    def test_who_ema_runs_only_who_among_extended(self):
        cfg = _cfg(["who", "ema"], ALL_ON)
        self.assertTrue(cfg.enable_who)
        for field in [f for f in EXT if f != "enable_who"] + list(MFDS):
            self.assertFalse(getattr(cfg, field), field)

    def test_mfds_token_keeps_mfds_subflags_from_env(self):
        on = _cfg(["mfds"], ALL_ON)
        for field in MFDS:
            self.assertTrue(getattr(on, field), field)
        for field in EXT:
            self.assertFalse(getattr(on, field), field)
        # 하위 기능은 종전대로 각 env 플래그가 정한다(토큰만으로 꺼진 기능을 켜지 않는다).
        off = _cfg(["mfds"], ALL_OFF)
        for field in MFDS:
            self.assertFalse(getattr(off, field), field)

    def test_extended_token_turns_source_on_even_if_env_off(self):
        for field, (_flag, token) in EXT.items():
            self.assertTrue(getattr(_cfg([token], ALL_OFF), field), field)

    def test_none_runs_nothing(self):
        cfg = _cfg(["none"], ALL_ON)
        for field in list(EXT) + list(MFDS):
            self.assertFalse(getattr(cfg, field), field)


class ScheduledRunUnchangedTest(unittest.TestCase):
    """--sources 미지정(정기 실행)은 env 플래그 그대로."""

    def test_env_on_runs_everything(self):
        cfg = _cfg(None, ALL_ON)
        self.assertEqual(cfg.active, frozenset(ci._ALL_SOURCES))
        for field in list(EXT) + list(MFDS):
            self.assertTrue(getattr(cfg, field), field)

    def test_env_off_runs_none_of_them(self):
        cfg = _cfg(None, ALL_OFF)
        for field in list(EXT) + list(MFDS):
            self.assertFalse(getattr(cfg, field), field)

    def test_each_flag_independent(self):
        for field, (flag, _t) in EXT.items():
            cfg = _cfg(None, dict(ALL_OFF, **{flag: "true"}))
            self.assertTrue(getattr(cfg, field), field)
            others = [f for f in EXT if f != field]
            self.assertFalse(any(getattr(cfg, f) for f in others), field)


if __name__ == "__main__":
    unittest.main()
