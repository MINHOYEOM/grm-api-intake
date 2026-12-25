#!/usr/bin/env python3
"""FDA 수입경보 새 등재 → 주간 브리프 후보(import_alert_candidates) — 네트워크·DB 0."""
from __future__ import annotations

import datetime as dt
import json
import unittest
from pathlib import Path
from unittest import mock

import card_scaffold as cs
import collect_fda_import_alert as ia
import findings_extractors
import findings_store
import grm_findings as gf
import grm_handoff as gh
import grm_queue as gq
import import_alert_candidates as iac
from findings_supabase_append import SupabaseRawSignalAppendResult

_FIX = Path(__file__).resolve().parent / "fixtures" / "fda_import_alert" / "ia_66-40_excerpt.html"
_NOW = dt.datetime(2026, 12, 23, 0, 0, tzinfo=dt.timezone.utc)
_CHARGE = "The article is subject to refusal of admission pursuant to Section 801(a)(3)"


def _firm(name, date, street, city, country, *lines):
    scope = "".join(f'<p class="clear"><div>{x}</div></p>' for x in lines)
    return (f'<div class="div-info"><div class="div-name floatleft">{name}</div>'
            f'<div class="div-name floatright">Date Published : {date}</div>'
            f'<div class="clear">{street} , {city}, {country}</div></div>'
            f'<div><div class="floatleft"><em>54 - D - -- </em> Vitamins</div>'
            f'<div class="floatright marginsmall">Date Published: {date}</div></div>{scope}')


_PAGE = ('<h3>Import Alert Name:</h3><div>"Detention Without Physical Examination of Drugs"</div>'
         f'<h3>Charge:</h3><div> "{_CHARGE}."<br/>OASIS Charge Code: DRUG GMPS</div>'
         + _firm("Acme Korea Co., Ltd.", "04/03/2026", "100 A-Ro", "Jecheon", "KOREA", "Desc: All Drugs")
         + _firm("ACME KOREA CO., LTD", "12/22/2026", "137 A-Ro", "Jecheon", "KOREA", "Desc: Injections", "Desc: injections")
         + _firm("Beta BV", "12/16/2026", "9 Weg", "Alkmaar", "NETHERLANDS", "Desc: Gel", "Notes: Label claims make it a drug.")
         + _firm("Gamma", "12/16/2026", "1 Rue", "Paris", "FRANCE", "Notes: All Drug Products"))


def _row(name, country, *sites):
    return {"firm_key": ia.firm_key("66-40", country, name), "firm_name": name,
            "name_norm": ia.normalize_firm_name(name), "country": country,
            "addresses": [{"address": a, "published": p} for a, p in sites],
            "firm_published": sites[0][1], "product_codes": [{"code": "54-D---"}]}


_ACME = _row("Acme Korea Co., Ltd.", "KOREA (THE REPUBLIC OF)", ("100 A-Ro , Jecheon, KOREA", "2026-04-03"),
             ("137 A-Ro , Jecheon, KOREA", "2026-12-22"))
_BETA = _row("Beta BV", "NETHERLANDS", ("9 Weg , Alkmaar, NETHERLANDS", "2026-12-16"))
_GAMMA = _row("Gamma", "FRANCE", ("1 Rue , Paris, FRANCE", "2026-12-16"))
_CUR = {r["firm_key"]: r for r in (_ACME, _BETA, _GAMMA)}


def _event(row, published, kind="listed", **detail):
    return {"alert_no": "66-40", "firm_key": row["firm_key"], "event": kind, "firm_name": row["firm_name"],
            "country": row["country"], "firm_published": published, "detail": detail}


_NEW_SITE = _event(_ACME, "2026-12-22", new_sites=[{"address": "137 A-Ro , Jecheon, KOREA", "published": "2026-12-22"}])


def _items(*events, **kw):
    return iac.build_items("66-40", _PAGE, _CUR, events, **kw)


