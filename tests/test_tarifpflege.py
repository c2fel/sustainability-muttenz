"""Tarife bestätigen, korrigieren und ergänzen (lokales Journal über tarife.toml)."""
import datetime as dt
import json
import unittest

from ladestatistik import analyze as A
from ladestatistik import config, db
from ladestatistik import tarifpflege as T
from ladestatistik.publish import publish
from tarif_fixture import HEUTE, TARIFE, Umgebung

IWB_API = {"id": "179904", "currency": "CHF", "tax_included": "YES", "elements": [
    {"price_components": [{"type": "TIME", "price": 0, "step_size": 60}],
     "restrictions": {"max_duration": 21600}},
    {"price_components": [{"type": "TIME", "price": 3.6, "step_size": 60},
                          {"type": "ENERGY", "price": 0.58, "step_size": 1}]}]}


def api_tarif(u, key, tariff, *evse_ids):
    db.upsert_tariff(u.conn, key, tariff, 2)
    for eid in evse_ids:
        db.upsert_evse_tariff(u.conn, eid, key, 2)
    u.conn.commit()


def gruppen(u, at=HEUTE):
    return T.groups(u.conn, u.cfg(), at=at)


def gruppe(u, evse_id, at=HEUTE):
    return next(g for g in gruppen(u, at) if evse_id in g["evse_ids"])


def pflege(u, at=HEUTE):
    return T.Pflege(u.cfg(), u.conn, at=at)


class GruppenTest(unittest.TestCase):
    def test_states_and_order(self):
        with Umgebung() as u:
            gs = gruppen(u)
            self.assertEqual([(g["state"], g["evse_ids"]) for g in gs], [
                ("ungeprueft", ["CH*IWB*E1", "CH*IWB*E2"]),
                ("fehlt", ["CH*ECU*E1"]),
                ("fehlt", ["CH*NEU*E1"]),
                ("api", ["CH*SUI*E1", "CH*SUI*E2"]),
            ])

    def test_group_shows_what_the_user_needs_to_decide(self):
        with Umgebung() as u:
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual(iwb["tariff"], "0.48 CHF/kWh")
            self.assertEqual(iwb["values"]["energy_chf_kwh"], 0.48)
            self.assertEqual((iwb["valid_from"], iwb["confidence"]), ("2026-11-06", "mittel"))
            self.assertEqual(iwb["url"], "https://example.org/iwb")
            self.assertEqual(iwb["power"], "2 × 22 kW AC")
            self.assertEqual((iwb["distance_m"], iwb["is_focus"]), (540, True))
            self.assertEqual(iwb["website"], [{"field": "energy_chf_kwh", "ref": "iwb:ac.energy",
                                               "value": 0.48, "status": "ok",
                                               "url": "https://example.org/iwb"}])
            ecu = gruppe(u, "CH*ECU*E1")
            self.assertIn("QR-Code", ecu["note"])
            self.assertIsNone(ecu["tariff"])
            sui = gruppe(u, "CH*SUI*E1")
            self.assertEqual(sui["tariff"], "0.39 CHF/kWh")
            self.assertEqual(sui["api_tariff"], "0.39 CHF/kWh")

    def test_ids_are_stable_and_unique(self):
        with Umgebung() as u:
            a, b = gruppen(u), gruppen(u)
            self.assertEqual([g["id"] for g in a], [g["id"] for g in b])
            self.assertEqual(len({g["id"] for g in a}), len(a))

    def test_counts(self):
        with Umgebung() as u:
            self.assertEqual(T.counts(gruppen(u)), {
                "gruppen": 4, "api": 1, "bestaetigt": 0, "ungeprueft": 1, "abweichung": 0,
                "fehlen": 2, "zu_pruefen": 1})

    def test_website_deviation_needs_attention_and_sorts_first(self):
        with Umgebung() as u:
            u.snapshot({"ac.energy": 0.50})
            gs = gruppen(u)
            self.assertEqual(gs[0]["state"], "abweichung")
            self.assertEqual(gs[0]["website"][0]["status"], "abweichung")
            self.assertEqual(gs[0]["website"][0]["value"], 0.50)

    def test_scraper_failure_is_reported_but_is_no_deviation(self):
        with Umgebung() as u:
            u.snapshot(None, error="Seitenstruktur geändert?")
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual(iwb["state"], "ungeprueft")
            self.assertEqual(iwb["website"][0]["status"], "fehler")

    def test_unusable_snapshots_are_ignored(self):
        with Umgebung() as u:
            folder = u.root / "data" / "pricewatch"
            for day, content in (("2026-12-01", "null"), ("2026-12-02", "[]"),
                                 ("2026-12-03", '{"iwb": 5}'), ("2026-12-04", "{halb")):
                (folder / f"{day}.json").write_text(content, encoding="utf-8")
            self.assertEqual(T.latest_snapshot(u.cfg())[0], HEUTE)
            (folder / "2026-12-05.json").write_text(json.dumps({"iwb": {
                "url": 7, "error": 3, "values": {"ac.energy": "abc", "dc50.energy": 0.6, "x": True}}}),
                encoding="utf-8")
            day, snap = T.latest_snapshot(u.cfg())
            self.assertEqual((day, snap["iwb"]["values"]), ("2026-12-05", {"dc50.energy": 0.6}))
            iwb = gruppe(u, "CH*IWB*E1")                     # rechnet, statt abzustürzen
            self.assertEqual((iwb["state"], iwb["website"][0]["value"]), ("ungeprueft", None))

    def test_newest_snapshot_is_used(self):
        with Umgebung() as u:
            u.snapshot({"ac.energy": 0.55}, day="2026-11-20")
            self.assertEqual(gruppe(u, "CH*IWB*E1")["website"][0]["value"], 0.48)
            self.assertEqual(T.latest_snapshot(u.cfg())[0], HEUTE)


