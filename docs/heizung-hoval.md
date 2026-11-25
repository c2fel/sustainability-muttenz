# Heizung: Hoval TopTronic E Gateway (TTE-GW) in Home Assistant

**Stand:** vorbereitet und gegen ein simuliertes Gateway mit Home Assistant 2026.2 getestet,
**noch nicht an der echten Anlage**. Zuerst das Prüfskript laufen lassen (Schritt 2).

Was danach im Dashboard „Heizung“ sichtbar ist:

* **Jetzt:** Brenner an/aus, Modulation, Heizbetrieb vs. Warmwasserladung, Aussen-, Kessel-,
  Vorlauf- und Warmwassertemperatur, Status Heizkreis/Warmwasser im Klartext, Störung.
* **Lief die Heizung?** Heizbetrieb pro Tag in Stunden (0 = nein), Heiztage pro Monat,
  Heiztage im laufenden Jahr, Jahresvergleich (Archiv jeweils am 31.12.).
* **Gas (Schätzung):** pro Tag, Monat, Jahr in kWh und m³, Kosten, Gas pro Heizgradtag
  (witterungsbereinigt, über Jahre vergleichbar).
* **Kessel:** Betriebsstunden, Brennerstarts pro Tag, mittlere Laufzeit pro Start (Taktung),
  Fehlercode mit Benachrichtigung.

Es wird **nur gelesen** – keine Sollwerte, keine Betriebsarten, keine Schreibbefehle.

Dateien: [`homeassistant/packages/hoval_tte.yaml`](../homeassistant/packages/hoval_tte.yaml),
[`homeassistant/dashboards/heizung.yaml`](../homeassistant/dashboards/heizung.yaml),
[`tools/hoval_probe.py`](../tools/hoval_probe.py)

## 1. Gateway vorbereiten

* Modbus TCP am TTE-GW aktivieren (Bedienteil: *Service → TTE-GW → Modbus → Einstellungen*,
  Port 502), siehe Hoval-Anleitung „TopTronic E Gateway-Modul, Inbetriebnahme Modbus“.
  Gateway-Software ≥ V2.38 (dafür gilt die verwendete Datenpunktliste V2-11-12).
* Dem Gateway im Router eine **feste IP-Adresse** geben (DHCP-Reservierung).

## 2. Prüfen, was die Anlage liefert

Auf einem Rechner im Heimnetz (oder im HA-Terminal-Add-on), nur Python 3 nötig:

```bash
python3 tools/hoval_probe.py <IP-des-Gateways> --json hoval_probe.json
```

Das Skript liest 35 Messwerte und 13 Einstellungen **je einmal**, mit 1 s Pause dazwischen
(knapp 1 Minute), nur Lesebefehle
(Modbus-Funktion 03). Ergebnis pro Zeile: Wert oder „nicht vorhanden“ (Modbus-Exception 2).
Plausibilität prüfen: Aussentemperatur, Kesseltemperatur und Warmwasser sollten zu den
Anzeigen am Bedienteil passen.

Fehlt ein Datenpunkt, den das Paket verwendet, den Sensor im Paket entfernen bzw. ersetzen:

| fehlt | Folge / Ersatz |
|---|---|
| `19754` WW-Ladepumpe | keine Trennung Heizen/Warmwasser → `binary_sensor.hoval_heizbetrieb` = Brenner; im Sommer zählen Warmwasser-Tage als Heiztage |
| `18726` Modulation | `1528` Brennerflamme (0/1) für „Brenner an“; Gasschätzung dann mit fester Durchschnittsmodulation |
| `1573` Fehlercode | `27534` Sammelstörung oder `1534` Fehlercode Automat |
| `1507`/`1518` Zähler | Sensoren weglassen; Laufzeiten kommen weiterhin aus HA (history_stats) |

## 3. Paket in Home Assistant installieren

1. Datei `homeassistant/packages/hoval_tte.yaml` nach `/config/packages/hoval_tte.yaml`
   kopieren (HA OS: Add-on „File editor“, „Studio Code Server“ oder „Samba share“
   → `\\homeassistant\config`; oder im Terminal-Add-on):
   ```bash
   mkdir -p /config/packages /config/dashboards
   curl -fsSL -o /config/packages/hoval_tte.yaml \
     https://raw.githubusercontent.com/c2fel/sustainability-muttenz/main/homeassistant/packages/hoval_tte.yaml
   curl -fsSL -o /config/dashboards/heizung.yaml \
     https://raw.githubusercontent.com/c2fel/sustainability-muttenz/main/homeassistant/dashboards/heizung.yaml
   ```
