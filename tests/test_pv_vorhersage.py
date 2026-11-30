"""Reiter "PV-Vorhersage" und Paket pv_vorhersage.yaml (Solcast-Vorhersage aus EVCC).

Die Rechenlogik steckt in Jinja-Vorlagen des Pakets; gerechnet wird mit der Nachbildung aus
ha_stub. Ohne PyYAML/Jinja2 (z.B. im Ladestatistik-Add-on) werden die Tests übersprungen.
"""
import re
import types
import unittest
from pathlib import Path

from ha_stub import HA, JETZT, jinja2, slug, walk, yaml

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "homeassistant" / "packages" / "pv_vorhersage.yaml"
VIEW = ROOT / "homeassistant" / "dashboards" / "pv_view.yaml"
DOC = ROOT / "docs" / "pv-vorhersage.md"

# Bestehen an der Anlage und sind nicht Teil des Pakets
PV_LEISTUNG = "sensor.smartme_pv_leistung"     # W, positiv = Produktion
PV_ZAEHLER = "sensor.smartme_pv_energie"       # kWh, läuft mit der Produktion ins Negative

HEUTE = "sensor.pv_vorhersage_heute"
TAGESBEGINN = "sensor.pv_zahler_tagesbeginn"
ZAEHLER = "sensor.pv_ertrag_zahler"
ERTRAG = "sensor.pv_ertrag_heute"
TAGESVORHERSAGE = "sensor.pv_tagesvorhersage"


def evcc(now=JETZT):
    """Ausschnitt aus /api/state von EVCC: Viertelstundenwerte in W als [Zeit, Wert]."""
    start = int(now) - 4 * 3600                 # die Reihe beginnt vor "jetzt"
    series = [[start + i * 900, 1000 + 100 * i] for i in range(40)]
    return {"forecast": {"solar": {
        "scale": 0.36094419964095487,
        "today": {"energy": 94039.05, "complete": True},
        "tomorrow": {"energy": 31905.45, "complete": True},
        "dayAfterTomorrow": {"energy": 152622.7, "complete": True},
        "timeseries": series}}, "pvPower": 12}


def this(state):
    return types.SimpleNamespace(state=state)


def trigger(platform):
    return types.SimpleNamespace(platform=platform)


