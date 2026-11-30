"""Konfiguration (TOML) mit Standardwerten."""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import set_contact
from .tariffs import DEFAULT_REF_SESSIONS, RefSession, from_simple

log = logging.getLogger(__name__)

# Felder, von denen mindestens eines gesetzt sein muss, damit ein manueller Tarif gilt
PRICE_FIELDS = ("energy_chf_kwh", "time_chf_h", "blocking_chf_h", "flat_chf")


CONFIDENCE = ("hoch", "mittel", "tief")

# Zonen nach Luftlinie zum Standort: Nah (näher als near_radius_m), Umgebung (bis und mit
# area_radius_m), Gemeinde (alles Übrige im aufgezeichneten Gebiet). Die Zonen überlappen nicht.
ZONES = ("nah", "umgebung", "gemeinde")


@dataclass
class ManualTariff:
    """Manuell erfasster Tarif, gültig ab ``valid_from`` (lokales Datum).

    ``tariff = None`` ist die Markierung "ab hier gilt wieder der Preis der BFE-API"
    (``use_api = true``): Sie hebt einen früher erfassten Preis auf.
    """
    evse_ids: list[str]
    valid_from: str
    tariff: dict | None
    site: str = ""
    source: str = ""
    confidence: str = ""      # hoch | mittel | tief (Einschätzung der Quelle)
    verified: bool = False    # von einer Person vor Ort / in der App bestätigt
    spec: dict = field(default_factory=dict)   # Rohdaten des Eintrags (Tarifpflege)

    @property
    def use_api(self) -> bool:
        return self.tariff is None


@dataclass
class Config:
    # Standort
    site_name: str = "Bahnhofstrasse 48, Muttenz"
    address: str = "Bahnhofstrasse 48, 4132 Muttenz"
    lat: float = 47.531982
    lon: float = 7.649472
    # Umfang
    municipality: str = "Muttenz"      # Fallback, falls swisstopo nicht erreichbar
    record_municipality: bool = True   # alle Ladepunkte innerhalb der Gemeindegrenze
    record_radius_km: float = 0.0      # optional zusätzlich ein Umkreis (0 = aus)
    focus_radius_m: float = 800.0      # "Nahbereich": Detailauswertung pro Standort
    near_radius_m: float = 300.0       # Zone "Nah": näher als so viele Meter
    area_radius_m: float = 1000.0      # Zone "Umgebung": bis und mit so viele Meter
    focus_evse_ids: list[str] = field(default_factory=list)
    exclude_evse_ids: list[str] = field(default_factory=list)
    # Collector
    db_path: Path = Path("data/ladestatistik.sqlite")
    cache_dir: Path = Path("data/cache")
    ocpi_delta_interval_s: int = 60
    ocpi_full_interval_s: int = 900
    oicp_enabled: bool = True
    oicp_interval_s: int = 120
    catalog_interval_s: int = 6 * 3600
    max_gap_s: int = 600
    flush_interval_s: int = 300
    # Auswertung
    time_mode: str = "session"
    ref_sessions: list[RefSession] = field(default_factory=lambda: list(DEFAULT_REF_SESSIONS))
    min_session_s: int = 300
    merge_gap_s: int = 180
    timeline_days: int = 7
    # Grenzen der Preisklassen in CHF/kWh (Preis eines Referenz-Ladevorgangs inkl. Zeitgebühr)
    price_class_bounds: list[float] = field(default_factory=lambda: [0.40, 0.50, 0.60])
    # Manuell erfasste Tarife (aus tarife.toml und/oder [[manual_tariff]] in der Konfiguration)
    manual_file: Path | None = None
    local_file: Path | None = None    # lokales Journal der Tarifpflege (tarife_lokal.json)
    local_error: str = ""             # Journal nicht lesbar / Einträge übersprungen
    manual_tariffs: list[ManualTariff] = field(default_factory=list)
    manual_open: list[dict] = field(default_factory=list)   # Einträge ohne Preis
    manual_specs: list[dict] = field(default_factory=list)  # alle Rohdaten (Preis-Watcher)
    # Publikation
    out_dir: Path = Path("site")             # Web-Root (stats.jumut.ch)
    report_path: str = "reports/charging"    # Unterpfad des Reports
    base_url: str = "https://stats.jumut.ch"
    public_title: str = "Ladestatistik Muttenz"
    allow_indexing: bool = False

    @property
    def municipality_cache(self) -> Path:
        return self.cache_dir / "gemeinde.json"

    @property
    def report_dir(self) -> Path:
        return self.out_dir / self.report_path.strip("/")

    @property
    def report_url(self) -> str:
        return f"{self.base_url.rstrip('/')}/{self.report_path.strip('/')}/"

    def zone(self, distance_m: float | None) -> str:
        """Zone eines Ladepunkts nach seiner Distanz (ohne Distanz: Gemeinde)."""
        if distance_m is not None and distance_m < self.near_radius_m:
            return "nah"
        if distance_m is not None and distance_m <= self.area_radius_m:
            return "umgebung"
        return "gemeinde"

    def manual_tariff_for(self, evse_id: str, at: dt.date | None = None) -> ManualTariff | None:
        """Neuester manueller Tarif mit ``valid_from <= at``."""
        at_s = (at or dt.date.today()).isoformat()
        best = None
        for m in self.manual_tariffs:
            if evse_id in m.evse_ids and m.valid_from <= at_s and \
                    (best is None or m.valid_from >= best.valid_from):
                best = m
        return best


