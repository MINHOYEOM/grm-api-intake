"""조항 알림 시범 발송기(clause_watch_notify_service.py) — 네트워크 없이 고정하는 성질.

  (1) 새 지적 = 공개일 창 안 ∧ 이 조항으로 아직 보내지 않은 것. 새 지적이 없으면 발송 0.
  (2) 연결은 이 조항을 직접 인용한 지적뿐이다(같은 주제 분류는 쓰지 않는다).
  (3) dry-run 은 읽기만 — 발송·기록 쓰기 0. 실발송은 기록을 못 읽으면 멈춘다.
  (4) 받는 사람 = 수신거부 아님 ∧ 뉴스레터 리스트에 있음 ∧ 그 리스트를 해지하지 않음.
  (5) 메일에 지적 본문이 없고, 영문 메일은 영어 문서만, 상한 넘는 건은 건수로만.
"""
import contextlib
import io
import json
import pathlib
import sys
import unittest
from datetime import date
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import clause_watch_notify_service as svc  # noqa: E402

HREF = "clauses/eu-gmp/annex1/9-30/"
VIEW = {
    "sources": [{"docs": [{"source_key": "eu_gmp", "key": "annex1", "clauses": [
        {"href": HREF, "number": "9.30", "code": "EU GMP Annex 1 9.30"},
        {"href": "clauses/eu-gmp/annex1/4-12/", "number": "4.12", "code": "EU GMP Annex 1 4.12"},
    ]}]}],
    "index": {},
}
VIEW["index"][("eu_gmp", "annex1")] = VIEW["sources"][0]["docs"][0]


def _doc(slug, date_, findings, agency="FDA", firm="Acme"):
    return {"slug": slug, "document_id": slug, "agency": agency, "firm_name": firm,
            "published_date": date_, "findings": findings}


DOCS = [
    _doc("d-new", "2026-12-15", [
        {"finding_id": "f1", "category_label_ko": "환경모니터링",
         "text_orig": "EM program was not adequate (EU GMP Annex 1, paragraph 9.30)."},
        {"finding_id": "f2", "category_label_ko": "환경모니터링", "text_orig": "Same topic, no clause cited."}]),
    _doc("d-old", "2026-10-01", [
        {"finding_id": "f3", "category_label_ko": "환경모니터링", "text_orig": "Old: Annex 1, paragraph 9.30 breached."}]),
    _doc("d-ko", "2026-12-16", [
        {"finding_id": "f4", "category_label_ko": "환경모니터링",
         "text_ko": "환경모니터링 미흡 — Annex 1, paragraph 9.30", "text_orig": "환경모니터링 미흡 — Annex 1, paragraph 9.30"}],
        agency="MFDS", firm="가나제약"),
    _doc("d-cite", "2026-12-17", [
        {"finding_id": "f5", "category_label_ko": "기타", "text_orig": "Contrary to EU GMP Annex 1, paragraph 9.30 action limits were exceeded."}],
        agency="EMA", firm="Beta"),
]
TODAY = date(2026, 12, 21)


class ItemsTest(unittest.TestCase):
    def test_direct_citations_only(self):
        items = svc.clause_items(DOCS, VIEW, [HREF])[HREF]
        ids = {i.finding_id: i for i in items}
        self.assertEqual(set(ids), {"f1", "f3", "f4", "f5"})  # f2 는 같은 주제지만 인용이 없어 빠진다
        self.assertTrue(all(i.cited for i in items))
        self.assertFalse(ids["f4"].english)
        self.assertEqual(svc.clause_items(DOCS, VIEW, ["clauses/eu-gmp/annex1/4-12/"])["clauses/eu-gmp/annex1/4-12/"], [])

    def test_new_items_window_and_ledger(self):
        items = svc.clause_items(DOCS, VIEW, [HREF])[HREF]
        fresh = svc.new_items(items, {"f1"}, today=TODAY)
        self.assertEqual({i.finding_id for i in fresh}, {"f4", "f5"})  # f3 는 창 밖, f1 은 이미 보냄
        self.assertEqual(svc.new_items(items, {"f1", "f4", "f5"}, today=TODAY), [])


class MailTest(unittest.TestCase):
    def setUp(self):
        self.items = svc.new_items(svc.clause_items(DOCS, VIEW, [HREF])[HREF], set(), today=TODAY)

    def test_ko_mail_has_links_not_bodies(self):
        m = svc.build_email("EU GMP Annex 1 9.30", HREF, self.items, lang="ko",
                            site_base_url="https://grm-solutions.com")
        self.assertIn("https://grm-solutions.com/findings/doc/d-ko/", m["html"])
        self.assertIn("https://grm-solutions.com/" + HREF, m["text"])
        for body in ("EM program was not adequate", "환경모니터링 미흡", "action limits were exceeded"):
            self.assertNotIn(body, m["html"])
            self.assertNotIn(body, m["text"])
        self.assertIn("회신", m["text"])
        self.assertNotIn("모든 기관", m["html"])

    def test_en_mail_only_english_docs(self):
        m = svc.build_email("EU GMP Annex 1 9.30", HREF, self.items, lang="en",
                            site_base_url="https://grm-solutions.com")
        self.assertNotIn("d-ko", m["html"])
        self.assertIn("/en/findings/doc/d-cite/", m["html"])
        only_ko = [i for i in self.items if not i.english]
        self.assertIsNone(svc.build_email("x", HREF, only_ko, lang="en", site_base_url="https://x"))

    def test_cap_shows_count_only(self):
        many = [svc.Item(f"f{n}", "FDA", f"Firm{n}", "2026-12-15", f"s{n}", True, False) for n in range(9)]
        m = svc.build_email("c", HREF, many, lang="ko", site_base_url="https://x")
        self.assertEqual(m["html"].count("<li"), svc.MAX_ITEMS_PER_MAIL)
        self.assertIn(f"{9 - svc.MAX_ITEMS_PER_MAIL}건", m["text"])


