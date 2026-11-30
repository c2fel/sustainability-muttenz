# Ladestationen in Home Assistant: Reiter „Ladestationen“ und Tarifpflege

Die Ladestatistik läuft als Add-on auf dem Raspberry Pi mit Home Assistant OS. In Home
Assistant erscheint sie an zwei Stellen:

* **Reiter „Ladestationen“** im Dashboard „Jumut AG“: wie stark die Ladepunkte in drei
  Zonen gerade belegt sind, wie die Auslastung von Standort und Preis abhängt, und welche
  Ladepunkte neu dazugekommen sind.
* **„Ladetarife“ in der Seitenleiste** (Adresse `/app/local_ladestatistik`): Preise
  bestätigen, korrigieren und ergänzen; dazu der ausführliche Bericht (Wochenraster,
  Preisvergleich, alle Ladepunkte der Gemeinde).

Beides bleibt im eigenen Netz. `stats.jumut.ch` und der Cloudflare-Tunnel sind dafür nicht
nötig (siehe [inbetriebnahme.md](inbetriebnahme.md), falls der Bericht später öffentlich
werden soll).

| Datei | Zweck |
|---|---|
| `deploy/homeassistant-addon/ladestatistik/` | das Add-on (vier Dateien) |
| `ladestatistik/hafeed.py` | schreibt `status.json` und `kennzahlen.json` für Home Assistant |
| `ladestatistik/tarifpflege.py` | Regeln der Tarifpflege, lokales Journal |
| `ladestatistik/admin.py` | die Seite „Ladetarife“ |
| `homeassistant/packages/ladestationen.yaml` | 12 Sensoren (REST) |
| `homeassistant/dashboards/ladestationen_view.yaml` | der Reiter (nur Standardkarten) |
| `tests/test_hafeed.py`, `test_tarifpflege.py`, `test_admin.py`, `test_addon.py`, `test_ladestationen_ha.py` | Tests |

## Wie die Teile zusammenhängen

```
ich-tanke-strom.ch (BFE) ──► Collector ──► SQLite
                                 │ nach jedem Abruf          alle 15 min
                                 ▼                               ▼
                    site/…/data/status.json      publish ──► kennzahlen.json, Bericht
                                 │                               │
              Webserver :8099 (nur lesen) ◄──────────────────────┘
                                 ▲
        Home Assistant: REST-Sensoren (60 s / 5 min) ──► Reiter „Ladestationen“

Preisseiten der Betreiber ──► Preis-Check (täglich) ──┐
tarife.toml (Repo, Webrecherche, ungeprüft) ──────────┼──► Seite „Ladetarife“ :8100
tarife_lokal.json (Pi, Ihre Entscheide) ◄─────────────┘    (nur über Home Assistant)
```

* Home Assistant fragt nur das eigene Add-on ab, nichts im Internet. Der Abruf einer Datei
  von wenigen Kilobyte pro Minute belastet den Pi nicht.
* Sind die Dateien älter als 15 Minuten (Status) bzw. 1 Stunde (Kennzahlen), zeigen die
  Sensoren „nicht verfügbar“ statt eines alten Standes.

## Zonen

Die Ladepunkte gehören nach ihrer Luftlinie zum Standort zu genau einer Zone:

| Zone | Grenze | Stand 30.11.2026 |
|---|---|---|
| **Nah** | näher als 300 m | 3 Ladepunkte an 2 Standorten |
| **Umgebung** | 300 m bis und mit 1 km | 13 Ladepunkte an 5 Standorten |
| **Gemeinde** | alle übrigen in Muttenz | 24 Ladepunkte an 10 Standorten |

Die Grenzen stehen in der `config.toml` des Add-ons (`near_radius_m`, `area_radius_m`).

* **Belegung** = Anteil der betriebsbereiten Ladepunkte, die gerade belegt sind (in
  Prozent). Gestörte Ladepunkte und solche ohne aktuellen Status zählen nicht mit.
