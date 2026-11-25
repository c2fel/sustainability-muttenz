#!/usr/bin/env python3
"""Hoval TTE-GW: welche Modbus-Datenpunkte liefert diese Anlage? (nur lesen)

Liest eine kuratierte Liste von Registern aus der offiziellen Hoval-Datenpunktliste
(V2-11-12) genau einmal – mit Pause zwischen den Anfragen, damit Gateway und CAN-Bus nicht
belastet werden: Messwerte und die aktuellen Einstellungen der Heizkreise 1 und 2
(Betriebswahl, Raumtemperaturen, Heizkennlinie, Vorlauf min/max …). Schreibt NIE (nur
Funktionscode 03), auch nicht die als beschreibbar markierten Einstellungen.

Aufruf (auf einem Rechner im gleichen Netz wie das Gateway, nur Python 3 nötig):

    python3 tools/hoval_probe.py <gateway-ip> [--unit 1] [--delay 1.0] [--json probe.json]
                                              [--befund homeassistant/hoval_geprueft.json]

Ausgabe: je Register der umgerechnete Wert oder ein Hinweis. Achtung: Manche Gateways melden
unbekannte Adressen nicht als Fehler, sondern wiederholen den zuletzt gelieferten Wert. Das
Skript erkennt das mit einer Gegenprobe und markiert solche Adressen als "wiederholt …".
Mit --json zusätzlich als Datei; --befund schreibt den kompakten Stand je Adresse, an dem
sich das HA-Paket misst (es darf nur Adressen mit Status "ok" verwenden).
"""

from __future__ import annotations

import argparse
import json
import socket
import struct
import sys
import time

# (Register, Typ, Dezimalstellen, Einheit, Name) – WEZ-Basismodul Unit 1, Hoval-Liste V2-11-12
REGISTERS = [
    (1477, "S16", 1, "°C", "AF1 Aussenfühler 1"),
    (1509, "S16", 1, "°C", "AF2 Aussenfühler 2"),
    (18722, "U8", 0, "", "Status Wärmeerzeugerregelung"),
    (18723, "U8", 0, "", "FA-Status"),
    (18724, "S16", 1, "°C", "Wärmeerzeuger-Soll"),   # Liste sagt Dezimal 0, Anlage liefert Zehntel
    (18725, "S16", 1, "°C", "Wärmeerzeuger-Ist"),
    (18726, "U8", 0, "%", "Modulation"),
    (18742, "S16", 1, "°C", "Rücklauftemperatur Wärmeerzeuger"),
    (18739, "U8", 0, "%", "Pumpe Wärmeerzeuger"),
    (18731, "U32", 1, "kW", "Aktuelle Leistung Heizen"),
    (1505, "U32", 3, "MWh", "Wärmemenge Heizen"),
    (1507, "U32", 0, "h", "Betriebsstunden Wärmeerzeuger"),
    (1518, "U32", 0, "", "Schaltzyklen Wärmeerzeuger"),
    (18727, "U32", 0, "h", "Betriebsstunden Wärmeerzeuger >50%"),
    (18729, "U32", 0, "", "Schaltzyklen Wärmeerzeuger >50%"),
    (18760, "S16", 1, "°C", "Anlage Vorlauftemperatur Heizen"),
    (1501, "U8", 0, "", "Status Heizkreisregelung HK1"),
    (1513, "S16", 1, "°C", "Vorlauf-Ist HK1"),
    (19562, "S16", 1, "°C", "Vorlauf-Soll HK1"),
    (19610, "S16", 1, "°C", "Rücklauf-Ist HK1"),
    (1502, "U8", 0, "", "Status Heizkreisregelung HK2"),
    (1514, "S16", 1, "°C", "Vorlauf-Ist HK2"),
    (19563, "S16", 1, "°C", "Vorlauf-Soll HK2"),
    (1493, "S16", 1, "°C", "Raum-Soll HK1 (aktuell wirksam)"),
    (1494, "S16", 1, "°C", "Raum-Soll HK2 (aktuell wirksam)"),
    (19658, "S8", 0, "%", "Mischer HK1"),
    (19659, "S8", 0, "%", "Mischer HK2"),
    (19706, "U8", 0, "", "Pumpe HK1"),
    (19707, "U8", 0, "", "Pumpe HK2"),
    (1504, "U8", 0, "", "Status Warmwasserregelung"),
    (1499, "S16", 1, "°C", "Warmwasser-Soll"),
    (1500, "S16", 1, "°C", "Warmwasser-Ist SF"),
    (19754, "U8", 0, "", "SLP Warmwasser-Ladepumpe"),
    (1528, "U8", 0, "", "Brennerflamme (Automat)"),
    (1525, "S16", 1, "°C", "WEZ-Temperatur (Automat)"),
    (1526, "S16", 1, "°C", "Abgastemperatur RS485 (Automat)"),
    (1535, "S16", 1, "°C", "Rücklauftemperatur (Automat)"),
    (1536, "U8", 0, "%", "WEZ-Leistung (Automat)"),
    (1539, "U8", 0, "", "WEZ-Status / Brennerstatus (Automat)"),
    (1534, "U8", 0, "", "Fehlercode vom Automaten"),
    (1573, "U16", 0, "", "Aktiver Fehler 1 – Fehlercode"),
    (27534, "U8", 0, "", "Sammelstörung Störmeldeausgang"),
]