@unittest.skipUnless(jinja2 and yaml, "PyYAML und Jinja2 werden für diese Tests benötigt")
class PaketTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pkg = yaml.safe_load(PKG.read_text(encoding="utf-8"))
        cls.rest = {s["unique_id"]: s for s in cls.pkg["rest"][0]["sensor"]}
        cls.templ = {}
        for block in cls.pkg["template"]:
            for s in block["sensor"]:
                cls.templ[s["unique_id"]] = (block, s)

    def rest_value(self, uid, data, now=JETZT):
        s = self.rest[uid]
        ha = HA(now=now)
        if not ha.render(s["availability"], value_json=data):
            return None
        return ha.render(s["value_template"], value_json=data)

    # ------------------------------------------------------------------ Aufbau
    def test_package_reads_evcc_locally_and_gently(self):
        self.assertEqual(set(self.pkg), {"rest", "template"})   # kein Neustart nötig
        self.assertEqual(len(self.pkg["rest"]), 1)
        res = self.pkg["rest"][0]
        self.assertEqual(res["resource"], "http://localhost:7070/api/state")
        self.assertGreaterEqual(res["scan_interval"], 300)
        self.assertLessEqual(res["timeout"], 20)
        for key in ("username", "password", "headers", "authentication"):
            self.assertNotIn(key, res)

    def test_entity_ids_follow_from_the_names(self):
        for uid, s in self.rest.items():
            self.assertEqual(slug(s["name"]), uid)
        for uid, (_b, s) in self.templ.items():
            self.assertEqual(slug(s["name"]), uid)
        self.assertEqual("sensor." + slug(self.rest["pv_vorhersage_heute"]["name"]), HEUTE)

    # --------------------------------------------------------------- Vorhersage
    def test_daily_forecasts_in_kwh(self):
        data = evcc()
        self.assertEqual(self.rest_value("pv_vorhersage_heute", data), 94.0)
        self.assertEqual(self.rest_value("pv_vorhersage_morgen", data), 31.9)
        self.assertEqual(self.rest_value("pv_vorhersage_ubermorgen", data), 152.6)

    def test_forecast_power_is_the_current_quarter_hour(self):
        data = evcc()
        # 4 h nach Beginn der Reihe: Eintrag 16 läuft gerade
        self.assertEqual(self.rest_value("pv_vorhersage_leistung", data), 1000 + 100 * 16)
        self.assertEqual(self.rest_value("pv_vorhersage_leistung", data, now=JETZT + 899), 2600)
        self.assertEqual(self.rest_value("pv_vorhersage_leistung", data, now=JETZT + 900), 2700)

    def test_forecast_power_outside_the_series_is_unavailable(self):
        data = evcc()
        self.assertIsNone(self.rest_value("pv_vorhersage_leistung", data, now=JETZT - 5 * 3600))
        self.assertIsNone(self.rest_value("pv_vorhersage_leistung", data, now=JETZT + 12 * 3600))

    def test_factor_of_evcc_in_percent(self):
        self.assertEqual(self.rest_value("pv_vorhersage_faktor_evcc", evcc()), 36.1)

    def test_missing_forecast_makes_the_sensors_unavailable(self):
        for data in ({}, {"forecast": {}}, {"forecast": {"solar": {}}},
                     {"forecast": {"solar": {"today": {"energy": None}, "timeseries": [],
                                             "scale": None}}}):
            for uid in self.rest:
                self.assertIsNone(self.rest_value(uid, data), (uid, data))

    # ------------------------------------------------------------------- Ertrag
    def test_yield_counter_mirrors_the_meter(self):
        _b, s = self.templ["pv_ertrag_zahler"]
        ha = HA({PV_ZAEHLER: "-359141.037"})
        self.assertEqual(ha.render(s["state"]), 359141.037)
        self.assertIs(ha.render(s["availability"]), True)
        self.assertIs(HA({PV_ZAEHLER: "unavailable"}).render(s["availability"]), False)
        self.assertEqual((s["device_class"], s["state_class"], s["unit_of_measurement"]),
                         ("energy", "total_increasing", "kWh"))

    def test_start_of_day_is_kept_until_midnight(self):
        block, s = self.templ["pv_zahler_tagesbeginn"]
        self.assertIn({"platform": "time", "at": "00:00:00"}, block["trigger"])
        ha = HA({ZAEHLER: "359200.5"})
        # erster Wert nach dem Einrichten
        self.assertEqual(ha.render(s["state"], this=this("unknown"), trigger=trigger("state")), 359200.5)
        # tagsüber bleibt der Stand vom Tagesbeginn
        self.assertEqual(ha.render(s["state"], this=this("359141.0"), trigger=trigger("state")), 359141.0)
        # um Mitternacht gilt der neue Stand
        self.assertEqual(ha.render(s["state"], this=this("359141.0"), trigger=trigger("time")), 359200.5)
        # ohne Zählerwert bleibt der alte Stand
        gone = HA({ZAEHLER: "unavailable"})
        self.assertEqual(gone.render(s["state"], this=this("359141.0"), trigger=trigger("time")), 359141.0)

    def test_yield_today_is_counter_minus_start_of_day(self):
        _b, s = self.templ["pv_ertrag_heute"]
        ha = HA({ZAEHLER: "359198.3", TAGESBEGINN: "359141.0"})
        self.assertEqual(ha.render(s["state"]), 57.3)
        self.assertIs(ha.render(s["availability"]), True)
        self.assertIs(HA({ZAEHLER: "359198.3", TAGESBEGINN: "unknown"}).render(s["availability"]), False)

    def test_frozen_values_are_filled_right_after_setup_and_restart(self):
        # sonst blieben sie nach dem Einrichten bis Mitternacht bzw. bis zur nächsten
        # Änderung der Vorhersage leer
        for uid in ("pv_zahler_tagesbeginn", "pv_tagesvorhersage"):
            block, _s = self.templ[uid]
            self.assertIn({"platform": "homeassistant", "event": "start"}, block["trigger"], uid)
            self.assertIn({"platform": "event", "event_type": "event_template_reloaded"},
                          block["trigger"], uid)
            _b, s = self.templ[uid]
            source = ZAEHLER if uid == "pv_zahler_tagesbeginn" else HEUTE
            ha = HA({source: "94.0"})
            for platform in ("homeassistant", "event"):
                self.assertEqual(ha.render(s["state"], this=this("unknown"), trigger=trigger(platform)), 94.0)
                self.assertEqual(ha.render(s["state"], this=this("80.0"), trigger=trigger(platform)), 80.0)
            self.assertEqual(ha.render(s["state"], this=None, trigger=trigger("event")), 94.0)

    # ---------------------------------------------------------------- Vergleich
    def test_day_forecast_is_frozen_at_the_start_of_the_day(self):
        block, s = self.templ["pv_tagesvorhersage"]
        self.assertIn({"platform": "time", "at": "00:10:00"}, block["trigger"])
        ha = HA({HEUTE: "94.0"})
        self.assertEqual(ha.render(s["state"], this=this("unknown"), trigger=trigger("state")), 94.0)
        self.assertEqual(ha.render(s["state"], this=this("80.0"), trigger=trigger("state")), 80.0)
        self.assertEqual(ha.render(s["state"], this=this("80.0"), trigger=trigger("time")), 94.0)
        gone = HA({HEUTE: "unavailable"})
        self.assertEqual(gone.render(s["state"], this=this("80.0"), trigger=trigger("time")), 80.0)

    def test_result_of_the_day_in_percent_of_the_forecast(self):
        block, s = self.templ["pv_ertrag_gegenuber_vorhersage"]
        self.assertEqual(block["trigger"], [{"platform": "time", "at": "23:58:00"}])
        ha = HA({ERTRAG: "57.3", TAGESVORHERSAGE: "159.0"})
        self.assertEqual(ha.render(s["state"]), 36)
        self.assertEqual(ha.render(s["attributes"]["ertrag_kwh"]), 57.3)
        self.assertEqual(ha.render(s["attributes"]["vorhersage_kwh"]), 159.0)
        self.assertRegex(ha.text(s["attributes"]["datum"]), r"^\d{4}-\d{2}-\d{2}$")
        self.assertIs(ha.render(s["availability"]), True)
        # ohne Vorhersage oder ohne Ertrag: nicht verfügbar statt einer erfundenen Zahl
        for states in ({ERTRAG: "57.3", TAGESVORHERSAGE: "0"}, {ERTRAG: "unknown", TAGESVORHERSAGE: "159"},
                       {ERTRAG: "57.3", TAGESVORHERSAGE: "unavailable"}):
            self.assertIs(HA(states).render(s["availability"]), False, states)
            HA(states).render(s["state"])                    # rechnet trotzdem ohne Fehler