class ApiPreisTest(unittest.TestCase):
    """Der Betreiber meldet inzwischen selbst einen Preis über die BFE-API."""

    def test_api_tariff_beats_an_open_entry(self):
        with Umgebung() as u:
            api_tarif(u, "CH*ECU*1", IWB_API, "CH*ECU*E1")
            ecu = gruppe(u, "CH*ECU*E1")
            self.assertEqual((ecu["state"], ecu["kind"]), ("api", "api"))
            self.assertIn("0.58 CHF/kWh", ecu["tariff"])

    def test_conflict_between_research_and_api_is_flagged(self):
        with Umgebung() as u:
            self.assertFalse(gruppe(u, "CH*IWB*E1")["api_conflict"])
            api_tarif(u, "CH*IWB*179904", IWB_API, "CH*IWB*E1", "CH*IWB*E2")
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual((iwb["state"], iwb["tariff"]), ("ungeprueft", "0.48 CHF/kWh"))
            self.assertTrue(iwb["api_conflict"])
            self.assertIn("0.58 CHF/kWh", iwb["api_tariff"])

    def test_use_the_api_price_instead_of_the_researched_one(self):
        with Umgebung() as u:
            api_tarif(u, "CH*IWB*179904", IWB_API, "CH*IWB*E1", "CH*IWB*E2")
            e = pflege(u).use_api(gruppe(u, "CH*IWB*E1")["id"])
            self.assertEqual((e["use_api"], e["valid_from"], e["_action"]), (True, "2026-11-06", "api"))
            self.assertNotIn("energy_chf_kwh", e)
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual((iwb["state"], iwb["kind"], iwb["local_id"]), ("api", "api", e["_id"]))
            self.assertIn("0.58 CHF/kWh", iwb["tariff"])
            cfg = u.cfg()
            self.assertEqual(A.current_tariffs(u.conn, cfg)["CH*IWB*E1"]["_origin"], "api")
            self.assertEqual(A.tariff_changes(u.conn, cfg), [])
            self.assertEqual(T.counts(gruppen(u))["api"], 2)
            self.assertTrue(pflege(u).undo(e["_id"]))
            self.assertEqual(gruppe(u, "CH*IWB*E1")["state"], "ungeprueft")

    def test_use_api_needs_an_api_tariff(self):
        with Umgebung() as u:
            for eid in ("CH*IWB*E1", "CH*ECU*E1", "CH*SUI*E1"):
                with self.assertRaises(ValueError):
                    pflege(u).use_api(gruppe(u, eid)["id"])
            self.assertEqual(u.entries(), [])

    def test_use_api_needs_a_tariff_for_every_point_of_the_group(self):
        with Umgebung() as u:
            api_tarif(u, "CH*IWB*179904", IWB_API, "CH*IWB*E1")          # nur einer von zweien
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual((iwb["evse_ids"], iwb["api_all"]), (["CH*IWB*E1", "CH*IWB*E2"], False))
            with self.assertRaises(ValueError):
                pflege(u).use_api(iwb["id"])
            self.assertEqual(u.entries(), [])
            api_tarif(u, "CH*IWB*179904", IWB_API, "CH*IWB*E2")
            self.assertTrue(gruppe(u, "CH*IWB*E1")["api_all"])

    def test_a_price_change_after_the_api_choice_is_reported(self):
        with Umgebung() as u:
            api_tarif(u, "CH*IWB*179904", IWB_API, "CH*IWB*E1", "CH*IWB*E2")
            pflege(u).use_api(gruppe(u, "CH*IWB*E1")["id"])
            pflege(u).set_price(gruppe(u, "CH*IWB*E1")["id"],
                                {"energy_chf_kwh": "0.70", "valid_from": HEUTE})
            changes = A.tariff_changes(u.conn, u.cfg())
            self.assertEqual({(c["evse_id"], A._local(c["ts"]).date().isoformat()) for c in changes},
                             {("CH*IWB*E1", HEUTE), ("CH*IWB*E2", HEUTE)})

    def test_after_the_api_choice_the_old_date_stays_the_earliest_possible(self):
        with Umgebung() as u:
            api_tarif(u, "CH*IWB*179904", IWB_API, "CH*IWB*E1", "CH*IWB*E2")
            pflege(u).use_api(gruppe(u, "CH*IWB*E1")["id"])
            gid = gruppe(u, "CH*IWB*E1")["id"]
            with self.assertRaises(ValueError):
                pflege(u).set_price(gid, {"energy_chf_kwh": "0.55", "valid_from": "2026-11-01"})
            pflege(u).set_price(gid, {"energy_chf_kwh": "0.55", "valid_from": "2026-11-06"})
            self.assertEqual(gruppe(u, "CH*IWB*E1")["tariff"], "0.55 CHF/kWh")

    def test_api_tariffs_cannot_smuggle_flags_or_links_into_the_report(self):
        with Umgebung() as u:
            api_tarif(u, "CH*NEU*1", {**IWB_API, "_url": "javascript:alert(1)", "_verified": True,
                                      "_manual_source": "x", "_origin": "manual"}, "CH*NEU*E1")
            t = A.api_tariffs(u.conn)["CH*NEU*E1"]
            self.assertEqual({k: v for k, v in t.items() if k.startswith("_")}, {"_origin": "api"})

    def test_marker_without_date_is_rejected_when_reading(self):
        done, open_ = config.parse_manual(
            [{"evse_ids": ["X"], "use_api": True, "valid_from": "2026-11-06"}], "t")
        self.assertEqual((len(done), done[0].use_api, done[0].tariff, open_), (1, True, None, []))
        with self.assertRaises(ValueError):
            config.parse_manual([{"evse_ids": ["X"], "use_api": True}], "t")

    def test_a_later_manual_price_wins_over_the_marker(self):
        with Umgebung() as u:
            api_tarif(u, "CH*IWB*179904", IWB_API, "CH*IWB*E1", "CH*IWB*E2")
            pflege(u).use_api(gruppe(u, "CH*IWB*E1")["id"])
            pflege(u).set_price(gruppe(u, "CH*IWB*E1")["id"],
                                {"energy_chf_kwh": "0.55", "valid_from": HEUTE})
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual((iwb["state"], iwb["tariff"]), ("bestaetigt", "0.55 CHF/kWh"))


