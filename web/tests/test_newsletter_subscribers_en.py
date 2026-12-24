"""영문 구독자 스냅샷(194) — 수집기 영문 행·국문 행 불변·순서 안전, 성장 일보 국문/영문/합계, 관리 화면, 마이그레이션 계약."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
ROOT = WEB.parent
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(ROOT))
import growth_daily as gd  # noqa: E402
import collect_newsletter_subscribers as cns  # noqa: E402

MIG = WEB / "migrations" / "194_newsletter_subscribers_en.sql"
CREDS = ("https://x.supabase.co", "k")


def _run(argv, *, lists, quarantine=None, upsert=None, env_en=None):
    """lists: {list_id: 응답 body 또는 Exception}. 적재된 행 목록과 종료 코드를 돌려준다."""
    calls = []

    def fake_fetch(api_key, list_id, **kw):
        v = lists[int(list_id)]
        if isinstance(v, Exception):
            raise v
        return v

    def fake_upsert(url, key, row, **kw):
        calls.append(dict(row))
        if upsert:
            upsert(row)

    env = {"NEWSLETTER_API_KEY": "k", "GRM_NEWSLETTER_LIST_ID_EN": env_en or ""}
    out = io.StringIO()
    with patch.dict(os.environ, env), \
         patch.object(cns, "fetch_list", side_effect=fake_fetch), \
         patch.object(cns, "measure_quarantine", return_value=quarantine), \
         patch.object(cns.grm_cli, "resolve_supabase_service_credentials", return_value=CREDS), \
         patch.object(cns, "upsert_row", side_effect=fake_upsert), \
         contextlib.redirect_stdout(out):
        code = cns.main(argv)
    return code, calls, out.getvalue()


class OutageNeverStoresZeroTest(unittest.TestCase):
    """[2026-12-24 Brevo 장애] 응답 이상이 '구독자 0명'·'격리 0명'으로 저장되지 않는다."""

    ZERO = {"uniqueSubscribers": 0, "totalSubscribers": 0}

    def _no_upsert(self, lists, probe=0):
        calls = []
        with patch.object(cns, "fetch_contacts_count", return_value=probe), \
             self.assertRaises((SystemExit, RuntimeError)) as cm:
            _run(["--list-id", "3"], lists=lists, upsert=calls.append)
        self.assertEqual(calls, [])
        return cm.exception

    def test_ko_timeout_zero_or_empty_body_stops_without_saving(self):
        self._no_upsert({3: RuntimeError("timeout")})
        for probe in (0, None):
            for body in (self.ZERO, {}):
                exc = self._no_upsert({3: body}, probe=probe)
                self.assertNotIn(exc.code if isinstance(exc, SystemExit) else 1, (0, None))

    def test_en_zero_or_missing_skips_en_only(self):
        for body in (self.ZERO, {}):
            with patch.object(cns, "fetch_contacts_count", return_value=0):
                code, calls, out = _run(["--list-id", "3"], lists={3: {"uniqueSubscribers": 80}, 4: body},
                                        env_en="4")
            self.assertEqual((code, [c["list_id"] for c in calls]), (0, [3]))
            self.assertIn("영문 행 건너뜀", out)

    def _measure(self, contacts, ko=("a@x.test",)):
        import newsletter as nl
        with patch.dict(os.environ, {"GRM_NEWSLETTER_QUARANTINE_LIST_ID": "9"}), \
             patch.object(nl.BrevoSender, "list_contacts", lambda _s, lid: contacts[lid]), \
             patch.object(nl.BrevoSender, "_list_emails", lambda _s, ids: list(ko)), \
             contextlib.redirect_stdout(io.StringIO()):
            return cns.measure_quarantine("k", 3, 4)

    def test_empty_contact_lists_are_unmeasured_not_zero(self):
        q = [{"email": "q@x.test", "listIds": [3, 9]}]
        en = [{"email": "a@x.test", "listIds": [4]}]
        self.assertEqual(self._measure({9: q, 4: en})["ko_en_both"], 1)
        self.assertIsNone(self._measure({9: [], 4: en}))
        self.assertNotIn("ko_en_both", self._measure({9: q, 4: []}))
        self.assertNotIn("ko_en_both", self._measure({9: q, 4: en}, ko=()))


class CollectorEnTest(unittest.TestCase):
    def test_en_list_is_its_own_row_and_ko_row_is_unchanged(self):
        q = {"quarantined_overlap": 4, "quarantine_list_total": 6, "en_quarantined_overlap": 1}
        code, calls, _ = _run(["--list-id", "3", "--as-of", "2026-12-22"],
                              lists={3: {"uniqueSubscribers": 80}, 4: {"uniqueSubscribers": 2}},
                              quarantine=q, env_en="4")
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 2)
        ko, en = calls
        self.assertEqual(ko["list_id"], 3)
        self.assertNotIn("lang", ko)                       # 국문 행은 종전 모양 그대로
        self.assertNotIn("en_quarantined_overlap", ko)
        self.assertEqual(ko["quarantined_overlap"], 4)
        self.assertEqual(en["list_id"], 4)
        self.assertEqual(en["lang"], "en")
        self.assertEqual(en["total_subscribers"], 2)
        self.assertEqual(en["snap_date"], "2026-12-22")
        self.assertEqual(en["quarantined_overlap"], 1)
        self.assertEqual(en["quarantine_list_total"], 6)

    def test_en_overlap_unmeasured_leaves_columns_empty(self):
        q = {"quarantined_overlap": 4, "quarantine_list_total": 6}
        _, calls, _ = _run(["--list-id", "3"], lists={3: {"uniqueSubscribers": 80}, 4: {"uniqueSubscribers": 2}},
                           quarantine=q, env_en="4")
        self.assertNotIn("quarantined_overlap", calls[1])   # 0 으로 채우지 않는다
        self.assertNotIn("quarantine_list_total", calls[1])

    def test_no_en_list_id_writes_ko_only(self):
        _, calls, _ = _run(["--list-id", "3"], lists={3: {"uniqueSubscribers": 80}})
        self.assertEqual([c["list_id"] for c in calls], [3])

    def test_same_id_as_ko_is_skipped(self):
        _, calls, _ = _run(["--list-id", "3"], lists={3: {"uniqueSubscribers": 80}}, env_en="3")
        self.assertEqual([c["list_id"] for c in calls], [3])

    def test_en_read_failure_does_not_fail_ko(self):
        code, calls, out = _run(["--list-id", "3"], lists={3: {"uniqueSubscribers": 80}, 4: RuntimeError("x")},
                                env_en="4")
        self.assertEqual(code, 0)
        self.assertEqual([c["list_id"] for c in calls], [3])
        self.assertIn("영문 행 건너뜀", out)

    def test_en_upsert_rejected_before_migration_is_a_warning(self):
        def reject_lang(row):
            if "lang" in row:
                raise SystemExit("Could not find the 'lang' column")
        code, calls, out = _run(["--list-id", "3"], lists={3: {"uniqueSubscribers": 80}, 4: {"uniqueSubscribers": 2}},
                                upsert=reject_lang, env_en="4")
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 2)
        self.assertIn("194", out)

    def test_dry_run_reads_en_but_writes_nothing(self):
        _, calls, out = _run(["--list-id", "3", "--dry-run"],
                             lists={3: {"uniqueSubscribers": 80}, 4: {"uniqueSubscribers": 2}}, env_en="4")
        self.assertEqual(calls, [])
        self.assertIn("영문 리스트 4: 구독자 2", out)

    def test_en_overlap_counted_from_same_quarantine_rows(self):
        rows = [{"listIds": [7, 3]}, {"listIds": [7, 4]}, {"listIds": [7]}]
        self.assertEqual(cns.count_overlap(rows, 3), 1)
        self.assertEqual(cns.count_overlap(rows, 4), 1)

    def test_workflow_passes_en_list_id(self):
        wf = (ROOT / ".github" / "workflows" / "grm-rum-analytics.yml").read_text(encoding="utf-8")
        step = wf.split("- name: Snapshot newsletter subscribers", 1)[1].split("- name:", 1)[0]
        self.assertIn("GRM_NEWSLETTER_LIST_ID_EN: ${{ vars.GRM_NEWSLETTER_LIST_ID_EN }}", step)


def _payload(by_lang=None, q=None):
    p = {"version": 2, "report_date": "2026-12-21",
         "growth": {"report_date": "2026-12-21", "day": {"best_visits": 50, "best_visits_sample_interval": 1.0},
                    "trend_14d": [], "funnel": {"day": {"submits": 1}, "this_week_submits": 2},
                    "referrers": {}, "countries": {"day": []},
                    "newsletter": {"latest": {"total": 100, "snap_date": "2026-12-22", "blacklisted": 0},
                                   "delta_since_previous": 1, "delta_7d": 3},
                    "data_quality": {"rum_present_on_date": True}, "week_compare": {}},
         "search": {}, "pages": {}, "mail": {}}
    if by_lang is not None:
        p["newsletter_by_lang"] = by_lang
    if q is not None:
        p["newsletter_quarantine"] = q
    return p


EN = {"available": True, "snap_date": "2026-12-22", "list_id": 4, "total": 3, "quarantined": None,
      "confirmed": None, "delta_since_previous": 1, "delta_7d": None}


class RenderEnTest(unittest.TestCase):
    def test_ko_en_and_total_are_all_shown(self):
        q = {"available": True, "raw_total": 100, "quarantined": 37, "quarantine_list_total": 41,
             "confirmed": 63, "delta_since_previous": 3, "delta_7d": 5}
        md = gd.render_daily(_payload({"ko": {"available": True}, "en": EN}, q))
        self.assertIn("구독자 **63**(+3, 7일 +5)", md)             # 국문 표기는 종전 그대로
        self.assertIn("영문 구독자 **3**(+1)", md)
        self.assertIn("구독자 합계 **66**", md)                    # 국문 확정 63 + 영문 3
        self.assertIn("| └ 영문 구독자 | 3 (+1) |", md)
        self.assertIn("| 구독자 합계(국문+영문) | 66 |", md)
        self.assertLess(md.index("| 확정 구독자 |"), md.index("| └ 영문 구독자 |"))
        self.assertLess(md.index("| └ 영문 구독자 |"), md.index("| 구독자 합계(국문+영문) |"))

    def test_en_confirmed_used_when_overlap_measured(self):
        en = dict(EN, quarantined=1, confirmed=2)
        md = gd.render_daily(_payload({"en": en}))
        self.assertIn("영문 구독자 **2**", md)
        self.assertIn("구독자 합계 **102**", md)                   # 국문 원래 100(보정 없음) + 영문 확정 2
        self.assertIn("원래 3명 − 격리 겹침 1명", md)

    def test_missing_migration_says_so_and_no_total(self):
        md = gd.render_daily(_payload())
        self.assertIn("194 미적용", md)
        self.assertIn("구독자 합계 **—**", md)
        self.assertIn("구독자 **100**(+1, 7일 +3)", md)

    def test_no_en_snapshot_yet(self):
        md = gd.render_daily(_payload({"ko": {"available": True}, "en": {"available": False}}))
        self.assertIn("영문 스냅샷 아직 없음", md)
        self.assertIn("구독자 합계 **—**", md)

    def test_instruction_mentions_three_lines(self):
        doc = (ROOT / "company" / "growth" / "daily-report.md").read_text(encoding="utf-8")
        self.assertIn("newsletter_by_lang", doc)
        self.assertIn("구독자 합계(국문+영문)", doc)


class MigrationEnTest(unittest.TestCase):
    SQL = MIG.read_text(encoding="utf-8")

    def test_additive_only(self):
        low = self.SQL.lower()
        self.assertNotRegex(low, r"\bdrop\s+(table|function|column|view)")
        self.assertNotRegex(low, r"\b(update|delete\s+from|truncate)\s+public\.newsletter_subscribers_daily\b")
        self.assertIn("add column if not exists lang text check (lang in ('ko', 'en'))", low)
        self.assertNotRegex(low, r"lang text[^,;]*default")       # 옛 행·국문 행은 NULL 그대로
        self.assertNotRegex(low, r"create\s+or\s+replace\s+function\s+public\.growth_daily_v2\s*\(")

    def test_ko_view_excludes_only_en(self):
        self.assertIn("where lang is distinct from 'en'", self.SQL)
        self.assertIn("security_invoker = true", self.SQL)

    def test_readers_patched_to_ko_view_idempotently(self):
        self.assertIn("pg_get_functiondef", self.SQL)
        self.assertIn(r"'public\.newsletter_subscribers_daily\M'", self.SQL)  # 낱말 끝 — _ko 를 다시 안 건드린다
        self.assertIn("'public.newsletter_subscribers_daily_ko'", self.SQL)
        self.assertIn("nspname in ('public', 'private')", self.SQL)           # 128 측정은 private 스키마
        # 국문 판독 정규식이 이미 바뀐 이름엔 안 걸리는지 파이썬 \b 로 같은 성질 확인
        pat = re.compile(r"public\.newsletter_subscribers_daily\b")
        self.assertIsNone(pat.search("from public.newsletter_subscribers_daily_ko where"))
        self.assertIsNotNone(pat.search("from public.newsletter_subscribers_daily where"))

    def test_v2_gets_key_once_and_service_role_only(self):
        self.assertIn("position('newsletter_by_lang' in src) > 0", self.SQL)
        self.assertIn("public.newsletter_lang_summary(d)", self.SQL)
        for sig in ("newsletter_lang_summary(date)", "growth_daily_v2(date)"):
            self.assertIn(f"revoke all on function public.{sig} from public, anon, authenticated", self.SQL)
            self.assertIn(f"grant execute on function public.{sig} to service_role", self.SQL)

    def test_summary_has_ko_en_blocks(self):
        for key in ("'ko'", "'en'", "'confirmed'", "'delta_since_previous'", "'delta_7d'", "'list_id'"):
            self.assertIn(key, self.SQL)


class AdminEnTest(unittest.TestCase):
    TS = (ROOT / "supabase" / "functions" / "admin-brevo" / "index.ts").read_text(encoding="utf-8")
    JS = (WEB / "assets" / "admin.js").read_text(encoding="utf-8")
    HTML = (WEB / "templates" / "admin.html").read_text(encoding="utf-8")

    def test_list_reads_both_lists_to_the_end(self):
        block = self.TS.split('action === "subscribers"', 1)[1].split("if (action ===", 1)[0]
        self.assertIn("loadPeople()", block)
        self.assertNotIn("limit", block)                       # 100명에서 잘리던 limit 을 쓰지 않는다
        self.assertIn('admin-brevo?action=subscribers")', self.JS)
        self.assertNotIn("list_counts", self.TS + self.JS)     # 중복을 두 번 세던 합계

    def test_quarantine_list_name_matches_newsletter(self):
        import newsletter as nl
        self.assertIn(f'const QUARANTINE_LIST_NAME = "{nl.QUARANTINE_LIST_NAME}"', self.TS)

    def test_admin_shows_receiving_split_and_failures(self):
        for s in ('txt("grm-kpi-subscribers", number(sum.total))', '"받는 사람 " + number(c.receiving)', '"국문 " + number(c.ko)', '"영문 " + number(c.en)',
                  '"영문 조회 실패"', '"격리 조회 실패', 'badge("격리", "bad")'):
            self.assertIn(s, self.JS)
        self.assertIn('id="grm-kpi-subscribers-split"', self.HTML)
        self.assertIn('id="grm-oc-kpi-subscribers-split"', self.HTML)

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_home_total_is_ko_list_plus_en_list(self):
        fn = self.JS[self.JS.index("  function listTotals("):self.JS.index("  function showSubscriberCounts(")]
        script = fn + """
