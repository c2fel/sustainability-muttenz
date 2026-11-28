"""Reiter "Strom & Heizstäbe" und Paket strom_heizstaebe.yaml (PV, Netz, Eigenverbrauch, Heizstäbe).

Die Rechenlogik steckt in Jinja-Vorlagen des Pakets; gerechnet wird mit der Nachbildung aus
ha_stub. Ohne PyYAML/Jinja2 (z.B. im Ladestatistik-Add-on) werden die Tests übersprungen.
"""
import re
import unittest
from pathlib import Path

from ha_stub import HA, jinja2, slug, walk, yaml

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "homeassistant" / "packages" / "strom_heizstaebe.yaml"
VIEW = ROOT / "homeassistant" / "dashboards" / "strom_view.yaml"

# Bestehen an der Anlage und sind nicht Teil des Pakets
PV = "sensor.smartme_pv_leistung"
NETZ = "sensor.smartme_netz_leistung"          # negativ = Einspeisung
STAEBE = "sensor.askoheat_gesamte_heizlast"    # Summe beider Heizstäbe
# Die Geräte-Entities tragen die Kennung des Geräts; im Repo steht dafür ein Platzhalter
GERAETE = {f"sensor.askoheat_HEIZSTAB{n}_{wert}" for n in (1, 2) for wert in ("heater_load", "internal_temp_sensor")}
EIGEN = "sensor.strom_eigenverbrauch"
LASTEN = "sensor.strom_unsteuerbare_lasten"


@unittest.skipUnless(jinja2 and yaml, "PyYAML und Jinja2 werden für diese Tests benötigt")
class PaketTest(unittest.TestCase):
    def setUp(self):
        self.pkg = yaml.safe_load(PKG.read_text(encoding="utf-8"))

    def sensor(self, unique_id):
        for block in self.pkg["template"]:
            for sensor in block.get("sensor", []):
                if sensor.get("unique_id") == unique_id:
                    return sensor
        self.fail(f"Sensor {unique_id} fehlt im Paket")

    def test_package_only_derives_values(self):
        # Keine eigene Abfrage von Geräten oder Diensten: nur Template-Sensoren
        self.assertEqual(set(self.pkg), {"template"})

    def test_entity_ids_follow_from_the_names(self):
        self.assertEqual("sensor." + slug(self.sensor("strom_eigenverbrauch")["name"]), EIGEN)
        self.assertEqual("sensor." + slug(self.sensor("strom_unsteuerbare_lasten")["name"]), LASTEN)

    def test_own_consumption_is_pv_plus_grid(self):
        state = self.sensor("strom_eigenverbrauch")["state"]
        self.assertEqual(HA({PV: "11.0", NETZ: "2483.0"}).render(state), 2494)
        self.assertEqual(HA({PV: "12000.0", NETZ: "-7000.0"}).render(state), 5000)   # Einspeisung

    def test_uncontrollable_loads_are_own_consumption_without_the_heating_rods(self):
        state = self.sensor("strom_unsteuerbare_lasten")["state"]
        self.assertEqual(HA({PV: "12000.0", NETZ: "-1000.0", STAEBE: "9000.0"}).render(state), 2000)
        self.assertEqual(HA({PV: "11.0", NETZ: "2483.0", STAEBE: "0.0"}).render(state), 2494)

    def test_heating_rods_without_a_value_count_as_off(self):
        sensor = self.sensor("strom_unsteuerbare_lasten")
        ha = HA({PV: "11.0", NETZ: "2483.0", STAEBE: "unavailable"})
        self.assertEqual(ha.render(sensor["state"]), 2494)
        self.assertIs(ha.render(sensor["availability"]), True)

    def test_values_are_unavailable_without_both_meter_readings(self):
        for unique_id in ("strom_eigenverbrauch", "strom_unsteuerbare_lasten"):
            availability = self.sensor(unique_id)["availability"]
            self.assertIs(HA({PV: "11.0", NETZ: "2483.0", STAEBE: "0.0"}).render(availability), True)
            self.assertIs(HA({PV: "unavailable", NETZ: "2483.0"}).render(availability), False, unique_id)
            self.assertIs(HA({PV: "11.0", NETZ: "unknown"}).render(availability), False, unique_id)

    def test_values_are_power_measurements_in_watts(self):
        # Gleiche Einheit wie die Quellen, damit sie im selben Diagramm stehen können
        for unique_id in ("strom_eigenverbrauch", "strom_unsteuerbare_lasten"):
            sensor = self.sensor(unique_id)
            self.assertEqual((sensor["unit_of_measurement"], sensor["device_class"], sensor["state_class"]),
                             ("W", "power", "measurement"))


