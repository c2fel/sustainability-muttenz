# Heizung: Hoval TopTronic E Gateway (TTE-GW) in Home Assistant

**Stand:** seit 25.11.2026 an der Anlage in Betrieb (Home Assistant 2026.11, HA OS auf dem
Raspberry Pi). Es wird **nur gelesen** – keine Sollwerte, keine Betriebsarten, keine
Schreibbefehle.

Im Dashboard „Jumut AG“ (bis 29.11.2026 „Heizung“; die Adresse `/dashboard-heizung` ist geblieben) gibt es dafür den Reiter **„Gaskessel“**:

* **Jetzt:** Brenner an/aus, Modulation, Heizbetrieb vs. Warmwasserladung, Aussen-, Kessel-
  und Warmwassertemperatur, Störung, geschätzte Gasleistung.
* **Heizkreise:** Status, Vorlauf-Ist und Vorlauf-Soll von Heizkreis 1 und 2, dazu die am
  Regler eingestellten Raumtemperaturen und die Betriebswahl (nur Anzeige).
* **Heute / Dieses Jahr:** Heizbetrieb in Stunden, Brennerstarts, Gas in kWh, m³ und CHF,
  Heiztage, Heizgradtage, Gas pro Heizgradtag.
* **Lief die Heizung?** Heizbetrieb pro Tag (0 = nein), Heiztage pro Monat, Jahresvergleich
  (Archiv jeweils am 31.12.).
* **Kessel:** Betriebsstunden, Brennerstarts pro Tag, Laufzeit pro Start (Taktung),
  Fehlercode mit Benachrichtigung.