class BestaetigenTest(unittest.TestCase):
    def test_confirm_keeps_price_and_date(self):
        with Umgebung() as u:
            iwb = gruppe(u, "CH*IWB*E1")
            e = pflege(u).confirm(iwb["id"], "vor Ort am Display abgelesen")
            self.assertEqual((e["verified"], e["valid_from"], e["energy_chf_kwh"]),
                             (True, "2026-11-06", 0.48))
            self.assertEqual(e["evse_ids"], ["CH*IWB*E1", "CH*IWB*E2"])
            self.assertEqual((e["_action"], e["verified_on"]), ("bestaetigt", HEUTE))
            self.assertEqual(e["verified_note"], "vor Ort am Display abgelesen")
            self.assertEqual(u.entries(), [e])
            after = gruppe(u, "CH*IWB*E1")
            self.assertEqual((after["state"], after["tariff"]), ("bestaetigt", "0.48 CHF/kWh"))
            self.assertEqual(after["local_id"], e["_id"])
            self.assertEqual(after["id"], iwb["id"])

    def test_confirmation_is_not_a_price_change(self):
        with Umgebung() as u:
            pflege(u).confirm(gruppe(u, "CH*IWB*E1")["id"])
            cfg = u.cfg()
            self.assertEqual(A.tariff_changes(u.conn, cfg), [])
            t = A.current_tariffs(u.conn, cfg)["CH*IWB*E1"]
            self.assertTrue(t["_verified"])

    def test_only_unverified_manual_tariffs_can_be_confirmed(self):
        with Umgebung() as u:
            for eid in ("CH*SUI*E1", "CH*ECU*E1"):
                with self.assertRaises(ValueError):
                    pflege(u).confirm(gruppe(u, eid)["id"])
            with self.assertRaises(ValueError):
                pflege(u).confirm("g-gibt-es-nicht")
            self.assertEqual(u.entries(), [])


