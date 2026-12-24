#!/usr/bin/env python3
"""식약처 GMP 적합판정서 월간 스냅샷(mfds_gmp_cert_snapshot.py · migration 142) 오프라인 계약."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mfds_gmp_cert_snapshot as m  # noqa: E402

RAW = {"BSSH_NM": "(주)예시제약", "FCTR_ADDR": "충청북도 청주시 " + "가" * 3000,
       "KGMP_BGMP_NAME": "완제의약품", "GMP_INGR_MM_GROUP_NAME": None,
       "VLD_PRD_YMD": "2028-05-24", "BIZRNO": "1234567890", "NEW_FIELD": "새 칸"}


def page(items, total, page_no=1, code="00"):
    return {"header": {"resultCode": code, "resultMsg": "NORMAL SERVICE."},
            "body": {"pageNo": page_no, "numOfRows": 100, "totalCount": total, "items": items}}


class RowTests(unittest.TestCase):
    def test_keeps_every_source_field_and_full_text(self):
        row = m.to_row(RAW, "2026-11-11")
        self.assertEqual(row["raw"], RAW)                     # 모르는 칸도 그대로
        self.assertEqual(row["factory_addr"], RAW["FCTR_ADDR"].strip())  # 자르지 않음
        self.assertEqual(row["bizrno"], "1234567890")
        self.assertEqual(row["valid_until"], "2028-05-24")
        self.assertEqual(row["dosage_group"], "")

    def test_cert_id_is_order_independent_and_field_sensitive(self):
        a = m.cert_id(RAW)
        self.assertEqual(a, m.cert_id(dict(reversed(list(RAW.items())))))
        self.assertNotEqual(a, m.cert_id({**RAW, "VLD_PRD_YMD": "2031-05-24"}))
        self.assertRegex(a, r"^gmpcert-[0-9a-f]{40}$")       # 142 의 check 제약과 같은 모양

    def test_parse_ymd(self):
        self.assertEqual(m.parse_ymd("20280524"), "2028-05-24")
        self.assertIsNone(m.parse_ymd("2028-02-30"))
        self.assertIsNone(m.parse_ymd(""))


class FetchTests(unittest.TestCase):
    def _get(self, pages):
        calls = []

        def http_get(url, params):
            calls.append(params["pageNo"])
            r = pages[params["pageNo"]]
            if isinstance(r, Exception):
                raise r
            return r
        return http_get, calls

    def test_fetches_all_pages_from_total_count(self):
        pages = {1: page([{"BSSH_NM": str(i)} for i in range(100)], 250),
                 2: page([{"BSSH_NM": str(i)} for i in range(100)], 250, 2),
                 3: page([{"BSSH_NM": str(i)} for i in range(50)], 250, 3)}
        get, calls = self._get(pages)
        got = m.fetch_all("KEY", http_get=get)
        self.assertEqual(calls, [1, 2, 3])
        self.assertEqual(len(got["items"]), 250)
        self.assertTrue(got["complete"])

    def test_page_failure_is_incomplete_and_masks_key(self):
        pages = {1: page([{"x": 1}] * 100, 200), 2: RuntimeError("boom serviceKey=KEY")}
        get, _ = self._get(pages)
        got = m.fetch_all("KEY", http_get=get)
        self.assertFalse(got["complete"])
        self.assertNotIn("KEY", " ".join(got["errors"]).replace("serviceKey", ""))

    def test_bad_status_is_error(self):
        get, _ = self._get({1: page([], 0, code="30"), 2: page([], 0, code="30"),
                            3: page([], 0, code="30")})
        got = m.fetch_all("KEY", http_get=get)
        self.assertFalse(got["complete"])
        self.assertTrue(got["errors"])

    def test_hard_max_stops(self):
        pages = {i: page([{"i": i}] * 100, 10_000, i) for i in range(1, 4)}
        get, calls = self._get(pages)
        got = m.fetch_all("KEY", http_get=get, hard_max=3)
        self.assertEqual(calls, [1, 2, 3])
        self.assertFalse(got["complete"])

    def test_probe_report_counts_filled(self):
        rep = m.probe_report([RAW, {**RAW, "BIZRNO": ""}], 2)
        self.assertEqual(rep["keys"]["BIZRNO"], {"present": 2, "filled": 1})
        self.assertEqual(rep["keys"]["GMP_INGR_MM_GROUP_NAME"]["filled"], 0)


class MigrationContract(unittest.TestCase):
    SQL = (ROOT / "web" / "migrations" / "142_mfds_gmp_cert.sql").read_text(encoding="utf-8")

    def test_tables_closed_and_public_rpc_hides_bizrno(self):
        self.assertIn("revoke all on table public.mfds_gmp_cert from public, anon, authenticated", self.SQL)
        pub = self.SQL.split("create or replace function public.mfds_gmp_cert_public()")[1]
        self.assertNotIn("bizrno", pub.split("$$")[1])
        self.assertNotIn("raw", pub.split("$$")[1].replace("raw_", ""))

    def test_link_function_service_role_only(self):
        self.assertIn("revoke all on function public.grm_link_mfds_gmp_cert() from public, anon, authenticated",
                      self.SQL)

    def test_link_methods_match_script_vocabulary(self):
        for meth in ("bizrno", "exact_name", "kr_name_normalized"):
            self.assertIn(f"'{meth}'", self.SQL)
        for note in ("bizrno_conflict", "ambiguous_name", "no_firm_node"):
            self.assertIn(f"'{note}'", self.SQL)

    def test_workflow_never_touches_notion(self):
        wf = (ROOT / ".github" / "workflows" / "grm-mfds-gmp-cert-monthly.yml").read_text(encoding="utf-8")
        self.assertNotIn("NOTION", wf)
        self.assertIn("mfds_gmp_cert_snapshot.py", wf)
        src = (ROOT / "mfds_gmp_cert_snapshot.py").read_text(encoding="utf-8")
        self.assertNotIn("collect_intake", src)


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = json.dumps(body, ensure_ascii=False)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeDb:
    """PostgREST + Postgres 흉내. 필수 칸은 142 SQL 에서 읽는다(not null 이고 기본값이 없는 칸).

    핵심: INSERT … ON CONFLICT 는 **충돌을 보기 전에** NOT NULL 을 검사한다. 그래서 이미 있는 행이라도
    필수 칸을 빼고 upsert 하면 23502 로 요청 전체가 거부된다(2026-12-03 실제 실패)."""

    REQUIRED = [ln.split()[0] for ln in MigrationContract.SQL.split(
        "create table if not exists public.mfds_gmp_cert (")[1].split(");")[0].splitlines()
        if re.search(r"not null(?! default)|primary key", ln)]

    def __init__(self, rows=(), lineage=True):
        self.certs = {r["cert_id"]: {"superseded_by": None, **r} for r in rows}
        self.lineage = lineage                      # migration 204 이 적용됐는가
        self.snapshots, self.writes = [], []
        self.never_links = set()                    # 연결 함수가 업체를 못 찾는 cert_id
        self.shown_at_start, self.lost = self.shown(), []

    def shown(self):
        """읽는 함수(204 의 mfds_gmp_cert_public)가 주는 판정서 — 묶음으로 센다."""
        return {r["lineage_id"] for r in self.certs.values()
                if r.get("firm_key") and r["superseded_by"] is None and r.get("lineage_id")}

    def _watch(self, what):
        """쓰기 한 번이 끝날 때마다: 처음에 보이던 판정서가 하나라도 빠졌으면 적는다."""
        if self.shown_at_start - self.shown():
            self.lost.append(what)

    def get(self, url, params=None, headers=None, timeout=None):
        if "lineage_id" in params["select"] and not self.lineage:
            return FakeResponse(400, {"code": "42703", "message": "column mfds_gmp_cert.lineage_id does not exist"})
        rows = [r for r in self.certs.values()
                if all(r.get(c) is None for c in ("firm_key", "superseded_by") if c in params)]
        cols = params["select"].split(",")
        start, end = map(int, headers["Range"].split("-"))
        return FakeResponse(200, [{c: r.get(c) for c in cols} for r in rows][start:end + 1])

    def post(self, url, params=None, headers=None, data=None, json=None, timeout=None):
        if url.endswith("/rpc/grm_mfds_gmp_cert_supersede"):
            self.writes.append("supersede")
            hit = 0
            for o, n in json["p_pairs"].items():     # 204 의 where 절 그대로
                a, b = self.certs.get(o), self.certs.get(n)
                if (a and b and a is not b and a["lineage_id"] == b["lineage_id"] and not b["superseded_by"]
                        and (not a.get("firm_key") or b.get("firm_key"))):
                    a["superseded_by"], hit = n, hit + 1
            self._watch("supersede")
            return FakeResponse(200, hit)
        if "/rpc/" in url:
            self.writes.append("rpc")
            for cid, r in self.certs.items():        # 142·143: 사업자번호·업체명으로 매번 다시 잇는다
                r["firm_key"] = None if cid in self.never_links else r["firm_name"]
                r["link_method"] = None if cid in self.never_links else "bizrno"
            self._watch("link")
            return FakeResponse(200, {"linked_rows": 1, "unlinked_rows": 0})
        rows = globals()["json"].loads(data)
        if url.endswith("mfds_gmp_cert_snapshot"):
            self.snapshots += rows
            return FakeResponse(201, None)
        self.writes.append("cert")
        for r in rows:
            for col in self.REQUIRED:
                if r.get(col) is None:
                    return FakeResponse(400, {
                        "code": "23502", "details": f"Failing row contains ({list(r.values())}).",
                        "message": f'null value in column "{col}" of relation "mfds_gmp_cert" '
                                   "violates not-null constraint"})
        for r in rows:
            if r["cert_id"] not in self.certs:
                self.certs[r["cert_id"]] = {"superseded_by": None, **r}
            elif "merge-duplicates" in headers["Prefer"]:
                self.certs[r["cert_id"]].update(r)
        self._watch("cert")
        return FakeResponse(201, None)

    def patch(self, url, params=None, headers=None, json=None, timeout=None):
        self.writes.append("patch")
        ids = params["cert_id"][len("in.("):-1].split(",")
        hit = [i for i in ids if i in self.certs]
        for i in hit:
            self.certs[i].update(json)
        self._watch("patch")
        return FakeResponse(200, [{"cert_id": i} for i in hit])


class SnapshotRunTests(unittest.TestCase):
    """main() 을 가짜 DB 위에서 끝까지 돌린다."""

    BIZRNO = "1234567890"
    LINK = {"firm_key": RAW["BSSH_NM"], "link_method": "bizrno"}

    def _raw(self, i):
        return {**RAW, "FCTR_ADDR": f"공장 {i}", "BIZRNO": self.BIZRNO}

    def _seed(self, n, seen="2026-11-11"):
        return [m.to_row(self._raw(i), seen) for i in range(n)]

    def _run(self, db, items, *args, complete=True):
        got = {"items": items, "total_count": len(items) if complete else len(items) + 100,
               "pages": 1, "complete": complete, "errors": [] if complete else ["page=2: boom"]}
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = {"DATA_GO_KR_SERVICE_KEY": "k", "SUPABASE_URL": "https://x.invalid",
               "SUPABASE_SERVICE_ROLE_KEY": "k"}
        out = io.StringIO()
        argv = ["--output", str(tmp / "r.json"), "--unlinked-output", str(tmp / "u.json"), *args]
        with mock.patch.dict(os.environ, env), mock.patch.object(m, "fetch_all", return_value=got), \
                mock.patch("requests.get", db.get), mock.patch("requests.post", db.post), \
                mock.patch("requests.patch", db.patch), mock.patch("time.sleep"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                contextlib.chdir(tmp):
            rc = m.main(argv)
        files = {p.name: p.read_text(encoding="utf-8") for p in tmp.iterdir()}
        return rc, json.loads(files["r.json"]), files, out.getvalue()

    def test_required_columns_come_from_the_migration(self):
        self.assertEqual(FakeDb.REQUIRED, ["cert_id", "raw", "first_seen_on", "last_seen_on"])

    def test_existing_rows_are_updated_and_first_seen_never_changes(self):
        db = FakeDb(self._seed(250))
        before = copy.deepcopy(db.certs)
        items = [self._raw(i) for i in range(1, 252)]          # 0 은 사라짐 · 250·251 은 새 행
        rc, rep, files, _ = self._run(db, items)
        self.assertEqual((rc, rep.get("append_error")), (0, None))
        today = rep["snapshot_on"]
        gone = m.cert_id(self._raw(0))
        for cid, old in before.items():
            now = db.certs[cid]
            self.assertEqual(now["first_seen_on"], "2026-11-11")
            self.assertEqual(now["last_seen_on"], "2026-11-11" if cid == gone else today)
            self.assertEqual({k: now[k] for k in old if k != "last_seen_on"},
                             {k: v for k, v in old.items() if k != "last_seen_on"})
        self.assertEqual((rep["rows_to_update"], rep["new_rows"], rep["not_in_this_listing"]), (249, 2, 1))
        self.assertEqual(rep["not_in_this_listing_by_last_seen"], {"2026-11-11": 1})
        self.assertEqual(len(db.snapshots), 1)
        listed = json.loads(files["mfds_gmp_cert_not_listed.json"])
        self.assertEqual([r["cert_id"] for r in listed["rows"]], [gone])

    def test_incomplete_listing_writes_nothing_and_judges_nothing(self):
        db = FakeDb(self._seed(3))
        before = copy.deepcopy(db.certs)
        rc, rep, files, _ = self._run(db, [self._raw(0), self._raw(9)], complete=False)
        self.assertEqual(rc, 3)
        self.assertEqual((db.certs, db.snapshots, db.writes), (before, [], []))
        self.assertIsNone(rep["not_in_this_listing"])
        self.assertNotIn("mfds_gmp_cert_not_listed.json", files)

    def test_dry_run_counts_and_lists_ids_without_writing(self):
        db = FakeDb(self._seed(3))
        rc, rep, files, _ = self._run(db, [self._raw(1), self._raw(2), self._raw(9)], "--dry-run")
        self.assertEqual((rc, db.writes, db.snapshots), (0, [], []))
        self.assertEqual((rep["rows_to_update"], rep["new_rows"], rep["not_in_this_listing"]), (2, 1, 1))
        self.assertIn("mfds_gmp_cert_not_listed.json", files)

    # ── 같은 판정서의 새 표기(204). 2026-12-24 실측: 원천이 빈 제형군 칸을 채우자 거의 전 행의 cert_id 가 바뀌었다.
    def _cert(self, i, group=None, **kw):
        return {**self._raw(i), "BIZRNO": f"99999{i:05d}", "GMP_INGR_MM_GROUP_NAME": group, **kw}

    def test_renotated_certs_inherit_first_seen_and_old_rows_keep_their_facts(self):
        db = FakeDb([m.to_row(self._cert(i), "2026-11-11") for i in range(10)])
        before = copy.deepcopy(db.certs)
        items = [self._cert(i, "비무균") for i in range(1, 11)]   # 1~9 글자만 바뀜 · 0 사라짐 · 10 새 판정서
        rc, rep, files, _ = self._run(db, items)
        self.assertEqual((rc, rep.get("append_error"), rep["blocked"]), (0, None, False))
        today = rep["snapshot_on"]
        for i in range(1, 10):
            old, new = m.cert_id(self._cert(i)), m.cert_id(self._cert(i, "비무균"))
            self.assertEqual(db.certs[old], {**before[old], "superseded_by": new, **self.LINK})
            got = db.certs[new]
            self.assertEqual((got["first_seen_on"], got["last_seen_on"], got["lineage_id"], got["superseded_by"]),
                             ("2026-11-11", today, old, None))
            self.assertEqual(got["raw"], self._cert(i, "비무균"))
        gone, fresh = m.cert_id(self._cert(0)), m.cert_id(self._cert(10, "비무균"))
        self.assertEqual(db.certs[gone], {**before[gone], **self.LINK})
        self.assertEqual((db.certs[fresh]["first_seen_on"], db.certs[fresh]["lineage_id"]), (today, fresh))
        self.assertEqual({k: rep[k] for k in ("rows_to_insert", "rows_to_update", "rows_to_supersede", "new_rows",
                                              "not_in_this_listing")},
                         {"rows_to_insert": 10, "rows_to_update": 0, "rows_to_supersede": 9, "new_rows": 1,
                          "not_in_this_listing": 1})
        self.assertEqual(rep["identity_check"], {"new_unpaired": 1, "review_groups": 1,   # 0 과 10: 이름만 같음
                                                 "changed_fields": {"dosage_group_filled": 9}})
        self.assertEqual([r["cert_id"] for r in json.loads(files["mfds_gmp_cert_not_listed.json"])["rows"]], [gone])
        self.assertEqual(db.snapshots[0]["new_rows"], 1)

    def test_lineage_runs_through_two_changes_and_back(self):
        db = FakeDb([m.to_row(self._cert(i), "2026-11-11") for i in range(3)])
        a, b, c = ([self._cert(i, g) for i in range(3)] for g in (None, "나", "다"))
        for items in (b, c, a):
            for r in db.certs.values():                    # 지난 달에 본 것으로
                r["last_seen_on"] = min(r["last_seen_on"], "2026-12-01")
            rc, rep, _, _ = self._run(db, items)
            self.assertEqual((rc, rep.get("append_error"), rep["new_rows"]), (0, None, 0))
            live = {r["cert_id"] for r in db.certs.values() if r["superseded_by"] is None}
            self.assertEqual(live, {m.cert_id(x) for x in items})
        self.assertEqual({r["lineage_id"] for r in db.certs.values()}, {m.cert_id(x) for x in a})
        self.assertEqual({r["first_seen_on"] for r in db.certs.values()}, {"2026-11-11"})
        self.assertEqual(len(db.certs), 9)

    def _tangled(self):
        """1:1 짝, 주소로만 갈리는 짝, 사람이 볼 짝이 섞인 목록."""
        def two(i, place, group=None):                     # 같은 업체·같은 유효기한의 두 공장
            return self._cert(i, group, FCTR_ADDR=place)
        seed = [self._cert(i) for i in range(12)] + [two(20, "가"), two(20, "나"), two(21, "가"), two(22, "가")]
        items = [self._cert(i, "비무균") for i in range(12)] + [
            two(20, "나", "무균"), two(20, "가", "무균"),    # 2:2 — 주소로 둘 다 이어짐
            two(21, "가", "무균"), two(21, "다", "무균"),    # 1:2 — 하나만 이어지고 하나는 사람이 본다
            two(22, "나", "무균"), two(22, "다", "무균")]    # 1:2 — 주소가 다 달라 잇지 않는다
        return [{**m.to_row(x, "2026-11-11"), **self.LINK} for x in seed], items

    def test_ambiguous_pairs_are_settled_by_address_or_left_for_review(self):
        seed, items = self._tangled()
        db = FakeDb(seed)
        rc, rep, files, _ = self._run(db, items)
        self.assertEqual((rc, rep["rows_to_supersede"], rep["new_rows"], rep["not_in_this_listing"]), (0, 15, 3, 1))
        by = {(r["bizrno"][-2:], r["factory_addr"], r["dosage_group"]): r for r in db.certs.values()}
        for place in "가나":
            self.assertEqual(by["20", place, ""]["superseded_by"], by["20", place, "무균"]["cert_id"])
        review = json.loads(files["mfds_gmp_cert_not_listed.json"])["review"]
        self.assertEqual(sorted((len(v["gone"]), len(v["new"])) for v in review), [(0, 1), (1, 2)])

    def test_same_name_with_another_bizrno_is_not_joined(self):
        db = FakeDb([m.to_row(self._cert(i), "2026-11-11") for i in range(9)])
        items = [self._cert(i) for i in range(8)] + [self._cert(8, BIZRNO="1112233333")]
        rc, rep, files, _ = self._run(db, items)
        self.assertEqual((rc, rep["rows_to_supersede"], rep["new_rows"], rep["identity_check"]["review_groups"]),
                         (0, 0, 1, 1))
        self.assertNotIn("1112233333", files["mfds_gmp_cert_not_listed.json"])

    def test_interrupted_run_ends_in_the_same_place_when_rerun(self):
        """새 행을 넣고 옛 행을 표시하기 전에 끊긴 경우를 포함해, 어디서 끊겨도 결과가 같다."""
        import grm_cli
        seed, items = self._tangled()
        clean = FakeDb(copy.deepcopy(seed))
        self.assertEqual(self._run(clean, items)[0], 0)

        def check(db, first_writes):
            self.assertEqual((db.snapshots, db.lost), ([], []), first_writes)
            self.assertEqual(db.shown_at_start - db.shown(), set(), first_writes)
            rc, rep, _, _ = self._run(db, items)
            self.assertEqual((rc, rep.get("append_error")), (0, None))
            self.assertEqual((db.certs, db.lost), (clean.certs, []))
            self.assertEqual([s_["new_rows"] for s_ in db.snapshots], [3])

        for name, match in (("새 행 적재", "/mfds_gmp_cert"), ("옛 행 표시", "supersede"), ("업체 연결", "grm_link")):
            with self.subTest(name):
                db = FakeDb(copy.deepcopy(seed))
                self._fail_on(db, "post", 1, match)
                self.assertEqual(self._run(db, items)[0], 1)
                inserted = len(db.certs) - len(seed)
                self.assertEqual(inserted, 0 if name == "새 행 적재" else len(items))
                marked = sum(r["superseded_by"] is not None for r in db.certs.values())
                self.assertEqual(marked, 0)
                db.__dict__.pop("post")
                check(db, name)
        # 새 행이 일부만 들어간 채 끊긴 경우: 묶음 크기를 줄여 모든 자리에서 끊어 본다.
        with mock.patch.object(grm_cli, "BULK_BATCH_MAX", 1), \
                mock.patch.object(grm_cli.BulkWriteRun.write, "__kwdefaults__", {"batch_size": 1}):
            for nth in range(1, len(items) + 1):
                with self.subTest(f"새 행 {nth}번째"):
                    db = FakeDb(copy.deepcopy(seed))
                    self._fail_on(db, "post", nth, "/mfds_gmp_cert")
                    self.assertEqual(self._run(db, items)[0], 1)
                    self.assertEqual(len(db.certs), len(seed) + nth - 1)
                    db.__dict__.pop("post")
                    check(db, nth)
            for nth in range(1, 16):
                with self.subTest(f"옛 행 표시 {nth}번째"):
                    db = FakeDb(copy.deepcopy(seed))
                    self._fail_on(db, "post", nth, "supersede")
                    self.assertEqual(self._run(db, items)[0], 1)
                    db.__dict__.pop("post")
                    check(db, nth)

    def test_no_cert_leaves_the_firm_page_at_any_step(self):
        """쓰는 순서: 새 행 → 갱신 → 업체 연결 → 옛 표기 표시 → 스냅샷. 연결이 실패해도 보이던 것은 그대로다."""
        seed, items = self._tangled()
        items += [self._cert(30)]                          # 그대로인 행 — 갱신 단계도 지나가게
        seed += [{**m.to_row(self._cert(30), "2026-11-11"), **self.LINK}]
        db = FakeDb(copy.deepcopy(seed))
        self.assertEqual(len(db.shown()), 17)
        self._fail_on(db, "post", 1, "grm_link")
        rc, _, _, _ = self._run(db, items)
        self.assertEqual((rc, db.snapshots, db.lost, db.writes), (1, [], [], ["cert", "patch"]))
        self.assertEqual(len(db.shown()), 17)
        db.__dict__.pop("post")
        self.assertEqual(self._run(db, items)[0], 0)
        self.assertEqual((db.writes[2:], db.lost), (["rpc", "supersede"], []))
        self.assertEqual(len(db.shown()), 20)              # 새 판정서 3 이 더해졌다

    def test_old_row_stays_when_the_new_notation_is_not_linked(self):
        seed, items = self._tangled()
        db = FakeDb(seed)
        old, new = m.cert_id(self._cert(3)), m.cert_id(self._cert(3, "비무균"))
        db.never_links = {new}
        rc, rep, _, _ = self._run(db, items)
        self.assertEqual((rc, db.lost, len(db.snapshots)), (0, [], 1))
        self.assertIsNone(db.certs[old]["superseded_by"])
        self.assertEqual(rep["link_check"], {"pairs": 15, "old_linked": 15, "new_unlinked_held": [[old, new]],
                                             "firm_key_differs": [], "link_method_differs": []})
        db.never_links = set()                             # 나중에 이어지면 그때 표시한다
        self.assertEqual(self._run(db, items)[0], 0)
        self.assertEqual((db.certs[old]["superseded_by"], db.lost), (new, []))

    def test_deferred_marks_leave_no_snapshot(self):
        import grm_cli
        seed, items = self._tangled()
        clean, db = FakeDb(copy.deepcopy(seed)), FakeDb(copy.deepcopy(seed))
        self._run(clean, items)
        with mock.patch.object(grm_cli, "BULK_RUN_MAX", len(items) + 5):
            rc, rep, _, _ = self._run(db, items)
            self.assertEqual((rc, db.snapshots), (1, []))
            self.assertIn("snapshot deferred: 11 rows", rep["append_error"])
            self.assertEqual(self._run(db, items)[0], 0)
        self.assertEqual((db.certs, len(db.snapshots)), (clean.certs, 1))

    def test_short_supersede_stops_before_the_snapshot(self):
        seed, items = self._tangled()
        db = FakeDb(seed)
        real = db.post

        def lossy(url, **kw):
            resp = real(url, **kw)
            return FakeResponse(200, resp.json() - 1) if url.endswith("supersede") else resp
        db.post = lossy
        rc, rep, _, _ = self._run(db, items)
        self.assertEqual((rc, db.snapshots), (1, []))
        self.assertIn("15행 중 14행만 표시됨", rep["append_error"])

    def test_change_of_the_pairing_key_itself_is_blocked(self):
        """유효기한 표기까지 바뀌면 짝을 못 찾는다 — 적재하지 않고 멈춘다."""
        db = FakeDb([m.to_row(self._cert(i), "2026-11-11") for i in range(10)])
        before = copy.deepcopy(db.certs)
        items = [self._cert(i, VLD_PRD_YMD="2028.05.24") for i in range(10)]
        for args, want in (((), 4), (("--dry-run",), 0)):
            rc, rep, _, _ = self._run(db, items, *args)
            self.assertEqual((rc, rep["blocked"], rep["identity_check"]["new_unpaired"]), (want, True, 10))
            self.assertEqual((db.certs, db.snapshots, db.writes), (before, [], []))

    def test_without_migration_204_only_dry_run_works(self):
        seed, items = self._tangled()
        for r in seed:
            r.pop("lineage_id")
        db = FakeDb(seed, lineage=False)
        before = copy.deepcopy(db.certs)
        rc, rep, _, _ = self._run(db, items, "--dry-run")
        self.assertEqual((rc, rep["lineage_ready"], rep["rows_to_supersede"]), (0, False, 15))
        rc, rep, _, _ = self._run(db, items)
        self.assertEqual(rc, 1)
        self.assertIn("migration 204", rep["append_error"])
        self.assertEqual((db.certs, db.snapshots, db.writes), (before, [], []))

    # ── 완료 기록의 뜻: 업체 화면은 '가장 최근 완전한 스냅샷에서 본 행만' 보여 준다.
    #    그래서 mfds_gmp_cert_snapshot 행은 새 행·기존 행·업체 연결이 모두 끝난 뒤에만 남아야 한다.
    def _fail_on(self, db, method, nth, match=""):
        real, seen = getattr(db, method), []

        def call(url, *a, **kw):
            if match in url:
                seen.append(url)
                if len(seen) == nth:
                    return FakeResponse(500, {"code": "XX000", "message": "boom"})
            return real(url, *a, **kw)
        setattr(db, method, call)

    def test_no_snapshot_when_any_write_fails_midway(self):
        items = [self._raw(i) for i in range(255)]            # 0~249 기존(100행씩 세 번) · 250~254 새 행
        for name, method, nth, match, touched in (
                ("새 행 적재", "post", 1, "/mfds_gmp_cert", 0),
                ("기존 행 첫 묶음", "patch", 1, "", 0),
                ("기존 행 둘째 묶음", "patch", 2, "", 100),
                ("기존 행 마지막 묶음", "patch", 3, "", 200),
                ("업체 연결", "post", 1, "/rpc/grm_link", 250)):
            with self.subTest(name):
                db = FakeDb(self._seed(250))
                self._fail_on(db, method, nth, match)
                rc, rep, _, _ = self._run(db, items)
                self.assertEqual((rc, db.snapshots), (1, []))
                self.assertIn("boom", rep["append_error"])
                old = [r for r in db.certs.values() if r["first_seen_on"] == "2026-11-11"]
                self.assertEqual(len(old), 250)
                self.assertEqual(sum(r["last_seen_on"] == rep["snapshot_on"] for r in old), touched)
                # 고쳐진 뒤 같은 날 다시 돌리면 남은 것만 이어서 끝내고, 그때 한 번 기록한다.
                for m_ in ("post", "patch"):
                    db.__dict__.pop(m_, None)
                rc, _, _, _ = self._run(db, items)
                self.assertEqual((rc, len(db.snapshots), db.snapshots[0]["complete"]), (0, 1, True))
                self.assertEqual({r["last_seen_on"] for r in db.certs.values()}, {rep["snapshot_on"]})

    def test_deferred_run_leaves_no_snapshot_until_every_row_is_written(self):
        """한 실행의 쓰기 한도를 넘으면 나눠 적재한다 — 기존 행이 남은 채로는 기록하지 않는다."""
        import grm_cli
        db = FakeDb(self._seed(25))
        items = [self._raw(i) for i in range(27)]
        with mock.patch.object(grm_cli, "BULK_RUN_MAX", 12):
            codes, errors = [], []
            for _ in range(3):
                self.assertEqual(db.snapshots, [])
                rc, rep, _, _ = self._run(db, items)
                codes.append(rc)
                errors.append(rep.get("append_error", ""))
        self.assertEqual(codes, [1, 1, 0])
        self.assertTrue(all("snapshot deferred" in e for e in errors[:2]), errors)
        self.assertEqual([(s_["complete"], s_["new_rows"]) for s_ in db.snapshots], [(True, 2)])
        self.assertEqual({r["last_seen_on"] for r in db.certs.values()}, {rep["snapshot_on"]})
        self.assertEqual(sum(r["first_seen_on"] == "2026-11-11" for r in db.certs.values()), 25)

    def test_short_update_stops_before_the_snapshot_is_recorded(self):
        db = FakeDb(self._seed(3))
        real = db.patch

        def lossy(url, params=None, **kw):
            resp = real(url, params=params, **kw)
            return FakeResponse(200, resp.json()[:-1])
        db.patch = lossy
        rc, rep, _, _ = self._run(db, [self._raw(i) for i in range(3)])
        self.assertEqual((rc, db.snapshots), (1, []))
        self.assertIn("3행 중 2행", rep["append_error"])

    def test_bizrno_and_row_contents_never_reach_logs_or_files(self):
        broken = FakeDb(self._seed(2))
        broken.patch = lambda *_a, **_k: FakeResponse(400, {
            "code": "23502", "message": "null value", "details": f"Failing row contains ({self.BIZRNO}, 공장 1)"})
        items = [self._raw(i) for i in range(1, 11)]       # 0 은 사라짐, 10 은 새 행
        broken.certs = {r["cert_id"]: r for r in self._seed(10)}
        for db in (FakeDb(self._seed(10)), broken):
            rc, _, files, log = self._run(db, items)
            self.assertEqual(rc, 1 if db is broken else 0)
            for name, text in {**files, "log": log}.items():
                self.assertNotIn(self.BIZRNO, text, name)
                self.assertNotIn("Failing row", text, name)
        _, _, files, _ = self._run(FakeDb(), [self._raw(1)], "--probe")
        self.assertNotIn(self.BIZRNO, files["r.json"])


class LineageMigrationContractTests(unittest.TestCase):
    SQL = (ROOT / "web" / "migrations" / "204_mfds_gmp_cert_lineage.sql").read_text(encoding="utf-8")

    def _fn(self, name):
        return self.SQL.split(f"function public.{name}(")[1].split("$$")[1]

    def test_every_reader_drops_old_notations_and_uses_complete_snapshots(self):
        view = self.SQL.split("create or replace view public.kg_firm_mfds_gmp_cert")[1].split(";")[0]
        for body in (view, self._fn("mfds_gmp_cert_public"), self._fn("mfds_gmp_cert_new_firms_public")):
            self.assertIn("superseded_by is null", body)
            self.assertIn("mfds_gmp_cert_snapshot where complete", body)
            self.assertNotRegex(body, r"last_seen_on = ")
        self.assertIn("security_invoker = true", view)

    def test_readers_keep_their_public_contract(self):
        for name, fn in (("142_mfds_gmp_cert", "mfds_gmp_cert_public"),
                         ("144_mfds_gmp_cert_new_firm_nodes", "mfds_gmp_cert_new_firms_public")):
            old = (ROOT / "web" / "migrations" / f"{name}.sql").read_text(encoding="utf-8")
            head = f"create or replace function public.{fn}()"
            self.assertEqual(old.split(head)[1].split("$$")[0], self.SQL.split(head)[1].split("$$")[0])

    def test_ci_runs_the_sql_contract(self):
        wf = (ROOT / ".github" / "workflows" / "grm-raw-signal-versions-check.yml").read_text(encoding="utf-8")
        self.assertIn("-f tests/sql/mfds_gmp_cert_lineage.sql", wf)
        self.assertIn("'web/migrations/*mfds_gmp_cert*'", wf)

    def test_nothing_rewrites_source_facts(self):
        for col in ("raw", "first_seen_on", "last_seen_on"):
            self.assertNotRegex(self.SQL, rf"set\s+{col}\s*=")
        self.assertNotRegex(self.SQL.lower(), r"\bdelete\b|drop column|truncate")


class LinkRuleMigrationContractTests(unittest.TestCase):
    SQL = (ROOT / "web" / "migrations" / "143_mfds_gmp_cert_link_rules.sql").read_text(encoding="utf-8")

    def test_rule_table_closed_and_function_service_role_only(self):
        self.assertIn("revoke all on table public.mfds_gmp_cert_link_rule from public, anon, authenticated", self.SQL)
        self.assertIn("revoke all on function public.grm_link_mfds_gmp_cert() from public, anon, authenticated", self.SQL)
        self.assertIn("revoke all on function public.grm_link_mfds_gmp_cert_auto() from public, anon, authenticated", self.SQL)

    def test_confirmed_rule_methods_are_in_link_method_vocabulary(self):
        import re
        vocab = self.SQL.split("add constraint mfds_gmp_cert_link_method_check")[1].split(";")[0]
        pat = r"'[0-9]{10}', '[^']*', '[^']*', '(confirmed|candidate)', '([a-z_]+)'"
        rules = re.findall(pat, self.SQL)
        self.assertGreaterEqual(len(rules), 6)
        for status, meth in rules:
            if status == "confirmed":
                self.assertIn(f"'{meth}'", vocab)

    def test_candidates_never_set_firm_key(self):
        body = self.SQL.split("create or replace function public.grm_link_mfds_gmp_cert()")[1].split("$$")[1]
        cand = body.split("set candidate_firm_key = c.firm_key")[1].split(";")[0]
        self.assertNotIn("firm_key = ", cand.replace("candidate_firm_key = ", ""))
        self.assertIn("t.firm_key is null", cand)

    def test_rules_require_both_bizrno_and_cert_name(self):
        self.assertIn("t.bizrno = r.bizrno and t.firm_name = r.cert_firm_name", self.SQL)

    def test_unlinked_output_carries_candidates(self):
        src = (ROOT / "mfds_gmp_cert_snapshot.py").read_text(encoding="utf-8")
        self.assertIn("candidate_firm_key,candidate_method,candidate_confidence,candidate_evidence", src)


if __name__ == "__main__":
    unittest.main()