@unittest.skipUnless(jinja2 and yaml, "PyYAML und Jinja2 werden für diese Tests benötigt")
class ViewTest(unittest.TestCase):
    def setUp(self):
        self.text = VIEW.read_text(encoding="utf-8")
        self.view = yaml.safe_load(self.text)
        self.cards = [node for node in walk(self.view) if "type" in node]

    def of_type(self, card_type):
        return [card for card in self.cards if card["type"] == card_type]

    def test_tab_is_labelled_with_its_name(self):
        self.assertEqual(self.view["title"], "Strom & Heizstäbe")
        self.assertEqual(self.view["path"], "strom")
        self.assertEqual(self.view["type"], "sections")
        self.assertNotIn("views", self.view)
        self.assertNotIn("icon", self.view)   # mit Icon zeigt HA im Reiter nur das Icon

    def test_headings_are_named_and_not_repeated(self):
        headings = [card["heading"] for card in self.of_type("heading")]
        self.assertGreaterEqual(len(headings), 3)
        self.assertNotIn("Neuer Abschnitt", headings)
        self.assertEqual(len(headings), len(set(headings)))
        titles = [card["title"] for card in self.cards if "title" in card]
        self.assertEqual(set(titles) & set(headings), set())

    def test_live_values_are_tiles(self):
        tiles = {card["entity"] for card in self.of_type("tile")}
        self.assertEqual(tiles, {PV, NETZ, EIGEN, LASTEN} | GERAETE)

    def test_every_tile_has_a_short_name(self):
        for card in self.of_type("tile"):
            self.assertTrue(card.get("name"), card["entity"])
            self.assertLessEqual(len(card["name"]), 20, card["name"])

    def test_every_entity_exists(self):
        pkg = yaml.safe_load(PKG.read_text(encoding="utf-8"))
        defined = {"sensor." + slug(s["name"]) for block in pkg["template"] for s in block["sensor"]}
        # Aus der eingelesenen Struktur, damit Kommentare der Datei nicht mitzählen
        values = " ".join(str(v) for node in walk(self.view) for v in node.values() if isinstance(v, str))
        used = set(re.findall(r"\b(?:sensor|binary_sensor|switch|number)\.\w+", values))
        self.assertGreaterEqual(len(used), 8)
        self.assertEqual(sorted(used - defined - {PV, NETZ, STAEBE} - GERAETE), [])

    def test_leftover_sensors_without_values_are_gone(self):
        self.assertNotIn("sensor.heizstab_1_temperatur", self.text)
        self.assertNotIn("sensor.heizstab_2_temperatur", self.text)

    def test_one_graph_for_the_meter_and_one_for_the_heating_rods(self):
        meter, rods = self.of_type("history-graph")
        self.assertEqual([e["entity"] for e in meter["entities"]], [PV, NETZ])
        self.assertEqual({e["entity"] for e in rods["entities"]}, GERAETE)

    def test_graph_lines_have_short_names(self):
        # Ohne Namen zeigt die Legende den langen Gerätenamen und schneidet ihn ab
        for graph in self.of_type("history-graph"):
            for entity in graph["entities"]:
                self.assertTrue(entity.get("name"), entity["entity"])
                self.assertLessEqual(len(entity["name"]), 22, entity["name"])

    def test_graphs_use_the_full_width_of_their_section(self):
        for graph in self.of_type("history-graph"):
            self.assertEqual(graph.get("grid_options", {}).get("columns"), "full")

    def test_notes_are_flowing_paragraphs_without_a_pasted_card_header(self):
        notes = [card["content"] for card in self.of_type("markdown")]
        self.assertGreaterEqual(len(notes), 1)
        for text in notes:
            self.assertNotIn("type: markdown", text)
            self.assertNotIn("content:", text)
            self.assertNotIn("{{", text, "Werte stehen in Kacheln, nicht im Text")
            # HA bricht in Markdown-Karten an jedem einzelnen Zeilenumbruch um
            self.assertNotRegex(text.strip(), r"[^\n]\n[^\n]", text[:40])

    def test_note_explains_the_sign_of_the_grid_value_and_the_delay(self):
        notes = " ".join(card["content"] for card in self.of_type("markdown"))
        self.assertIn("Einspeisung", notes)
        self.assertRegex(notes, r"30 bis 60 Sekunden")


class OeffentlichesRepoTest(unittest.TestCase):
    def test_no_device_identifiers_in_the_public_repo(self):
        # Die Entity-IDs der Heizstäbe enthalten die Hardware-Adresse der Geräte
        for path in (PKG, VIEW, ROOT / "docs" / "strom-heizstaebe.md"):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?i)\b[0-9a-f]{2}(?:[_:-][0-9a-f]{2}){5}\b", path.name)


if __name__ == "__main__":
    unittest.main()