* **Auslastung** = derselbe Anteil über die Zeit, höchstens die letzten 28 Tage.

## Der Reiter

* **Belegung jetzt:** drei Anzeigen in Prozent (Nah, Umgebung, Gemeinde), darunter je Zone
  „x von y frei“.
* **Auslastung über 28 Tage:** je Zone, dazu die Zahl der Ladepunkte im Katalog.
* **Tarife:** wie viele Tarifgruppen zu prüfen sind und wie viele keinen Preis haben. Ein
  Tipp auf die Kachel öffnet „Ladetarife“.
* **Belegung nach Zone:** Verlauf in Prozent über drei Tage und das Tagesmittel über 30
  Tage. Diese Verläufe zeichnet Home Assistant selbst auf.
* **Auslastung nach Preisklasse:** Tabelle mit Balken, siehe unten.
* **Standorte in Nah und Umgebung:** Zone, Distanz, Stand von jetzt, Auslastung,
  Ladevorgänge, Standzeit, Tarif und Stand des Preises. Ein neuer Standort erscheint von
  selbst.
* **Neue und verschwundene Ladepunkte:** siehe unten.

Der Status kommt vom Betreiber über das BFE und ist ein bis zwei Minuten alt.

### Auslastung nach Preisklasse

Die Ladepunkte sind nach dem Preis eines typischen Ladevorgangs eingeteilt: Kosten pro kWh
für „Einkauf, 1 h, 10 kWh“ inklusive Zeit- und Startgebühren. Klassen: bis 0.40,
0.40–0.50, 0.50–0.60, über 0.60 CHF/kWh; Schnelllader (DC) und Ladepunkte ohne Preis
stehen in eigenen Zeilen. Je Klasse: Ladepunkte, Standorte, Auslastung mit Balken,
Ladevorgänge je Ladepunkt und Tag, Standzeit.