class PreisTest(unittest.TestCase):
    FORM = {"energy_chf_kwh": "0,45", "blocking_chf_h": "2", "blocking_after_min": "240",
            "valid_from": HEUTE, "source": "eCarUp-App, 29.11.2026"}

    def test_add_price_for_an_open_group(self):
        with Umgebung() as u:
            e = pflege(u).set_price(gruppe(u, "CH*ECU*E1")["id"], self.FORM)
            self.assertEqual((e["energy_chf_kwh"], e["blocking_chf_h"], e["blocking_after_min"]),
                             (0.45, 2.0, 240))
            self.assertEqual((e["_action"], e["verified"], e["confidence"]), ("ergaenzt", True, "hoch"))
            ecu = gruppe(u, "CH*ECU*E1")
            self.assertEqual(ecu["state"], "bestaetigt")
            self.assertIn("0.45 CHF/kWh", ecu["tariff"])
            self.assertIn("2.00 CHF/h", ecu["tariff"])
            self.assertEqual(ecu["source"], "eCarUp-App, 29.11.2026")

    def test_new_station_without_any_entry(self):
        with Umgebung() as u:
            pflege(u).set_price(gruppe(u, "CH*NEU*E1")["id"], {"energy_chf_kwh": "0.69",
                                                              "valid_from": HEUTE})
            self.assertEqual(gruppe(u, "CH*NEU*E1")["state"], "bestaetigt")

    def test_price_change_keeps_the_history(self):
        with Umgebung() as u:
            e = pflege(u).set_price(gruppe(u, "CH*IWB*E1")["id"],
                                    {"energy_chf_kwh": "0.52", "valid_from": "2026-11-20"})
            self.assertEqual(e["_action"], "korrigiert")
            cfg = u.cfg()
            self.assertEqual(cfg.manual_tariff_for("CH*IWB*E1", dt.date(2026, 11, 19)).spec[
                "energy_chf_kwh"], 0.48)
            self.assertEqual(cfg.manual_tariff_for("CH*IWB*E1", dt.date(2026, 11, 20)).spec[
                "energy_chf_kwh"], 0.52)
            changes = A.tariff_changes(u.conn, cfg)
            self.assertEqual({(c["evse_id"], A._local(c["ts"]).date().isoformat()) for c in changes},
                             {("CH*IWB*E1", "2026-11-20"), ("CH*IWB*E2", "2026-11-20")})

    def test_correction_with_the_same_date_replaces_the_entry(self):
        with Umgebung() as u:
            pflege(u).set_price(gruppe(u, "CH*IWB*E1")["id"],
                                {"energy_chf_kwh": "0.50", "valid_from": "2026-11-06"})
            cfg = u.cfg()
            self.assertEqual(A.tariff_changes(u.conn, cfg), [])
            self.assertEqual(gruppe(u, "CH*IWB*E1")["values"]["energy_chf_kwh"], 0.50)

    def test_manual_price_overrides_the_api_and_keeps_it_visible(self):
        with Umgebung() as u:
            pflege(u).set_price(gruppe(u, "CH*SUI*E1")["id"],
                                {"energy_chf_kwh": "0.42", "time_chf_h": "1.2", "valid_from": HEUTE})
            sui = gruppe(u, "CH*SUI*E1")
            self.assertEqual(sui["state"], "bestaetigt")
            self.assertIn("0.42 CHF/kWh", sui["tariff"])
            self.assertEqual(sui["api_tariff"], "0.39 CHF/kWh")

    def test_a_date_before_the_current_entry_is_rejected(self):
        # sonst würde "gespeichert" gemeldet, aber der ältere Eintrag käme nie zum Zug
        with Umgebung() as u:
            with self.assertRaises(ValueError) as cm:
                pflege(u).set_price(gruppe(u, "CH*IWB*E1")["id"],
                                    {"energy_chf_kwh": "0.55", "valid_from": "2026-11-01"})
            self.assertIn("6.11.2026", str(cm.exception))
            self.assertEqual(u.entries(), [])

    def test_links_other_than_http_never_reach_the_report(self):
        done, _ = config.parse_manual([
            {"evse_ids": ["A"], "valid_from": "2026-11-01", "energy_chf_kwh": 0.4,
             "url": "javascript:alert(1)"},
            {"evse_ids": ["B"], "valid_from": "2026-11-01", "energy_chf_kwh": 0.4,
             "url": "https://example.org/preise"}], "t")
        self.assertEqual([m.tariff["_url"] for m in done], [None, "https://example.org/preise"])

    def test_swiss_date_format_is_accepted(self):
        with Umgebung() as u:
            e = pflege(u).set_price(gruppe(u, "CH*ECU*E1")["id"],
                                    {"energy_chf_kwh": "0.45", "valid_from": "28.11.2026"})
            self.assertEqual(e["valid_from"], "2026-11-28")

    def test_free_charging_is_a_valid_price(self):
        with Umgebung() as u:
            e = pflege(u).set_price(gruppe(u, "CH*NEU*E1")["id"],
                                    {"energy_chf_kwh": "0", "valid_from": HEUTE})
            self.assertEqual(e["energy_chf_kwh"], 0.0)
            self.assertEqual(gruppe(u, "CH*NEU*E1")["state"], "bestaetigt")

    def test_invalid_input_is_rejected_with_a_readable_message(self):
        faelle = [
            ({"valid_from": HEUTE}, "Preis"),
            ({"energy_chf_kwh": "abc", "valid_from": HEUTE}, "Zahl"),
            ({"energy_chf_kwh": "-0.1", "valid_from": HEUTE}, "zwischen"),
            ({"energy_chf_kwh": "12", "valid_from": HEUTE}, "zwischen"),
            ({"energy_chf_kwh": "0.4", "valid_from": "irgendwann"}, "Datum"),
            ({"energy_chf_kwh": "0.4", "valid_from": "31.02.2026"}, "Datum"),
            ({"energy_chf_kwh": "0.4"}, "Datum"),
            ({"energy_chf_kwh": "0.4", "valid_from": "2027-03-01"}, "Zukunft"),
            ({"energy_chf_kwh": "0.4", "valid_from": "2019-01-01"}, "Datum"),
            ({"energy_chf_kwh": "0.4", "blocking_after_min": "60", "valid_from": HEUTE}, "Blockier"),
            ({"energy_chf_kwh": "0.4", "valid_from": HEUTE, "source": "x" * 400}, "lang"),
            ({"energy_chf_kwh": "0.4", "valid_from": HEUTE, "url": "javascript:alert(1)"}, "Link"),
        ]
        with Umgebung() as u:
            gid = gruppe(u, "CH*ECU*E1")["id"]
            for form, wort in faelle:
                with self.assertRaises(ValueError, msg=form) as cm:
                    pflege(u).set_price(gid, form)
                self.assertIn(wort, str(cm.exception), form)
            with self.assertRaises(ValueError):
                pflege(u).set_price("g-unbekannt", self.FORM)
            self.assertEqual(u.entries(), [])

    def test_text_is_cleaned_before_it_is_stored(self):
        with Umgebung() as u:
            e = pflege(u).set_price(gruppe(u, "CH*ECU*E1")["id"], {
                "energy_chf_kwh": " 0.45 ", "valid_from": HEUTE,
                "source": "  App\x00\x07, Zeile 1\r\nZeile 2  ", "url": "https://example.org/preise"})
            self.assertEqual(e["source"], "App, Zeile 1 Zeile 2")
            self.assertEqual(e["url"], "https://example.org/preise")
            self.assertEqual(e["evse_ids"], ["CH*ECU*E1"])


