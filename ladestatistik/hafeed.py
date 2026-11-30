"""Daten für Home Assistant: zwei kleine JSON-Dateien im Web-Root des Reports.

* ``data/status.json``      Live-Status je Zone (frei, belegt, Belegung in Prozent) und je
                            Standort der beiden inneren Zonen. Schreibt der Collector nach
                            jedem Abruf.
* ``data/kennzahlen.json``  Auslastung je Zone und Standort, Auslastung je Preisklasse,
                            Änderungen im Katalog, Tarife. Schreibt ``publish``.

Home Assistant liest beide mit REST-Sensoren (``homeassistant/packages/ladestationen.yaml``).

Zonen (``Config.zone``): ``nah`` = näher als ``near_radius_m``, ``umgebung`` = bis und mit
``area_radius_m``, ``gemeinde`` = alles Übrige. Die Zonen überlappen nicht.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections import defaultdict
from pathlib import Path

from . import status as S
from .config import ZONES
from .tariffs import TZ

STATE_LABEL = {"api": "BFE-API", "bestaetigt": "bestätigt", "ungeprueft": "ungeprüft",
               "abweichung": "Website weicht ab", "fehlt": "fehlt"}
# Reihenfolge = Dringlichkeit; der dringendste Zustand bestimmt die Anzeige eines Standorts
STATE_ORDER = ["abweichung", "ungeprueft", "fehlt", "bestaetigt", "api"]


def site_slug(site_key: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (site_key or "").lower()).strip("_")


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------------------ Live-Status

def _count(evse_ids, status: dict[str, str]) -> dict:
    c = {"total": 0, "frei": 0, "belegt": 0, "reserviert": 0, "ausser_betrieb": 0, "unbekannt": 0}
    for eid in evse_ids:
        c["total"] += 1
        st = status.get(eid)
        if st == S.AVAILABLE:
            c["frei"] += 1
        elif st == S.OCCUPIED:
            c["belegt"] += 1
        elif st == S.RESERVED:
            c["reserviert"] += 1
        elif st == S.OUT_OF_SERVICE:
            c["ausser_betrieb"] += 1
        else:
            c["unbekannt"] += 1
    known = c["total"] - c["unbekannt"]
    c["text"] = f"{c['frei']} von {c['total']} frei" if known else "keine aktuellen Daten"
    # Belegung = belegte von den betriebsbereiten Ladepunkten (wie die Auslastung der Auswertung)
    ready = c["frei"] + c["belegt"] + c["reserviert"]
    c["belegt_pct"] = round(100 * c["belegt"] / ready, 1) if ready else None
    return c


def _bounds(near_m: float, area_m: float) -> dict:
    return {"nah_m": round(near_m), "umgebung_m": round(area_m)}


def live(meta: dict[str, dict], status: dict[str, str], now: int, cfg) -> dict:
    """``meta``: Ladepunkte im Scope (Zeilen der Tabelle ``evse``), ``status``: aktueller
    Status pro Ladepunkt (fehlt = keine aktuellen Daten)."""
    zone_of = {eid: cfg.zone(m.get("distance_m")) for eid, m in meta.items()}
    by_site: dict[str, list[str]] = defaultdict(list)
    for eid in sorted(meta):
        if zone_of[eid] != "gemeinde":
            by_site[meta[eid].get("site_key") or eid].append(eid)
    sites = []
    for key, ids in sorted(by_site.items(),
                           key=lambda kv: (meta[kv[1][0]].get("distance_m") or 0, kv[0])):
        m = meta[ids[0]]
        dist = m.get("distance_m")
        sites.append({"key": site_slug(key), "name": m.get("site_name") or "",
                      "zone": zone_of[ids[0]],
                      "distance_m": round(dist) if dist is not None else None,
                      **_count(ids, status)})
    return {"generated_at": int(now),
            "grenzen": _bounds(cfg.near_radius_m, cfg.area_radius_m),
            "zonen": {z: _count(sorted(e for e in meta if zone_of[e] == z), status) for z in ZONES},
            "alle": _count(sorted(meta), status),
            "sites": sites}


# ------------------------------------------------------------------------- Kennzahlen

def _pct(share) -> float | None:
    return round(100 * share, 1) if share is not None else None


def _per_day(value, known_h):
    # "pro Tag" erst ab einem halben Tag beobachteter Zeit (vorher rechnet die Auswertung
    # mit 0, was wie "keine Ladevorgänge" aussähe)
    return value if (known_h or 0) >= 12 else None


def kennzahlen(res: dict, gruppen: list[dict]) -> dict:
    """Kompakte Kennzahlen aus dem Ergebnis von ``analyze`` und den Tarifgruppen."""
    from .tarifpflege import counts

    state_of: dict[str, str] = {}
    for g in gruppen:
        for eid in g["evse_ids"]:
            state_of[eid] = g["state"]

    def site_state(site: dict) -> str:
        states = {state_of[e] for e in site["evse_ids"] if e in state_of}
        if not states:
            if not site.get("tariff"):
                return "fehlt"
            if site.get("tariff_origin") == "api":
                return "api"
            return "bestaetigt" if site.get("tariff_verified") else "ungeprueft"
        return next(s for s in STATE_ORDER if s in states)

    zonen = {}
    for zone in ZONES:
        z = res["zones"][zone]
        zonen[zone] = {
            "ladepunkte": z["n_evse"], "standorte": z["n_sites"],
            "auslastung_pct": _pct(z["utilization"]),
            "ladevorgaenge": z["sessions"],
            "ladevorgaenge_pro_tag": _per_day(z["sessions_per_day"], z["known_h"]),
            "standzeit_median_min": z["median_session_min"],
            "anteil_alle_belegt_pct": _pct(z["full_share"]),
        }

    standorte = []
    for s in res["sites"]:
        if s["zone"] == "gemeinde":
            continue
        dist = s.get("distance_m")
        standorte.append({
            "key": site_slug(s["site_key"]), "name": s["site_name"], "zone": s["zone"],
            "adresse": s["address"], "betreiber": s["operator"],
            "distanz_m": round(dist) if dist is not None else None,
            "ladepunkte": s["n_evse"], "leistung": s["power"],
            "auslastung_pct": _pct(s.get("utilization")),
            "ladevorgaenge_pro_tag": _per_day(s.get("sessions_per_day"), s.get("known_h")),
            "standzeit_median_min": s.get("median_session_min"),
            "tarif": s.get("tariff") or "fehlt",
            "tarif_status": STATE_LABEL[site_state(s)],
        })

    pc = res["price_classes"]
    preisklassen = [{
        "klasse": c["label"], "ladepunkte": c["n_evse"], "standorte": c["n_sites"],
        "preis_von": c["price_min"], "preis_bis": c["price_max"],
        "auslastung_pct": _pct(c["utilization"]),
        "ladevorgaenge_pro_punkt_tag": c["sessions_per_evse_day"],
        "standzeit_median_min": c["median_session_min"],
    } for c in pc["classes"]]

    def change(item: dict) -> dict:
        return {"evse_id": item["evse_id"], "name": item["site_name"], "adresse": item["address"],
                "betreiber": item["operator"], "zone": item["zone"],
                "distanz_m": item["distance_m"], "seit": item["date"]}

    cat = res["catalog"]
    start = res["window"]["start"]
    bounds = res["zone_bounds"]
    return {
        "generated_at": res["generated_at"],
        "fenster_tage": res["window"]["days"],
        "seit": dt.datetime.fromtimestamp(start, tz=TZ).date().isoformat(),
        "grenzen": _bounds(bounds["near_m"], bounds["area_m"]),
        "zonen": zonen,
        "standorte": standorte,
        "preisklassen": preisklassen,
        "preis_basis": pc["reference"],
        "katalog": {"ladepunkte": cat["n_evse"], "standorte": cat["n_sites"],
                    "neu": [change(i) for i in cat["new"][:20]],
                    "weg": [change(i) for i in cat["gone"][:20]]},
        "tarife": counts(gruppen),
    }