# Einstellungen Heizkreise / Wärmeerzeuger (in der Liste "Writable: Yes") – hier NUR gelesen
CONFIG_REGISTERS = [
    (1478, "U8", 0, "", "Betriebswahl Heizkreis 1"),
    (1479, "U8", 0, "", "Betriebswahl Heizkreis 2"),
    (27510, "U8", 0, "", "Regelstrategie HK1 (VL-Sollwertbestimmung)"),
    (27511, "U8", 0, "", "Regelstrategie HK2 (VL-Sollwertbestimmung)"),
    (1481, "S16", 1, "°C", "Normal-Raumtemperatur HK1"),
    (1482, "S16", 1, "°C", "Spar-Raumtemperatur HK1"),
    (1483, "S16", 1, "°C", "Normal-Raumtemperatur HK2"),
    (1484, "S16", 1, "°C", "Spar-Raumtemperatur HK2"),
    (30612, "S8", 0, "°C", "Heizkennlinie: Auslegepunkt Aussentemperatur"),
    (30615, "S16", 1, "°C", "Heizkennlinie: Auslegepunkt Vorlauftemperatur"),
    (30618, "S16", 1, "°C", "Heizkennlinie: Fusspunkt Vorlauftemperatur"),
    (30687, "S16", 1, "°C", "Vorlauf Minimaltemperatur"),
    (30690, "S16", 1, "°C", "Vorlauf Maximaltemperatur"),
    (30684, "S16", 1, "K", "Überhöhung/Abschlag VL-Sollwert"),
    (1490, "S16", 1, "°C", "Vorlauf-Soll Konstantanforderung HK1"),
    (1491, "S16", 1, "°C", "Vorlauf-Soll Konstantanforderung HK2"),
    (1561, "U8", 0, "", "Betriebswahl Wärmeerzeuger"),
    (27549, "S16", 1, "°C", "Aussentemperatur Freigabe Wärmeerzeuger"),
]

STATUS_HK = {0: "Abgeschaltet", 1: "Normal Heizbetrieb", 2: "Komfort Heizbetrieb",
             3: "Spar Heizbetrieb", 4: "Frostbetrieb", 5: "Zwangsabnahme", 6: "Zwangsdrosselung",
             7: "Ferienbetrieb", 8: "Partybetrieb", 12: "Störung", 13: "Handbetrieb",
             23: "Heizbetrieb Extern/Konstantanforderung"}
STATUS_WW = {0: "Abgeschaltet", 1: "Normal Ladebetrieb", 2: "Komfort Ladebetrieb",
             3: "Zwangsdrosselung", 4: "Zwangsladung", 5: "Störung", 6: "WW-Entnahme",
             7: "Warnung", 8: "Reduzierter Ladebetrieb"}
BETRIEBSWAHL_HK = {0: "Standby", 1: "Woche 1", 2: "Woche 2", 4: "Konstant", 5: "Sparbetrieb",
                   7: "Handbetrieb Heizen", 8: "Handbetrieb Kühlen"}
