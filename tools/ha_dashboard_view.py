#!/usr/bin/env python3
"""Einen Reiter (View) in ein bestehendes Home-Assistant-Dashboard einfügen.

Dashboards, die in der HA-Oberfläche angelegt wurden, liegen als JSON unter
``/config/.storage/lovelace.<name>``. Dieses Skript ergänzt genau einen Reiter – erkannt am
``path`` – und lässt alle anderen Reiter unverändert. Ein zweiter Lauf ersetzt den Reiter
nur, wenn sich sein Inhalt geändert hat.

    python3 tools/ha_dashboard_view.py /config/.storage/lovelace.dashboard_heizung \\
        homeassistant/dashboards/gaskessel_view.yaml

Home Assistant liest die Datei nur beim Start: danach ``ha core restart``. Vorher ein Backup
anlegen. Reiter als .json brauchen nur Python; für .yaml wird PyYAML benötigt (im SSH-Add-on
von Home Assistant vorhanden).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def merge_view(config: dict, view: dict) -> dict:
    """Gibt eine Kopie von ``config`` zurück, in der ``view`` den Reiter mit gleichem ``path``
    ersetzt oder – falls es keinen gibt – hinten angefügt ist."""
    if not view.get("path"):
        raise ValueError("Der Reiter braucht einen 'path' (daran wird er wiedererkannt).")
    views = list(config.get("views", []))
    for i, existing in enumerate(views):
        if existing.get("path") == view["path"]:
            views[i] = view
            break
    else:
        views.append(view)
    return {**config, "views": views}


def update_storage(path: Path, view: dict) -> bool:
    """Fügt ``view`` in die Dashboard-Datei ``path`` ein. Rückgabe: wurde etwas geändert?"""
    path = Path(path)
    stored = json.loads(path.read_text(encoding="utf-8"))
    if not str(stored.get("key", "")).startswith("lovelace.") or "config" not in stored.get("data", {}):
        raise ValueError(f"{path} ist keine Dashboard-Datei von Home Assistant.")
    merged = merge_view(stored["data"]["config"], view)
    if merged == stored["data"]["config"]:
        return False
    stored["data"]["config"] = merged
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)  # entweder die alte oder die neue Datei, nie eine halbe
    return True


def load_view(path: Path) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    if str(path).endswith(".json"):
        return json.loads(text)
    try:
        import yaml
    except ImportError:
        raise SystemExit("Für .yaml wird PyYAML benötigt – oder den Reiter als .json übergeben.")
    return yaml.safe_load(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("storage", help="z.B. /config/.storage/lovelace.dashboard_heizung")
    ap.add_argument("view", help="Reiter als .yaml oder .json")
    args = ap.parse_args(argv)
    changed = update_storage(Path(args.storage), load_view(Path(args.view)))
    print("Reiter eingefügt/aktualisiert – jetzt HA neu starten." if changed else "Keine Änderung nötig.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