Seit 28.11.2026 gibt es zusätzlich den Reiter **„Gaszähler“**: Zählerstände eintragen, mit
der Schätzung vergleichen und den Kalibrierfaktor justieren (siehe
[Gaszähler ablesen und Schätzung justieren](#gaszähler-ablesen-und-schätzung-justieren)).

Dateien:

| Datei | Zweck |
|---|---|
| [`homeassistant/packages/hoval_tte.yaml`](../homeassistant/packages/hoval_tte.yaml) | Modbus-Sensoren und alle abgeleiteten Werte |
| [`homeassistant/dashboards/gaskessel_view.yaml`](../homeassistant/dashboards/gaskessel_view.yaml) | Reiter „Gaskessel“ |
| [`homeassistant/packages/hoval_gaszaehler.yaml`](../homeassistant/packages/hoval_gaszaehler.yaml) | Zählerstände eintragen und mit der Schätzung vergleichen (ohne Modbus) |
| [`homeassistant/dashboards/gaszaehler_view.yaml`](../homeassistant/dashboards/gaszaehler_view.yaml) | Reiter „Gaszähler“ |
| [`homeassistant/hoval_geprueft.json`](../homeassistant/hoval_geprueft.json) | Befund: welche Adressen die Anlage liefert |
| [`tools/hoval_probe.py`](../tools/hoval_probe.py) | Prüfskript (liest jede Adresse einmal) |
| [`tools/ha_dashboard_view.py`](../tools/ha_dashboard_view.py) | fügt den Reiter in ein bestehendes Dashboard ein |

## Befund an der Anlage (25.11.2026)

* **Das Gateway meldet unbekannte Adressen nicht als Fehler.** Es antwortet mit dem zuletzt
  gelieferten Wert noch einmal. Ein einzelner Lesewert beweist darum nichts; das Prüfskript
  macht bei gleichen Werten eine Gegenprobe mit einem Kontrollregister. Das Paket verwendet
  nur Adressen, die in `hoval_geprueft.json` den Status `ok` haben (ein Test erzwingt das).
* **Vorhanden:** Aussenfühler, Kessel-Ist/-Soll, Modulation, beide Heizkreise (Status,
  Vorlauf-Ist/-Soll, Raum-Soll, Mischer, Pumpe), Warmwasser (Ist, Soll, Ladepumpe, Status),
  Betriebsstunden, Brennerstarts, Fehlercode, Abgastemperatur, Betriebswahl,
  Regelstrategie, Normal- und Spar-Raumtemperatur.
* **Nicht vorhanden (Wert bleibt 0):** Rücklauftemperatur, Pumpe Wärmeerzeuger, aktuelle
  Leistung, Wärmemenge. Die Anlage hat **keinen Gas- oder Wärmezähler** am Gateway.
* **Nicht bereitgestellt:** Heizkennlinie (30612, 30615, 30618), Vorlauf min/max (30687,
  30690), Überhöhung (30684). Das Gateway bedient Adressen bis etwa 29437; die
  Software-Version (32156) lässt sich per Modbus nicht lesen.
* **Abweichungen von der Hoval-Liste:** Der Kessel-Sollwert (18724) kommt in Zehntelgrad.
  „Kein Fehler“ ist 65535 (nicht 0).
* Das Gateway antwortet in rund 70 ms.

## 1. Gateway vorbereiten

* Modbus TCP am TTE-GW aktivieren (Bedienteil: *Service → TTE-GW → Modbus → Einstellungen*,
  Port 502), siehe Hoval-Anleitung „TopTronic E Gateway-Modul, Inbetriebnahme Modbus“.
* Dem Gateway im Router eine **feste IP-Adresse** geben (DHCP-Reservierung).
* Home Assistant muss das Gateway erreichen (bei getrennten Netzen: Firewall-Regel für
  Port 502 nur vom Pi aus). Nur **ein** Gerät soll das Gateway per Modbus abfragen.

## 2. Prüfen, was die Anlage liefert

Auf einem Rechner, der das Gateway erreicht (z.B. im SSH-Add-on von Home Assistant), nur
Python 3 nötig:

```bash
python3 tools/hoval_probe.py <IP-des-Gateways> --befund homeassistant/hoval_geprueft.json
```

Das Skript liest 42 Messwerte und 18 Einstellungen **je einmal**, mit 1 s Pause dazwischen
(gut eine Minute), nur Lesebefehle (Modbus-Funktion 03). Bleiben drei Anfragen
hintereinander unbeantwortet, bricht es ab. Ergebnis pro Zeile: Wert, Fehler oder
„wiederholt den vorherigen Wert“ (Adresse wird nicht bereitgestellt). Plausibilität prüfen:
Aussen-, Kessel- und Warmwassertemperatur sollten zu den Anzeigen am Bedienteil passen.

Fehlt ein Datenpunkt, den das Paket verwendet, den Sensor im Paket entfernen bzw. ersetzen:

| fehlt | Folge / Ersatz |
|---|---|
| `19754` WW-Ladepumpe | keine Trennung Heizen/Warmwasser → `binary_sensor.hoval_heizbetrieb` = Brenner; im Sommer zählen Warmwasser-Tage als Heiztage |
| `18726` Modulation | `1536` Leistung laut Automat; Gasschätzung sonst mit fester Durchschnittsmodulation |
| `1573` Fehlercode | `27534` Sammelstörung oder `1534` Fehlercode Automat |
| `1507`/`1518` Zähler | Sensoren weglassen; Laufzeiten kommen weiterhin aus HA (history_stats) |

## 3. Paket und Reiter installieren

Vorher eine HA-Sicherung anlegen (Einstellungen → System → Backups, oder
`ha backups new --folders homeassistant`).

1. `homeassistant/packages/hoval_tte.yaml` und `homeassistant/packages/hoval_gaszaehler.yaml`
   nach `/config/packages/` kopieren.
2. In `/config/configuration.yaml` (falls noch nicht vorhanden):
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
3. In `/config/secrets.yaml`: `hoval_tte_host: <IP des Gateways>`.
4. Reiter in das bestehende Dashboard einfügen (die übrigen Reiter bleiben unverändert):
   ```bash
   python3 tools/ha_dashboard_view.py /config/.storage/lovelace.dashboard_heizung \
       homeassistant/dashboards/gaskessel_view.yaml
   python3 tools/ha_dashboard_view.py /config/.storage/lovelace.dashboard_heizung \
       homeassistant/dashboards/gaszaehler_view.yaml
   ```
   Alternative ohne Skript: Dashboard → Stift → ⋮ → „Raw-Konfigurationseditor“, den Inhalt
   der Datei als weiteren Eintrag unter `views:` einfügen.
5. `ha core check`, dann `ha core restart` (HA liest Dashboard-Dateien nur beim Start).
6. Kontrolle: Entwicklerwerkzeuge → Zustände → `hoval` filtern. Nach etwa 30 Sekunden sind
   alle Werte da (25 Abfragen im Sekundentakt).
7. **Einmalig die Startwerte eintragen** (Reiter „Gaskessel“, Abschnitt „Einstellungen
   Gasschätzung“), siehe nächster Abschnitt. Die Eingabefelder haben bewusst keine
   Vorgabe in der Datei – so bleiben eingetragene Werte über Neustarts erhalten.

Die Jahreszähler „Heiztage“ und „Heizgradtage“ zeigen nach der Installation „unbekannt“, bis
um 23:59 der erste Tag gezählt ist. So lassen und **nicht** vorher mit
`utility_meter.calibrate` auf 0 setzen: Ein Verbrauchszähler übernimmt seine Einheit erst mit
der ersten Änderung seiner Quelle. Steht er vorher auf 0, beginnt die Langzeitstatistik ohne
Einheit, und nach dem ersten gezählten Tag meldet Home Assistant je Zähler eine Reparatur
(„Die Einheit … hat sich geändert“). Beheben: Entwicklerwerkzeuge → Statistik → beim Eintrag
„Problem beheben“ → Einheit der bisherigen Statistik aktualisieren. Die Werte bleiben, die
Meldung verschwindet, und die Langzeitstatistik der beiden Zähler läuft wieder.

Rückbau: Paketdatei löschen, Reiter im Dashboard löschen, Neustart.

Spätere Änderungen an Eingabefeldern, Skripten und Template-Sensoren der Pakete brauchen
keinen Neustart: Dateien kopieren, `ha core check`, dann unter Entwicklerwerkzeuge → YAML
die betreffenden Bereiche neu laden (Aktionen `input_number.reload`, `input_datetime.reload`,
`script.reload`, `template.reload`). Ein geänderter Reiter und Änderungen an den
Modbus-Sensoren brauchen einen Neustart.

## 4. Einstellungen und Kalibrierung

| Einstellung | Startwert |
|---|---|
| Nenn-Wärmebelastung | vom **Typenschild** des Kessels (kW, bezogen auf Hi). 20 kW ist nur ein Platzhalter – bis der richtige Wert eingetragen ist, sind alle kWh-Werte unbrauchbar |
| Kalibrierfaktor | 1.00, danach aus den Zählerständen (Reiter „Gaszähler“) |
| Hs/Hi | 1.108 (Erdgas) |
| Brennwert | kWh pro m³ laut Gasrechnung (Brennwert × Zustandszahl), sonst 11.2 kWh/m³ |
| Gaspreis | Rp./kWh laut Gasrechnung (0 = keine Kosten anzeigen) |
| Heiztag ab | 30 min Heizbetrieb pro Tag |
| Verbrauch dieses Jahr vor Aufzeichnungsbeginn | kWh laut Gaszähler oder Rechnung (siehe „Gas dieses Jahr“) |

**Kalibrierung mit dem Gaszähler:** Zählerstände im Reiter „Gaszähler“ eintragen; der Reiter
rechnet die Abweichung und den passenden Kalibrierfaktor aus (nächster Abschnitt). Der Faktor
gleicht auch eine noch nicht eingetragene Nenn-Wärmebelastung aus (Bereich 0.1–10).

## Gaszähler ablesen und Schätzung justieren

Am Gaszähler hängt nur der Kessel; er zählt in m³. Der Reiter **„Gaszähler“** vergleicht
seine Stände mit der Schätzung aus der Brennermodulation.

1. **Eintragen:** Datum und Zeit der Ablesung (Knopf „Jetzt“ für „gerade eben“, sonst
   zurückdatieren) und den Zählerstand in m³, dann „Eintragen“.
2. **Speichern:** Home Assistant legt die Ablesung in einer Liste ab, zusammen mit dem Stand
   der Schätzung (`sensor.hoval_gasverbrauch`) zum Ablesezeitpunkt. Für zurückliegende
   Zeitpunkte kommt dieser Stand aus der Statistik von Home Assistant (5-Minuten-Werte für
   rund 10 Tage, danach Stundenwerte), linear zwischen zwei Werten interpoliert.
3. **Vergleichen:** Ab der zweiten Ablesung zeigt die Tabelle je Zeitraum den Verbrauch laut
   Zähler (m³ und kWh), die Schätzung, die Abweichung und den passenden Faktor.
4. **Justieren:** „Übernehmen“ setzt den Kalibrierfaktor auf den passenden Faktor des letzten
   Zeitraums. Das geschieht nur von Hand, damit ein Tippfehler die Schätzung nicht verstellt.
5. **Korrigieren:** „Löschen“ entfernt die zuletzt gespeicherte Ablesung.

Rechnung je Zeitraum:

    Zähler kWh   = (Stand neu − Stand alt) × kWh pro m³ laut Gasrechnung
    Abweichung   = Schätzung kWh / Zähler kWh − 1        (positiv = Schätzung zu hoch)
    Faktor       = Faktor im Zeitraum × Zähler kWh / Schätzung kWh

Zu jeder Ablesung merkt sich Home Assistant, mit welcher Gasleistung bei 100 % Modulation
bis dahin geschätzt wurde (Nenn-Wärmebelastung × Hs/Hi × Kalibrierfaktor). Wird die
Nenn-Wärmebelastung später korrigiert, passt sich der vorgeschlagene Faktor darum an.

Zu beachten:

* **Abgelehnte Eingaben:** Stand 0, Zeit in der Zukunft, Zeit nicht nach der letzten
  Ablesung, Stand kleiner als der letzte. Der Grund steht unter „Benachrichtigungen“.
* **Ablesungen vor Aufzeichnungsbeginn** (vor dem 25.11.2026) werden gespeichert, aber ohne
  Vergleich – dafür gibt es keine Schätzung.
* **Faktor direkt nach einer Ablesung übernehmen.** Wird er mitten in einem Zeitraum
  geändert (oder die Nenn-Wärmebelastung), ist der Vergleich für diesen einen Zeitraum
  verfälscht; der nächste stimmt wieder.
* **Der neue Faktor wirkt ab dem Übernehmen.** Bereits aufgezeichnete Tages- und Monatswerte
  bleiben, wie sie sind; die Tabelle zeigt für die Vergangenheit den Zählerverbrauch.
* **Längere Zeiträume sind verlässlicher** (ein bis zwei Wochen oder mehr): Die Modulation
  bildet den Gasdurchsatz nicht exakt linear ab, und kurze Zeiträume hängen stark von der
  Betriebsweise ab.
* Die Liste fasst 120 Ablesungen (die älteste fällt danach weg) und die Tabelle die letzten
  24 Zeiträume. Die Liste liegt im Zustand von `sensor.hoval_ablesungen_gas` und ist Teil
  jeder HA-Sicherung.
* Das Paket liest nichts vom Gateway: keine zusätzliche Modbus-Anfrage.

## Gas dieses Jahr

Die Kachel **„Gas dieses Jahr (Schätzung)“** (`sensor.hoval_gas_jahr_gesamt`) zeigt die kWh
im laufenden Kalenderjahr:

    aufgezeichnete Schätzung seit Beginn der Aufzeichnung bzw. seit 1. Januar
    + eingetragener Verbrauch vor Aufzeichnungsbeginn

Home Assistant kann erst ab der Installation mitzählen; die Zähler des Kessels
(Betriebsstunden, Starts) sind Lebensdauer-Summen und sagen nichts über einzelne Jahre. Für
das Jahr der Installation trägt man darum den bisherigen Verbrauch von Hand ein. Am
1. Januar setzt eine Automation dieses Feld auf 0, und der Jahreszähler beginnt neu. m³ und
Kosten rechnen mit der Summe; „Gas pro Heizgradtag“ nur mit dem aufgezeichneten Teil.

## Definitionen

* **Brenner an:** Modulation > 0 %.
* **Heizbetrieb:** Brenner an und Warmwasser-Ladepumpe aus (Brenner, der nur Warmwasser
  lädt, zählt nicht als Heizen).
* **Heiztag:** Tag mit Heizbetrieb ≥ Schwelle (Startwert 30 min), gezählt um 23:59.
* **Heizgradtage HGT 20/12** (SIA 381/3): an Tagen mit Tagesmittel < 12 °C wird
  20 °C − Tagesmittel addiert. Tagesmittel = 24-h-Mittel des Aussenfühlers um 23:59
  (Näherung; der Fühler am Gebäude kann von MeteoSchweiz abweichen).
* **Gasverbrauch (Schätzung):** Gasleistung ≈ Nenn-Wärmebelastung × Modulation × Hs/Hi ×
  Kalibrierfaktor, über die Zeit aufsummiert. Annahme: Modulation proportional zur
  Belastung. Ohne Kalibrierung ist eine Abweichung von ±20 % realistisch.
* **Gas pro Heizgradtag (kWh/Kd):** Verbrauch ÷ Heizgradtage – vergleicht Jahre unabhängig
  vom Wetter (z.B. Wirkung einer anderen Raumtemperatur oder einer Dämmung).

## Modbus-Last

Das Gateway übersetzt jede Modbus-Anfrage auf den CAN-Bus der Heizung. Darum fragt das Paket
gestaffelt und wenig ab:

| Intervall | Datenpunkte | Anfragen/Minute |
|---|---|---:|
| 60 s | Modulation, WW-Ladepumpe | 2.0 |
| 120 s | Kessel-Ist, Vorlauf HK1, Vorlauf HK2, Warmwasser-Ist | 2.0 |
| 300 s | Aussen, Kessel-Soll, Vorlauf-Soll HK1/HK2, Status HK1/HK2/Warmwasser | 1.4 |
| 900 s | Betriebsstunden, Brennerstarts, Fehlercode, Warmwasser-Soll, Raum-Soll HK1/HK2 | 0.4 |
| 3600 s | Raumtemperatur normal/spar HK1/HK2, Betriebswahl HK1/HK2 | 0.1 |
| | **Total** | **≈ 5.9** |

Dazu mindestens 1 s Pause zwischen zwei Anfragen (`message_wait_milliseconds: 1000`), eine
einzige TCP-Verbindung, HA fragt nacheinander ab (nicht parallel). Gemessen an der Anlage:
beim Start von Home Assistant 25 Abfragen in 26 Sekunden, je eine pro 1.07 s; danach die
Intervalle der Tabelle. Bei Erweiterungen: keine Live-Werte schneller als 60 s, Zähler und
Sollwerte ≥ 5 min. Der Test `tests/test_hoval_probe.py` stellt sicher, dass das Paket nicht
schreibt, nur geprüfte Adressen liest und bei höchstens 6 Anfragen/Minute bleibt.

## Verwendete Register

Quelle: offizielle Hoval-Datenpunktliste „Modbus datapoints list“ V2-11-12,
[toptronice-gateway-modbus-datapoints_hybris_original.xlsx](https://cdn.hoval.com/toptronice-gateway-modbus-datapoints_hybris_original.xlsx),
Modul WEZ (Wärmeerzeuger-Basismodul), Unit 1. Holding-Register; 32-Bit-Werte als
High-Wort an der Adresse, Low-Wort an Adresse + 1.

| Register | Datenpunkt | Typ | Skalierung |
|---:|---|---|---|
| 1477 | AF1 Aussenfühler 1 | S16 | 0.1 °C |
| 18726 | Modulation | U8 | % |
| 18725 / 18724 | Wärmeerzeuger-Ist / -Soll | S16 | 0.1 °C |
| 19754 | SLP Warmwasser-Ladepumpe | U8 | 0 = aus |
| 1513 / 19562 | Vorlauf-Ist / Vorlauf-Soll Heizkreis 1 | S16 | 0.1 °C |
| 1514 / 19563 | Vorlauf-Ist / Vorlauf-Soll Heizkreis 2 | S16 | 0.1 °C |
| 1500 / 1499 | Warmwasser-Ist SF / Warmwasser-Soll | S16 | 0.1 °C |
| 1501 / 1502 | Status Heizkreisregelung HK1 / HK2 (0 Abgeschaltet, 1 Normal, 2 Komfort, 3 Spar, 4 Frost, …) | U8 | Liste |
| 1504 | Status Warmwasserregelung (0 Abgeschaltet, 1 Normal Laden, …) | U8 | Liste |
| 1507–1508 | Betriebsstunden Wärmeerzeuger | U32 | h |
| 1518–1519 | Schaltzyklen Wärmeerzeuger (Brennerstarts) | U32 | – |
| 1573 | Aktiver Fehler 1, Fehlercode | U16 | 0 oder 65535 = kein Fehler |
| 1493 / 1494 | Raum-Soll HK1 / HK2, aktuell wirksam | S16 | 0.1 °C |
| 1481 / 1482 | Normal- / Spar-Raumtemperatur HK1 (Einstellung) | S16 | 0.1 °C |
| 1483 / 1484 | Normal- / Spar-Raumtemperatur HK2 (Einstellung) | S16 | 0.1 °C |
| 1478 / 1479 | Betriebswahl HK1 / HK2 (0 Standby, 1 Woche 1, 2 Woche 2, 4 Konstant, 5 Spar, 7 Hand) | U8 | Liste |

Geprüft, im Paket noch nicht aktiv: Abgastemperatur `1526`, Leistung laut Automat `1536`,
Mischer `19658`/`19659`, Heizkreispumpen `19706`/`19707`, Regelstrategie `27510`/`27511`,
Konstant-Vorlauf `1490`/`1491`.

## Einstellungen lesen und ändern (Vorlauftemperatur)

**Was sich lesen lässt** (Stand 25.11.2026, beide Heizkreise gleich): Betriebswahl
„Woche 1“, Regelstrategie „reine Witterungsführung“, Raumtemperatur normal 22 °C, spar
16 °C, aktuell wirksamer Raum-Sollwert 23 °C. Der Regler berechnet daraus und aus der
Aussentemperatur den Vorlauf-Sollwert (bei 8 °C aussen: 52 °C).

**Die Heizkennlinie selbst liefert das Gateway nicht** (Auslegepunkt, Fusspunkt, Vorlauf
min/max). Über Modbus lässt sie sich darum weder anzeigen noch ändern. Zwei Wege bleiben:

* **Kennlinie aus den Messwerten ablesen:** Home Assistant zeichnet Aussentemperatur und
  Vorlauf-Sollwert auf. Nach einigen Wochen mit unterschiedlichem Wetter ergibt das Paar
  die wirksame Kennlinie.
* **Kennlinie verschieben statt ändern:** Die Kennlinie bezieht sich auf 20 °C Raum; ein
  höherer oder tieferer Raum-Sollwert (1481–1484) hebt oder senkt den Vorlauf-Sollwert.
  Das ist auch, was die Raumtemperatur-Einstellung am Bedienteil tut.

Für das **Ändern** gelten diese Punkte aus der Hoval-Anleitung zur Modbus-Integration. Ob
das Gateway dieser Anlage Schreibbefehle annimmt, ist nicht getestet:

* **Raumtemperatur normal/spar** (1481–1484): Wochenprogramm und Witterungsführung bleiben
  erhalten. Für „wärmer/kühler“ der schonendste Weg.
* **Betriebswahl** (1478/1479): „Konstant“ schaltet das Wochenprogramm (Nachtabsenkung) ab.
* **Vorlauftemperatur direkt** (Konstantanforderung 1490/1491): funktioniert erst, nachdem
  der Hoval-Service vor Ort die Grundeinstellungen gesetzt hat. Der Wert bleibt aktiv, auch
  wenn die Verbindung abbricht – fällt Home Assistant aus, läuft die Heizung mit dem
  zuletzt geschriebenen festen Vorlauf weiter (keine Witterungsführung).
* Bedienteil und Modbus ändern denselben Datenpunkt – der zuletzt geschriebene Wert gilt und
  erscheint auch am Touchscreen.
* Hoval verlangt für Modbus die Registrierung des Gateways in der HovalConnect-App.
* Einstellungen nur bei Bedarf schreiben, nie zyklisch (Regler speichern Parameter dauerhaft).

Geplant als nächste Etappe: eine kleine Bedienung in Home Assistant für einzelne, begrenzte
Einstellungen – mit Bestätigung, Rücklese-Prüfung und engen Grenzen.

## Weitere Ideen

1. **Gaszähler direkt messen** (Impulsausgang/Reed-Kontakt am Gaszähler, z.B. mit ESPHome):
   echte statt geschätzte Werte und Einbindung ins HA-Energie-Dashboard.
2. **Heizkurven-Check:** Vorlauf-Soll gegen Aussentemperatur auftragen; zu hohe
   Vorlauftemperaturen zeigen Sparpotenzial.
3. **Taktung:** viele Starts mit kurzer Laufzeit (< 10 min) deuten auf einen zu gross
   eingestellten Kessel oder eine zu kleine Wärmeabnahme hin (Daten dafür sind schon da).
4. **Sommerbetrieb:** Gas an Tagen ohne Heizbetrieb = Warmwasser-Grundlast; zeigt, was die
   Warmwasserbereitung kostet.
5. **Störung aufs Handy:** die Benachrichtigung von „persistent_notification“ auf die
   HA-Companion-App umstellen.
6. **Abgastemperatur-Trend** (`1526`): steigende Werte zeigen Wartungsbedarf.

## Was nicht Teil dieser Integration ist

* **Schreiben** (Sollwerte, Betriebsarten, Smart-Grid-Steuerung) – bewusst weggelassen, siehe
  oben „Einstellungen lesen und ändern“.
* **EVCC** bleibt unverändert. EVCC steuert die beiden Heizstäbe mit PV-Überschuss; der
  Gaskessel wird nicht über EVCC geregelt.

## Testprotokoll

**28.11.2026, zwei Reparaturmeldungen „Einheit hat sich geändert“ behoben:**

* Betroffen: `sensor.hoval_heiztage_jahr` und `sensor.hoval_heizgradtage_jahr`. Ursache: Am
  25.11. um 16:53 wurden beide Zähler mit `utility_meter.calibrate` auf 0 gesetzt, bevor die
  Quelle sich das erste Mal geändert hatte. Der Zähler hatte damit einen Wert, aber noch keine
  Einheit; die Langzeitstatistik begann um 16:55 ohne Einheit. Mit dem ersten Tagesabschluss
  um 23:59 kam die Einheit („Tage“, „Kd“), die Statistik setzte aus, und Home Assistant
  meldete je Zähler eine Reparatur.
* Behoben: Einheit der bisherigen Statistik auf „Tage“ bzw. „Kd“ gesetzt (Werte unverändert,
  Sicherung `vor-statistik-einheit-2026-11-28`). Danach keine Meldung der Statistikprüfung
  mehr, keine offene Reparatur, und die Statistik schreibt wieder (Stand 3 Tage, 39.4 Kd).
* Die Anleitung empfiehlt das Setzen auf 0 nicht mehr (Abschnitt 3).

**28.11.2026, Reiter „Gaszähler“ an der Anlage (Home Assistant 2026.11.0):**

* Alle Vorlagen des Pakets von der Vorlagen-Engine der Anlage gerechnet (nur gerendert),
  Ergebnisse wie in den Unit-Tests.
* Mit drei Test-Ablesungen durchgespielt: Ablesung vor Aufzeichnungsbeginn (ohne Vergleich),
  rückdatierte Ablesung (Schätzung = Statistikwert zum Zeitpunkt, 172.71 kWh), Ablesung
  „jetzt“; Abweichung −2.0 % und Faktor 1.02 wie erwartet. Stand 0, kleinerer Stand, Zeit vor
  der letzten Ablesung und Zeit in der Zukunft wurden abgelehnt. „Übernehmen“ und „Löschen“
  geprüft, „Löschen“ auch im Browser mit Rückfrage.
* Die Liste übersteht HA-Neustarts (zweimal geprüft). Danach Test-Ablesungen entfernt,
  Kalibrierfaktor wieder 1.0.
* Seit 25.11. zwei Modbus-Zeitüberschreitungen im HA-Protokoll (beide am 28.11. um 04:52,
  im Abstand von 20 s), sonst keine Fehler der Hoval-Abfrage.

**25.11.2026, an der Anlage (Home Assistant 2026.11.0):**

* Prüflauf mit Gegenprobe: 54 von 60 Adressen liefern Werte, 6 werden nicht bereitgestellt.
* `ha core check` ohne Fehler; nach dem Neustart alle 25 Modbus-Sensoren mit Werten, die
  zum Prüflauf passen (Aussen 8.0 °C, Kessel-Soll 54.0 °C, 3763 Betriebsstunden,
  2713 Starts, Fehlercode 65535 → keine Störung).
* Kein Modbus-Fehler im HA-Protokoll. Einstellungen und Gaszähler überstehen einen Neustart.
* Reiter „Gaskessel“ im Browser geprüft: alle Karten ohne Fehler; Statistik-Diagramme
  füllen sich ab der ersten vollen Stunde.

**22.11.2026, gegen ein simuliertes Gateway (Home Assistant 2026.2.3):** Gasleistung
20 kW × 40 % × 1.108 = 8.86 kW korrekt; Gasverbrauch summiert; Tagesabschluss (Heiztag +1,
Heizgradtage +22 bei −2 °C) und Jahresarchiv mit vorgezogener Auslösezeit geprüft.
