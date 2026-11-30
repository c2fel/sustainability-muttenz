"""Reiter "Ladestationen" und Paket ladestationen.yaml (REST-Sensoren auf die Ladestatistik).

Die Vorlagen des Pakets werden mit den Daten gerechnet, die ``hafeed`` wirklich erzeugt –
so passen Programm und Home Assistant zusammen. Gerechnet wird mit der Nachbildung aus
ha_stub. Ohne PyYAML/Jinja2 (z.B. im Ladestatistik-Add-on) werden die Tests übersprungen.
"""
import json
import re
import tempfile
import unittest
from pathlib import Path

from ha_stub import HA, jinja2, slug, walk, yaml
from ladestatistik import analyze as A
from ladestatistik import config, hafeed, tarifpflege
from ladestatistik.collector import Collector
from ladestatistik.config import Config

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "homeassistant" / "packages" / "ladestationen.yaml"
VIEW = ROOT / "homeassistant" / "dashboards" / "ladestationen_view.yaml"
DOC = ROOT / "docs" / "ladestationen-home-assistant.md"
BASE = "http://local-ladestatistik:8099/reports/charging/data/"
T0 = 1_795_000_000

# Standorte der Testdaten: (Schlüssel im BFE-Katalog, Name, Distanz, Ladepunkte) -> Zone
SITES = {
    "eotec": ("ocpi:CH*SUI*46875", "Eotec AG", 224, 2),                       # Nah
    "ageba": ("ocpi:CH*SUI*43981", "Ageba Treuhand AG", 249, 1),              # Nah
    "iwb": ("ocpi:CH*IWB*47020", "IWB - Jakob Eglin-Strasse Muttenz", 540, 2),  # Umgebung
    "coop": ("ocpi:CH*360*44187", "JOYA Coop Muttenz Dorf", 561, 4),          # Umgebung
    "migros": ("oicp:CH*MIG:rothausstrasse:4132", "Migros | Muttenz 1", 770, 2),  # Umgebung
    "fern": ("ocpi:CH*IWB*47292", "IWB - Hauptstrasse 2 Muttenz", 1059, 1),   # Gemeinde
}
ZONES = ("nah", "umgebung", "gemeinde")


def feed():
    """(status, kennzahlen, Zeitpunkt) wie sie die Ladestatistik schreibt: zwei Stunden
    Aufzeichnung, ein IWB-Punkt seit einer Stunde belegt, ein Migros-Punkt ausser Betrieb."""
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Config(db_path=Path(tmp) / "t.sqlite", cache_dir=Path(tmp) / "cache",
                     out_dir=Path(tmp) / "site")
        cfg.manual_tariffs, cfg.manual_open = config.parse_manual([
            {"site": "IWB", "evse_ids": ["IWB-1", "IWB-2"], "valid_from": "2026-11-06",
             "energy_chf_kwh": 0.48, "verified": False}], "test")
        col = Collector(cfg)
        ids = []
        for short, (key, name, dist, n) in SITES.items():
            for i in range(1, n + 1):
                eid = f"{short.upper()}-{i}"
                ids.append(eid)
                col.conn.execute(
                    "INSERT INTO evse (evse_id, site_key, site_name, address, operator, "
                    "distance_m, power_kw, power_type, is_focus, in_ocpi, in_oicp, "
                    "in_municipality, last_seen) VALUES (?,?,?,?,?,?,22,'AC_3_PHASE',1,1,0,1,1)",
                    (eid, key, name, "Adresse", "Betreiber", dist))
        col.conn.commit()
        col._load_scope_from_db()
        for eid in ids:
            col.observe(eid, "ocpi", "OUTOFORDER" if eid == "MIGROS-2" else "AVAILABLE", T0)
        for t in range(600, 7201, 600):
            ts = T0 + t
            rest = list(ids)
            if t == 3600:
                col.observe("IWB-1", "ocpi", "CHARGING", ts, src_ts=ts)
                rest.remove("IWB-1")
            col.extend("ocpi", ts, rest)
        col.flush()
        end = T0 + 7200
        status = col.live(end)
        kenn = hafeed.kennzahlen(A.analyze(col.conn, cfg, days=1, end=end),
                                 tarifpflege.groups(col.conn, cfg, snapshot={}, at="2026-11-29"))
        col.conn.close()
        return json.loads(json.dumps(status)), json.loads(json.dumps(kenn)), end


