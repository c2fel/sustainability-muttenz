import copy
import importlib.util
import json
import re
import tempfile
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ha_dashboard_view", ROOT / "tools" / "ha_dashboard_view.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

BESTEHEND = {"type": "sections", "sections": [{"cards": [{"type": "heading", "heading": "Alt"}]}]}
GASKESSEL = {"title": "Gaskessel", "path": "gaskessel", "type": "sections", "sections": []}


def storage(views):
    return {"version": 1, "minor_version": 1, "key": "lovelace.dashboard_heizung",
            "data": {"config": {"views": views}}}


class MergeViewTest(unittest.TestCase):
    def test_new_view_is_appended_and_existing_views_stay_untouched(self):
        config = {"views": [copy.deepcopy(BESTEHEND)]}
        result = tool.merge_view(config, GASKESSEL)
        self.assertEqual(result["views"], [BESTEHEND, GASKESSEL])
        self.assertEqual(config["views"], [BESTEHEND])  # Eingabe bleibt unverändert

    def test_view_with_same_path_is_replaced_in_place(self):
        alt = dict(GASKESSEL, sections=[{"cards": []}])
        config = {"views": [BESTEHEND, alt, {"path": "andere"}]}
        result = tool.merge_view(config, GASKESSEL)
        self.assertEqual(result["views"], [BESTEHEND, GASKESSEL, {"path": "andere"}])

    def test_view_without_path_is_rejected(self):
        with self.assertRaises(ValueError):
            tool.merge_view({"views": []}, {"title": "ohne Pfad"})


class UpdateStorageTest(unittest.TestCase):
    def test_storage_file_keeps_its_envelope_and_gains_the_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lovelace.dashboard_heizung"
            path.write_text(json.dumps(storage([BESTEHEND])), encoding="utf-8")
            changed = tool.update_storage(path, GASKESSEL)
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(changed)
        self.assertEqual(data["key"], "lovelace.dashboard_heizung")
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["data"]["config"]["views"], [BESTEHEND, GASKESSEL])

    def test_second_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lovelace.dashboard_heizung"
            path.write_text(json.dumps(storage([BESTEHEND])), encoding="utf-8")
            tool.update_storage(path, GASKESSEL)
            first = path.read_text(encoding="utf-8")
            self.assertFalse(tool.update_storage(path, GASKESSEL))
            self.assertEqual(path.read_text(encoding="utf-8"), first)

    def test_file_that_is_not_a_dashboard_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "core.config"
            path.write_text(json.dumps({"version": 1, "key": "core.config", "data": {}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                tool.update_storage(path, GASKESSEL)


def slug(name: str) -> str:
    """Näherung an die Entity-ID, die Home Assistant aus einem Namen bildet."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


class GaskesselViewTest(unittest.TestCase):
    """Der Reiter darf nur Entities zeigen, die das Paket auch anlegt."""

    def setUp(self):
        self.view = (ROOT / "homeassistant" / "dashboards" / "gaskessel_view.yaml").read_text(encoding="utf-8")
        self.pkg = (ROOT / "homeassistant" / "packages" / "hoval_tte.yaml").read_text(encoding="utf-8")

    def test_it_is_one_view_named_gaskessel(self):
        self.assertRegex(self.view, r"(?m)^title: Gaskessel$")
        self.assertRegex(self.view, r"(?m)^path: gaskessel$")
        self.assertNotRegex(self.view, r"(?m)^views:")

    def test_tab_is_labelled_with_its_name(self):
        # Mit einem Icon zeigt Home Assistant im Reiter nur das Icon statt "Gaskessel"
        self.assertNotRegex(self.view, r"(?m)^icon:")

    def test_all_entities_are_defined_by_the_package(self):
        defined = {slug(n) for n in re.findall(r"(?m)^\s+(?:- )?name: \"?([^\"#\n]+?)\"?\s*$", self.pkg)}
        defined |= set(re.findall(r"(?m)^  (hoval_\w+):\s*$", self.pkg))  # input_number, counter, Zähler
        used = set(re.findall(r"\b(?:sensor|binary_sensor|input_number|counter)\.(\w+)", self.view))
        self.assertGreater(len(used), 30)
        self.assertEqual(sorted(used - defined), [])

    def test_year_estimate_in_kwh_is_shown(self):
        self.assertIn("sensor.hoval_gas_jahr_gesamt", self.view)
        self.assertIn("input_number.hoval_gas_jahr_startwert_kwh", self.view)

    def test_both_heating_circuits_are_shown(self):
        for entity in ("sensor.hoval_vorlauf_hk1", "sensor.hoval_vorlauf_hk2",
                       "sensor.hoval_vorlauf_soll_hk1", "sensor.hoval_vorlauf_soll_hk2",
                       "sensor.hoval_status_hk1", "sensor.hoval_status_hk2"):
            self.assertIn(entity, self.view)


if __name__ == "__main__":
    unittest.main()
