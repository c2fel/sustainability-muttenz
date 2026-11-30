"""Daten für Home Assistant: Live-Status (status.json) und Kennzahlen (kennzahlen.json)."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from ladestatistik import analyze as A
from ladestatistik import config, hafeed
from ladestatistik.collector import Collector
from ladestatistik.config import Config
from ladestatistik.publish import publish

T0 = 1_793_000_000

EVSES = [
    # evse_id, site_key, site_name, distance, is_focus, in_ocpi, in_oicp
    ("A1", "ocpi:CH*SUI*46875", "Eotec AG", 224, 1, 1, 1),
    ("A2", "ocpi:CH*SUI*46875", "Eotec AG", 224, 1, 1, 1),
    ("B1", "oicp:CH*MIG:rothausstrasse:4132", "Migros | Muttenz 1", 770, 1, 0, 1),
    ("B2", "oicp:CH*MIG:rothausstrasse:4132", "Migros | Muttenz 2", 770, 1, 0, 1),
    ("C1", "ocpi:CH*IWB*47292", "IWB - Hauptstrasse 2 Muttenz", 1059, 0, 1, 0),
]   # Zonen: A = Nah (< 300 m), B = Umgebung (bis 1000 m), C = übrige Gemeinde


def collector(tmp: str) -> Collector:
    cfg = Config(db_path=Path(tmp) / "t.sqlite", cache_dir=Path(tmp) / "cache",
                 out_dir=Path(tmp) / "site")
    col = Collector(cfg)
    for eid, key, name, dist, focus, ocpi, oicp in EVSES:
        col.conn.execute(
            "INSERT INTO evse (evse_id, site_key, site_name, address, operator, distance_m, "
            "power_kw, power_type, is_focus, in_ocpi, in_oicp, in_municipality, last_seen) "
            "VALUES (?,?,?,?,?,?,22,'AC_3_PHASE',?,?,?,1,1)",
            (eid, key, name, "Teststrasse 1", "Betreiber", dist, focus, ocpi, oicp))
    col.conn.commit()
    col._load_scope_from_db()
    return col


class CurrentStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.col = collector(self.tmp.name)

    def tearDown(self):
        self.col.conn.close()
        self.tmp.cleanup()

    def test_latest_run_wins_after_a_change(self):
        c = self.col
        c.observe("B1", "oicp", "Available", T0)
        c.observe("B1", "oicp", "Occupied", T0 + 120)      # Wechsel vor 2 Minuten
        c.flush()
        self.assertEqual(A.current_status(c.conn, T0 + 240, 600)["B1"], "occupied")

    def test_ocpi_is_preferred_over_oicp(self):
        c = self.col
        c.observe("A1", "oicp", "Available", T0)
        c.observe("A1", "ocpi", "CHARGING", T0)
        c.flush()
        self.assertEqual(A.current_status(c.conn, T0 + 60, 600)["A1"], "occupied")

    def test_stale_source_falls_back_and_then_drops_out(self):
        c = self.col
        c.observe("A1", "ocpi", "CHARGING", T0)
        c.observe("A1", "oicp", "Available", T0 + 900)     # OCPI seit 15 min still
        c.flush()
        self.assertEqual(A.current_status(c.conn, T0 + 960, 600)["A1"], "available")
        self.assertNotIn("A1", A.current_status(c.conn, T0 + 3000, 600))

    def test_analyze_reports_the_new_status_for_oicp_only_points(self):
        c = self.col
        c.observe("B1", "oicp", "Available", T0)
        c.observe("B1", "oicp", "Occupied", T0 + 120)
        c.observe("B1", "oicp", "Occupied", T0 + 240)
        c.flush()
        res = A.analyze(c.conn, c.cfg, days=1, end=T0 + 240)
        b1 = next(e for e in res["evses"] if e["evse_id"] == "B1")
        self.assertEqual(b1["status_now"], "occupied")


class ZonenTest(unittest.TestCase):
    """Drei Zonen nach Luftlinie: Nah, Umgebung, übrige Gemeinde."""

    def test_default_boundaries(self):
        cfg = Config()
        self.assertEqual([cfg.zone(d) for d in (0, 224, 299.9)], ["nah"] * 3)
        self.assertEqual([cfg.zone(d) for d in (300, 770, 1000)], ["umgebung"] * 3)
        self.assertEqual([cfg.zone(d) for d in (1000.1, 1942, None)], ["gemeinde"] * 3)

    def test_boundaries_come_from_the_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "config.toml")
            path.write_text("[scope]\nnear_radius_m = 250\narea_radius_m = 800\n", encoding="utf-8")
            cfg = config.load(path)
            self.assertEqual([cfg.zone(d) for d in (249, 250, 800, 801)],
                             ["nah", "umgebung", "umgebung", "gemeinde"])
            path.write_text("[scope]\nnear_radius_m = 900\narea_radius_m = 800\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                config.load(path)


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.col = collector(self.tmp.name)
        c = self.col
        c.observe("A1", "ocpi", "AVAILABLE", T0)
        c.observe("A2", "ocpi", "CHARGING", T0)
        c.observe("B1", "oicp", "OutOfService", T0)
        c.observe("C1", "ocpi", "RESERVED", T0)            # B2: noch nie gemeldet

    def tearDown(self):
        self.col.conn.close()
        self.tmp.cleanup()

    def test_slug_is_usable_as_a_key(self):
        self.assertEqual(hafeed.site_slug("ocpi:CH*SUI*46875"), "ocpi_ch_sui_46875")
        self.assertEqual(hafeed.site_slug("oicp:CH*MIG:rothausstrasse:4132"),
                         "oicp_ch_mig_rothausstrasse_4132")

    def test_counts_and_occupancy_per_zone(self):
        live = self.col.live(T0 + 60)
        self.assertEqual(live["generated_at"], T0 + 60)
        self.assertEqual(live["zonen"]["nah"], {
            "total": 2, "frei": 1, "belegt": 1, "reserviert": 0, "ausser_betrieb": 0,
            "unbekannt": 0, "text": "1 von 2 frei", "belegt_pct": 50.0})
        umgebung = live["zonen"]["umgebung"]
        self.assertEqual((umgebung["total"], umgebung["ausser_betrieb"], umgebung["unbekannt"]),
                         (2, 1, 1))
        self.assertIsNone(umgebung["belegt_pct"])          # kein betriebsbereiter Ladepunkt
        gemeinde = live["zonen"]["gemeinde"]
        self.assertEqual((gemeinde["total"], gemeinde["reserviert"], gemeinde["belegt_pct"]),
                         (1, 1, 0.0))
        self.assertEqual(live["alle"]["total"], 5)
        self.assertEqual(live["grenzen"], {"nah_m": 300, "umgebung_m": 1000})

    def test_zones_do_not_overlap(self):
        live = self.col.live(T0 + 60)
        self.assertEqual(sum(z["total"] for z in live["zonen"].values()), live["alle"]["total"])

    def test_sites_of_the_two_inner_zones_are_listed_nearest_first(self):
        sites = self.col.live(T0 + 60)["sites"]
        self.assertEqual([(s["key"], s["zone"], s["name"], s["distance_m"], s["text"]) for s in sites], [
            ("ocpi_ch_sui_46875", "nah", "Eotec AG", 224, "1 von 2 frei"),
            ("oicp_ch_mig_rothausstrasse_4132", "umgebung", "Migros | Muttenz 1", 770, "0 von 2 frei")])

    def test_points_without_recent_data_count_as_unknown(self):
        live = self.col.live(T0 + 5000)                    # > max_gap seit der letzten Meldung
        nah = live["zonen"]["nah"]
        self.assertEqual((nah["unbekannt"], nah["text"], nah["belegt_pct"]),
                         (2, "keine aktuellen Daten", None))

    def test_file_is_written_on_change_and_as_heartbeat(self):
        c = self.col
        path = c.cfg.report_dir / "data" / "status.json"
        self.assertTrue(c.write_live(T0 + 60))
        first = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(first["zonen"]["nah"]["frei"], 1)
        self.assertFalse(c.write_live(T0 + 120))           # nichts geändert, Datei frisch
        c.observe("A1", "ocpi", "CHARGING", T0 + 180, src_ts=T0 + 170)
        self.assertTrue(c.write_live(T0 + 180))            # Statuswechsel -> sofort
        now = json.loads(path.read_text(encoding="utf-8"))["zonen"]["nah"]
        self.assertEqual((now["frei"], now["belegt_pct"]), (0, 100.0))
        c.extend("ocpi", T0 + 400, ["A1", "A2", "C1"])
        self.assertFalse(c.write_live(T0 + 400))
        c.extend("ocpi", T0 + 460, ["A1", "A2", "C1"])
        self.assertTrue(c.write_live(T0 + 460))            # Lebenszeichen nach > 240 s
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["generated_at"], T0 + 460)

    def test_a_failing_write_never_stops_the_collector(self):
        c = self.col
        c.cfg.out_dir = Path(self.tmp.name) / "datei"
        c.cfg.out_dir.write_text("kein Ordner")            # Schreiben muss scheitern
        with self.assertLogs("ladestatistik.collector", level="ERROR") as logs:
            self.assertTrue(c._run_task("oicp", lambda: 0))
            self.assertTrue(c._run_task("oicp", lambda: 0))
        self.assertEqual(len(logs.output), 1)              # derselbe Fehler nur einmal


def record(col, hours=4):
    """A1 eine Stunde belegt (2. Stunde), alles andere frei; B2 meldet nie."""
    h = 3600
    for eid in ("A1", "A2", "C1"):
        col.observe(eid, "ocpi", "AVAILABLE", T0)
    col.observe("B1", "oicp", "Available", T0)
    for t in range(600, hours * h + 1, 600):
        ts = T0 + t
        if t == h:
            col.observe("A1", "ocpi", "CHARGING", ts, src_ts=ts)
        elif t == 2 * h:
            col.observe("A1", "ocpi", "AVAILABLE", ts, src_ts=ts)
        else:
            col.extend("ocpi", ts, ["A1"])
        col.extend("ocpi", ts, ["A2", "C1"])
        col.observe("B1", "oicp", "Available", ts)
    col.flush()
    return T0 + hours * h


GRUPPEN = [{"state": "api", "evse_ids": ["A1", "A2"]}, {"state": "ungeprueft", "evse_ids": ["B1", "B2"]},
           {"state": "abweichung", "evse_ids": ["C1"]}, {"state": "fehlt", "evse_ids": ["D1"]},
           {"state": "bestaetigt", "evse_ids": ["E1"]}]


class KennzahlenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.col = collector(self.tmp.name)
        self.end = record(self.col)

    def tearDown(self):
        self.col.conn.close()
        self.tmp.cleanup()

    def kennzahlen(self, gruppen=GRUPPEN):
        res = A.analyze(self.col.conn, self.col.cfg, days=1, end=self.end)
        return hafeed.kennzahlen(res, gruppen)

    def test_figures_per_zone(self):
        k = self.kennzahlen()
        self.assertEqual(k["generated_at"], self.end)
        self.assertAlmostEqual(k["fenster_tage"], 4 / 24, places=2)
        self.assertEqual(k["grenzen"], {"nah_m": 300, "umgebung_m": 1000})
        nah = k["zonen"]["nah"]
        self.assertEqual((nah["ladepunkte"], nah["standorte"]), (2, 1))
        self.assertAlmostEqual(nah["auslastung_pct"], 12.5, places=1)      # 1 h von 2 × 4 h
        self.assertEqual((nah["ladevorgaenge"], nah["standzeit_median_min"]), (1, 60))
        self.assertEqual(nah["anteil_alle_belegt_pct"], 0.0)
        self.assertIsNone(nah["ladevorgaenge_pro_tag"])    # erst ab einem halben Tag Daten
        umgebung = k["zonen"]["umgebung"]
        self.assertEqual((umgebung["ladepunkte"], umgebung["auslastung_pct"]), (1, 0.0))  # B2 fehlt
        self.assertEqual((k["zonen"]["gemeinde"]["ladepunkte"], k["zonen"]["gemeinde"]["standorte"]),
                         (1, 1))

    def test_sites_of_the_two_inner_zones(self):
        k = self.kennzahlen()
        self.assertEqual([(s["key"], s["zone"]) for s in k["standorte"]],
                         [("ocpi_ch_sui_46875", "nah"), ("oicp_ch_mig_rothausstrasse_4132", "umgebung")])
        eotec = k["standorte"][0]
        self.assertEqual((eotec["name"], eotec["distanz_m"], eotec["ladepunkte"]), ("Eotec AG", 224, 2))
        self.assertAlmostEqual(eotec["auslastung_pct"], 12.5, places=1)
        self.assertEqual((eotec["tarif"], eotec["tarif_status"]), ("fehlt", "BFE-API"))
        self.assertIsNone(eotec["ladevorgaenge_pro_tag"])

    def test_tariff_counts(self):
        self.assertEqual(self.kennzahlen()["tarife"], {
            "gruppen": 5, "api": 1, "bestaetigt": 1, "ungeprueft": 1, "abweichung": 1,
            "fehlen": 1, "zu_pruefen": 2})

    def test_sessions_per_day_from_half_a_day_of_data(self):
        res = A.analyze(self.col.conn, self.col.cfg, days=1, end=self.end)
        res["zones"]["nah"]["known_h"] = 12.0
        res["zones"]["nah"]["sessions_per_day"] = 2.0
        res["sites"][0]["known_h"] = 12.0
        k = hafeed.kennzahlen(res, [])
        self.assertEqual(k["zonen"]["nah"]["ladevorgaenge_pro_tag"], 2.0)
        self.assertIsNone(k["zonen"]["umgebung"]["ladevorgaenge_pro_tag"])
        self.assertIsNotNone(k["standorte"][0]["ladevorgaenge_pro_tag"])
        self.assertIsNone(k["standorte"][1]["ladevorgaenge_pro_tag"])   # dort erst 4 h Daten

    def test_no_figures_before_the_first_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            col = collector(tmp)                           # Katalog da, noch kein Status
            res = A.analyze(col.conn, col.cfg, days=28, end=T0)
            k = hafeed.kennzahlen(res, [])
            col.conn.close()
        self.assertEqual(k["standorte"], [])
        self.assertEqual(k["preisklassen"], [])
        for zone in ("nah", "umgebung", "gemeinde"):
            self.assertEqual(k["zonen"][zone]["ladepunkte"], 0)
            for key in ("auslastung_pct", "ladevorgaenge_pro_tag", "standzeit_median_min",
                        "anteil_alle_belegt_pct"):
                self.assertIsNone(k["zonen"][zone][key], key)

    def test_lists_fit_into_home_assistant_attributes(self):
        # Home Assistant speichert Attribute nur bis 16 kB; gerechnet mit 20 Standorten und
        # langen Namen (im Umkreis von 1 km sind es sieben)
        res = A.analyze(self.col.conn, self.col.cfg, days=1, end=self.end)
        site = dict(res["sites"][0], site_name="N" * 70, address="A" * 70, operator="B" * 40,
                    tariff="Zeit gratis (bis 2.5 h); 9.00 CHF/h; 0.60 CHF/kWh + 1.20 CHF/h")
        res["sites"] = [dict(site, site_key=f"ocpi:CH*XXX*{i:05d}") for i in range(20)]
        k = hafeed.kennzahlen(res, [])
        self.assertEqual(len(k["standorte"]), 20)
        for keys in (("standorte", "fenster_tage", "seit"), ("preisklassen", "preis_basis"),
                     ("katalog",)):
            size = len(json.dumps({key: k[key] for key in keys}, ensure_ascii=False).encode())
            self.assertLess(size, 16_384, keys)

    def test_publish_writes_the_file_next_to_the_report(self):
        publish(self.col.conn, self.col.cfg, days=1)
        path = self.col.cfg.report_dir / "data" / "kennzahlen.json"
        k = json.loads(path.read_text(encoding="utf-8"))
        for key in ("zonen", "standorte", "preisklassen", "katalog", "tarife"):
            self.assertIn(key, k)
        self.assertEqual(k["tarife"]["gruppen"], len(hafeed_groups(self.col)))


class PreisklassenTest(unittest.TestCase):
    """Auslastung nach Preisklasse: Preis eines typischen Ladevorgangs (1 h, 10 kWh)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.col = collector(self.tmp.name)
        self.end = record(self.col)
        cfg = self.col.cfg
        cfg.manual_tariffs, _ = config.parse_manual([
            # Eotec: 0.39 + 1.20/h -> 1 h, 10 kWh = 5.10 CHF = 0.51 CHF/kWh
            {"evse_ids": ["A1", "A2"], "valid_from": "2026-01-01", "energy_chf_kwh": 0.39,
             "time_chf_h": 1.2, "verified": True},
            {"evse_ids": ["B1", "B2"], "valid_from": "2026-01-01", "energy_chf_kwh": 0.38,
             "verified": True},
        ], "test")                                         # C1: kein Preis

    def tearDown(self):
        self.col.conn.close()
        self.tmp.cleanup()

    def klassen(self):
        res = A.analyze(self.col.conn, self.col.cfg, days=1, end=self.end)
        return hafeed.kennzahlen(res, [])

    def test_classes_by_effective_price(self):
        k = self.klassen()
        self.assertIn("1 h", k["preis_basis"])
        by = {c["klasse"]: c for c in k["preisklassen"]}
        self.assertEqual(list(by), ["bis 0.40", "0.50–0.60", "ohne Preis"])   # leere Klassen fehlen
        cheap = by["bis 0.40"]
        self.assertEqual((cheap["ladepunkte"], cheap["standorte"], cheap["preis_von"], cheap["preis_bis"]),
                         (1, 1, 0.38, 0.38))
        self.assertEqual(cheap["auslastung_pct"], 0.0)
        mid = by["0.50–0.60"]
        self.assertEqual((mid["ladepunkte"], mid["preis_von"]), (2, 0.51))
        self.assertAlmostEqual(mid["auslastung_pct"], 12.5, places=1)
        self.assertEqual(mid["standzeit_median_min"], 60)
        self.assertEqual(by["ohne Preis"]["ladepunkte"], 1)

    def test_boundary_belongs_to_the_cheaper_class(self):
        self.col.cfg.price_class_bounds = [0.38, 0.51]
        self.assertEqual([c["klasse"] for c in self.klassen()["preisklassen"]],
                         ["bis 0.38", "0.38–0.51", "ohne Preis"])

    def test_fast_chargers_form_their_own_class(self):
        self.col.conn.execute("UPDATE evse SET power_type='DC', power_kw=150 WHERE evse_id='A2'")
        self.col.conn.commit()
        by = {c["klasse"]: c for c in self.klassen()["preisklassen"]}
        self.assertEqual(by["DC (Schnellladen)"]["ladepunkte"], 1)
        self.assertEqual(by["0.50–0.60"]["ladepunkte"], 1)

    def test_bounds_come_from_the_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "config.toml")
            path.write_text("[analysis]\nprice_class_bounds = [0.6, 0.45]\n", encoding="utf-8")
            self.assertEqual(config.load(path).price_class_bounds, [0.45, 0.6])
            path.write_text("[analysis]\nprice_class_bounds = [0.4, -1]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                config.load(path)


class KatalogTest(unittest.TestCase):
    """Neue und verschwundene Ladepunkte: der Katalog wird alle sechs Stunden abgeglichen."""

    DAY = 86400

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.col = collector(self.tmp.name)
        self.end = record(self.col)
        c = self.col.conn
        c.execute("UPDATE evse SET first_seen = ?, last_seen = ?", (T0 - 40 * self.DAY, T0))
        c.execute("INSERT INTO evse (evse_id, site_key, site_name, address, operator, distance_m, "
                  "power_kw, power_type, is_focus, in_ocpi, in_municipality, first_seen, last_seen) "
                  "VALUES ('NEU1','ocpi:CH*NEU*1','Neue Station','Neuweg 1','Neu AG',280,22,"
                  "'AC_3_PHASE',1,1,1,?,?)", (T0 - 2 * self.DAY, T0))
        c.execute("INSERT INTO evse (evse_id, site_key, site_name, address, operator, distance_m, "
                  "power_kw, power_type, is_focus, in_ocpi, in_municipality, first_seen, last_seen) "
                  "VALUES ('WEG1','ocpi:CH*WEG*1','Alte Station','Altweg 1','Alt AG',1500,22,"
                  "'AC_3_PHASE',0,1,1,?,?)", (T0 - 40 * self.DAY, T0 - 3 * self.DAY))
        c.execute("INSERT INTO evse (evse_id, site_key, site_name, distance_m, in_municipality, "
                  "first_seen, last_seen) VALUES ('LANGEWEG','x','Längst weg',900,1,?,?)",
                  (T0 - 90 * self.DAY, T0 - 60 * self.DAY))
        c.commit()

    def tearDown(self):
        self.col.conn.close()
        self.tmp.cleanup()

    def katalog(self):
        res = A.analyze(self.col.conn, self.col.cfg, days=1, end=self.end)
        return hafeed.kennzahlen(res, [])["katalog"]

    def test_new_and_vanished_points_of_the_last_30_days(self):
        k = self.katalog()
        self.assertEqual((k["ladepunkte"], k["standorte"]), (6, 4))      # 5 + NEU1, ohne WEG1
        self.assertEqual(len(k["neu"]), 1)
        neu = k["neu"][0]
        self.assertEqual((neu["evse_id"], neu["name"], neu["zone"], neu["distanz_m"]),
                         ("NEU1", "Neue Station", "nah", 280))
        self.assertRegex(neu["seit"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual([(w["evse_id"], w["zone"]) for w in k["weg"]], [("WEG1", "gemeinde")])

    def test_the_first_catalog_is_not_reported_as_new(self):
        self.col.conn.execute("DELETE FROM evse WHERE last_seen < ?", (T0,))
        self.col.conn.execute("UPDATE evse SET first_seen = ?", (T0 - 60,))   # frisch installiert
        self.col.conn.commit()
        self.assertEqual(self.katalog()["neu"], [])


class PublishLockTest(unittest.TestCase):
    """Zwei publish-Läufe (Zeitplan und Verwaltungsseite) dürfen sich nicht überholen."""

    def test_runs_are_serialized_and_load_the_config_inside_the_lock(self):
        from ladestatistik import publish as P
        from tarif_fixture import Umgebung
        with Umgebung() as u:
            order, held, release = [], threading.Event(), threading.Event()

            def first():
                with P.publish_lock(u.cfg_path):
                    held.set()
                    release.wait(10)
                    order.append("erster")

            def second():
                P.run_publish(u.cfg_path, days=1)
                order.append("zweiter")
            a = threading.Thread(target=first)
            a.start()
            self.assertTrue(held.wait(5))
            b = threading.Thread(target=second)
            b.start()
            time.sleep(0.3)
            self.assertEqual(order, [])                      # der zweite wartet
            # der Preis ändert sich, während der zweite Lauf wartet: er muss ihn sehen
            (u.root / "tarife.toml").write_text(
                (u.root / "tarife.toml").read_text(encoding="utf-8").replace(
                    "verified = false", "verified = true"), encoding="utf-8")
            release.set()
            a.join(10)
            b.join(20)
            self.assertEqual(order, ["erster", "zweiter"])
            k = json.loads((u.root / "site" / "reports" / "charging" / "data" /
                            "kennzahlen.json").read_text(encoding="utf-8"))
            self.assertEqual((k["tarife"]["bestaetigt"], k["tarife"]["ungeprueft"]), (1, 0))


def hafeed_groups(col):
    from ladestatistik import tarifpflege
    return tarifpflege.groups(col.conn, col.cfg)


if __name__ == "__main__":
    unittest.main()