@unittest.skipUnless(jinja2 and yaml, "PyYAML und Jinja2 werden für diese Tests benötigt")
class PaketTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pkg = yaml.safe_load(PKG.read_text(encoding="utf-8"))
        cls.status, cls.kenn, cls.end = feed()
        cls.sensors = {}
        for res in cls.pkg["rest"]:
            for s in res["sensor"]:
                cls.sensors[s["unique_id"]] = (res, s)

    def data(self, res):
        return self.status if res["resource"].endswith("status.json") else self.kenn

    def value(self, unique_id, data=None, now=None):
        res, s = self.sensors[unique_id]
        data = self.data(res) if data is None else data
        ha = HA(now=self.end + 30 if now is None else now)
        if not ha.render(s["availability"], value_json=data):
            return None
        return ha.render(s["value_template"], value_json=data)

    # ------------------------------------------------------------------ Aufbau
    def test_package_only_reads_two_local_files(self):
        self.assertEqual(set(self.pkg), {"rest"})
        self.assertEqual([r["resource"] for r in self.pkg["rest"]],
                         [BASE + "status.json", BASE + "kennzahlen.json"])

    def test_polling_is_gentle_and_bounded(self):
        status, kenn = self.pkg["rest"]
        self.assertGreaterEqual(status["scan_interval"], 60)
        self.assertGreaterEqual(kenn["scan_interval"], 300)
        for res in self.pkg["rest"]:
            self.assertLessEqual(res["timeout"], 15)

    def test_every_sensor_is_complete(self):
        self.assertEqual(len(self.sensors), 12)
        for uid, (_res, s) in self.sensors.items():
            self.assertEqual(slug(s["name"]), uid, "Entity-ID folgt aus dem Namen")
            for key in ("value_template", "availability", "icon", "unit_of_measurement"):
                self.assertIn(key, s, uid)
            self.assertEqual(s.get("state_class"), "measurement", uid)

    def test_attributes_exist_in_the_feed(self):
        for uid, (res, s) in self.sensors.items():
            node = self.data(res)
            path = s.get("json_attributes_path", "$")
            self.assertRegex(path, r"^\$(\.[a-z0-9_]+)*$", uid)
            for part in path.split(".")[1:]:
                self.assertIn(part, node, f"{uid}: {path}")
                node = node[part]
            for attr in s.get("json_attributes", []):
                self.assertIn(attr, node, f"{uid}: {attr}")

    # ------------------------------------------------------------------- Werte
    def test_occupancy_now_per_zone_in_percent(self):
        belegung = {z: self.value(f"ladestationen_{z}_belegung") for z in ZONES}
        # Nah 0 von 3, Umgebung 1 von 7 betriebsbereiten (einer ist ausser Betrieb), Gemeinde 0 von 1
        self.assertEqual(belegung, {"nah": 0.0, "umgebung": 14.3, "gemeinde": 0.0})
        self.assertEqual([self.status["zonen"][z]["text"] for z in ZONES],
                         ["3 von 3 frei", "6 von 8 frei", "1 von 1 frei"])

    def test_utilization_over_time_per_zone(self):
        auslastung = {z: self.value(f"ladestationen_{z}_auslastung") for z in ZONES}
        self.assertEqual(auslastung, {"nah": 0.0, "umgebung": 7.1, "gemeinde": 0.0})  # 1 h von 14 h

    def test_lists_for_the_tables(self):
        self.assertEqual(self.value("ladestationen_standorte"), 5)          # ohne den fernen
        self.assertEqual(self.value("ladestationen_standorte_jetzt"), 5)
        self.assertEqual(self.value("ladestationen_preisklassen"), 2)
        self.assertEqual(self.value("ladestationen_ladepunkte_im_katalog"), 12)
        self.assertEqual(self.value("ladestationen_tarife_zu_prufen"), 1)
        self.assertEqual(self.value("ladestationen_tarife_ohne_preis"), self.kenn["tarife"]["fehlen"])

    def test_a_zone_without_a_ready_point_is_unavailable_not_zero(self):
        status = json.loads(json.dumps(self.status))
        status["zonen"]["nah"].update(frei=0, unbekannt=3, belegt_pct=None, text="keine aktuellen Daten")
        self.assertIsNone(self.value("ladestationen_nah_belegung", status))
        self.assertEqual(self.value("ladestationen_umgebung_belegung", status), 14.3)
        kenn = json.loads(json.dumps(self.kenn))
        kenn["zonen"]["gemeinde"]["auslastung_pct"] = None
        self.assertIsNone(self.value("ladestationen_gemeinde_auslastung", kenn))

    def test_stale_files_make_the_sensors_unavailable(self):
        late = self.end + 3 * 3600
        for uid in self.sensors:
            self.assertIsNone(self.value(uid, now=late), uid)
        self.assertIsNotNone(self.value("ladestationen_nah_belegung", now=self.end + 600))

    def test_an_older_feed_without_zones_is_unavailable(self):
        # z.B. das Add-on läuft noch mit einem älteren Stand
        for uid, (res, _s) in self.sensors.items():
            self.assertIsNone(self.value(uid, {"generated_at": self.end}), uid)


