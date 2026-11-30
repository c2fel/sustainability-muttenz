# PV-Vorhersage: Solcast aus EVCC neben dem gemessenen Ertrag

Der Reiter „PV-Vorhersage“ im Dashboard „Jumut AG“ zeigt, was die PV-Anlage laut Vorhersage
liefern sollte und was sie tatsächlich liefert.

| Datei | Zweck |
|---|---|
| `homeassistant/packages/pv_vorhersage.yaml` | Sensoren: Vorhersage aus EVCC, Ertragszähler, Tagesvergleich |
| `homeassistant/dashboards/pv_view.yaml` | der Reiter (nur Standardkarten) |
| `tests/test_pv_vorhersage.py` | Tests für Rechnung und Reiter |

## Woher die Werte kommen

* **Vorhersage:** EVCC holt sie bei Solcast. Home Assistant liest sie aus dem Zustand von
  EVCC auf demselben Gerät (`http://localhost:7070/api/state`, alle 5 Minuten, ohne
  Anmeldung). Solcast selbst wird von Home Assistant nie abgefragt; das Tageskontingent
  bleibt bei EVCC.
* **Ertrag:** vom bestehenden Zähler (`sensor.smartme_pv_leistung`,
  `sensor.smartme_pv_energie`). Der Zählerstand läuft mit der Produktion ins Negative; das
  Paket spiegelt ihn zu einem aufsteigenden Ertragszähler.

## Sensoren

| Sensor | Bedeutung |
|---|---|
| PV Vorhersage heute / morgen / übermorgen | Tagesertrag laut Vorhersage in kWh |
| PV Vorhersage Leistung | Vorhersage für die laufende Viertelstunde in W |
| PV Vorhersage Faktor EVCC | Verhältnis von Ertrag zu Vorhersage, wie EVCC es aus den letzten Tagen schätzt (100 % = trifft zu) |
| PV Ertrag Zähler | gespiegelter Zählerstand in kWh (für die Statistik „Ertrag pro Tag“) |
| PV Zähler Tagesbeginn | Zählerstand um Mitternacht |
| PV Ertrag heute | Ertrag seit Mitternacht in kWh |
| PV Tagesvorhersage | Vorhersage für heute, festgehalten um 00:10 Uhr |
| PV Ertrag gegenüber Vorhersage | Ertrag des Tages in Prozent der Tagesvorhersage, berechnet um 23:58 Uhr |

EVCC passt „Vorhersage heute“ im Lauf des Tages an. Für den Vergleich zählt deshalb die
**Tagesvorhersage** vom Tagesbeginn: Sie ändert sich bis Mitternacht nicht mehr.

## Der Reiter

* **Heute (Energie):** Vorhersage und bisheriger Ertrag in kWh.
* **Jetzt (Leistung):** Vorhersage und Messung in W.
* **Nächste Tage:** morgen und übermorgen.
* **Treffsicherheit:** Tagesvorhersage, Ergebnis des letzten Tages, Faktor laut EVCC.
* **Leistung in den letzten drei Tagen:** Vorhersage und Messung als Kurven im selben
  Diagramm.
* **Ertrag pro Tag gegenüber der Tagesvorhersage:** Balken über 14 Tage.
* **Ertrag in Prozent der Tagesvorhersage:** ein Balken pro Tag über 30 Tage.

Die Diagramme füllen sich ab dem Einrichten; vergangene Vorhersagen liefert EVCC nicht
nach.

## Installieren

1. Backup anlegen.
2. `homeassistant/packages/pv_vorhersage.yaml` nach `/config/packages/` kopieren, dann
   `ha core check`.
3. Entwicklerwerkzeuge → YAML → „REST-Entitäten“ und „Template-Entitäten“ neu laden. Ein
   Neustart ist nicht nötig.
4. Reiter einfügen: Dashboard → Stift → ⋮ → „Raw-Konfigurationseditor“, den Inhalt von
   `homeassistant/dashboards/pv_view.yaml` als Eintrag unter `views:` einfügen.

Voraussetzung: EVCC läuft auf demselben Gerät auf Port 7070 und hat eine Solar-Vorhersage
eingerichtet. Läuft EVCC anderswo, die Adresse im Paket anpassen.

Rückbau: Reiter löschen, Paketdatei löschen, beide Arten von Entitäten neu laden.

## Testprotokoll

**30.11.2026, an der Anlage (Home Assistant 2026.11.0):**

* Vorlagen des Pakets vor dem Einspielen von der Vorlagen-Engine der Anlage mit dem
  echten Zustand von EVCC gerechnet: Vorhersage heute 94.0 kWh, morgen 31.9 kWh,
  übermorgen 152.6 kWh, Faktor laut EVCC 36.1 %.
* Zum Vergleich: Am 29.11.2026 lieferte die Anlage laut Zähler 57.3 kWh.
* Sicherung vorher: `vor-zonen-und-pv-2026-11-30`. `ha core check` ohne Fehler; Paket über
  „REST-Entitäten“ und „Template-Entitäten“ neu laden geladen, ohne Neustart. Zehn neue
  Sensoren mit Werten; die übrigen Sensoren der Anlage liefen weiter, die gespeicherte
  Gaszähler-Ablesung blieb erhalten. Kein Eintrag im Protokoll von Home Assistant.
* Tagesbeginn und Tagesvorhersage waren nach dem ersten Laden leer, weil sich ihre Quelle
  nicht mehr änderte. Seither füllen die Auslöser „Start“ und „neu geladen“ einen leeren
  Wert sofort (eingerichtet um 03:20 Uhr, vor Sonnenaufgang: Der Ertrag des ersten Tages
  ist vollständig).
* Reiter als zweiter Reiter eingefügt, die übrigen Reiter unverändert (verglichen). Im
  Browser geprüft: alle Kacheln mit Werten, die gemessene Leistung der letzten drei Tage im
  Diagramm. Nach dem ersten Stundenlauf der Statistik (04:00 Uhr) zeigt das Balkendiagramm
  Ertrag und Tagesvorhersage nebeneinander; je Tag stehen die beiden Balken links und rechts
  der Datumsmarke. „Ertrag in Prozent“ füllt sich ab dem ersten Tagesabschluss (23:58 Uhr).