class BuildItemsTest(unittest.TestCase):
    def test_new_site_names_only_that_site_and_keeps_the_earlier_one_apart(self):
        (it,) = _items(_NEW_SITE)
        raw = it.raw_payload
        self.assertEqual(raw["sites"], [{"address": "137 A-Ro, Jecheon, KOREA", "listed_on": "2026-12-22"}])
        self.assertEqual(raw["other_listed_sites"], [{"address": "100 A-Ro, Jecheon, KOREA", "listed_on": "2026-04-03"}])
        self.assertTrue(raw["new_site_of_listed_firm"])
        self.assertEqual(raw["product_scope"], ["Injections"])     # 먼저 오른 공장의 범위를 섞지 않는다
        self.assertEqual(raw["product_codes"], [])                 # 원장의 코드는 두 공장이 합쳐진 값이다
        self.assertEqual((it.signal_tier, it.date_iso), ("Tier 3", "2026-12-22"))

    def test_overseas_is_a_candidate_not_a_must(self):
        (it,) = _items(_event(_BETA, "2026-12-16"))
        self.assertEqual(it.signal_tier, "Tier 2")
        self.assertEqual(it.raw_payload["product_scope"], ["Gel"])
        self.assertEqual(it.raw_payload["listing_notes"], ["Label claims make it a drug."])

    def test_notes_only_block_is_the_product_scope(self):
        (it,) = _items(_event(_GAMMA, "2026-12-16"))
        self.assertEqual((it.raw_payload["product_scope"], it.raw_payload["listing_notes"]), (["All Drug Products"], []))

    def test_only_new_listings_become_items(self):
        for kind in ("seed", "delisted", "products_changed"):
            self.assertEqual(_items(_event(_BETA, "2026-12-16", kind)), [], kind)
        self.assertEqual(len(_items(_event(_BETA, "2026-12-16", "relisted"))), 1)
        gone = _row("Gone", "FRANCE", ("x, y, FRANCE", "2026-12-01"))
        self.assertEqual(_items(_event(gone, "2026-12-01")), [])

    def test_document_id_is_stable_per_listing_and_url_safe(self):
        (a,), (b,) = _items(_NEW_SITE), _items(_event(_ACME, "2026-04-03"))
        self.assertNotEqual(a.document_id, b.document_id)
        self.assertRegex(a.document_id, r"^ia-66-40-[A-Za-z0-9-]+-2026-12-22$")
        self.assertEqual(len(_items(_NEW_SITE, _NEW_SITE)), 1)

    def test_charge_is_whole_and_without_the_oasis_code(self):
        self.assertEqual(iac.alert_header(_PAGE)["charge"], _CHARGE + ".")
        real = iac.alert_header(ia.decode_page(_FIX.read_bytes()))
        self.assertIn("Detention Without Physical Examination", real["alert_name"])
        self.assertTrue(real["charge"].endswith("501(a)(2)(B)."), real["charge"])


class CardTest(unittest.TestCase):
    def _brief_card(self, item):
        rec = findings_store.raw_signal_from_intake_item(item, collected_at=_NOW)
        self.assertEqual(gf.validate_raw_signal(rec), [])
        self.assertEqual(findings_extractors.findings_from_raw_signal(rec), [])   # 지적사항 DB 에는 들어가지 않는다

        class Store:
            def open_candidates(self, *_):
                return [{"source": item.source, "document_id": item.document_id,
                         "first_seen_run_date": "2026-12-23", "first_seen_at": _NOW.isoformat()}]

            def raw_signals(self, _keys):
                return {gq.row_key(item.source, item.document_id): rec}

        payload, _stats = gq.build_db_handoff(Store(), dt.date(2026, 12, 28), 30, 7, _NOW, apply=False)
        return payload["rows"][0]

    def test_handoff_row_carries_what_the_writer_needs(self):
        rel = [{"event_kind": "fda_warning_letter", "event_date": "2026-06-23"}]
        (it,) = _items(_NEW_SITE, related={_ACME["firm_key"]: rel})
        row = self._brief_card(it)
        self.assertEqual(row["web_card_id"], it.document_id)
        prose = row["prose_input"]
        self.assertEqual((prose["kind"], prose["evidence"]), ("import-alert", "A"))
        self.assertEqual(prose["related_records"], rel)
        self.assertEqual(prose["other_listed_sites"][0]["listed_on"], "2026-04-03")
        self.assertTrue(prose["source_body_captured"])
        self.assertEqual(list(prose["w2_facts"]), ["등재일", "문서번호", "제조소/업체", "소재지", "제품범위"])
        self.assertIn("66-40", prose["w2_facts"]["문서번호"])
        self.assertNotIn("ACME", prose["w2_facts"]["문서번호"])

    def test_regulator_is_fda(self):
        self.assertEqual(cs._regulator(iac.SOURCE_FDA_IMPORT_ALERT), "FDA")


