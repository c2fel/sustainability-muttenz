# sustainability-muttenz – Ladestatistik Muttenz

Entscheidungsgrundlage für 1–2 öffentliche Ladestationen an der **Bahnhofstrasse 48,
4132 Muttenz**: Wie oft und wie lange sind die Ladestationen in der Nähe belegt, was
kosten sie, und wie hängt die Nutzung vom Preis ab?

Datenquelle ist [ich-tanke-strom.ch](https://www.ich-tanke-strom.ch) des Bundesamts für
Energie (BFE): die neue OCPI-API (Standorte, **Tarife**, Live-Status) und die bisherigen
OICP-Dateien (alle Betreiber). Ein Collector auf dem Raspberry Pi zeichnet den Status
**aller Ladepunkte in der Gemeinde Muttenz** laufend auf; die Standorte in unmittelbarer
Nähe (bis 1 km) werden einzeln im Detail ausgewertet. Fehlende Preise werden manuell in
[`tarife.toml`](tarife.toml) erfasst. Auf dem Pi läuft das Ganze als Add-on von Home
Assistant: ein Reiter „Ladestationen“ zeigt, was jetzt frei ist und wie stark die Standorte
ausgelastet sind; unter „Ladetarife“ werden Preise bestätigt, korrigiert und ergänzt
(**[docs/ladestationen-home-assistant.md](docs/ladestationen-home-assistant.md)**).
Öffentlich kann der Bericht später unter **`https://stats.jumut.ch/reports/charging/`**
erscheinen (über den bestehenden Cloudflare-Tunnel).

## Schritt 1: Ladepunkte in der Nähe (Stand 6.11.2026)

| Distanz | Standort | EVSE-IDs | Tarif (inkl. MWST) |
|---:|---|---|---|
| 224 m | Eotec AG, Hardstrasse 21 (Swisscharge) | `CH*SUI*E31283`, `CH*SUI*E31284` (2 × 22 kW) | 0.39 CHF/kWh + 1.20 CHF/h |
| 249 m | Ageba Treuhand AG, Hofackerstrasse 3 (Swisscharge) | `CH*SUI*E30985` (11 kW) | 0.35 CHF/kWh + 1.81 CHF/h |
| 540 m | IWB, Jakob-Eglin-Strasse / Hauptstrasse 80 | `CH*IWB*E55318`, `CH*IWB*E55319` (2 × 22 kW) | 0.48 CHF/kWh* |
| 561 m | Coop Muttenz Dorf, Brühlweg 8 (Energie 360°) | `CH*360*E88149`, `…E88150`, `…E88186`, `…E88187` (4 × 22 kW) | 0.39 CHF/kWh* |
| 770 m | Migros Muttenz, Rothausstrasse (M-Charge) | `CH*MIG*E*246815`, `CH*MIG*E*246816` (2 × 22 kW) | 0.38 CHF/kWh* |

\* Ad-hoc-Preis (ohne Abo/Konto) aus der Website des Betreibers, erfasst in
[`tarife.toml`](tarife.toml), noch nicht vor Ort geprüft. Die übrigen Preise stammen aus der BFE-API.

Details, OCPI-Schlüssel, Zugänglichkeit und alle 49 Ladepunkte der Gemeinde:
**[docs/standorte-muttenz.md](docs/standorte-muttenz.md)** ·
CSV: [data/discovery/2026-11-06_muttenz.csv](data/discovery/2026-11-06_muttenz.csv)

## Schnellstart

Python ≥ 3.11, keine weiteren Abhängigkeiten.

```bash
cp config.example.toml config.toml

# Ladepunkte in der Gemeinde finden (CSV + Markdown-Tabelle)
python3 -m ladestatistik -c config.toml discover

# Aufzeichnung starten (Dauerbetrieb; --once für einen Testlauf)
python3 -m ladestatistik -c config.toml collect

# Web-Root erzeugen: site/index.html + site/reports/charging/{index.html,data/*}
python3 -m ladestatistik -c config.toml publish --days 28

# Web-Root ausliefern (http://127.0.0.1:8099/reports/charging/)
python3 -m ladestatistik -c config.toml serve

# Tarife bestätigen/korrigieren/ergänzen (http://127.0.0.1:8100/; in Home Assistant: „Ladetarife“)
python3 -m ladestatistik -c config.toml admin --allow 127.0.0.1

# Zustand prüfen (inkl. welche Tarife noch fehlen)
python3 -m ladestatistik -c config.toml health

# neue Stationen ohne Tarif in tarife.toml ergänzen
python3 -m ladestatistik -c config.toml tariff-template --out tarife.toml

# Preisseiten der Betreiber abrufen (Webscraping) und mit tarife.toml vergleichen
python3 -m ladestatistik -c config.toml tariff-check

# Tests
python3 -m unittest discover -s tests
```

## Was wird ausgewertet?

* **Drei Zonen:** „Nah“ (näher als 300 m), „Umgebung“ (bis 1 km), „Gemeinde“ (der Rest von
  Muttenz) – Belegung jetzt und Auslastung über die Zeit je Zone.
* **Umkreis bis 1 km (Nah und Umgebung):** Steckbrief pro Standort
  (Betreiber, Eigentümer, Zugang, Öffnungszeiten, Tarif, OCPI-IDs), Auslastung,
  Ladevorgänge pro Tag, Standzeiten-Verteilung, Heatmap Wochentag × Stunde, Anteil der
  Zeit ohne freien Ladepunkt und ein 7-Tage-Verlauf pro Ladepunkt.
* **Gemeinde Muttenz (18 Standorte / 49 Ladepunkte):** Vergleichstabelle mit Auslastung,
  Standzeiten und Tarifen.
* **Tarife:** Kosten von Referenz-Ladevorgängen (Einkauf 1 h, Pendler 9 h, Nacht 12 h)
  inkl. Zeit- und Blockiergebühren – vergleichbar über alle Tarifmodelle.
* **Preis ↔ Auslastung:** Auslastung je Preisklasse, Vergleich der Muttenzer Standorte und
  Vorher/Nachher-Vergleich bei jeder Tarifänderung (BFE-API oder neuer Eintrag in
  `tarife.toml`).
* **Neue Ladepunkte:** Der Katalog wird alle sechs Stunden abgeglichen; neue und
  verschwundene Ladepunkte werden aufgeführt.

Methodik und Grenzen: [docs/methodik.md](docs/methodik.md) ·
Datenquellen und Nutzungsbedingungen: [docs/datenquellen.md](docs/datenquellen.md)

## Betrieb und Veröffentlichung

* **[docs/inbetriebnahme.md](docs/inbetriebnahme.md)** – Schritt für Schritt: Installation
  auf dem Raspberry Pi (systemd, Docker Compose oder Home-Assistant-OS-Add-on),
  **Auto-Deploy** (jeder Push auf `main` wird innerhalb von ~2 min geprüft und ausgerollt,
  bei Fehlern Rollback), Cloudflare-Tunnel und Subdomain `stats.jumut.ch`.
* [docs/deployment.md](docs/deployment.md) – Referenz: Architektur, URL-Struktur
  (`/` Übersicht, `/reports/charging/` Ladestatistik, Platz für `/api/v1/…`), Zugriffsschutz
  pro Pfad, Webserver, optionaler Push der Daten in den Branch `data`, Ressourcen.

## Heizung: Hoval-Gaskessel in Home Assistant

Zweiter Teil des Projekts: Der Hoval-Gaskessel wird über das TopTronic-E-Gateway (Modbus TCP,
nur lesend, gedrosselte Abfrage) in Home Assistant eingebunden. Im Dashboard „Jumut AG“ zeigt der
Reiter „Gaskessel“ beide Heizkreise, Heizbetrieb pro Tag, Heiztage pro Jahr, den geschätzten
Gasverbrauch pro Tag/Monat/Jahr und Heizgradtage. Seit 25.11.2026 an der Anlage in Betrieb.
Im Reiter „Gaszähler“ (seit 28.11.2026) werden Zählerstände eingetragen, mit der Schätzung
verglichen und der Kalibrierfaktor justiert.
Anleitung, Befund und Registerliste: **[docs/heizung-hoval.md](docs/heizung-hoval.md)**
(Pakete `homeassistant/packages/hoval_tte.yaml` und `hoval_gaszaehler.yaml`, Reiter in
`homeassistant/dashboards/`, Prüfskript `tools/hoval_probe.py`).

Der erste Reiter des Dashboards, „Strom & Heizstäbe“ (seit 28.11.2026), zeigt PV-Produktion,
Netz, Eigenverbrauch und die beiden Heizstäbe: **[docs/strom-heizstaebe.md](docs/strom-heizstaebe.md)**.
Der Reiter „PV-Vorhersage“ (seit 30.11.2026) stellt die Solcast-Vorhersage aus EVCC dem
gemessenen Ertrag gegenüber: **[docs/pv-vorhersage.md](docs/pv-vorhersage.md)**.

## Aufbau

```
ladestatistik/
  sources.py     OCPI-API + OICP-Dateien (BFE)
  catalog.py     einheitlicher Ladepunkt-Katalog, Distanz, Gemeindegrenze
  geo.py         swisstopo: Geokodierung, Gemeindepolygon
  tariffs.py     OCPI-Tarifrechner, Klartext, Kennzahlen
  collector.py   Polling-Schleife -> SQLite (Status-Intervalle, Tarifversionen)
  analyze.py     Auslastung, Ladevorgänge, Heatmap, Preis-Analyse
  publish.py     Web-Root: Übersicht + reports/charging/ (Dashboard, CSV/JSON)
  hafeed.py      status.json und kennzahlen.json für Home Assistant
  serve.py       statischer Webserver für stats.jumut.ch (Cache-Header, kein Listing)
  pricewatch.py  Webscraping der Preisseiten (Migrol, Energie 360°, IWB, Shell)
  tarifpflege.py Preise bestätigen, korrigieren, ergänzen (lokales Journal)
  admin.py       Seite „Ladetarife“ für Home Assistant (Ingress)
  templates/dashboard.html
tarife.toml      manuell erfasste Tarife (Preisverlauf, versioniert)
deploy/          Auto-Deploy, systemd, Docker, Home-Assistant-Add-on, cloudflared, git-publish.sh
homeassistant/   HA-Pakete, Dashboard-Reiter und Befund für den Hoval-Kessel (Modbus, nur lesen),
                 Pakete und Reiter „Strom & Heizstäbe“, „PV-Vorhersage“, „Ladestationen“
tools/           hoval_probe.py: prüft, welche Hoval-Datenpunkte die Anlage liefert
                 ha_dashboard_view.py: fügt einen Reiter in ein bestehendes HA-Dashboard ein
docs/            Standorte, Datenquellen, Methodik, Betrieb
tests/           Unit-Tests (unittest)
```

## Nächste Schritte

1. Aufzeichnung 4–8 Wochen laufen lassen (Add-on auf dem Pi, seit 29.11.2026). Der
   Feature-Branch ist noch nicht nach `main` gemergt; die Add-on-Option `branch` bestimmt,
   welchem Stand das Add-on folgt.
2. Preise prüfen, in Home Assistant unter „Ladetarife“: die per Webscraping befüllten
   Einträge vor Ort bzw. in der App kontrollieren und bestätigen, die offenen (eCarUp, MOVE)
   an der Station per QR-Code erfassen. Bei den IWB-Ladepunkten meldet die BFE-API
   inzwischen einen anderen Preis als die Webrecherche – entscheiden, welcher gilt. Dabei
   auch die MWST der BFE-API-Tarife kontrollieren
   ([datenquellen.md](docs/datenquellen.md#mwst-in-der-bfe-api-prüfen)).
3. Zugriff auf `stats.jumut.ch` festlegen (öffentlich oder Cloudflare Access). Vor einer
   öffentlichen Publikation die kommerzielle Nutzung beim BFE abklären
   (ich-tanke-strom@bfe.admin.ch).
4. Später: eigene Ladepunkte über EVCC steuern und deren Sitzungen (EVCC-API) mit der
   Umgebung vergleichen; API unter `stats.jumut.ch/api/v1/…`.

Datenquelle: ich-tanke-strom.ch, Bundesamt für Energie BFE.
