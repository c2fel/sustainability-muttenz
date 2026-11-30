# Strom & Heizstäbe: erster Reiter im Dashboard „Jumut AG“

Der Reiter zeigt, was die PV-Anlage gerade liefert, was aus dem Netz kommt oder eingespeist
wird, und was die beiden Heizstäbe (Askoheat) tun.

* **Strom jetzt:** PV-Produktion, Netz, Eigenverbrauch, unsteuerbare Lasten.
* **Heizstab 1 / Heizstab 2:** Leistung und Temperatur.
* **Verlauf (10 Stunden):** ein Diagramm für PV und Netz, eines für die Heizstäbe (Leistung
  und Temperatur).

| Datei | Zweck |
|---|---|
| `homeassistant/packages/strom_heizstaebe.yaml` | zwei Rechen-Sensoren: Eigenverbrauch, unsteuerbare Lasten |
| `homeassistant/dashboards/strom_view.yaml` | der Reiter (nur Standardkarten) |
| `tests/test_strom_heizstaebe.py` | Tests für Rechnung und Reiter |

## Was vorhanden sein muss

Das Paket fragt selbst nichts ab. Es rechnet mit Sensoren, die an der Anlage schon bestehen:

| Sensor | Bedeutung |
|---|---|
| `sensor.smartme_pv_leistung` | PV-Produktion in W |
| `sensor.smartme_netz_leistung` | Netzleistung in W, negativ = Einspeisung |
| `sensor.askoheat_gesamte_heizlast` | Leistung beider Heizstäbe zusammen in W |
| `sensor.askoheat_<kennung>_heater_load` | Leistung eines Heizstabs in W |
| `sensor.askoheat_<kennung>_internal_temp_sensor` | Temperatur am Heizstab in °C |

Die Entity-IDs der Heizstäbe enthalten die Gerätekennung. Sie steht nicht im Repo: Im Reiter
stehen dafür die Platzhalter `HEIZSTAB1` und `HEIZSTAB2`.

## Definitionen

* **Eigenverbrauch** = PV-Produktion + Netz. Bei Einspeisung ist „Netz“ negativ, der
  Eigenverbrauch ist dann kleiner als die Produktion.
* **Unsteuerbare Lasten** = Eigenverbrauch − Leistung der Heizstäbe. Ein Heizstab ohne Wert
  zählt als ausgeschaltet.
* Beide Werte sind nicht verfügbar, solange PV- oder Netzwert fehlen.
* Zähler und Heizstäbe melden ihre Werte in unterschiedlichen Abständen. Nach einer Schaltung
  kann es 30 bis 60 Sekunden dauern, bis die Zahlen wieder zusammenpassen; die unsteuerbaren
  Lasten können in dieser Zeit kurz zu hoch oder negativ sein.
* Alle Leistungen stehen in Watt, wie die Quellen. So bleiben die Sensoren, mit denen die
  Automationen rechnen, unverändert.

## Installieren

1. Backup anlegen (`ha backups new --folders homeassistant`).
2. `homeassistant/packages/strom_heizstaebe.yaml` nach `/config/packages/` kopieren, dann
   `ha core check`.
3. Entwicklerwerkzeuge → YAML → „Template-Entitäten“ neu laden. Ein Neustart ist nicht nötig.
4. Im Reiter die Platzhalter durch die eigenen Gerätekennungen ersetzen:
   ```bash
   sed -e 's/HEIZSTAB1/<kennung 1>/g' -e 's/HEIZSTAB2/<kennung 2>/g' \
       homeassistant/dashboards/strom_view.yaml > /tmp/strom_view.yaml
   ```
5. Reiter einfügen, auf einem der beiden Wege:
   * **Ohne Neustart:** Dashboard → Stift → ⋮ → „Raw-Konfigurationseditor“, den Inhalt von
     `/tmp/strom_view.yaml` als Eintrag unter `views:` einfügen (an erster Stelle, wenn der
     Reiter die Startseite sein soll) und speichern.
   * **Mit Skript:** `python3 tools/ha_dashboard_view.py
     /config/.storage/lovelace.dashboard_heizung /tmp/strom_view.yaml`, danach
     `ha core restart`. Das Skript erkennt den Reiter am Pfad `strom` und ersetzt ihn an
     seiner Stelle; gibt es ihn noch nicht, hängt es ihn hinten an.

Rückbau: Paketdatei löschen, „Template-Entitäten“ neu laden, Reiter im Dashboard löschen.

## Noch offen

* **Ladestationen:** EVCC läuft, liefert aber keine Werte an Home Assistant. Der Reiter nennt
  sie deshalb nur als Ausblick.

## Testprotokoll

**28.11.2026, an der Anlage (Home Assistant 2026.11.0):**

* Der Reiter ersetzt die bisherige unbenannte erste Ansicht (eine Textkarte mit eingerechneten
  Werten und ein Diagramm mit acht Linien, zwei davon ohne Werte). Inhalt gleich, Darstellung
  neu. Sicherung vorher: `vor-strom-ansicht-2026-11-28`.
* Vorlagen des Pakets vor dem Einspielen von der Vorlagen-Engine der Anlage gerechnet: gleiches
  Ergebnis wie die Rechnung der bisherigen Karte (2276 W).
* `ha core check` ohne Fehler. Paket über „Template-Entitäten neu laden“ geladen, ohne
  Neustart: beide Sensoren liefern Werte, alle übrigen Entitäten unverändert, die gespeicherte
  Gaszähler-Ablesung blieb erhalten.
* Reiter über die Schnittstelle des Raw-Konfigurationseditors gespeichert, ohne Neustart; die
  Reiter „Gaskessel“ und „Gaszähler“ sind unverändert (verglichen).
* Im Browser geprüft: Reitername, acht Kacheln mit Werten, Hinweistext, beide Diagramme.