2. In `/config/configuration.yaml` (falls noch nicht vorhanden):
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   lovelace:
     dashboards:
       dashboard-heizung:
         mode: yaml
         title: Heizung
         icon: mdi:radiator
         show_in_sidebar: true
         filename: dashboards/heizung.yaml
   ```
3. In `/config/secrets.yaml`: `hoval_tte_host: 192.168.21.xx` (IP des Gateways).
4. Entwicklerwerkzeuge → YAML → **Konfiguration prüfen** → Home Assistant **neu starten**.
5. Kontrolle: Entwicklerwerkzeuge → Zustände → `hoval` filtern; nach 1–5 Minuten sind alle
   Werte da (Zähler nach bis zu 15 Minuten).

Vor Schritt 1 eine HA-Sicherung anlegen (Einstellungen → System → Backups). Rückbau:
Paketdatei löschen, Neustart.

## 4. Einstellungen und Kalibrierung (Dashboard, Abschnitt „Einstellungen“)

| Einstellung | Wert |
|---|---|
| Nenn-Wärmebelastung | vom **Typenschild** des Kessels (kW, bezogen auf Hi), Vorgabe 20 kW ist nur ein Platzhalter |
| Kalibrierfaktor | siehe unten, Start 1.00 |
| Hs/Hi | 1.108 (Erdgas) |
| Brennwert | laut Gasrechnung, Vorgabe 11.2 kWh/m³ |
| Gaspreis | Rp./kWh laut Gasrechnung (0 = Kosten nicht anzeigen) |
| Heiztag ab | Mindest-Heizbetrieb pro Tag, Vorgabe 30 min |

**Kalibrierung mit dem Gaszähler:** Zählerstand notieren, nach 1–2 Wochen erneut ablesen.
Gemessene kWh (m³ × Brennwert) durch die geschätzten kWh im Dashboard für denselben Zeitraum
teilen → Kalibrierfaktor eintragen. Nach einem Monat wiederholen.

## Definitionen

* **Brenner an:** Modulation > 0 %.
* **Heizbetrieb:** Brenner an und Warmwasser-Ladepumpe aus (Brenner, der nur Warmwasser
  lädt, zählt nicht als Heizen).
* **Heiztag:** Tag mit Heizbetrieb ≥ Schwelle (Vorgabe 30 min), gezählt um 23:59.
* **Heizgradtage HGT 20/12** (SIA 381/3): an Tagen mit Tagesmittel < 12 °C wird
  20 °C − Tagesmittel addiert. Tagesmittel = 24-h-Mittel des Aussenfühlers um 23:59
  (Näherung; der Fühler am Gebäude kann von MeteoSchweiz abweichen).
* **Gasverbrauch (Schätzung):** Gasleistung ≈ Nenn-Wärmebelastung × Modulation × Hs/Hi ×
  Kalibrierfaktor, über die Zeit aufsummiert. Annahme: Modulation proportional zur
  Belastung. Ohne Kalibrierung ist eine Abweichung von ±20 % realistisch.
* **Gas pro Heizgradtag (kWh/Kd):** Jahresverbrauch ÷ Heizgradtage – vergleicht Jahre
  unabhängig vom Wetter (z.B. Wirkung einer neuen Heizkurve oder Dämmung).
* **Daten ab Inbetriebnahme:** Frühere Jahre lassen sich nicht rekonstruieren (die
  Betriebsstunden- und Startzähler des Kessels sind Lebensdauer-Summen).

## Modbus-Last

Das Gateway übersetzt jede Modbus-Anfrage auf den CAN-Bus der Heizung. Darum fragt das Paket
gestaffelt und wenig ab:

| Intervall | Datenpunkte | Anfragen/Minute |
|---|---|---:|
| 60 s | Modulation, Kessel-Ist, WW-Ladepumpe | 3 |
| 120 s | Vorlauf HK1, Warmwasser-Ist | 1 |
| 300 s | Aussen, Kessel-Soll, Vorlauf-Soll, WW-Soll, Status HK1, Status WW | 1.2 |
| 900 s | Betriebsstunden, Brennerstarts, Fehlercode | 0.2 |
| | **Total** | **≈ 5.4** |

Zusätzlich mindestens 500 ms Pause zwischen zwei Anfragen (`message_wait_milliseconds`),
eine einzige TCP-Verbindung, HA fragt nacheinander ab (nicht parallel). Gemessen im Test
gegen das simulierte Gateway: 5.9 Anfragen/Minute, kleinster Abstand 0.5 s, nur
Funktionscode 03. Bei Erweiterungen: keine Live-Werte schneller als 30 s, Zähler und
Sollwerte ≥ 5 min. Der Test `tests/test_hoval_probe.py` stellt sicher, dass das Paket nicht
schreibt und unter 8 Anfragen/Minute bleibt.

## Verwendete Register

Quelle: offizielle Hoval-Datenpunktliste „Modbus datapoints list“ V2-11-12,
[toptronice-gateway-modbus-datapoints_hybris_original.xlsx](https://cdn.hoval.com/toptronice-gateway-modbus-datapoints_hybris_original.xlsx),
Modul WEZ (Wärmeerzeuger-Basismodul), Unit 1. Holding-Register; 32-Bit-Werte als
High-Wort an der Adresse, Low-Wort an Adresse + 1.

| Register | Datenpunkt | Typ | Skalierung |
|---:|---|---|---|
| 1477 | AF1 Aussenfühler 1 | S16 | 0.1 °C |
| 18726 | Modulation | U8 | % |
| 18725 | Wärmeerzeuger-Ist | S16 | 0.1 °C |
| 18724 | Wärmeerzeuger-Soll | S16 | 1 °C |
| 19754 | SLP Warmwasser-Ladepumpe | U8 | 0 = aus |
| 1513 / 19562 | Vorlauf-Ist / Vorlauf-Soll Heizkreis 1 | S16 | 0.1 °C |
| 1500 / 1499 | Warmwasser-Ist SF / Warmwasser-Soll | S16 | 0.1 °C |
| 1501 | Status Heizkreisregelung HK1 (0 Abgeschaltet, 1 Normal, 2 Komfort, 3 Spar, 4 Frost, …) | U8 | Liste |
| 1504 | Status Warmwasserregelung (0 Abgeschaltet, 1 Normal Laden, …) | U8 | Liste |
| 1507–1508 | Betriebsstunden Wärmeerzeuger | U32 | h |
| 1518–1519 | Schaltzyklen Wärmeerzeuger (Brennerstarts) | U32 | – |
| 1573 | Aktiver Fehler 1, Fehlercode | U16 | 0 = kein Fehler |

Weitere Kandidaten (im Prüfskript enthalten, im Paket noch nicht aktiv): Abgastemperatur
`1526`, Rücklauf `18742`/`1535`, aktuelle Leistung Heizen `18731`, Wärmemenge Heizen `1505`,
Brennerflamme `1528`.

## Weitere Ideen

1. **Gaszähler direkt messen** (Impulsausgang/Reed-Kontakt am Gaszähler, z.B. mit ESPHome):
   echte statt geschätzte Werte und Einbindung ins HA-Energie-Dashboard.
2. **Brennwertnutzung:** Rücklauftemperatur < ca. 55 °C heisst, der Kessel kondensiert
   (effizienter). Anteil der Brennerzeit mit Rücklauf < 55 °C anzeigen (braucht `18742`).
3. **Heizkurven-Check:** Vorlauf gegen Aussentemperatur auftragen; zu hohe Vorlauftemperaturen
   zeigen Sparpotenzial.
4. **Taktung:** viele Starts mit kurzer Laufzeit (< 10 min) deuten auf einen zu gross
   eingestellten Kessel oder eine zu kleine Wärmeabnahme hin (Daten dafür sind schon da).
5. **Sommerbetrieb:** Gas an Tagen ohne Heizbetrieb = Warmwasser-Grundlast; zeigt, was die
   Warmwasserbereitung kostet.
6. **Störung aufs Handy:** die Benachrichtigung von „persistent_notification“ auf die
   HA-Companion-App umstellen.
7. **Abgastemperatur-Trend** (falls `1526` verfügbar): steigende Werte zeigen Wartungsbedarf.

## Einstellungen lesen und ändern (Vorlauftemperatur)

**Lesen** ist unbedenklich: `tools/hoval_probe.py` fragt neben den Messwerten auch die
aktuellen Einstellungen von Heizkreis 1 ab (nur Funktionscode 03):

| Register | Einstellung | Bereich laut Hoval-Liste |
|---:|---|---|
| 1478 | Betriebswahl HK1 (0 Standby, 1 Woche 1, 2 Woche 2, 4 Konstant, 5 Spar, 7 Hand) | Liste |
| 27510 | Regelstrategie (0 Witterungsführung, 1 + Raumaufschaltung, 2 Raum, 3 Konstant, …) | 0–5 |
| 1481 / 1482 | Normal- / Spar-Raumtemperatur | 10–30 / 5–20 °C |
| 30612 | Heizkennlinie: Auslegepunkt Aussentemperatur | −30 … 5 °C |
| 30615 | Heizkennlinie: Auslegepunkt Vorlauftemperatur | 10–110 °C |
| 30618 | Heizkennlinie: Fusspunkt Vorlauftemperatur | 0–80 °C |
| 30687 / 30690 | Vorlauf Minimal- / Maximaltemperatur | 0–80 / 10–110 °C |
| 30684 | Überhöhung/Abschlag Vorlauf-Sollwert | −100 … 30 K |
| 1490 | Vorlauf-Soll Konstantanforderung Heizen | 10–110 °C |
| 19562 | aktueller Vorlauf-Sollwert (berechnet, nur lesbar) | – |

**Ändern** ist technisch möglich (alle oben sind in der Hoval-Liste als beschreibbar markiert;
Modbus-Funktion 06) – mit diesen Punkten aus der Hoval-Anleitung zur Modbus-Integration:

* **Raum-Sollwert** (Hovals Fallbeispiel 1): 1478 auf 4 „Konstant/dauernder Normalbetrieb“,
  dann 1481 schreiben. Die Heizkennlinie bezieht sich auf 20 °C Raum; ein höherer Raum-Sollwert
  hebt den Vorlauf-Sollwert an. *Achtung:* Betriebswahl „Konstant“ schaltet das
  Wochenprogramm (Nachtabsenkung) ab.
* **Vorlauftemperatur direkt** (Fallbeispiel 2, 1490): funktioniert erst, nachdem der
  **Hoval-Service vor Ort** die Grundeinstellungen gesetzt hat. 0 °C = Heizkreis aus.
  Der Wert bleibt aktiv, auch wenn die Verbindung abbricht – fällt Home Assistant aus,
  läuft die Heizung mit dem zuletzt geschriebenen festen Vorlauf weiter (keine
  Witterungsführung).
* **Heizkennlinie** (30612/30615/30618, Vorlauf min/max): entspricht den Einstellungen am
  Bedienteil; Wochenprogramm und Witterungsführung bleiben erhalten. Für „wärmer/kühler“
  der schonendste Weg.
* Bedienteil und Modbus ändern denselben Datenpunkt – der zuletzt geschriebene Wert gilt und
  erscheint auch am Touchscreen.
* Hoval verlangt für Modbus die Registrierung des Gateways in der HovalConnect-App.
* Einstellungen nur bei Bedarf schreiben, nie zyklisch (Regler speichern Parameter dauerhaft).

Empfohlenes Vorgehen: zuerst die aktuellen Werte lesen und einige Wochen zusammen mit dem
Gasverbrauch aufzeichnen; Schreiben danach nur für einzelne, begrenzte Einstellungen
(z.B. Fusspunkt ±3 K) über einen Knopf mit Bestätigung und Rücklese-Prüfung.

## Was nicht Teil dieser Integration ist

* **Schreiben** (Sollwerte, Betriebsarten, Smart-Grid-Steuerung) – bewusst weggelassen, siehe
  oben „Einstellungen lesen und ändern“.
* **EVCC** bleibt unverändert: Ein Gaskessel lässt sich nicht sinnvoll über EVCC steuern;
  EVCC bleibt für das Laden der Fahrzeuge zuständig.

## Testprotokoll (22.11.2026)

* Home Assistant 2026.2.3, `check_config`: keine Fehler.
* Lauftest 7 Minuten gegen ein simuliertes TTE-GW (realistische Registerwerte): alle 40
  Entitäten des Dashboards vorhanden; Gasleistung 20 kW × 40 % × 1.108 = 8.86 kW korrekt;
  Gasverbrauch summiert; Tagesabschluss (Heiztag +1, Heizgradtage +22 bei −2 °C) und
  Jahresarchiv mit vorgezogener Auslösezeit geprüft.
* Noch offen: Test an der echten Anlage (Datenpunkte, U8-Werte der Ladepumpe, Plausibilität).