class RecipientsTest(unittest.TestCase):
    def test_filters(self):
        contacts = [
            {"email": "a@x.com", "listIds": [7], "attributes": {"SIGNUP_LANG": "en"}},
            {"email": "b@x.com", "listIds": [7], "emailBlacklisted": True},
            {"email": "c@x.com", "listIds": [99]},
            {"email": "d@x.com", "listIds": [7], "listUnsubscribed": [7]},
            {"email": "A@x.com", "listIds": [8]},
            {"email": "e@x.com", "listIds": [8], "attributes": {}},
        ]
        got = svc.eligible_recipients(contacts, {7, 8})
        self.assertEqual([(r.email, r.lang) for r in got], [("a@x.com", "en"), ("e@x.com", "ko")])


class RunTest(unittest.TestCase):
    CFG = svc.Config(supabase_url="https://db", service_key="k", brevo_key="b",
                     sender_email="brief@x.com", list_ids={7})

    def _run(self, *, send, sent=None, ledger_err=""):
        calls = {"mail": [], "record": []}
        with mock.patch.object(svc, "fetch_sent", return_value=(sent or {}, ledger_err)), \
             mock.patch.object(svc, "fetch_watchers",
                               return_value=([{"email": "a@x.com", "listIds": [7]}], "")), \
             mock.patch.object(svc, "send_mail", side_effect=lambda *a: calls["mail"].append(a) or ""), \
             mock.patch.object(svc, "record_sent", side_effect=lambda *a: calls["record"].append(a) or ""):
            rep = svc.run(self.CFG, send=send, today=TODAY, docs=DOCS, view=VIEW, pilot=[HREF])
        return rep, calls

    def test_dry_run_reads_only(self):
        rep, calls = self._run(send=False)
        self.assertEqual(calls, {"mail": [], "record": []})
        self.assertEqual(rep["clauses"][0]["would_send"], 1)
        self.assertNotIn("@", json.dumps(rep, ensure_ascii=False))

    def test_send_records_once(self):
        rep, calls = self._run(send=True)
        self.assertEqual(len(calls["mail"]), 1)
        self.assertEqual(rep["emails_sent"], 1)
        self.assertEqual(sorted(calls["record"][0][3]), ["f1", "f4", "f5"])

    def test_nothing_new_sends_nothing(self):
        rep, calls = self._run(send=True, sent={"eu-gmp/annex1/9-30": {"f1", "f4", "f5"}})
        self.assertEqual(calls, {"mail": [], "record": []})
        self.assertEqual(rep["clauses"][0]["new"], 0)

    def test_send_stops_without_ledger(self):
        rep, calls = self._run(send=True, ledger_err="http_404")
        self.assertEqual(calls, {"mail": [], "record": []})
        self.assertIn("ledger_error:http_404", rep["errors"])


class WorkflowSwitchTest(unittest.TestCase):
    def test_send_needs_repo_var_and_defaults_to_dry_run(self):
        wf = (ROOT / ".github" / "workflows" / "grm-clause-watch-notify.yml").read_text(encoding="utf-8")
        self.assertIn("vars.GRM_CLAUSE_WATCH_SEND", wf)
        self.assertIn("default: 'true'", wf)
        self.assertEqual(wf.count("--send"), 1)


class CrashNoteTest(unittest.TestCase):
    def test_unexpected_error_keeps_only_type_and_place(self):
        out = io.StringIO()
        with mock.patch.object(svc, "run", side_effect=ValueError("someone@corp.example")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(svc.main([]), 1)
        self.assertIn("ValueError", out.getvalue())
        self.assertNotIn("someone", out.getvalue())


if __name__ == "__main__":
    unittest.main()


class SubscribeFunctionGateTest(unittest.TestCase):
    """창구 함수(newsletter-subscribe)는 머지하면 자동 배포된다 — 조항 알림 칸(slot clause-watch)이 아닌
    신청에는 Brevo 에 보내는 속성·재시도가 종전과 같아야 한다(상자 게이트가 꺼져 있으면 그 slot 은 오지 않는다)."""

    def test_clause_watch_only_when_key(self):
        src = (ROOT / "supabase" / "functions" / "newsletter-subscribe" / "index.ts").read_text(encoding="utf-8")
        self.assertIn('const watch: Record<string, string> = clauseWatch ? { CLAUSE_WATCH: clauseWatch } : {};', src)
        self.assertIn('if (res.status === 400 && clauseWatch) res = await create({ ...base, ...watch });', src)
        self.assertIn('if (res.status === 400) res = await create(base);', src)
        logic = (ROOT / "supabase" / "functions" / "newsletter-subscribe" / "logic.ts").read_text(encoding="utf-8")
        self.assertIn('if (slot !== "clause-watch") return "";', logic)
        base = (ROOT / "web" / "templates" / "base.html").read_text(encoding="utf-8")
        line = "if(row.getAttribute('data-sub-zone')==='clause-watch')return 'clause-watch';"
        self.assertEqual(base.count(line), 1)  # slotOf 한 곳 — data-sub-zone="clause-watch" 칸에서만
        self.assertEqual(base.count("clause-watch"), 2)  # 그 줄 밖에는 없다