def parse_manual(entries: list[dict], origin: str) -> tuple[list[ManualTariff], list[dict]]:
    """Wandelt ``[[manual_tariff]]``-Einträge um. Einträge ohne Preis oder Datum gelten
    als noch offen und werden separat zurückgegeben."""
    done, open_ = [], []
    for spec in entries:
        ids = [e.strip().upper() for e in spec.get("evse_ids", [])]
        if not ids:
            log.warning("%s: Eintrag ohne evse_ids ignoriert", origin)
            continue
        has_price = any(k in spec for k in PRICE_FIELDS)
        valid_from = str(spec.get("valid_from") or "")
        if spec.get("use_api"):
            try:
                dt.date.fromisoformat(valid_from)
            except ValueError:
                raise ValueError(f"{origin}: use_api braucht ein valid_from (JJJJ-MM-TT)") from None
            done.append(ManualTariff(ids, valid_from, None, spec.get("site", ""),
                                     spec.get("source", ""), "", True, spec))
            continue
        if not has_price or not valid_from:
            open_.append({"site": spec.get("site", ""), "evse_ids": ids,
                          "note": spec.get("note", ""), "spec": spec})
            continue
        try:
            dt.date.fromisoformat(valid_from)
        except ValueError:
            raise ValueError(f"{origin}: valid_from '{valid_from}' ist kein Datum (JJJJ-MM-TT)")
        conf = str(spec.get("confidence") or "")
        if conf and conf not in CONFIDENCE:
            raise ValueError(f"{origin}: confidence '{conf}' – erlaubt: {', '.join(CONFIDENCE)}")
        tariff = from_simple({**spec, "id": f"manual:{ids[0]}:{valid_from}"})
        url = spec.get("url")
        if not (isinstance(url, str) and re.match(r"https?://", url, flags=re.I)):
            url = None      # der Bericht macht daraus einen Link: nur http(s)
        tariff.update({"_origin": "manual", "_confidence": conf,
                       "_verified": bool(spec.get("verified", False)), "_url": url})
        done.append(ManualTariff(ids, valid_from, tariff, spec.get("site", ""),
                                 spec.get("source", ""), conf, bool(spec.get("verified", False)),
                                 spec))
    return done, open_


_NUMBERS = PRICE_FIELDS + ("blocking_after_min",)
_TEXTS = ("site", "source", "url", "note", "confidence", "verified_on", "verified_note",
          "blocking_start", "blocking_end")


def _check_journal_entry(e) -> None:
    """Typen eines Journal-Eintrags prüfen (das Journal kann von Hand bearbeitet oder aus
    einem Backup zurückgespielt sein). ``ValueError`` = Eintrag überspringen."""
    if not isinstance(e, dict):
        raise ValueError("kein Eintrag")
    ids = e.get("evse_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i.strip() for i in ids):
        raise ValueError("evse_ids ist keine Liste von IDs")
    if not isinstance(e.get("valid_from"), str):
        raise ValueError("valid_from fehlt oder ist kein Text")
    for key in _NUMBERS:
        v = e.get(key)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))
                              or not math.isfinite(v) or v < 0):
            raise ValueError(f"{key} ist keine Zahl")
    for key in _TEXTS:
        if e.get(key) is not None and not isinstance(e[key], str):
            raise ValueError(f"{key} ist kein Text")
    watch = e.get("watch")
    if watch is not None and not (isinstance(watch, dict) and all(
            isinstance(k, str) and isinstance(v, str) for k, v in watch.items())):
        raise ValueError("watch ist keine Zuordnung Feld -> Quelle")
    seen = e.get("watch_seen")
    if seen is not None and not (isinstance(seen, dict) and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in seen.values())):
        raise ValueError("watch_seen enthält keine Zahlen")


def read_journal(path: Path | None) -> tuple[list[dict], str]:
    """Lokales Journal der Tarifpflege lesen: ``(Einträge, Fehlertext)``.

    Das Journal liegt neben der Konfiguration (nicht im Repo) und enthält, was in der
    Verwaltungsseite bestätigt, korrigiert oder ergänzt wurde. Format wie
    ``[[manual_tariff]]``, zusätzliche Felder beginnen mit ``_``. Ein unlesbares Journal
    oder ein fehlerhafter Eintrag hält die Auswertung nicht auf.
    """
    if not path or not path.exists():
        return [], ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data["entries"]
        if not isinstance(entries, list):
            raise ValueError("'entries' ist keine Liste")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.error("Tarif-Journal %s nicht lesbar: %s", path, exc)
        return [], f"Journal nicht lesbar: {exc}"
    good, bad = [], 0
    for e in entries:
        try:
            _check_journal_entry(e)
            done, _ = parse_manual([e], path.name)
            if not done:
                raise ValueError("ohne Preis oder Datum")
            good.append(e)
        except (ValueError, TypeError, AttributeError) as exc:
            log.error("Tarif-Journal %s: Eintrag übersprungen (%s)", path, exc)
            bad += 1
    return good, (f"{bad} fehlerhafte Einträge im Journal übersprungen" if bad else "")