class StandTest(unittest.TestCase):
    """Eine Aktion gilt dem, was die Seite gezeigt hat – nicht dem, was inzwischen gilt."""

    def test_stand_is_stable_until_something_changes(self):
        with Umgebung() as u:
            a, b = gruppe(u, "CH*IWB*E1")["stand"], gruppe(u, "CH*IWB*E1")["stand"]
            self.assertEqual(a, b)
            u.snapshot({"ac.energy": 0.50})
            self.assertNotEqual(gruppe(u, "CH*IWB*E1")["stand"], a)

    def test_confirm_refuses_when_the_price_changed_since_the_page_was_shown(self):
        with Umgebung() as u:
            shown = gruppe(u, "CH*IWB*E1")
            (u.root / "tarife.toml").write_text(TARIFE.replace("0.48", "0.61"), encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                pflege(u).confirm(shown["id"], expected=shown["stand"])
            self.assertIn("geändert", str(cm.exception))
            self.assertEqual(u.entries(), [])
            now = gruppe(u, "CH*IWB*E1")
            self.assertEqual(pflege(u).confirm(now["id"], expected=now["stand"])["energy_chf_kwh"], 0.61)

    def test_adopt_refuses_when_the_website_changed_since_the_page_was_shown(self):
        with Umgebung() as u:
            u.snapshot({"ac.energy": 0.50})
            shown = gruppe(u, "CH*IWB*E1")
            u.snapshot({"ac.energy": 0.77})
            with self.assertRaises(ValueError):
                pflege(u).adopt_website(shown["id"], expected=shown["stand"])
            self.assertEqual(u.entries(), [])

    def test_use_api_refuses_when_the_api_price_changed(self):
        with Umgebung() as u:
            api_tarif(u, "CH*IWB*179904", IWB_API, "CH*IWB*E1", "CH*IWB*E2")
            shown = gruppe(u, "CH*IWB*E1")
            other = {**IWB_API, "elements": [{"price_components": [
                {"type": "ENERGY", "price": 0.99, "step_size": 1}]}]}
            u.conn.execute("DELETE FROM tariff_version")
            api_tarif(u, "CH*IWB*179904", other, "CH*IWB*E1", "CH*IWB*E2")
            with self.assertRaises(ValueError):
                pflege(u).use_api(shown["id"], expected=shown["stand"])
            self.assertEqual(u.entries(), [])


class WebsiteTest(unittest.TestCase):
    def test_adopt_the_scraped_price_as_a_price_change_from_today(self):
        with Umgebung() as u:
            u.snapshot({"ac.energy": 0.50})
            e = pflege(u).adopt_website(gruppe(u, "CH*IWB*E1")["id"])
            self.assertEqual((e["energy_chf_kwh"], e["valid_from"], e["verified"], e["_action"]),
                             (0.50, HEUTE, True, "website"))
            self.assertEqual(e["watch"], {"energy_chf_kwh": "iwb:ac.energy"})
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual((iwb["state"], iwb["website"][0]["status"]), ("bestaetigt", "ok"))

    def test_adopt_needs_a_deviation(self):
        with Umgebung() as u:
            with self.assertRaises(ValueError):
                pflege(u).adopt_website(gruppe(u, "CH*IWB*E1")["id"])

    def test_a_knowingly_different_price_stays_quiet_until_the_website_changes(self):
        with Umgebung() as u:
            u.snapshot({"ac.energy": 0.50})
            pflege(u).set_price(gruppe(u, "CH*IWB*E1")["id"],
                                {"energy_chf_kwh": "0.45", "valid_from": HEUTE,
                                 "source": "Display an der Station"})
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual((iwb["state"], iwb["website"][0]["status"]), ("bestaetigt", "bekannt"))
            u.snapshot({"ac.energy": 0.52})
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual((iwb["state"], iwb["website"][0]["status"]), ("abweichung", "abweichung"))

    def test_confirming_despite_a_deviation_acknowledges_it(self):
        with Umgebung() as u:
            u.snapshot({"ac.energy": 0.50})
            pflege(u).confirm(gruppe(u, "CH*IWB*E1")["id"], "Station zeigt 0.48")
            self.assertEqual(gruppe(u, "CH*IWB*E1")["state"], "bestaetigt")


class JournalTest(unittest.TestCase):
    def test_undo_removes_only_the_local_entry(self):
        with Umgebung() as u:
            e = pflege(u).confirm(gruppe(u, "CH*IWB*E1")["id"])
            self.assertFalse(pflege(u).undo("gibt-es-nicht"))
            self.assertTrue(pflege(u).undo(e["_id"]))
            self.assertEqual(u.entries(), [])
            iwb = gruppe(u, "CH*IWB*E1")
            self.assertEqual((iwb["state"], iwb["local_id"]), ("ungeprueft", None))

    def test_journal_lives_next_to_the_config_unless_configured(self):
        with Umgebung() as u:
            self.assertEqual(u.cfg().local_file, u.journal.resolve())
            u.cfg_path.write_text(u.cfg_path.read_text() .replace(
                'manual_file = "tarife.toml"', 'manual_file = "tarife.toml"\nlocal_file = "x/l.json"'))
            self.assertEqual(u.cfg().local_file, (u.root / "x" / "l.json").resolve())

    def test_a_broken_journal_is_kept_and_does_not_stop_the_report(self):
        with Umgebung() as u:
            u.journal.write_text("{kaputt", encoding="utf-8")
            with self.assertLogs("ladestatistik.config", level="ERROR"):
                cfg = u.cfg()                               # darf nicht scheitern
                self.assertEqual(len(cfg.manual_tariffs), 1)
                self.assertTrue(cfg.local_error)
                publish(u.conn, cfg, days=1)
                self.assertTrue((cfg.report_dir / "data" / "kennzahlen.json").is_file())
                pflege(u).set_price(gruppe(u, "CH*ECU*E1")["id"], PreisTest.FORM)
            self.assertEqual(len(u.entries()), 1)
            kopien = list(u.root.glob("tarife_lokal.json.defekt-*"))
            self.assertEqual([k.read_text(encoding="utf-8") for k in kopien], ["{kaputt"])

    def test_a_bad_entry_is_skipped_and_the_others_still_count(self):
        with Umgebung() as u:
            good = pflege(u).set_price(gruppe(u, "CH*ECU*E1")["id"], PreisTest.FORM)
            u.journal.write_text(json.dumps({"version": 1, "entries": [
                {"evse_ids": ["CH*IWB*E1"], "valid_from": "kein Datum", "energy_chf_kwh": 1},
                "kein Eintrag", good]}), encoding="utf-8")
            with self.assertLogs("ladestatistik.config", level="ERROR"):
                cfg = u.cfg()
                self.assertIn("2 fehlerhafte", cfg.local_error)
                self.assertEqual(gruppe(u, "CH*ECU*E1")["state"], "bestaetigt")

    def test_entries_with_wrong_types_are_skipped_and_nothing_crashes(self):
        with Umgebung() as u:
            good = pflege(u).set_price(gruppe(u, "CH*ECU*E1")["id"], PreisTest.FORM)
            bad = [{**good, "_id": "b1", "energy_chf_kwh": "0,45"},
                   {**good, "_id": "b2", "watch": "iwb:ac.energy"},
                   {**good, "_id": "b3", "evse_ids": "CH*ECU*E1"},
                   {**good, "_id": "b4", "blocking_after_min": True},
                   {**good, "_id": "b5", "valid_from": 20261129},
                   {**good, "_id": "b6", "energy_chf_kwh": float("nan")},
                   {**good, "_id": "b7", "watch": {"energy_chf_kwh": 5}},
                   {**good, "_id": "b8", "evse_ids": []}]
            u.journal.write_text(json.dumps({"version": 1, "entries": bad + [good]}), encoding="utf-8")
            with self.assertLogs("ladestatistik.config", level="ERROR"):
                cfg = u.cfg()
                self.assertIn("8 fehlerhafte", cfg.local_error)
                self.assertEqual(gruppe(u, "CH*ECU*E1")["state"], "bestaetigt")
                self.assertEqual(len(gruppen(u)), 4)
                publish(u.conn, cfg, days=1)

    def test_undo_copes_with_foreign_content_in_the_journal(self):
        with Umgebung() as u:
            e = pflege(u).confirm(gruppe(u, "CH*IWB*E1")["id"])
            u.journal.write_text(json.dumps({"version": 1, "entries": ["kein Eintrag", 7, e]}),
                                 encoding="utf-8")
            with self.assertLogs("ladestatistik.config", level="ERROR"):
                self.assertTrue(pflege(u).undo(e["_id"]))
                self.assertFalse(pflege(u).undo(e["_id"]))
            self.assertEqual(u.entries(), ["kein Eintrag", 7])

    def test_history_lists_local_entries_newest_first(self):
        with Umgebung() as u:
            a = pflege(u).confirm(gruppe(u, "CH*IWB*E1")["id"])
            b = pflege(u).set_price(gruppe(u, "CH*ECU*E1")["id"], PreisTest.FORM)
            self.assertEqual([e["_id"] for e in T.history(u.cfg())], [b["_id"], a["_id"]])
            self.assertEqual(json.loads(u.journal.read_text(encoding="utf-8"))["version"], 1)


if __name__ == "__main__":
    unittest.main()