class SameFirmTwoNamesTest(unittest.TestCase):
    """2026-12-16 실측: Pouch Alliance BV(Wormer)와 POUCH ALLIANCE B.V.(Alkmaar)가 카드 두 장으로 나왔다."""

    def _row(self, firm, address, *, scope=("Microdot Glucose Gel Tube",), country="NETHERLANDS",
             day="2026-12-16", alert="66-41"):
        doc = iac.document_id(alert, ia.firm_key(alert, country, firm), day)
        raw = {"alert_no": alert, "firm": firm, "country": country, "listed_on": day, "product_scope": list(scope),
               "import_alert_charge": _CHARGE + ".", "sites": [{"address": address, "listed_on": day}],
               "other_listed_sites": [], "listing_notes": [], "related_records": []}
        return {"source": iac.SOURCE_FDA_IMPORT_ALERT, "document_id": doc, "date": day, "firm": firm,
                "headline": f"{firm} — FDA Import Alert {alert}", "type_or_class": iac.TYPE_OR_CLASS, "body": _CHARGE,
                "signal_tier": "Tier 2", "language": "EN", "evidence_candidate": "A", "raw": raw, "raw_fetch_ok": True}

    def _live(self, *rows):
        return [c for c in gh.build_cards(list(rows)) if not c.merged_into]

    def test_two_spellings_become_one_card_with_both_sites(self):
        rows = [self._row("POUCH ALLIANCE B.V.", "Egelskoog 9, Alkmaar"),
                self._row("Pouch Alliance BV", "Eendrachtstraat 1, Wormer")]
        self.assertNotEqual(rows[0]["document_id"], rows[1]["document_id"])
        for order in (rows, rows[::-1]):
            (rep,) = self._live(*order)
            self.assertIn("POUCHALLIANCE-2026-12-16", rep.card_id)
            site = rep.prose_input["w2_facts"]["소재지"]
            self.assertIn("Alkmaar", site)
            self.assertIn("Wormer", site)
            self.assertEqual(len(rep.prose_input["sites"]), 2)
        brief = gh.build_web_brief_payload_v2(rows, dt.date(2026, 12, 28), 7)
        (card,) = brief["cards"]
        self.assertIn("Alkmaar", next(f["value"] for f in card["facts"] if f["label"] == "소재지"))
        payload = gh.build_routine_handoff_payload_v2(rows, dt.date(2026, 12, 28), 7, _NOW)
        self.assertEqual([r.get("merged_into") for r in payload["rows"]], [rep.card_id, None])

    def test_anything_else_different_stays_apart(self):
        base = self._row("Pouch Alliance BV", "A")
        for other in (self._row("Pouch Alliances B.V.", "B"),
                      self._row("Pouch Alliance B.V.", "B", scope=("Other Gel",)),
                      self._row("Pouch Alliance B.V.", "B", country="BELGIUM"),
                      self._row("Pouch Alliance B.V.", "B", day="2026-12-17"),
                      self._row("Pouch Alliance B.V.", "B", alert="66-40")):
            self.assertEqual(len(self._live(base, other)), 2, other["document_id"])

    def test_unknown_scope_is_not_merged(self):
        self.assertEqual(len(self._live(self._row("Pouch Alliance BV", "A", scope=()),
                                        self._row("Pouch Alliance B.V.", "B", scope=()))), 2)


class QueueStateTest(unittest.TestCase):
    def test_unselected_overseas_listing_closes_but_domestic_stays_open(self):
        rows = [{"source": iac.SOURCE_FDA_IMPORT_ALERT, "document_id": d, "signal_tier": t}
                for d, t in (("kr", "Tier 3"), ("nl", "Tier 2"), ("later", "Tier 2"))]
        got = gq.compute_states(rows, {"cards": {}, "deferred": ["later"]}, {"cards": []}, "2026-12-28")
        self.assertEqual([got[gq.row_key(iac.SOURCE_FDA_IMPORT_ALERT, d)]["state"] for d in ("kr", "nl", "later")],
                         [gq.STATE_NEW, gq.STATE_SKIPPED, gq.STATE_DEFERRED])