def normalize_specs(entries: list[dict]) -> list[dict]:
    return [{**spec, "evse_ids": [e.strip().upper() for e in spec.get("evse_ids", [])],
             "watch": dict(spec.get("watch") or {})} for spec in entries]


def load(path: str | Path | None) -> Config:
    cfg = Config()
    if not path:
        return cfg
    p = Path(path)
    data = tomllib.loads(p.read_text(encoding="utf-8"))
    base = p.resolve().parent

    site = data.get("site", {})
    cfg.site_name = site.get("name", cfg.site_name)
    cfg.address = site.get("address", cfg.address)
    cfg.lat = float(site.get("lat", cfg.lat))
    cfg.lon = float(site.get("lon", cfg.lon))

    scope = data.get("scope", {})
    cfg.municipality = scope.get("municipality", cfg.municipality)
    cfg.record_radius_km = float(scope.get("record_radius_km", cfg.record_radius_km))
    cfg.record_municipality = bool(scope.get("record_municipality", cfg.record_municipality))
    cfg.focus_radius_m = float(scope.get("focus_radius_m", cfg.focus_radius_m))
    cfg.near_radius_m = float(scope.get("near_radius_m", cfg.near_radius_m))
    cfg.area_radius_m = float(scope.get("area_radius_m", cfg.area_radius_m))
    if not 0 < cfg.near_radius_m < cfg.area_radius_m:
        raise ValueError(f"{p}: near_radius_m muss grösser als 0 und kleiner als area_radius_m sein")
    cfg.focus_evse_ids = [s.upper() for s in scope.get("focus_evse_ids", [])]
    cfg.exclude_evse_ids = [s.upper() for s in scope.get("exclude_evse_ids", [])]

    col = data.get("collector", {})
    for key in ("ocpi_delta_interval_s", "ocpi_full_interval_s", "oicp_interval_s",
                "catalog_interval_s", "max_gap_s", "flush_interval_s"):
        if key in col:
            setattr(cfg, key, int(col[key]))
    cfg.oicp_enabled = bool(col.get("oicp_enabled", cfg.oicp_enabled))
    set_contact(col.get("user_agent_contact", ""))
    cfg.db_path = (base / col.get("db_path", str(cfg.db_path))).resolve()
    cfg.cache_dir = (base / col.get("cache_dir", str(cfg.cache_dir))).resolve()

    ana = data.get("analysis", {})
    cfg.time_mode = ana.get("time_mode", cfg.time_mode)
    cfg.min_session_s = int(ana.get("min_session_s", cfg.min_session_s))
    cfg.merge_gap_s = int(ana.get("merge_gap_s", cfg.merge_gap_s))
    cfg.timeline_days = int(ana.get("timeline_days", cfg.timeline_days))
    if ana.get("reference_session"):
        cfg.ref_sessions = [RefSession(**s) for s in ana["reference_session"]]
    if "price_class_bounds" in ana:
        bounds = sorted(float(b) for b in ana["price_class_bounds"])
        if not bounds or bounds[0] <= 0 or len(set(bounds)) != len(bounds):
            raise ValueError(f"{p}: price_class_bounds braucht verschiedene Werte grösser als 0")
        cfg.price_class_bounds = bounds

    entries = list(data.get("manual_tariff", []))
    tar = data.get("tariffs", {})
    mfile = tar.get("manual_file")
    if mfile:
        cfg.manual_file = (base / mfile).resolve()
        if cfg.manual_file.exists():
            entries += tomllib.loads(cfg.manual_file.read_text(encoding="utf-8")).get(
                "manual_tariff", [])
        else:
            log.warning("Tarifdatei %s nicht gefunden", cfg.manual_file)
    # Lokales Journal zuletzt: bei gleichem valid_from gilt der später gelistete Eintrag
    cfg.local_file = (base / tar.get("local_file", "tarife_lokal.json")).resolve()
    local, cfg.local_error = read_journal(cfg.local_file)
    entries += local
    cfg.manual_tariffs, cfg.manual_open = parse_manual(entries, str(mfile or p))
    cfg.manual_specs = normalize_specs(entries)

    pub = data.get("publish", {})
    cfg.out_dir = (base / pub.get("out_dir", str(cfg.out_dir))).resolve()
    cfg.report_path = pub.get("report_path", cfg.report_path).strip("/")
    cfg.base_url = pub.get("base_url", cfg.base_url)
    cfg.public_title = pub.get("title", cfg.public_title)
    cfg.allow_indexing = bool(pub.get("allow_indexing", cfg.allow_indexing))
    return cfg
