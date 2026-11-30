"""Gemeinsame Testumgebung für Tarifpflege und Verwaltungsseite: Konfiguration, Tarifdatei,
Datenbank mit sechs Ladepunkten und ein Preis-Snapshot in einem temporären Ordner."""
import json
import sqlite3
import tempfile
from pathlib import Path

from ladestatistik import config, db

HEUTE = "2026-11-29"

TARIFE = """\
[[manual_tariff]]
site = "IWB Test, Hauptstrasse 80 (540 m)"
evse_ids = ["CH*IWB*E1", "CH*IWB*E2"]
valid_from = "2026-11-06"
energy_chf_kwh = 0.48
source = "IWB-Website, abgerufen 2026-11-06"
url = "https://example.org/iwb"
confidence = "mittel"
verified = false
note = "An der Station prüfen."
watch = { energy_chf_kwh = "iwb:ac.energy" }

[[manual_tariff]]
site = "eCarUp Test, St. Jakobs-Strasse 72 (825 m)"
evse_ids = ["CH*ECU*E1"]
note = "OFFEN: Preis nur per QR-Code an der Station sichtbar."
"""

CONFIG = """\
[collector]
db_path = "data/l.sqlite"
cache_dir = "data/cache"
[tariffs]
manual_file = "tarife.toml"
[publish]
out_dir = "site"
"""

EVSES = [
    ("CH*SUI*E1", "s-sui", "Eotec AG", "Hardstrasse 21", "JOYA (swisscharge)", 224, 22, "AC_3_PHASE", 1),
    ("CH*SUI*E2", "s-sui", "Eotec AG", "Hardstrasse 21", "JOYA (swisscharge)", 224, 22, "AC_3_PHASE", 1),
    ("CH*IWB*E1", "s-iwb", "IWB <b>Test</b>", "Hauptstrasse 80", "IWB", 540, 22, "AC_3_PHASE", 1),
    ("CH*IWB*E2", "s-iwb", "IWB <b>Test</b>", "Hauptstrasse 80", "IWB", 540, 22, "AC_3_PHASE", 1),
    ("CH*ECU*E1", "s-ecu", "Abt Automobile", "St. Jakobs-Strasse 72", "eCarUp", 825, 22, "AC_3_PHASE", 0),
    ("CH*NEU*E1", "s-neu", "Neue Station", "Neuweg 1", "Neu AG", 1500, 50, "DC", 0),
]

API_TARIF = {"id": "4335", "currency": "CHF", "elements": [
    {"price_components": [{"type": "ENERGY", "price": 0.36, "vat": 8.1, "step_size": 1}]}]}


class Umgebung:
    """``with Umgebung() as u`` – ``u.cfg()`` lädt die Konfiguration jedes Mal frisch."""

    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfg_path = self.root / "config.toml"
        self.cfg_path.write_text(CONFIG, encoding="utf-8")
        (self.root / "tarife.toml").write_text(TARIFE, encoding="utf-8")
        self.journal = self.root / "tarife_lokal.json"
        self.conn = db.connect(self.root / "data" / "l.sqlite")
        for row in EVSES:
            self.conn.execute(
                "INSERT INTO evse (evse_id, site_key, site_name, address, operator, distance_m, "
                "power_kw, power_type, is_focus, in_municipality, last_seen) "
                "VALUES (?,?,?,?,?,?,?,?,?,1,1)", row)
        db.upsert_tariff(self.conn, "CH*SUI*4335", API_TARIF, 1)
        for eid in ("CH*SUI*E1", "CH*SUI*E2"):
            db.upsert_evse_tariff(self.conn, eid, "CH*SUI*4335", 1)
        self.conn.commit()
        self.snapshot({"ac.energy": 0.48})
        return self

    def __exit__(self, *exc):
        self.conn.close()
        self._tmp.cleanup()

    def cfg(self) -> config.Config:
        return config.load(self.cfg_path)

    def snapshot(self, values: dict | None, error: str | None = None, day: str = HEUTE) -> None:
        folder = self.root / "data" / "pricewatch"
        folder.mkdir(parents=True, exist_ok=True)
        res = {"operator": "IWB", "url": "https://example.org/iwb",
               "fetched_at": f"{day}T05:00:00+00:00"}
        if values is not None:
            res["values"] = values
        if error:
            res["error"] = error
        (folder / f"{day}.json").write_text(json.dumps({"iwb": res}), encoding="utf-8")

    def entries(self) -> list[dict]:
        if not self.journal.exists():
            return []
        return json.loads(self.journal.read_text(encoding="utf-8"))["entries"]

    def reader(self) -> sqlite3.Connection:
        return db.connect(self.root / "data" / "l.sqlite")
