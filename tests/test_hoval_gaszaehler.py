"""Gaszähler-Ablesungen in Home Assistant: Paket hoval_gaszaehler.yaml und Reiter "Gaszähler".

Die Rechenlogik steckt in Jinja-Vorlagen des Pakets. Die Tests laden die Vorlagen aus der
YAML-Datei und rechnen sie mit einer kleinen Nachbildung der HA-Vorlagenumgebung durch.
Ohne PyYAML/Jinja2 (z.B. im Ladestatistik-Add-on) werden sie übersprungen.
"""
import ast
import datetime as dt
import re
import unicodedata
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    import jinja2
    import yaml
except ImportError:  # pragma: no cover
    jinja2 = yaml = None

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "homeassistant" / "packages" / "hoval_gaszaehler.yaml"
KESSEL = ROOT / "homeassistant" / "packages" / "hoval_tte.yaml"
VIEW = ROOT / "homeassistant" / "dashboards" / "gaszaehler_view.yaml"

TZ = ZoneInfo("Europe/Zurich")
JETZT = dt.datetime(2026, 12, 12, 10, 0, tzinfo=TZ).timestamp()
TAG = 86400
_FEHLT = object()

A = {"ts": int(JETZT) - 14 * TAG, "m3": 1000.0, "kwh_s": 500.0, "p100": 22.16}
B = {"ts": int(JETZT), "m3": 1100.0, "kwh_s": 1400.0, "p100": 22.16}
EINSTELLUNGEN = {
    "input_number.hoval_brennwert_kwh_m3": "10.5",
    "input_number.hoval_nennwaermebelastung_kw": "20.0",
    "input_number.hoval_hs_hi_faktor": "1.108",
    "input_number.hoval_kalibrierfaktor": "1.0",
}


def _float(value, default=_FEHLT):
    try:
        return float(value)
    except (TypeError, ValueError):
        if default is _FEHLT:
            raise
        return default


def _int(value, default=_FEHLT):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        if default is _FEHLT:
            raise
        return default


def _round(value, precision=0, method="common", default=_FEHLT):
    try:
        result = round(float(value), precision)
    except (TypeError, ValueError):
        if default is _FEHLT:
            raise
        return default
    return int(result) if precision == 0 else result


def _as_timestamp(value, default=_FEHLT):
    if isinstance(value, dt.datetime):
        return value.timestamp()
    try:
        return dt.datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        if default is _FEHLT:
            raise
        return default


class HA:
    """Nachbildung der Vorlagenumgebung von Home Assistant, soweit das Paket sie nutzt."""

    def __init__(self, states=None, attributes=None, now=JETZT):
        self.states = dict(states or {})
        self.attributes = dict(attributes or {})
        self.now = now
        self.env = jinja2.Environment(extensions=["jinja2.ext.loopcontrols", "jinja2.ext.do"])
        self.env.globals.update(
            states=lambda entity: self.states.get(entity, "unknown"),
            state_attr=lambda entity, name: self.attributes.get(entity, {}).get(name),
            has_value=lambda entity: self.states.get(entity, "unknown") not in ("unknown", "unavailable"),
            now=lambda: dt.datetime.fromtimestamp(self.now, TZ),
            as_timestamp=_as_timestamp,
        )
        self.env.filters.update(
            float=_float, int=_int, round=_round,
            timestamp_custom=lambda v, fmt, local=True, default=None:
                dt.datetime.fromtimestamp(float(v), TZ).strftime(fmt),
            timestamp_local=lambda v, default=None: dt.datetime.fromtimestamp(float(v), TZ).isoformat(),
        )

    def text(self, template, **variables):
        return self.env.from_string(template).render(**variables).strip()

    def render(self, template, **variables):
        """Wie HA: das Ergebnis wird nach Möglichkeit als Python-Wert gelesen."""
        text = self.text(template, **variables)
        try:
            return ast.literal_eval(text)
        except (ValueError, SyntaxError):
            return text