REGELSTRATEGIE = {0: "Reine Witterungsführung", 1: "Witterungsführung mit Raumaufschaltung",
                  2: "Reine Raumregelung", 3: "Konstantregelung",
                  4: "Witterung Heizen + Konstant Kühlen", 5: "Witterung+Raum Heizen + Konstant Kühlen"}
BETRIEBSWAHL_WEZ = {0: "Deaktiviert", 1: "Automatik", 4: "Heizen (manuell)", 5: "Kühlen (manuell)"}
TEXTS = {1501: STATUS_HK, 1502: STATUS_HK, 1504: STATUS_WW, 1478: BETRIEBSWAHL_HK,
         1479: BETRIEBSWAHL_HK, 27510: REGELSTRATEGIE, 27511: REGELSTRATEGIE, 1561: BETRIEBSWAHL_WEZ}
# Kontrollregister für die Wiederholungs-Erkennung (Standardblock, auf jedem WEZ-Modul vorhanden)
CONTROLS = (1481, 1499)
ECHO_TEXT = "wiederholt den vorherigen Wert – Adresse wird vom Gateway nicht bereitgestellt"
EXCEPTIONS = {1: "illegal function", 2: "illegal data address (nicht vorhanden)",
              3: "illegal data value", 4: "device failure", 6: "busy", 11: "gateway target no response"}


class ModbusError(Exception):
    pass


def read_holding(sock: socket.socket, tid: int, unit: int, address: int, count: int) -> list[int]:
    """Modbus TCP, Funktionscode 03 (Read Holding Registers)."""
    pdu = struct.pack(">BHH", 3, address, count)
    sock.sendall(struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu)
    while True:
        header = _recv(sock, 7)
        rtid, _pid, length, _unit = struct.unpack(">HHHB", header)
        body = _recv(sock, length - 1)
        if rtid == tid:
            break  # sonst: verspätete Antwort auf eine frühere Anfrage – verwerfen
    if body[0] & 0x80:
        code = body[1]
        raise ModbusError(f"Exception {code}: {EXCEPTIONS.get(code, '?')}")
    nbytes = body[1]
    return list(struct.unpack(f">{nbytes // 2}H", body[2:2 + nbytes]))


def _recv(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Verbindung geschlossen")
        buf += chunk
    return buf


def run(host: str, port: int, unit: int, todo: list, delay: float, timeout: float,
        max_failures: int = 3, out=print, controls: tuple = CONTROLS) -> tuple[list[dict], bool]:
    """Liest alle Einträge aus ``todo`` je einmal. Bricht ab, wenn ``max_failures`` Anfragen
    hintereinander unbeantwortet bleiben (Gateway nicht weiter belasten).

    Manche TTE-GW beantworten unbekannte Adressen nicht mit einem Fehler, sondern wiederholen
    den zuletzt gelieferten Wert. Ist ein Wert gleich dem vorherigen, wird deshalb mit einem
    Kontrollregister gegengeprüft (max. 2 Zusatzanfragen) und der Eintrag bei einer
    Wiederholung als ``echo`` markiert.

    Rückgabe: (Ergebnisse, abgebrochen)."""
    results: list[dict] = []
    failures = 0
    section = None
    last = None                                   # zuletzt vom Gateway geliefertes Wort
    tids = iter(range(1, 60000))
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)

        def read(reg: int, count: int) -> list[int]:
            nonlocal last
            words = read_holding(sock, next(tids), unit, reg, count)
            last = words[-1]
            return words

        def is_echo(reg: int, count: int, words: list[int]) -> tuple[bool, list[int]]:
            """Gegenprobe: Kontrollwert lesen, Ziel erneut lesen. Folgt das Ziel dem
            Kontrollwert, ist es eine Wiederholung."""
            suspect = words[0]
            for control in controls:
                time.sleep(delay)
                cval = read(control, 1)[0]
                if cval != suspect:
                    time.sleep(delay)
                    again = read(reg, count)
                    return all(w == cval for w in again), again
            return False, words                   # kein unterscheidbarer Kontrollwert

        for group, (reg, typ, dec, unit_text, name) in todo:
            if group != section:
                section = group
                out(f"\n== {group}")
            count = 2 if typ in ("U32", "S32") else 1
            entry = {"register": reg, "type": typ, "decimals": dec, "unit": unit_text,
                     "name": name, "group": group}
            try:
                before = last
                words = read(reg, count)
                echo = False
                if controls and before is not None and all(w == before for w in words):
                    echo, words = is_echo(reg, count, words)
                if echo:
                    entry.update(ok=False, echo=True, error=ECHO_TEXT)
                    text = f"– {ECHO_TEXT}"
                else:
                    raw, value = decode(words, typ, dec)
                    entry.update(ok=True, raw=raw, value=value)
                    text = f"{value:g} {unit_text}".strip()
                    if reg in TEXTS:
                        text += f"  ({TEXTS[reg].get(raw, '?')})"
                failures = 0
            except ModbusError as exc:          # Gateway hat geantwortet: Datenpunkt fehlt
                entry.update(ok=False, error=str(exc))
                text = f"– {exc}"
                failures = 0
            except OSError as exc:              # Zeitüberschreitung / Verbindung weg
                entry.update(ok=False, error=f"keine Antwort ({exc})")
                text = f"– keine Antwort ({exc})"
                failures += 1
            results.append(entry)
            out(f"{reg:>6}  {name:<46} {text}")
            if failures >= max_failures:
                out(f"\nAbbruch: {failures} Anfragen hintereinander ohne Antwort.")
                return results, True
            time.sleep(delay)
    return results, False