Warum nicht der reine Energiepreis: Ein Tarif mit 0.39 CHF/kWh und 1.20 CHF/h kostet für
diesen Ladevorgang 0.51 CHF/kWh und gehört damit nicht zu den günstigen. Begründung und
Grenzen der Aussage: [methodik.md](methodik.md#auslastung-je-preisklasse).

### Neue und verschwundene Ladepunkte

Der Collector gleicht den Katalog des BFE alle sechs Stunden ab. Geht in der Gemeinde ein
neuer Ladepunkt online, wird er von da an aufgezeichnet, zählt in seiner Zone mit und
erscheint 30 Tage lang in der Liste „Neu seit …“; unter „Ladetarife“ entsteht eine Gruppe
für seinen Preis. Ladepunkte, die das BFE nicht mehr meldet, stehen als „Nicht mehr
gemeldet seit …“ in derselben Liste. Der Sensor „Ladepunkte im Katalog“ zeigt die Anzahl;
sein Verlauf in Home Assistant macht jede Änderung sichtbar.

## Tarife pflegen

Nicht jeder Betreiber meldet seinen Preis über die BFE-API. Die Seite „Ladetarife“ führt
jede Gruppe von Ladepunkten mit gleichem Preis in einem von fünf Zuständen:

| Zustand | Bedeutung | Was Sie tun |
|---|---|---|
| **Website weicht ab** | die Preisseite des Betreibers zeigt einen anderen Preis als erfasst | Website-Preis übernehmen oder den erfassten bestätigen |
| **ungeprüft** | Preis aus der Webrecherche, noch von niemandem bestätigt | an der Station oder in der App vergleichen, dann bestätigen oder ändern |
| **fehlt** | kein Preis bekannt (meist nur in einer App sichtbar) | Preis nachschlagen und erfassen |
| **bestätigt** | von Ihnen bestätigt oder selbst erfasst | nichts |
| **BFE-API** | der Betreiber meldet den Preis selbst | nichts; nur ändern, wenn er nachweislich falsch ist |

Es gilt immer der **Ad-hoc-Preis**: ohne Abo und ohne Konto, in CHF inkl. MWST.

Aktionen:

* **Preis stimmt – bestätigen:** Preis und Gültigkeitsdatum bleiben, der Eintrag gilt als
  geprüft. Freiwillig mit Angabe, wo geprüft wurde.
* **Preis ändern / Preis erfassen:** Energie, Zeitpreis, Blockiergebühr (mit „ab Minute“),
  Startgebühr, „gültig ab“, Quelle. Mit dem bisherigen Datum ersetzt der neue Preis den
  alten (er war von Anfang an falsch). Mit einem neuen Datum entsteht eine Preisänderung;
  der Bericht vergleicht dann die Auslastung vorher und nachher.
* **Website-Preis übernehmen:** erscheint bei „Website weicht ab“; gilt ab heute.
* **Preis der BFE-API verwenden:** erscheint, wenn der Betreiber inzwischen selbst einen
  Preis meldet – für alle Ladepunkte der Gruppe denselben. Der recherchierte Preis wird
  aufgehoben; künftige Änderungen der API kommen von selbst.
* **Zurücknehmen:** macht jede dieser Entscheidungen rückgängig; es gilt wieder der Stand
  davor.
* **Preisseiten jetzt abrufen:** liest die Preisseiten von Migrol, Energie 360°, IWB und
  Shell neu (höchstens alle zehn Minuten; sonst täglich von selbst). Der Abruf läuft im
  Hintergrund; die Seite nach einer Minute neu laden. Ist eine Preisseite nicht erreichbar,
  gilt ihr letzter gelesener Stand weiter, mit einem Hinweis.

Regeln:

* Ein erfasster Preis geht dem Preis der BFE-API vor – auch ein ungeprüfter. Meldet die
  API etwas anderes, steht das fett beim Eintrag.
* Weicht Ihr bestätigter Preis bewusst von der Website ab, meldet sich der Eintrag erst
  wieder, wenn sich die Website ändert.
* Ein neuer Preis kann nicht vor dem bisherigen Eintrag beginnen: Es gilt immer der Eintrag
  mit dem jüngsten Datum.
* Bestätigen, Übernehmen und „Preis der BFE-API verwenden“ gelten dem, was die Seite beim
  Laden gezeigt hat. Hat sich in der Zwischenzeit etwas geändert (neuer Website-Preis,
  neue `tarife.toml`), lehnt die Seite ab und bittet, neu zu prüfen.
* Preise für Apps und geschützte Bereiche (eCarUp, MOVE, AVIA VOLT) werden nicht
  automatisch abgefragt; viele Apps verbieten das. Diese Preise erfassen Sie von Hand.

### Wo die Entscheide liegen

Alles, was auf der Seite erfasst wird, steht im **lokalen Journal**
`/addon_configs/local_ladestatistik/tarife_lokal.json` auf dem Pi (über „Lokale Änderungen
herunterladen“ als Datei erhältlich, unverändert, auch wenn sie beschädigt wäre). `tarife.toml` im Repo bleibt unverändert; das Journal
wird darübergelegt. Das Journal ist in den Backups des Add-ons enthalten. Ein unlesbares
Journal hält die Auswertung nicht auf: Es wird beim nächsten Speichern als
`tarife_lokal.json.defekt-…` aufbewahrt. Einzelne fehlerhafte Einträge (etwa nach einer
Bearbeitung von Hand) werden übersprungen und auf der Seite gemeldet.

Nach einer Änderung rechnet das Add-on Bericht und Kennzahlen sofort neu; der Reiter zeigt
sie innert fünf Minuten. Eine Sperre sorgt dafür, dass ein gleichzeitig laufender Lauf nach
Zeitplan den neuen Stand nicht mit dem alten überschreibt.

### Zugriff

Die Seite ist nur über Home Assistant erreichbar (Ingress): Home Assistant meldet an, das
Add-on nimmt Verbindungen ausschliesslich vom Ingress-Proxy des Supervisors an, und Port
8100 ist nach aussen nicht geöffnet. Standardmässig sehen nur Administratoren den Eintrag
in der Seitenleiste. Port 8099 liefert Bericht und Daten nur lesend aus.

## Installieren

Voraussetzung: Home Assistant OS, Zugang zum Terminal (Add-on „Terminal & SSH“ oder
„Advanced SSH & Web Terminal“). Vorher ein Backup anlegen.

1. **Add-on-Dateien** nach `/addons/ladestatistik/` laden (vier Dateien, siehe
   [inbetriebnahme.md](inbetriebnahme.md#c--home-assistant-os-lokales-add-on)).
2. **Add-on installieren:** Einstellungen → Apps (früher „Add-ons“) → Store → ⋮ → „Nach
   Updates suchen“ → „Ladestatistik Muttenz“ → Installieren (baut das Image, einige
   Minuten). Im Reiter „Konfiguration“ den Branch setzen, „In der Seitenleiste anzeigen“
   einschalten, dann starten. Das Protokoll zeigt `Dienste gestartet (Stand …)`.
   Im Terminal: `ha store reload`, `ha apps install local_ladestatistik`,
   `ha apps start local_ladestatistik`.
3. **Paket:** `homeassistant/packages/ladestationen.yaml` nach `/config/packages/`
   kopieren, `ha core check`, dann Entwicklerwerkzeuge → YAML → „REST-Entitäten und
   Benachrichtigungsdienste“ neu laden. Ein Neustart ist nicht nötig.
4. **Reiter:** Dashboard → Stift → ⋮ → „Raw-Konfigurationseditor“, den Inhalt von
   `homeassistant/dashboards/ladestationen_view.yaml` als Eintrag unter `views:` einfügen.
   Oder mit `python3 tools/ha_dashboard_view.py
   /config/.storage/lovelace.dashboard_heizung
   homeassistant/dashboards/ladestationen_view.yaml` und danach `ha core restart`.

Der Status ist nach ein bis zwei Minuten da, die erste Auslastungszahl nach etwa einer
Viertelstunde. „Ladevorgänge pro Tag“ erscheint ab einem halben Tag Aufzeichnung.
Aussagekräftig wird die Auslastung nach einigen Wochen
([methodik.md](methodik.md#wie-viele-daten-braucht-es)).

Rückbau: Reiter im Dashboard löschen, Paketdatei löschen und „REST-Entitäten“ neu laden,
Add-on deinstallieren. Datenbank und Journal liegen in
`/addon_configs/local_ladestatistik/`.

## Andere Grenzen

Zonen und Preisklassen sind Einstellungen des Add-ons
(`/addon_configs/local_ladestatistik/config.toml`: `near_radius_m`, `area_radius_m`,
`price_class_bounds`); nach einer Änderung das Add-on neu starten. Die Namen der Zonen im
Reiter stehen in `ladestationen_view.yaml`.

## Noch offen

* Eigene Ladepunkte (EVCC) im selben Reiter zeigen.
* Öffentlicher Zugang über `stats.jumut.ch`: bewusst zurückgestellt.

## Testprotokoll

**29.11.2026, vor dem Einspielen (Mac, echte Daten des BFE):**

* Ein Durchlauf des Collectors: 40 Ladepunkte in der Gemeinde, 11 im Nahbereich an 5
  Standorten. `status.json` zeigte „9 von 11 frei“.
* Preisseiten von Migrol, Energie 360°, IWB und Shell gelesen: alle 14 verknüpften Werte
  stimmen mit `tarife.toml` überein.
* Befund: Für die IWB-Ladepunkte meldet die BFE-API inzwischen einen eigenen Tarif, der vom
  recherchierten abweicht. Die Seite „Ladetarife“ zeigt beide; die Entscheidung liegt bei
  der Person, die die Preise prüft. Für AVIA VOLT (Trimag) meldet die API jetzt ebenfalls
  einen Preis.

**29.11.2026, an der Anlage (Home Assistant 2026.11.0, Raspberry Pi 5):**

* Sicherung vorher: `vor-ladestatistik-2026-11-29`.
* Add-on 0.3.0 gebaut, eingestellt und gestartet: Collector, Webserver und Verwaltungsseite
  laufen; Katalog mit 40 Ladepunkten, 11 im Nahbereich. Der Preis-Check lief drei Minuten
  nach dem Start, alle verknüpften Werte stimmen.
* Zugriffsschutz geprüft: Die Verwaltungsseite antwortet auf einen direkten Aufruf aus dem
  internen Netz mit 403 (lesen und schreiben), Port 8100 ist am Gerät nicht geöffnet, Port
  8099 nimmt keine Schreibzugriffe an.
* Paket über „REST-Entitäten neu laden“ geladen, ohne Neustart: 16 Sensoren mit Werten
  („9 von 11 frei“); Kennzahlen ohne Daten sind „nicht verfügbar“. Die übrigen
  REST-Sensoren der Anlage liefen weiter. Kein Eintrag im Protokoll von Home Assistant.
* Reiter über die Schnittstelle des Raw-Konfigurationseditors angefügt; die anderen Reiter
  sind unverändert (verglichen).
* Im Browser geprüft: Reiter mit allen Kacheln; „Ladetarife“ in der Seitenleiste; ein Preis
  zur Probe bestätigt und wieder zurückgenommen (Journal danach leer); der Bericht öffnet
  sich innerhalb von Home Assistant.
* Aktualisierung geprüft: Ein neuer Stand wurde vom Add-on erkannt, mit allen Tests geprüft
  (88 davon brauchen Jinja2/PyYAML und überspringen sich im Add-on) und ausgerollt.
* Der Code wurde vor dem Abschluss unabhängig durchgesehen; die Befunde (Datum vor dem
  bisherigen Eintrag, misslungener Preis-Abruf, veraltete Seite, von Hand veränderte
  Dateien, Reihenfolge gleichzeitiger Läufe) sind behoben und mit Tests belegt.
* Solange dieser Stand nicht auf GitHub liegt, holt das Add-on den Code aus einem lokalen
  Repo auf dem Pi (`repo.git` im Ordner des Add-ons, Option `repository`). Danach die
  Optionen auf das GitHub-Repo und den Branch umstellen und das Add-on neu starten.

**30.11.2026, an der Anlage:**

* Sicherung vorher: `vor-zonen-und-pv-2026-11-30` (Konfiguration von Home Assistant und das
  Add-on mit seinen Daten). Das Journal mit den 19 erfassten Preisen blieb unverändert.
* Dashboard in „Jumut AG“ umbenannt (Adresse `/dashboard-heizung` unverändert).
* Drei Zonen, Auslastung je Preisklasse und die Liste neuer Ladepunkte eingeführt; die
  Sensoren je Standort und die absolute Belegung sind dafür entfallen (13 Einträge von
  gestern aus Home Assistant entfernt, keine Reparaturmeldung).
* `config.toml` des Add-ons: `near_radius_m = 300`, `area_radius_m = 1000`,
  `focus_radius_m = 1000` (vorher 800; Kopie `config.toml.vor-zonen-2026-11-30` daneben).
* Stand der Zonen: Nah 3 Ladepunkte an 2 Standorten, Umgebung 13 an 5, Gemeinde 24 an 10.
* Preisklassen nach knapp sieben Stunden Aufzeichnung (noch nicht aussagekräftig): bis
  0.40 CHF/kWh 11 Ladepunkte mit 7 % Auslastung, 0.50–0.60 CHF/kWh 24 Ladepunkte mit 20 %,
  über 0.60 CHF/kWh 1 Ladepunkt, Schnelllader 4 Ladepunkte mit 5 %.
* Im Browser geprüft: drei Anzeigen in Prozent, je Zone „x von y frei“, Tabelle der
  Preisklassen mit Balken, Tabelle der sieben Standorte mit dem Stand von jetzt, Liste der
  Änderungen im Katalog; nach dem ersten Stundenlauf der Statistik auch das Tagesmittel der
  Belegung je Zone.