def slug(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def walk(node):
    """Alle Dicts einer verschachtelten YAML-Struktur."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


@unittest.skipUnless(jinja2 and yaml, "PyYAML und Jinja2 werden für diese Tests benötigt")
class PaketTest(unittest.TestCase):
    def setUp(self):
        self.text = PKG.read_text(encoding="utf-8")
        self.pkg = yaml.safe_load(self.text)

    # -- Hilfen ---------------------------------------------------------------
    def sensor(self, unique_id):
        for block in self.pkg["template"]:
            for sensor in block.get("sensor", []):
                if sensor.get("unique_id") == unique_id:
                    return sensor
        self.fail(f"Sensor {unique_id} fehlt im Paket")

    def variable(self, script, name):
        for node in walk(self.pkg["script"][script]["sequence"]):
            if name in node.get("variables", {}):
                return node["variables"][name]
        self.fail(f"Variable {name} fehlt im Skript {script}")

    def zeilen(self, ablesungen, **states):
        ha = HA(states={**EINSTELLUNGEN, **states},
                attributes={"sensor.hoval_ablesungen_gas": {"ablesungen": ablesungen}})
        return ha.render(self.sensor("hoval_ablesung_vergleich")["attributes"]["zeilen"])


class RahmenTest(PaketTest):
    def test_no_additional_modbus_requests(self):
        self.assertNotIn("modbus", self.pkg)
        self.assertNotRegex(self.text, r"(action|service):\s*modbus\.")

    def test_inputs_survive_restart(self):
        self.assertNotRegex(self.text, r"(?m)^\s+initial:")

    def test_reading_time_has_date_and_time(self):
        zeit = self.pkg["input_datetime"]["hoval_zaehler_ablesezeit"]
        self.assertTrue(zeit["has_date"] and zeit["has_time"])

    def test_meter_reading_is_entered_in_cubic_metres(self):
        stand = self.pkg["input_number"]["hoval_zaehler_stand_m3"]
        self.assertEqual(stand["unit_of_measurement"], "m³")
        self.assertLessEqual(stand["step"], 0.01)
        self.assertGreaterEqual(stand["max"], 999999)

    def test_script_and_sensor_use_the_same_event(self):
        events = {node["event"] for node in walk(self.pkg["script"]) if "event" in node}
        triggers = {t["event_type"] for block in self.pkg["template"] for t in block.get("triggers", [])}
        self.assertEqual(len(events), 1)
        self.assertEqual(events, triggers)

    def test_calibration_factor_covers_a_wrong_nameplate_placeholder(self):
        kessel = KESSEL.read_text(encoding="utf-8")
        block = re.search(r"(?m)^  hoval_kalibrierfaktor:\n(?:    .*\n)+", kessel).group(0)
        self.assertRegex(block, r"min: 0\.1\b")
        self.assertRegex(block, r"max: 10\b")


class AblesungenSensorTest(PaketTest):
    """Der Sensor hält die Liste der Ablesungen; er ändert sich nur durch Ereignisse."""

    def fire(self, alt, **data):
        sensor = self.pkg["template"][0]["sensor"][0]
        this = {"state": str(len(alt)), "attributes": {"ablesungen": alt}} if alt is not None \
            else {"state": "unknown", "attributes": {}}
        ha = HA()
        kwargs = {"this": this, "trigger": {"event": {"data": data}}}
        return (ha.render(sensor["state"], **kwargs),
                ha.render(sensor["attributes"]["ablesungen"], **kwargs))

    def test_first_reading_starts_the_list(self):
        state, liste = self.fire(None, aktion="neu", **A)
        self.assertEqual(liste, [A])
        self.assertEqual(state, 1)

    def test_new_reading_is_appended(self):
        state, liste = self.fire([A], aktion="neu", **B)
        self.assertEqual(liste, [A, B])
        self.assertEqual(state, 2)

    def test_reading_without_estimate_is_kept_with_none(self):
        _, liste = self.fire([], aktion="neu", ts=A["ts"], m3=1000, kwh_s=None, p100=22.16)
        self.assertEqual(liste, [dict(A, kwh_s=None)])

    def test_delete_removes_only_the_last_reading(self):
        state, liste = self.fire([A, B], aktion="loeschen")
        self.assertEqual(liste, [A])
        self.assertEqual(state, 1)

    def test_delete_on_empty_list_keeps_it_empty(self):
        state, liste = self.fire([], aktion="loeschen")
        self.assertEqual(liste, [])
        self.assertEqual(state, 0)

    def test_unknown_action_changes_nothing(self):
        state, liste = self.fire([A], aktion="irgendwas")
        self.assertEqual(liste, [A])
        self.assertEqual(state, 1)

    def test_list_is_capped_and_drops_the_oldest(self):
        alt = [dict(A, ts=A["ts"] - (200 - i) * TAG, m3=float(i)) for i in range(120)]
        state, liste = self.fire(alt, aktion="neu", **B)
        self.assertEqual(len(liste), 120)
        self.assertEqual(liste[0], alt[1])
        self.assertEqual(liste[-1], B)
        self.assertEqual(state, 120)


class VergleichTest(PaketTest):
    """Zähler gegen Schätzung, je Zeitraum zwischen zwei Ablesungen."""

    def test_single_reading_gives_no_comparison(self):
        self.assertEqual(self.zeilen([A]), [])
        self.assertEqual(self.zeilen([]), [])

    def test_consumption_deviation_and_factor(self):
        (zeile,) = self.zeilen([A, B])
        self.assertEqual(zeile["von"], A["ts"])
        self.assertEqual(zeile["bis"], B["ts"])
        self.assertEqual(zeile["tage"], 14.0)
        self.assertEqual(zeile["stand"], 1100.0)
        self.assertEqual(zeile["m3"], 100.0)
        self.assertEqual(zeile["kwh_zaehler"], 1050)      # 100 m³ × 10.5 kWh/m³
        self.assertEqual(zeile["kwh_schaetzung"], 900)    # 1400 − 500
        self.assertEqual(zeile["abweichung"], -14.3)      # Schätzung 14.3 % zu tief
        self.assertEqual(zeile["faktor"], 1.167)          # 1.0 × 1050 / 900

    def test_factor_follows_a_nameplate_value_corrected_later(self):
        # Ablesung mit 20 kW Platzhalter erfasst, danach 40 kW vom Typenschild eingetragen
        (zeile,) = self.zeilen([A, B], **{"input_number.hoval_nennwaermebelastung_kw": "40.0"})
        self.assertEqual(zeile["faktor"], 0.583)

    def test_factor_builds_on_the_factor_valid_in_that_period(self):
        (zeile,) = self.zeilen([A, dict(B, p100=22.16 * 1.5)],
                               **{"input_number.hoval_kalibrierfaktor": "1.5"})
        self.assertEqual(zeile["faktor"], 1.75)           # 1.5 × 1050 / 900

    def test_reading_from_before_recording_has_consumption_but_no_comparison(self):
        (zeile,) = self.zeilen([dict(A, kwh_s=None), B])
        self.assertEqual(zeile["kwh_zaehler"], 1050)
        self.assertIsNone(zeile["kwh_schaetzung"])
        self.assertIsNone(zeile["abweichung"])
        self.assertIsNone(zeile["faktor"])

    def test_no_division_by_zero(self):
        (ohne_verbrauch,) = self.zeilen([A, dict(B, m3=1000.0)])
        self.assertEqual(ohne_verbrauch["kwh_zaehler"], 0)
        self.assertIsNone(ohne_verbrauch["abweichung"])
        self.assertIsNone(ohne_verbrauch["faktor"])
        (ohne_schaetzung,) = self.zeilen([A, dict(B, kwh_s=500.0)])
        self.assertEqual(ohne_schaetzung["abweichung"], -100.0)
        self.assertIsNone(ohne_schaetzung["faktor"])

    def test_factor_stays_within_the_range_of_the_input(self):
        (hoch,) = self.zeilen([A, dict(B, kwh_s=501.0)])
        (tief,) = self.zeilen([A, dict(B, kwh_s=500000.0)])
        self.assertEqual(hoch["faktor"], 10)
        self.assertEqual(tief["faktor"], 0.1)

    def test_each_period_is_compared_on_its_own(self):
        c = {"ts": B["ts"] + 7 * TAG, "m3": 1150.0, "kwh_s": 1925.0, "p100": 22.16}
        erste, zweite = self.zeilen([A, B, c])
        self.assertEqual(erste["faktor"], 1.167)
        self.assertEqual((zweite["m3"], zweite["kwh_zaehler"], zweite["kwh_schaetzung"]), (50.0, 525, 525))
        self.assertEqual(zweite["abweichung"], 0.0)
        self.assertEqual(zweite["faktor"], 1.0)

    def test_only_the_latest_periods_are_kept(self):
        viele = [dict(A, ts=A["ts"] + i * TAG, m3=1000.0 + i, kwh_s=500.0 + 10 * i) for i in range(40)]
        zeilen = self.zeilen(viele)
        self.assertEqual(len(zeilen), 24)
        self.assertEqual(zeilen[-1]["bis"], viele[-1]["ts"])

    def test_tiles_show_the_latest_period(self):
        attributes = {"sensor.hoval_ablesung_vergleich": {"zeilen": self.zeilen([A, B])}}
        ha = HA(attributes=attributes)
        abweichung = self.sensor("hoval_ablesung_abweichung")
        vorschlag = self.sensor("hoval_ablesung_faktor_vorschlag")
        self.assertEqual(ha.render(abweichung["state"]), -14.3)
        self.assertEqual(ha.render(vorschlag["state"]), 1.167)
        self.assertIs(ha.render(abweichung["availability"]), True)
        self.assertIs(ha.render(vorschlag["availability"]), True)

    def test_tiles_are_unavailable_without_a_comparison(self):
        for zeilen in (None, [], self.zeilen([dict(A, kwh_s=None), B])):
            ha = HA(attributes={"sensor.hoval_ablesung_vergleich": {"zeilen": zeilen}})
            for uid in ("hoval_ablesung_abweichung", "hoval_ablesung_faktor_vorschlag"):
                self.assertIs(ha.render(self.sensor(uid)["availability"]), False, (uid, zeilen))


class EintragenTest(PaketTest):
    """Skript "Ablesung eintragen": Eingabe prüfen, Schätzung zum Ablesezeitpunkt holen."""

    def fehler(self, ts, stand, liste):
        return HA().render(self.variable("hoval_ablesung_eintragen", "fehler"),
                           ts=ts, stand=stand, liste=liste)

    def test_plausible_reading_is_accepted(self):
        self.assertEqual(self.fehler(int(JETZT), 1100.0, [A]), "")
        self.assertEqual(self.fehler(int(JETZT), 1000.0, [A]), "", "gleicher Stand ist erlaubt")
        self.assertEqual(self.fehler(int(JETZT) - 3 * TAG, 5.0, []), "", "erste Ablesung, rückdatiert")

    def test_missing_reading_is_rejected(self):
        self.assertIn("Zählerstand", self.fehler(int(JETZT), 0.0, [A]))

    def test_missing_time_is_rejected(self):
        self.assertIn("Ablesezeit", self.fehler(0, 1100.0, []))

    def test_time_in_the_future_is_rejected(self):
        self.assertIn("Zukunft", self.fehler(int(JETZT) + 3600, 1100.0, [A]))

    def test_time_not_after_the_last_reading_is_rejected(self):
        self.assertIn("letzten Ablesung", self.fehler(A["ts"], 1100.0, [A]))
        self.assertIn("letzten Ablesung", self.fehler(A["ts"] - 60, 1100.0, [A]))

    def test_reading_below_the_last_one_is_rejected(self):
        meldung = self.fehler(int(JETZT), 999.5, [A])
        self.assertIn("kleiner", meldung)
        self.assertIn("1000.0", meldung)

    # -- Schätzung zum Ablesezeitpunkt ----------------------------------------
    def schaetzung(self, ts, buckets, aktuell="1400.0", now=JETZT):
        def iso(t):
            return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()
        rows = [{"start": iso(end - 300), "end": iso(end), "state": state} for end, state in buckets]
        statistik = {"statistics": {"sensor.hoval_gasverbrauch": rows} if rows else {}}
        ha = HA(states={"sensor.hoval_gasverbrauch": aktuell}, now=now)
        return ha.render(self.variable("hoval_ablesung_eintragen", "schaetzung"), ts=ts, statistik=statistik)

    def test_estimate_is_interpolated_between_two_statistics_values(self):
        t = int(JETZT) - 2 * TAG
        self.assertEqual(self.schaetzung(t + 120, [(t - 300, 990.0), (t, 1000.0), (t + 300, 1010.0), (t + 600, 1020.0)]),
                         1004.0)

    def test_estimate_at_a_statistics_boundary_is_that_value(self):
        t = int(JETZT) - 2 * TAG
        self.assertEqual(self.schaetzung(t, [(t - 300, 990.0), (t, 1000.0), (t + 300, 1010.0)]), 1000.0)

    def test_reading_taken_just_now_uses_the_live_value(self):
        t = int(JETZT)
        self.assertEqual(self.schaetzung(t, [(t - 600, 1390.0), (t - 300, 1395.0)]), 1400.0)

    def test_recent_reading_is_interpolated_up_to_the_live_value(self):
        t = int(JETZT)
        self.assertEqual(self.schaetzung(t - 150, [(t - 600, 1390.0), (t - 300, 1396.0)]), 1398.0)

    def test_no_estimate_before_recording_started(self):
        t = int(JETZT) - 30 * TAG
        self.assertIsNone(self.schaetzung(t, []))
        self.assertIsNone(self.schaetzung(t, [(t + 300, 10.0), (t + 600, 12.0)]))

    def test_no_estimate_when_the_live_value_is_missing(self):
        t = int(JETZT)
        self.assertIsNone(self.schaetzung(t, [(t - 300, 1395.0)], aktuell="unavailable"))

    def test_statistics_are_requested_for_the_gas_estimate_only(self):
        (call,) = [n for n in walk(self.pkg["script"]["hoval_ablesung_eintragen"]["sequence"])
                   if n.get("action") == "recorder.get_statistics"]
        self.assertEqual(call["data"]["statistic_ids"], ["sensor.hoval_gasverbrauch"])
        self.assertEqual(call["data"]["types"], ["state"])
        self.assertEqual(call["response_variable"], "statistik")
        ha = HA()
        neu = ha.render(call["data"]["period"], ts=int(JETZT) - 3600)
        alt = ha.render(call["data"]["period"], ts=int(JETZT) - 30 * TAG)
        self.assertEqual((neu, alt), ("5minute", "hour"))

    def test_event_carries_reading_estimate_and_the_scale_in_effect(self):
        (event,) = [n for n in walk(self.pkg["script"]["hoval_ablesung_eintragen"]["sequence"]) if "event" in n]
        ha = HA(states=dict(EINSTELLUNGEN, **{"input_number.hoval_kalibrierfaktor": "1.5"}))
        data = {k: ha.render(v, ts=B["ts"], stand=1100.0, schaetzung=1400.0) if isinstance(v, str) else v
                for k, v in event["event_data"].items()}
        self.assertEqual(data, {"aktion": "neu", "ts": B["ts"], "m3": 1100.0, "kwh_s": 1400.0, "p100": 33.24})
        ohne = ha.render(event["event_data"]["kwh_s"], ts=B["ts"], stand=1100.0, schaetzung=None)
        self.assertIsNone(ohne)

    def test_rejected_input_stops_before_anything_is_stored(self):
        sequence = self.pkg["script"]["hoval_ablesung_eintragen"]["sequence"]
        keys = [next(k for k in ("variables", "if", "action", "event") if k in step) for step in sequence]
        self.assertLess(keys.index("if"), keys.index("event"))
        pruefung = sequence[keys.index("if")]
        self.assertTrue(any("stop" in step for step in pruefung["then"]))
        self.assertTrue(any(step.get("action") == "persistent_notification.create" for step in pruefung["then"]))


class WeitereSkripteTest(PaketTest):
    def test_now_button_sets_the_reading_time_to_the_current_minute(self):
        (step,) = self.pkg["script"]["hoval_ablesung_zeit_jetzt"]["sequence"]
        self.assertEqual(step["action"], "input_datetime.set_datetime")
        self.assertEqual(step["target"]["entity_id"], "input_datetime.hoval_zaehler_ablesezeit")
        self.assertEqual(HA().render(step["data"]["datetime"]), "2026-12-12 10:00:00")

    def test_delete_fires_the_delete_event(self):
        (step,) = self.pkg["script"]["hoval_ablesung_loeschen"]["sequence"]
        self.assertEqual(step["event_data"], {"aktion": "loeschen"})

    def test_apply_sets_the_calibration_factor_to_the_proposal_only_if_there_is_one(self):
        bedingung, setzen = self.pkg["script"]["hoval_ablesung_faktor_uebernehmen"]["sequence"]
        self.assertEqual(setzen["action"], "input_number.set_value")
        self.assertEqual(setzen["target"]["entity_id"], "input_number.hoval_kalibrierfaktor")
        mit = HA(states={"sensor.hoval_ablesung_faktor_vorschlag": "1.167"})
        ohne = HA(states={"sensor.hoval_ablesung_faktor_vorschlag": "unavailable"})
        self.assertEqual(mit.render(setzen["data"]["value"]), 1.167)
        self.assertIs(mit.render(bedingung["value_template"]), True)
        self.assertIs(ohne.render(bedingung["value_template"]), False)


@unittest.skipUnless(jinja2 and yaml, "PyYAML und Jinja2 werden für diese Tests benötigt")
class GaszaehlerViewTest(unittest.TestCase):
    def setUp(self):
        self.text = VIEW.read_text(encoding="utf-8")
        self.view = yaml.safe_load(self.text)
        self.pkg_text = PKG.read_text(encoding="utf-8")
        self.pkg = yaml.safe_load(self.pkg_text)

    def test_it_is_one_view_named_gaszaehler_labelled_with_its_name(self):
        self.assertEqual(self.view["title"], "Gaszähler")
        self.assertEqual(self.view["path"], "gaszaehler")
        self.assertNotIn("views", self.view)
        self.assertNotIn("icon", self.view)   # mit Icon zeigt HA im Reiter nur das Icon

    def test_all_entities_and_scripts_exist(self):
        defined = set()
        for text in (self.pkg_text, KESSEL.read_text(encoding="utf-8")):
            defined |= {slug(n) for n in re.findall(r"(?m)^\s+(?:- )?name: \"?([^\"#\n]+?)\"?\s*$", text)}
            defined |= set(re.findall(r"(?m)^  (hoval_\w+):\s*$", text))
        used = set(re.findall(r"\b(?:sensor|input_number|input_datetime|script)\.(\w+)", self.text))
        self.assertGreater(len(used), 8)
        self.assertEqual(sorted(used - defined), [])

    def test_form_has_time_reading_now_and_save(self):
        for needed in ("input_datetime.hoval_zaehler_ablesezeit", "input_number.hoval_zaehler_stand_m3",
                       "script.hoval_ablesung_zeit_jetzt", "script.hoval_ablesung_eintragen"):
            self.assertIn(needed, self.text)

    def test_delete_and_apply_ask_for_confirmation(self):
        actions = {n["perform_action"]: n for n in walk(self.view) if "perform_action" in n}
        for script in ("script.hoval_ablesung_loeschen", "script.hoval_ablesung_faktor_uebernehmen"):
            self.assertIn("confirmation", actions[script], script)
        self.assertNotIn("confirmation", actions["script.hoval_ablesung_eintragen"])

    def tabelle(self, ablesungen):
        sensor = next(s for b in self.pkg["template"] for s in b.get("sensor", [])
                      if s.get("unique_id") == "hoval_ablesung_vergleich")
        ha = HA(states=EINSTELLUNGEN, attributes={"sensor.hoval_ablesungen_gas": {"ablesungen": ablesungen}})
        ha.attributes["sensor.hoval_ablesung_vergleich"] = {"zeilen": ha.render(sensor["attributes"]["zeilen"])}
        (card,) = [n for n in walk(self.view) if n.get("type") == "markdown" and "zeilen" in n.get("content", "")]
        return ha.text(card["content"])

    def test_table_lists_periods_newest_first_as_one_markdown_table(self):
        c = {"ts": B["ts"] + 7 * TAG, "m3": 1150.0, "kwh_s": None, "p100": 22.16}
        lines = self.tabelle([A, B, c]).splitlines()
        table = [line for line in lines if line.startswith("|")]
        self.assertEqual(len(table), 4)                       # Kopf, Trennzeile, zwei Zeiträume
        self.assertEqual(lines[:4], table, "Tabellenzeilen müssen ohne Leerzeile aufeinander folgen")
        self.assertIn("19.12.2026", table[2])
        self.assertIn("–", table[2])                          # ohne Schätzung kein Vergleich
        self.assertIn("12.12.2026 10:00", table[3])
        for wert in ("1100", "100", "1050", "900", "-14.3", "1.167"):
            self.assertIn(wert, table[3])

    def test_table_uses_the_full_width_of_its_section(self):
        # Mit der Standardbreite (halbe Sektion) schneidet HA die Spalten Abweichung/Faktor ab
        (card,) = [n for n in walk(self.view) if n.get("type") == "markdown" and "zeilen" in n.get("content", "")]
        self.assertEqual(card.get("grid_options", {}).get("columns"), "full")

    def test_help_texts_are_flowing_paragraphs(self):
        # HA bricht in Markdown-Karten an jedem einzelnen Zeilenumbruch um
        texts = [n["content"] for n in walk(self.view) if n.get("type") == "markdown" and "{%" not in n["content"]]
        self.assertGreaterEqual(len(texts), 3)
        for text in texts:
            self.assertNotRegex(text.strip(), r"[^\n]\n[^\n]", text[:40])

    def test_table_explains_the_first_reading(self):
        self.assertIn("Noch keine Ablesung", self.tabelle([]))
        erste = self.tabelle([A])
        self.assertIn("1000", erste)
        self.assertIn("zweiten Ablesung", erste)


if __name__ == "__main__":
    unittest.main()