const p = (lists, quarantined) => ({ lists, quarantined });
console.log(JSON.stringify([listTotals([p(["ko"], false), p(["ko"], true), p(["en"], false), p(["ko", "en"], false)]), listTotals()]));"""
        r = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertEqual(json.loads(r.stdout), [{"ko": 3, "en": 2, "total": 5}, {"ko": 0, "en": 0, "total": 0}])

    def test_remove_uses_the_lists_of_that_row(self):
        self.assertIn('data-lists="', self.JS)
        self.assertIn("lists: lists", self.JS)
        self.assertIn("removeTargets(body.lists)", self.TS)

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_function_logic(self):
        for fn in ("admin-brevo", "newsletter-optin"):
            r = subprocess.run(["node", "--test", "--experimental-strip-types", f"supabase/functions/{fn}/logic_test.ts"],
                               cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1000:])


class KoEnOverlapTest(unittest.TestCase):
    """[196] 둘 다 받는 사람은 합계에서 한 번만."""
    SQL = (WEB / "migrations" / "196_newsletter_ko_en_overlap.sql").read_text(encoding="utf-8")
    Q = {"quarantined_overlap": 29, "quarantine_list_total": 30, "en_quarantined_overlap": 1, "ko_en_both": 1}

    def test_quarantined_people_are_not_counted_as_overlap(self):
        en = [{"email": "A@x.com"}, {"email": "b@x.com"}, {"email": "c@x.com"}, {"email": ""}]
        self.assertEqual(cns.count_both(en, {"a@x.com", "b@x.com", "z@x.com"}, {"b@x.com"}), 1)

    def test_total_counts_shared_person_once(self):
        q = {"available": True, "raw_total": 80, "quarantined": 29, "quarantine_list_total": 30, "confirmed": 51}
        en = dict(EN, quarantined=0, confirmed=3, ko_overlap=1)
        md = gd.render_daily(_payload({"en": en}, q))
        self.assertIn("구독자 합계 **53**", md)
        self.assertIn("한 번만 셈", md)
        self.assertIn("중복 미측정", gd.render_daily(_payload({"en": EN}, q)))

    def _run(self, upsert=None):
        return _run(["--list-id", "3"], lists={3: {"uniqueSubscribers": 80}, 4: {"uniqueSubscribers": 3}},
                    quarantine=self.Q, env_en="4", upsert=upsert)

    def test_overlap_is_on_en_row_only(self):
        _, calls, _ = self._run()
        self.assertNotIn("ko_overlap", calls[0])
        self.assertEqual(calls[1]["ko_overlap"], 1)

    def test_before_196_en_row_is_still_loaded(self):
        def reject(row):
            if "ko_overlap" in row:
                raise SystemExit("Could not find the 'ko_overlap' column")
        code, calls, out = self._run(reject)
        self.assertEqual((code, len(calls)), (0, 3))
        self.assertEqual((calls[2]["lang"], calls[2]["quarantined_overlap"]), ("en", 1))
        self.assertNotIn("ko_overlap", calls[2])
        self.assertIn("196", out)

    def test_measure_reads_overlap_and_leaves_blank_on_failure(self):
        import newsletter as nl
        lists = {3: ["a@x.com", "f@x.com"], 4: ["a@x.com", "f@x.com", "e@x.com"], 7: ["f@x.com"]}
        ids = lambda e: [k for k, v in lists.items() if e in v]                     # noqa: E731
        rows = lambda _s, lid: [{"email": e, "listIds": ids(e)} for e in lists[lid]]  # noqa: E731
        with patch.dict(os.environ, {"GRM_NEWSLETTER_QUARANTINE_LIST_ID": "7"}), \
             patch.object(nl.BrevoSender, "list_contacts", rows), \
             patch.object(nl.BrevoSender, "_list_emails", lambda _s, i: lists[i[0]]):
            self.assertEqual(cns.measure_quarantine("k", 3, 4), {
                "quarantined_overlap": 1, "quarantine_list_total": 1, "en_quarantined_overlap": 1, "ko_en_both": 1})
            lists.pop(4)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertNotIn("ko_en_both", cns.measure_quarantine("k", 3, 4))
            self.assertIn("중복 측정 실패", out.getvalue())

    def test_migration_only_adds_the_overlap(self):
        def fn(sql):
            return sql.split("create or replace function public.newsletter_lang_summary", 1)[1].split("$$;", 1)[0]
        new, old = fn(self.SQL), fn(MigrationEnTest.SQL)
        self.assertIn("'ko_overlap', l.ko_overlap", new)
        self.assertEqual([l for l in old.splitlines() if l not in new.splitlines() and "합계는" not in l
                          and "total_subscribers, quarantined_overlap" not in l], [])
        self.assertNotRegex(self.SQL.lower(), r"\b(drop|delete|truncate|update)\b")
        self.assertIn("grant execute on function public.newsletter_lang_summary(date) to service_role", self.SQL)
        self.assertIn("revoke all on function public.newsletter_lang_summary(date) from public, anon, authenticated", self.SQL)


if __name__ == "__main__":
    unittest.main()