class SendTest(unittest.TestCase):
    def _send(self, statuses, enqueue=None, related=None):
        store = mock.Mock()
        store.recent_events.return_value = [_event(_BETA, "2026-12-16"), _NEW_SITE]
        store.related_records.side_effect = related or (lambda *_: [])
        with mock.patch("findings_supabase_append.append_intake_item_to_supabase",
                        side_effect=[SupabaseRawSignalAppendResult(s) for s in statuses]), \
                mock.patch("grm_queue.enqueue_items",
                           return_value=enqueue or {"inserted": 1, "failed": 0}) as enq:
            res = iac.send_candidates("66-40", _PAGE, _CUR, run_date="2026-12-23",
                                      supabase=("https://example.invalid", "k"), now=_NOW, store=store)
        return res, enq, store

    def test_failed_save_is_counted_and_not_queued(self):
        res, enq, store = self._send(["inserted", "error"])
        self.assertEqual((res["saved"], res["failed"], res["queued"]), (1, 1, 1))
        self.assertEqual(len(enq.call_args.args[1]), 1)
        self.assertEqual(enq.call_args.args[2], dt.date(2026, 12, 23))
        store.recent_events.assert_called_once_with("66-40", "2026-12-09")

    def test_already_saved_is_queued_again_so_a_half_done_run_heals(self):
        res, enq, _ = self._send(["duplicate", "duplicate"], {"inserted": 0, "failed": 0})
        self.assertEqual((res["duplicate"], res["failed"]), (2, 0))
        self.assertEqual(len(enq.call_args.args[1]), 2)

    def test_history_read_failure_only_warns(self):
        res, _, _ = self._send(["inserted", "inserted"], related=RuntimeError("x"))
        self.assertEqual((res["saved"], len(res["warnings"])), (2, 2))


_APPROVED = Path(__file__).resolve().parent.parent / "company" / "editorial" / "approved" / "import_alert_2026-12-28.json"
_HUONS = "ia-66-40-KOREA-THE-REPUBLIC-OF-HUONS-2026-12-22"
_KM = "ia-66-40-KOREA-THE-REPUBLIC-OF-KMPHARMACEUTICAL-2026-12-17"


class _Tables:
    """raw_signals·intake_queue 흉내 — publish 가 넣은 것을 읽어 준다."""

    def __init__(self, present=()):
        self.items = {i.document_id: i for i in iac.load_approved(str(_APPROVED))}
        self.have = set(present)

    def _get(self, table, params):
        assert params["source"] == "eq.FDA Import Alert"
        ids = [d for d in self.have if f'"{d}"' in params["document_id"]]
        if table == "raw_signals":
            return [{"document_id": d, "published_date": self.items[d].date_iso,
                     "raw_json": json.dumps(self.items[d].raw_payload)} for d in ids]
        return [{"document_id": d, "state": "new", "first_seen_run_date": "2026-12-24"} for d in ids]

    def publish(self, items, *_):
        new = [i.document_id for i in items if i.document_id not in self.have]
        self.have.update(new)
        return {"saved": len(new), "duplicate": len(items) - len(new), "queued": len(new), "failed": 0}


class SeedTest(unittest.TestCase):
    def _seed(self, tables, apply):
        with mock.patch.object(iac, "publish", side_effect=tables.publish) as pub:
            lines, code = iac.seed(str(_APPROVED), ("u", "k"), apply=apply, now=_NOW, store=tables)
        return "\n".join(lines), code, pub

    def test_file_is_limited_to_the_two_approved_listings(self):
        items = {i.document_id: i for i in iac.load_approved(str(_APPROVED))}
        self.assertEqual(set(items), {_HUONS, _KM})
        self.assertIn("137 Bio Valley-Ro", items[_HUONS].raw_payload["sites"][0]["address"])
        self.assertIn("100 Bio", items[_HUONS].raw_payload["other_listed_sites"][0]["address"])
        for i in items.values():
            rec = findings_store.raw_signal_from_intake_item(i, collected_at=_NOW)
            self.assertEqual(gf.validate_raw_signal(rec), [])
            self.assertEqual(i.signal_tier, "Tier 3")

    def test_preview_writes_nothing(self):
        text, code, pub = self._seed(_Tables(), False)
        self.assertEqual((code, pub.call_count), (0, 0))
        self.assertEqual(text.count("| 없음 | 없음 |"), 2)

    def test_apply_reports_both_rows_and_skips_what_exists(self):
        text, code, _ = self._seed(_Tables([_KM]), True)
        self.assertEqual(code, 0)
        self.assertIn("새로 저장 1 · 이미 있어 건너뜀 1", text)
        self.assertIn("정본·대기열에 2건 모두 있음", text)

    def test_missing_row_after_apply_fails(self):
        tables = _Tables()
        with mock.patch.object(tables, "publish", return_value={"saved": 0, "duplicate": 0, "queued": 0, "failed": 2}):
            text, code, _ = self._seed(tables, True)
        self.assertEqual(code, 1)
        self.assertIn("빠진 행:", text)


if __name__ == "__main__":
    unittest.main()