def befund(results: list[dict], datum: str) -> dict:
    """Kompakter Befund je Register (für die Versionierung, ohne Netzwerkangaben):
    ``ok`` | ``nicht bereitgestellt`` (Gateway wiederholt nur) | ``fehler``."""
    register = {}
    for r in results:
        if r.get("ok"):
            e = {"name": r["name"], "status": "ok", "wert": r["value"], "einheit": r["unit"]}
        else:
            e = {"name": r["name"], "status": "nicht bereitgestellt" if r.get("echo") else "fehler",
                 "hinweis": r.get("error", "")}
        register[str(r["register"])] = e
    return {"datum": datum, "quelle": "tools/hoval_probe.py", "register": register}


def decode(words: list[int], typ: str, decimals: int):
    if typ in ("U32", "S32"):
        raw = (words[0] << 16) | words[1]
        if typ == "S32" and raw >= 1 << 31:
            raw -= 1 << 32
    else:
        raw = words[0]
        if typ == "S16" and raw >= 1 << 15:
            raw -= 1 << 16
        elif typ == "S8":
            raw = raw - (1 << 16) if raw >= 1 << 15 else (raw - (1 << 8) if raw >= 1 << 7 else raw)
    value = raw / (10 ** decimals) if decimals else raw
    return raw, value


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("host")
    ap.add_argument("--port", type=int, default=502)
    ap.add_argument("--unit", type=int, default=1, help="Modbus Unit-ID (bei TCP laut Hoval meist irrelevant)")
    ap.add_argument("--delay", type=float, default=1.0, help="Pause zwischen Anfragen in s (min. 0.5)")
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--json", help="Ergebnis zusätzlich als JSON speichern")
    ap.add_argument("--befund", help="kompakten Befund je Register als JSON speichern "
                                     "(z.B. homeassistant/hoval_geprueft.json)")
    ap.add_argument("--no-config", action="store_true",
                    help="Einstellungen (Heizkennlinie, Betriebswahl …) nicht abfragen")
    args = ap.parse_args()
    delay = max(0.5, args.delay)

    todo = [("Messwerte", r) for r in REGISTERS]
    if not args.no_config:
        todo += [("Einstellungen (nur gelesen)", r) for r in CONFIG_REGISTERS]
    results, aborted = run(args.host, args.port, args.unit, todo, delay, args.timeout,
                           out=lambda s: print(s, flush=True))

    ok = sum(r["ok"] for r in results)
    print(f"\n{ok} von {len(results)} Datenpunkten lesbar.")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"host": args.host, "unit": args.unit, "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "aborted": aborted, "results": results}, f, ensure_ascii=False, indent=1)
        print(f"Gespeichert: {args.json}")
    if args.befund and not aborted:
        with open(args.befund, "w", encoding="utf-8") as f:
            json.dump(befund(results, time.strftime("%Y-%m-%d")), f, ensure_ascii=False, indent=1)
            f.write("\n")
        print(f"Befund gespeichert: {args.befund}")
    return 0 if ok and not aborted else 1


if __name__ == "__main__":
    sys.exit(main())
