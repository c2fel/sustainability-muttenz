"""Tarifpflege: Preise bestätigen, korrigieren und ergänzen.

Nicht jeder Betreiber liefert seinen Preis über die BFE-API. Für die übrigen gibt es drei
Wege zum Preis:

* ``tarife.toml`` im Repo: Erstbefüllung aus den Preisseiten der Betreiber (ungeprüft),
* der Preis-Watcher (``pricewatch``): liest diese Preisseiten täglich neu,
* die Person vor Ort: bestätigt, korrigiert oder ergänzt, was nur in einer App steht.

Was die Person entscheidet, steht im **lokalen Journal** (``tarife_lokal.json`` neben der
Konfiguration). ``tarife.toml`` bleibt unverändert; das Journal wird darübergelegt
(``config.load``). Jeder Journal-Eintrag ist ein vollständiger ``[[manual_tariff]]``-Eintrag:

* **bestätigt**   gleiche Preise und gleiches ``valid_from`` wie bisher, ``verified = true``
* **korrigiert**  neue Preise; mit dem bisherigen ``valid_from`` ersetzt er den alten Eintrag
                  (Fehler behoben), mit einem neuen Datum entsteht eine Preisänderung
* **ergänzt**     erster Preis für eine Gruppe ohne Tarif
* **website**     Preis der Betreiber-Website übernommen (Preisänderung ab heute)
* **api**         ``use_api = true``: der erfasste Preis wird aufgehoben, es gilt der Preis,
                  den der Betreiber über die BFE-API meldet

Eine *Gruppe* sind Ladepunkte mit derselben Tarifsituation (gleicher Eintrag bzw. gleicher
API-Tarif am gleichen Standort). Der Zustand einer Gruppe:

``abweichung``  Website zeigt einen anderen Preis als erfasst – prüfen
``ungeprueft``  Preis aus Webrecherche, noch von niemandem bestätigt
``fehlt``       kein Preis bekannt
``bestaetigt``  von einer Person bestätigt oder selbst erfasst
``api``         Preis aus der BFE-API
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import re
import secrets
import shutil
from collections import defaultdict
from pathlib import Path

from . import analyze as A
from . import pricewatch
from .config import Config, read_journal
from .hafeed import STATE_ORDER
from .tariffs import TZ, describe, summarize

# Feld, Bezeichnung, Einheit, kleinster und grösster plausibler Wert
FIELDS = [
    ("energy_chf_kwh", "Energie", "CHF/kWh", 0.0, 5.0),
    ("time_chf_h", "Zeitpreis ab Beginn", "CHF/h", 0.0, 100.0),
    ("blocking_chf_h", "Blockiergebühr", "CHF/h", 0.0, 200.0),
    ("blocking_after_min", "Blockiergebühr ab Minute", "min", 0.0, 1440.0),
    ("flat_chf", "Startgebühr pro Ladevorgang", "CHF", 0.0, 100.0),
]
PRICE_KEYS = ("energy_chf_kwh", "time_chf_h", "blocking_chf_h", "flat_chf")
COPY_KEYS = tuple(f[0] for f in FIELDS) + ("blocking_start", "blocking_end", "source", "url",
                                             "note", "watch")
MAX_SOURCE, MAX_NOTE, MAX_URL = 300, 500, 300
EARLIEST = "2020-01-01"


def today() -> str:
    return dt.datetime.now(TZ).date().isoformat()


def ch_date(day: str | None) -> str:
    """``2026-11-06`` (auch mit Uhrzeit dahinter) -> ``6.11.2026``."""
    if not day:
        return ""
    try:
        y, m, d = str(day)[:10].split("-")
        return f"{int(d)}.{int(m)}.{y}"
    except ValueError:
        return str(day)


def group_id(evse_ids) -> str:
    return "g" + hashlib.sha1("|".join(sorted(evse_ids)).encode()).hexdigest()[:10]


def _stand(g: dict) -> str:
    """Fingerabdruck dessen, was die Seite zu einer Gruppe zeigt. Eine Aktion gilt nur,
    wenn er beim Absenden noch stimmt (sonst würde etwas anderes bestätigt als gelesen)."""
    shown = [g["kind"], g["valid_from"], g["values"], g["tariff"], g["api_tariff"], g["api_all"],
             g["local_id"], [(w["field"], w["value"], w["status"]) for w in g["website"]]]
    return hashlib.sha1(json.dumps(shown, sort_keys=True, default=str).encode()).hexdigest()[:12]


# ------------------------------------------------------------------- Preis-Snapshot

def snapshot_dir(cfg: Config) -> Path:
    return cfg.cache_dir.parent / "pricewatch"


def latest_snapshot(cfg: Config) -> tuple[str, dict] | None:
    """Neuester Abruf der Preisseiten: ``(Datum, {quelle: {values, error, url, …}})``."""
    return pricewatch.latest_snapshot(snapshot_dir(cfg))


def _same(a, b) -> bool:
    return abs(float(a) - float(b)) < 0.005


def _website(spec: dict, snap: dict) -> list[dict]:
    out = []
    for field, ref in (spec.get("watch") or {}).items():
        src, _, key = str(ref).partition(":")
        res = snap.get(src) or {}
        scraped = (res.get("values") or {}).get(key)
        cur = spec.get(field)
        if scraped is None:
            status = "fehler" if res.get("error") else "unbekannt"
        elif cur is not None and _same(cur, scraped):
            status = "ok"
        else:
            seen = (spec.get("watch_seen") or {}).get(field)
            status = "bekannt" if seen is not None and _same(seen, scraped) else "abweichung"
        out.append({"field": field, "ref": ref, "value": scraped, "status": status,
                    "url": res.get("url")})
    return out


# --------------------------------------------------------------------------- Gruppen

def _power(rows: list[dict]) -> str:
    c: dict[tuple, int] = defaultdict(int)
    for r in rows:
        dc = (r.get("power_type") or "").upper().startswith("DC")
        c[(r.get("power_kw") or 0, "DC" if dc else "AC")] += 1
    return ", ".join(f"{n} × {kw:g} kW {kind}" for (kw, kind), n in
                     sorted(c.items(), key=lambda kv: (kv[0][1], kv[0][0])))


def groups(conn, cfg: Config, snapshot: dict | None = None, at: str | None = None) -> list[dict]:
    """Alle Ladepunkte im Scope, gruppiert nach Tarifsituation; Dringendes zuerst."""
    at = at or today()
    at_date = dt.date.fromisoformat(at)
    if snapshot is None:
        snapshot = (latest_snapshot(cfg) or ("", {}))[1]
    meta = A._evse_meta(conn)
    api = A.api_tariffs(conn)
    open_of = {eid: i for i, o in enumerate(cfg.manual_open) for eid in o["evse_ids"]}

    buckets: dict[tuple, list[str]] = defaultdict(list)
    manual, markers = {}, {}
    for eid, m in meta.items():
        man = cfg.manual_tariff_for(eid, at_date)
        marker = None
        if man is not None and man.use_api:
            marker, man = man, None
        if man is not None:
            key = ("manual", id(man))
            manual[key] = man
        elif eid in api:                    # meldet der Betreiber einen Preis, gilt er –
            key = ("api", m.get("site_key"), describe(api[eid]))   # auch bei offenem Eintrag
        elif eid in open_of:
            key = ("open", open_of[eid])
        else:
            key = ("none", m.get("site_key"), (m.get("power_type") or "").upper().startswith("DC"))
        buckets[key].append(eid)
        if marker is not None:
            markers[key] = marker

    out = []
    for key, ids in buckets.items():
        ids.sort()
        rows = [meta[e] for e in ids]
        r0 = min(rows, key=lambda r: (r.get("distance_m") is None, r.get("distance_m") or 0))
        dist = r0.get("distance_m")
        api_t = next((api[e] for e in ids if e in api), None)
        api_all = bool(api_t) and all(e in api and describe(api[e]) == describe(api_t) for e in ids)
        g = {
            "id": group_id(ids), "kind": key[0], "evse_ids": ids,
            "site_key": r0.get("site_key"), "site_name": r0.get("site_name") or "",
            "address": r0.get("address") or "", "operator": r0.get("operator") or "",
            "distance_m": round(dist) if dist is not None else None,
            "is_focus": any(r.get("is_focus") for r in rows), "power": _power(rows),
            "state": "fehlt", "tariff": None, "values": {}, "valid_from": None,
            "source": "", "url": "", "confidence": "", "note": "",
            "api_tariff": describe(api_t) if api_t else None,
            "api_all": api_all,             # alle Ladepunkte der Gruppe, derselbe API-Tarif
            "api_conflict": False,
            "floor": None,                  # frühestes Datum für einen neuen Preis
            "website": [], "local_id": None, "action": None, "verified_on": None,
            "verified_note": "", "spec": {},
        }
        if key in markers:                  # "Preis der API verwenden" wurde gewählt
            mspec = markers[key].spec
            g.update(local_id=mspec.get("_id"), action=mspec.get("_action"),
                     verified_on=mspec.get("verified_on"), floor=markers[key].valid_from)
        if key[0] == "manual":
            man = manual[key]
            spec = man.spec
            g.update(state="bestaetigt" if man.verified else "ungeprueft",
                     tariff=describe(man.tariff), valid_from=man.valid_from, floor=man.valid_from,
                     values={f[0]: spec[f[0]] for f in FIELDS if spec.get(f[0]) is not None},
                     source=spec.get("source") or "", url=spec.get("url") or "",
                     confidence=man.confidence, note=spec.get("note") or "",
                     website=_website(spec, snapshot), local_id=spec.get("_id"),
                     action=spec.get("_action"), verified_on=spec.get("verified_on"),
                     verified_note=spec.get("verified_note") or "", spec=spec)
            if any(w["status"] == "abweichung" for w in g["website"]):
                g["state"] = "abweichung"
            g["api_conflict"] = bool(api_t) and describe(api_t) != g["tariff"]
        elif key[0] == "open":
            entry = cfg.manual_open[key[1]]
            g.update(note=entry.get("note") or "", spec=entry.get("spec") or {})
        elif key[0] == "api":
            sm = summarize(api_t)
            g.update(state="api", tariff=sm["description"],
                     values={f[0]: sm[f[0]] for f in FIELDS if sm.get(f[0]) is not None})
        g["stand"] = _stand(g)
        out.append(g)
    out.sort(key=lambda g: (STATE_ORDER.index(g["state"]), g["distance_m"] is None,
                            g["distance_m"] or 0, g["site_name"], g["evse_ids"]))
    return out


def counts(gruppen: list[dict]) -> dict:
    n = {s: sum(1 for g in gruppen if g["state"] == s) for s in STATE_ORDER}
    return {"gruppen": len(gruppen), "api": n["api"], "bestaetigt": n["bestaetigt"],
            "ungeprueft": n["ungeprueft"], "abweichung": n["abweichung"], "fehlen": n["fehlt"],
            "zu_pruefen": n["ungeprueft"] + n["abweichung"]}


def label(g: dict) -> str:
    place = ", ".join(p for p in (g["site_name"], g["address"]) if p)
    return place + (f" ({g['distance_m']} m)" if g["distance_m"] is not None else "")


# ---------------------------------------------------------------------------- Eingabe

def _text(value, name: str, limit: int) -> str:
    s = re.sub(r"[\r\n\t]", " ", str(value or ""))
    s = re.sub(r"[\x00-\x1f\x7f]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        raise ValueError(f"{name} ist zu lang (höchstens {limit} Zeichen).")
    return s


def _number(form: dict, key: str, name: str, unit: str, lo: float, hi: float) -> float | None:
    raw = str(form.get(key) or "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise ValueError(f"{name}: «{raw[:20]}» ist keine Zahl.")
    if not lo <= value <= hi:
        raise ValueError(f"{name} muss zwischen {lo:g} und {hi:g} {unit} liegen.")
    return value


def _date(raw, heute: str) -> str:
    raw = str(raw or "").strip()
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", raw)
    if m:
        raw = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    try:
        day = dt.date.fromisoformat(raw).isoformat()
    except ValueError:
        raise ValueError("Datum fehlt oder ist ungültig (JJJJ-MM-TT oder TT.MM.JJJJ).") from None
    if day > heute:
        raise ValueError("Das Datum liegt in der Zukunft. Bitte erst eintragen, wenn der Preis gilt.")
    if day < EARLIEST:
        raise ValueError("Das Datum liegt vor 2020 – bitte prüfen.")
    return day


def parse_form(form: dict, heute: str) -> dict:
    """Formularwerte prüfen und in Felder eines Tarif-Eintrags umwandeln."""
    out: dict = {}
    for key, name, unit, lo, hi in FIELDS:
        value = _number(form, key, name, unit, lo, hi)
        if value is not None:
            out[key] = int(value) if key == "blocking_after_min" else value
    if not any(k in out for k in PRICE_KEYS):
        raise ValueError("Mindestens ein Preis ist nötig (für gratis: Energie = 0).")
    if out.get("blocking_chf_h") and not out.get("blocking_after_min"):
        raise ValueError("Blockiergebühr braucht «ab Minute». Gilt sie ab Beginn, bitte als "
                         "Zeitpreis eintragen.")
    if out.get("blocking_after_min") and not out.get("blocking_chf_h"):
        raise ValueError("«Blockiergebühr ab Minute» ohne Blockiergebühr – bitte den Preis "
                         "pro Stunde ergänzen oder das Feld leeren.")
    out["valid_from"] = _date(form.get("valid_from"), heute)
    source = _text(form.get("source"), "Quelle", MAX_SOURCE)
    note = _text(form.get("note"), "Bemerkung", MAX_NOTE)
    url = _text(form.get("url"), "Link", MAX_URL)
    if url and not re.fullmatch(r"https?://[^\s\"'<>]+", url):
        raise ValueError("Der Link muss mit http:// oder https:// beginnen.")
    out["source"] = source or f"Eigene Abklärung, erfasst am {heute}"
    if note:
        out["note"] = note
    if url:
        out["url"] = url
    return out


# ---------------------------------------------------------------------------- Journal

def save_journal(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"version": 1, "entries": entries}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)


def history(cfg: Config) -> list[dict]:
    """Lokale Einträge, neueste zuerst."""
    return list(reversed(read_journal(cfg.local_file)[0]))


class Pflege:
    """Schreibende Aktionen auf dem Journal. Nach jeder Aktion die Konfiguration neu laden."""

    def __init__(self, cfg: Config, conn, at: str | None = None, snapshot: dict | None = None):
        self.cfg = cfg
        self.at = at or today()
        self.snapshot = snapshot if snapshot is not None else (latest_snapshot(cfg) or ("", {}))[1]
        self.gruppen = groups(conn, cfg, snapshot=self.snapshot, at=self.at)

    # ------------------------------------------------------------------ intern
    def _group(self, gid: str, expected: str | None = None) -> dict:
        """Die Gruppe – und, wenn ``expected`` (der Stand der Seite) mitkommt, nur solange
        sie noch zeigt, was die Person gesehen hat."""
        for g in self.gruppen:
            if g["id"] == gid:
                if expected is not None and expected != g["stand"]:
                    raise ValueError("Die Angaben zu diesen Ladepunkten haben sich seit dem Laden "
                                     "der Seite geändert. Bitte neu prüfen und nochmals auslösen.")
                return g
        raise ValueError("Diese Gruppe gibt es nicht mehr – bitte die Seite neu laden.")

    def _entries(self) -> list[dict]:
        path = self.cfg.local_file
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data.get("entries"), list):
                    return data["entries"]
                raise ValueError("unerwartetes Format")
            except (OSError, ValueError, AttributeError):
                stamp = dt.datetime.now(TZ).strftime("%Y%m%d-%H%M%S")
                shutil.copy2(path, path.with_name(f"{path.name}.defekt-{stamp}"))
        return []

    def _append(self, g: dict, action: str, fields: dict, price: bool = True) -> dict:
        watch = dict(g["spec"].get("watch") or {}) if price else {}
        entry = {"_id": secrets.token_hex(6), "_action": action,
                 "_at": dt.datetime.now(TZ).isoformat(timespec="seconds"),
                 "site": g["spec"].get("site") or label(g), "evse_ids": list(g["evse_ids"]),
                 **fields}
        if price:
            entry.update(confidence="hoch", verified=True)
        if watch:
            entry["watch"] = watch
            seen = {}
            for field, ref in watch.items():
                src, _, key = str(ref).partition(":")
                value = ((self.snapshot.get(src) or {}).get("values") or {}).get(key)
                if value is not None:
                    seen[field] = value
            entry["watch_seen"] = seen
        entries = self._entries()
        entries.append(entry)
        save_journal(self.cfg.local_file, entries)
        return entry

    # ---------------------------------------------------------------- Aktionen
    def confirm(self, gid: str, note: str = "", expected: str | None = None) -> dict:
        """Erfassten Preis bestätigen (Preis und Gültigkeitsdatum bleiben)."""
        g = self._group(gid, expected)
        if g["kind"] != "manual" or g["state"] not in ("ungeprueft", "abweichung"):
            raise ValueError("Bestätigen geht nur bei einem erfassten, noch ungeprüften Preis.")
        fields = {k: g["spec"][k] for k in COPY_KEYS if k != "watch" and g["spec"].get(k) is not None}
        fields.update(valid_from=g["valid_from"], verified_on=self.at,
                      verified_note=_text(note, "Bemerkung", MAX_NOTE))
        return self._append(g, "bestaetigt", fields)

    def set_price(self, gid: str, form: dict) -> dict:
        """Preis neu erfassen (Gruppe ohne Preis) oder ändern (Korrektur / Preisänderung)."""
        g = self._group(gid)
        fields = parse_form(form, self.at)
        if g["floor"] and fields["valid_from"] < g["floor"]:
            # ein älterer Eintrag käme nie zum Zug: es gilt immer der mit dem jüngsten Datum
            raise ValueError(f"Das Datum liegt vor dem bisherigen Eintrag (gültig ab "
                             f"{ch_date(g['floor'])}). War der bisherige Preis von Anfang an "
                             f"falsch, bitte genau dieses Datum eintragen.")
        fields["verified_on"] = self.at
        return self._append(g, "ergaenzt" if g["kind"] in ("open", "none") else "korrigiert", fields)

    def adopt_website(self, gid: str, expected: str | None = None) -> dict:
        """Preis der Betreiber-Website übernehmen: neuer Eintrag, gültig ab heute."""
        g = self._group(gid, expected)
        new = {w["field"]: w["value"] for w in g["website"]
               if w["status"] == "abweichung" and w["value"] is not None}
        if g["kind"] != "manual" or not new:
            raise ValueError("Für diese Gruppe liegt kein abweichender Website-Preis vor.")
        fields = {k: g["spec"][k] for k in COPY_KEYS
                  if k not in ("watch", "source", "note") and g["spec"].get(k) is not None}
        fields.update(new)
        if "blocking_after_min" in fields:
            fields["blocking_after_min"] = int(fields["blocking_after_min"])
        fields.update(valid_from=self.at, verified_on=self.at,
                      source=f"Website {g['operator']}, abgerufen und übernommen am {self.at}".strip())
        return self._append(g, "website", fields)

    def use_api(self, gid: str, expected: str | None = None) -> dict:
        """Den erfassten Preis aufheben: Es gilt, was der Betreiber über die BFE-API meldet.
        Die Markierung trägt das Datum des aufgehobenen Eintrags und ersetzt ihn damit ganz."""
        g = self._group(gid, expected)
        if g["kind"] != "manual" or not g["api_all"]:
            raise ValueError("Die BFE-API meldet nicht für alle diese Ladepunkte denselben Preis.")
        return self._append(g, "api", {"use_api": True, "valid_from": g["valid_from"],
                                       "verified_on": self.at}, price=False)

    def undo(self, entry_id: str) -> bool:
        """Einen lokalen Eintrag entfernen; es gilt wieder, was davor galt."""
        entries = self._entries()
        rest = [e for e in entries if not (isinstance(e, dict) and e.get("_id") == entry_id)]
        if len(rest) == len(entries):
            return False
        save_journal(self.cfg.local_file, rest)
        return True