@unittest.skipUnless(jinja2 and yaml, "PyYAML und Jinja2 werden für diese Tests benötigt")
class ViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = yaml.safe_load(VIEW.read_text(encoding="utf-8"))
        pkg = yaml.safe_load(PKG.read_text(encoding="utf-8"))
        cls.known = {"sensor." + s["unique_id"] for s in pkg["rest"][0]["sensor"]}
        cls.known |= {"sensor." + s["unique_id"] for b in pkg["template"] for s in b["sensor"]}

    def of_type(self, kind):
        return [c for c in walk(self.view) if c.get("type") == kind]

    def test_tab_is_named_and_addressable(self):
        self.assertEqual((self.view["title"], self.view["path"], self.view["type"]),
                         ("PV-Vorhersage", "pv", "sections"))

    def test_every_entity_exists(self):
        used = set()
        for node in walk(self.view):
            for key in ("entity", "entities"):
                value = node.get(key)
                for item in ([value] if isinstance(value, str) else value or []):
                    used.add(item["entity"] if isinstance(item, dict) else item)
        self.assertTrue(used)
        self.assertEqual(used - self.known - {PV_LEISTUNG}, set())

    def test_forecast_and_measurement_share_a_chart(self):
        power = next(g for g in self.of_type("history-graph")
                     if PV_LEISTUNG in [e["entity"] for e in g["entities"]])
        self.assertIn("sensor.pv_vorhersage_leistung", [e["entity"] for e in power["entities"]])
        daily = next(g for g in self.of_type("statistics-graph")
                     if ZAEHLER in [e["entity"] for e in g["entities"]])
        self.assertIn(TAGESVORHERSAGE, [e["entity"] for e in daily["entities"]])
        self.assertEqual((daily["period"], daily["chart_type"]), ("day", "bar"))
        self.assertEqual(set(daily["stat_types"]), {"change", "max"})   # Ertrag / Vorhersage
        for card in (power, daily):
            self.assertEqual(card["grid_options"]["columns"], "full")
            for e in card["entities"]:
                self.assertLessEqual(len(e["name"]), 22)

    def test_tiles_have_short_names_and_headings_are_unique(self):
        # halbe Breite fasst bei vergrösserter Darstellung rund zwölf Zeichen
        for t in self.of_type("tile"):
            full = t.get("grid_options", {}).get("columns") == "full"
            self.assertLessEqual(len(t["name"]), 26 if full else 12, t["name"])
        headings = [c["heading"] for c in self.of_type("heading")]
        self.assertGreaterEqual(len(headings), 3)
        self.assertEqual(len(headings), len(set(headings)))

    def test_notes_are_flowing_text(self):
        notes = [c["content"] for c in self.of_type("markdown")]
        self.assertTrue(notes)
        for note in notes:
            self.assertNotIn("{{", note)
            self.assertNotRegex(note, r"\S\n\S", "Einzelne Zeilenumbrüche brechen den Text um")
        joined = " ".join(notes)
        for word in ("Solcast", "EVCC", "00:10"):
            self.assertIn(word, joined)


class OeffentlichesRepoTest(unittest.TestCase):
    def test_no_private_addresses_or_credentials_in_the_public_files(self):
        for path in (PKG, VIEW, DOC):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b",
                                path.name)
            self.assertNotRegex(text, r"(?i)api[_-]?key|token|passwor", path.name)


if __name__ == "__main__":
    unittest.main()