@unittest.skipUnless(jinja2 and yaml, "PyYAML und Jinja2 werden für diese Tests benötigt")
class ViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = VIEW.read_text(encoding="utf-8")
        cls.view = yaml.safe_load(cls.text)
        pkg = yaml.safe_load(PKG.read_text(encoding="utf-8"))
        cls.known = {"sensor." + s["unique_id"] for r in pkg["rest"] for s in r["sensor"]}
        cls.status, cls.kenn, cls.end = feed()

    def of_type(self, kind):
        return [c for c in walk(self.view) if c.get("type") == kind]

    def markdown(self, marker, attributes):
        """Rendert die Markdown-Karte, deren Vorlage ``marker`` enthält."""
        card = next(c for c in self.of_type("markdown") if marker in c["content"])
        return HA(attributes=attributes).text(card["content"])

    def attributes(self):
        k = self.kenn
        return {
            "sensor.ladestationen_standorte": {"standorte": k["standorte"], "seit": k["seit"]},
            "sensor.ladestationen_standorte_jetzt": {"sites": self.status["sites"]},
            "sensor.ladestationen_preisklassen": {"preisklassen": k["preisklassen"],
                                                  "preis_basis": k["preis_basis"]},
            "sensor.ladestationen_ladepunkte_im_katalog": k["katalog"],
        }

    def rows(self, text):
        lines = text.split("\n")
        rows = [line for line in lines if line.startswith("|")]
        first = lines.index(rows[0])
        self.assertEqual(lines[first:first + len(rows)], rows, "keine Leerzeile in der Tabelle")
        self.assertTrue(all(r.count("|") == rows[0].count("|") for r in rows), rows)
        return rows

    def test_tab_is_named_and_addressable(self):
        self.assertEqual((self.view["title"], self.view["path"], self.view["type"]),
                         ("Ladestationen", "ladestationen", "sections"))
        self.assertNotIn("icon", self.view)

    def test_every_entity_comes_from_the_package(self):
        used = set()
        for node in walk(self.view):
            for key in ("entity", "entities"):
                value = node.get(key)
                for item in ([value] if isinstance(value, str) else value or []):
                    used.add(item["entity"] if isinstance(item, dict) else item)
        used |= set(re.findall(r"sensor\.[a-z0-9_]+", " ".join(
            c["content"] for c in self.of_type("markdown"))))
        self.assertEqual(used, self.known)                   # alle Sensoren werden auch gezeigt

    def test_headings_are_named_and_unique(self):
        headings = [c["heading"] for c in self.of_type("heading")]
        self.assertGreaterEqual(len(headings), 5)
        self.assertEqual(len(headings), len(set(headings)))

    def test_occupancy_is_shown_in_percent_per_zone(self):
        zones = [f"sensor.ladestationen_{z}_belegung" for z in ZONES]
        gauges = self.of_type("gauge")
        self.assertEqual([g["entity"] for g in gauges], zones)
        for g in gauges:
            self.assertEqual((g["min"], g["max"]), (0, 100))
        graph = self.of_type("history-graph")
        self.assertEqual(len(graph), 1)                      # keine absolute Belegung mehr
        self.assertEqual([e["entity"] for e in graph[0]["entities"]], zones)
        daily = self.of_type("statistics-graph")[0]
        self.assertEqual(([e["entity"] for e in daily["entities"]], daily["period"], daily["stat_types"]),
                         (zones, "day", ["mean"]))
        for card in graph + [daily]:
            self.assertEqual(card["grid_options"]["columns"], "full")

    def test_each_zone_shows_free_of_total(self):
        tiles = [t for t in self.of_type("tile") if t.get("state_content") == "text"]
        self.assertEqual([t["entity"] for t in tiles],
                         [f"sensor.ladestationen_{z}_belegung" for z in ZONES])
        # halbe Breite fasst bei vergrösserter Darstellung rund zwölf Zeichen
        for t in self.of_type("tile"):
            full = t.get("grid_options", {}).get("columns") == "full"
            self.assertLessEqual(len(t["name"]), 26 if full else 12, t["name"])

    def test_tariff_tiles_open_the_price_page(self):
        tiles = {t["entity"]: t for t in self.of_type("tile")}
        for entity in ("sensor.ladestationen_tarife_zu_prufen", "sensor.ladestationen_tarife_ohne_preis"):
            self.assertEqual(tiles[entity]["tap_action"],
                             {"action": "navigate", "navigation_path": "/app/local_ladestatistik"})

    def test_site_table_shows_zone_live_state_figures_and_price(self):
        text = self.markdown("ladestationen_standorte_jetzt", self.attributes())
        rows = self.rows(text)
        self.assertEqual(len(rows), 2 + 5)
        self.assertEqual([r.split("|")[1].strip() for r in rows[2:]],
                         ["Nah", "Nah", "Umgebung", "Umgebung", "Umgebung"])
        iwb = next(r for r in rows if "Jakob Eglin" in r)
        for part in ("540 m", "1 von 2 frei", "25.0 %", "0.48 CHF/kWh", "ungeprüft"):
            self.assertIn(part, iwb)
        self.assertIn("Migros / Muttenz 1", text)            # "|" im Namen würde die Tabelle brechen
        self.assertIn("1 von 2 frei", next(r for r in rows if "Migros" in r))   # einer ausser Betrieb
        self.assertIn("seit 18.11.2026", text)             # Beginn der Aufzeichnung (Testdaten)

    def test_site_table_works_without_the_live_list(self):
        attributes = self.attributes()
        del attributes["sensor.ladestationen_standorte_jetzt"]
        rows = self.rows(self.markdown("ladestationen_standorte_jetzt", attributes))
        self.assertEqual(len(rows), 2 + 5)
        self.assertIn("| – |", rows[2])

    def test_price_class_table_has_a_bar_per_class(self):
        text = self.markdown("ladestationen_preisklassen", self.attributes())
        rows = self.rows(text)
        self.assertEqual(len(rows), 2 + 2)
        mid = next(r for r in rows if "0.40–0.50" in r)      # IWB: 0.48 CHF/kWh, 25 % belegt
        self.assertIn("25.0 %", mid)
        self.assertEqual(mid.count("█"), 20)                 # höchste Klasse = voller Balken
        none = next(r for r in rows if "ohne Preis" in r)
        self.assertEqual(none.count("█"), 0)                 # 0 % belegt
        self.assertIn("1 h", text)                           # nennt den Referenz-Ladevorgang

    def test_bars_scale_to_the_highest_class(self):
        attributes = self.attributes()
        base = dict(ladepunkte=1, standorte=1, preis_von=0.4, preis_bis=0.4,
                    ladevorgaenge_pro_punkt_tag=None, standzeit_median_min=None)
        attributes["sensor.ladestationen_preisklassen"]["preisklassen"] = [
            dict(base, klasse="bis 0.40", auslastung_pct=30.0),
            dict(base, klasse="0.40–0.50", auslastung_pct=15.0),
            dict(base, klasse="über 0.60", auslastung_pct=None)]
        rows = self.rows(self.markdown("ladestationen_preisklassen", attributes))
        self.assertEqual([r.count("█") for r in rows[2:]], [20, 10, 0])
        self.assertIn("–", rows[4])

    def test_catalog_card_lists_new_and_vanished_points(self):
        attributes = self.attributes()
        text = self.markdown("ladepunkte_im_katalog", attributes)
        self.assertIn("kein Ladepunkt dazugekommen", text)
        self.assertIn("sechs Stunden", text)
        item = {"evse_id": "CH*NEU*E1", "name": "Neue | Station", "adresse": "Neuweg 1",
                "betreiber": "Neu AG", "zone": "nah", "distanz_m": 280, "seit": "2026-12-01"}
        attributes["sensor.ladestationen_ladepunkte_im_katalog"] = {
            "neu": [item], "weg": [dict(item, evse_id="CH*ALT*E1", name="Alte Station",
                                        zone="gemeinde", seit="2026-11-30")]}
        text = self.markdown("ladepunkte_im_katalog", attributes)
        self.assertNotIn("kein Ladepunkt dazugekommen", text)
        self.assertIn("**Neu seit 01.12.2026:** Neue / Station, Neuweg 1 – 280 m, Zone Nah", text)
        self.assertIn("**Nicht mehr gemeldet seit 30.11.2026:** Alte Station", text)
        self.assertEqual(len([line for line in text.split("\n") if line.startswith("- ")]), 2)

    def test_tables_explain_themselves_before_the_first_figures(self):
        for marker in ("ladestationen_standorte_jetzt", "ladestationen_preisklassen"):
            text = self.markdown(marker, {})
            self.assertNotIn("|", text)
            self.assertIn("Noch keine Kennzahlen", text)
            self.assertNotIn("\n", text)                     # ein Zeilenumbruch bräche den Satz um

    def test_notes_are_flowing_text(self):
        notes = [c["content"] for c in self.of_type("markdown") if "{%" not in c["content"]]
        self.assertTrue(notes)
        for note in notes:
            self.assertNotRegex(note, r"\S\n\S", "Einzelne Zeilenumbrüche brechen den Text um")
        joined = " ".join(notes)
        for word in ("ad hoc", "BFE", "Ladetarife", "300 m", "1 km", "Überlappung"):
            self.assertIn(word, joined)


class OeffentlichesRepoTest(unittest.TestCase):
    def test_no_private_addresses_in_the_public_files(self):
        for path in (PKG, VIEW, DOC):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b",
                                path.name)
            self.assertNotRegex(text, r"(?i)\b[0-9a-f]{2}(?:[_:-][0-9a-f]{2}){5}\b", path.name)


if __name__ == "__main__":
    unittest.main()
