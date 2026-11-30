"""Verwaltungsseite: Tarife bestätigen, korrigieren, ergänzen – und der Bericht.

Gedacht für Home Assistant (Add-on mit *Ingress*): Die Seite erscheint in der Seitenleiste
von Home Assistant, die Anmeldung übernimmt Home Assistant. Deshalb:

* Der Server nimmt nur Verbindungen von den erlaubten Adressen an (Standard: der
  Ingress-Proxy des Supervisors, ``172.30.32.2``). Der Port wird nicht nach aussen geöffnet.
* Alle Links sind relativ (Ingress hängt einen Pfad davor).
* Schreibende Aktionen brauchen das Formular-Token (CSRF-Schutz) und gehen als POST.
* Die Seite kommt ohne JavaScript aus.

Der öffentliche, statische Webserver (``serve.py``, Port 8099) bleibt davon getrennt und
kann nichts schreiben.

Pfade:  ``/``                    Tarife pflegen
        ``/aktion``  (POST)      bestaetigen | speichern | website | api | loeschen | preischeck
        ``/bericht/…``           der Report (wie unter /reports/charging/)
        ``/tarife_lokal.json``   das lokale Journal zum Herunterladen
"""

from __future__ import annotations

import hmac
import html
import json
import logging
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, db, pricewatch
from . import tarifpflege as T
from .hafeed import STATE_LABEL

log = logging.getLogger(__name__)

INGRESS_PROXY = "172.30.32.2"
MAX_BODY = 64 * 1024
CHECK_EVERY_S = 600      # Preisseiten höchstens alle 10 Minuten von Hand abrufen

CSP_PAGE = ("default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
            "script-src 'none'; form-action 'self'; base-uri 'none'")
CSP_REPORT = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
              "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
              "base-uri 'none'; form-action 'none'")
TYPES = {".html": "text/html; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".csv": "text/csv; charset=utf-8", ".txt": "text/plain; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}

MESSAGES = {
    "bestaetigt": "Preis bestätigt.",
    "gespeichert": "Preis gespeichert.",
    "website": "Website-Preis übernommen, gültig ab heute.",
    "api": "Es gilt jetzt der Preis der BFE-API.",
    "geloescht": "Lokale Änderung zurückgenommen.",
    "gestartet": "Die Preisseiten werden abgerufen. Bitte die Seite in einer Minute neu laden.",
    "kuerzlich": "Die Preisseiten wurden eben erst abgerufen – bitte in zehn Minuten nochmals.",
    "unbekannt": "Diesen Eintrag gibt es nicht mehr.",
}
ACTION_LABEL = {"bestaetigt": "bestätigt", "korrigiert": "geändert", "ergaenzt": "ergänzt",
                "website": "von der Website übernommen", "api": "Preis der BFE-API gewählt"}
SECTIONS = [
    (("abweichung", "ungeprueft"), "Zu prüfen",
     "Preise aus der Webrecherche. Bitte an der Station oder in der App vergleichen."),
    (("fehlt",), "Preis fehlt",
     "Für diese Ladepunkte ist kein Preis bekannt – meist steht er nur in einer App oder "
     "an der Station."),
    (("bestaetigt",), "Bestätigt", "Von Ihnen bestätigt oder selbst erfasst."),
    (("api",), "Aus der BFE-API", "Der Betreiber meldet den Preis selbst. Nur ändern, wenn "
                                 "der gemeldete Preis nachweislich nicht stimmt."),
]

STYLE = """
:root{color-scheme:light dark;--bg:#f7f7f5;--card:#fff;--line:#d9d8d2;--text:#16160f;
--muted:#5c5b55;--accent:#1f6fd0;--warn:#b25a00;--bad:#b3261e;--ok:#1e7a3c}
@media (prefers-color-scheme:dark){:root{--bg:#111110;--card:#1c1c1a;--line:#3a3a36;
--text:#efeee9;--muted:#b3b2aa;--accent:#6aa9f5;--warn:#f0a44b;--bad:#f2867f;--ok:#6fcf8f}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:860px;margin:0 auto;padding:20px 16px 60px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 2px}
p{margin:6px 0}a{color:var(--accent)}.muted{color:var(--muted)}.small{font-size:13px}
nav{display:flex;gap:16px;flex-wrap:wrap;margin:6px 0 14px}
.msg{padding:10px 12px;border-radius:8px;margin:12px 0;border:1px solid var(--ok)}
.msg.err{border-color:var(--bad);color:var(--bad)}
article{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:12px 14px;margin:10px 0}
article h3{font-size:16px;margin:0}
.badge{display:inline-block;font-size:12px;padding:1px 8px;border-radius:999px;
border:1px solid var(--line);white-space:nowrap;vertical-align:middle}
.b-abweichung,.b-fehlt{border-color:var(--bad);color:var(--bad)}
.b-ungeprueft{border-color:var(--warn);color:var(--warn)}
.b-bestaetigt{border-color:var(--ok);color:var(--ok)}
.price{font-size:17px;font-weight:600;margin:6px 0 2px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:end;margin-top:8px}
label{display:block;font-size:13px;color:var(--muted)}
input[type=text],input[type=date]{font:inherit;padding:6px 8px;border:1px solid var(--line);
border-radius:6px;background:var(--bg);color:var(--text);width:100%}
.f{flex:1 1 150px}.f.wide{flex:1 1 100%}
button{font:inherit;padding:7px 12px;border-radius:6px;border:1px solid var(--accent);
background:var(--accent);color:#fff;cursor:pointer}
button.plain{background:transparent;color:var(--accent)}
details{margin-top:8px}summary{cursor:pointer;color:var(--accent)}
code{font-size:12px;word-break:break-all}
table{border-collapse:collapse;width:100%}td{padding:4px 6px 4px 0;vertical-align:top;
border-top:1px solid var(--line)}
"""


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _fmt(value) -> str:
    return "–" if value is None else f"{float(value):g}"


_ch_date = T.ch_date


class Debounced:
    """Führt ``fn`` im Hintergrund aus, nie zweimal gleichzeitig. Auslöser während eines
    Laufs ergeben zusammen genau einen weiteren Lauf (zehn schnelle Bestätigungen =
    höchstens zwei Neuberechnungen)."""

    def __init__(self, fn):
        self.fn = fn
        self._lock = threading.Lock()
        self._running = False
        self._again = False
        self._idle = threading.Event()
        self._idle.set()

    def trigger(self) -> None:
        with self._lock:
            if self._running:
                self._again = True
                return
            self._running = True
            self._idle.clear()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                self.fn()
            except Exception:  # noqa: BLE001 - der nächste Auslöser soll wieder laufen
                log.exception("Hintergrundaufgabe fehlgeschlagen")
            with self._lock:
                if self._again:
                    self._again = False
                    continue
                self._running = False
                self._idle.set()
                return

    def wait(self, timeout: float) -> bool:
        return self._idle.wait(timeout)


# ------------------------------------------------------------------------- Anwendung

class App:
    def __init__(self, cfg_path, allow, on_change=None, fetch=None, today=None):
        self.cfg_path = Path(cfg_path)
        self.allow = set(allow)
        self.republish = Debounced(self._publish_now)
        self.on_change = on_change or self.republish.trigger
        self.fetch = fetch or pricewatch.fetch_all
        self.today = today or T.today
        self.token = secrets.token_urlsafe(24)
        self.write_lock = threading.Lock()
        self.check_lock = threading.Lock()
        self.check_thread: threading.Thread | None = None
        self.last_check = 0.0

    def load(self):
        """Konfiguration und Datenbank – bei jeder Anfrage frisch, damit die Seite immer den
        Stand von tarife.toml, Journal und Katalog zeigt."""
        cfg = config.load(self.cfg_path)
        return cfg, db.connect(cfg.db_path)

    def _publish_now(self) -> None:
        """Kennzahlen und Bericht neu erzeugen (Home Assistant zeigt den neuen Stand beim
        nächsten Abruf). Mit der Sperre aus ``publish``: kein älterer Lauf überholt diesen."""
        from .publish import run_publish
        run_publish(self.cfg_path)

    # ---------------------------------------------------------------- Preis-Check
    def start_check(self) -> str:
        """Preisseiten der Betreiber im Hintergrund abrufen. Der Abruf kann bei einer
        unerreichbaren Seite Minuten dauern und darf weder die Anfrage noch andere
        Aktionen aufhalten."""
        with self.check_lock:
            running = self.check_thread is not None and self.check_thread.is_alive()
            if running or (self.last_check and time.monotonic() - self.last_check < CHECK_EVERY_S):
                return "kuerzlich"
            self.last_check = time.monotonic()
            self.check_thread = threading.Thread(target=self._check, daemon=True)
            self.check_thread.start()
        return "gestartet"

    def _check(self) -> None:
        try:
            result = self.fetch()
            cfg = config.load(self.cfg_path)
            pricewatch.save_snapshot(result, T.snapshot_dir(cfg), day=self.today())
            self.on_change()
        except Exception:  # noqa: BLE001
            log.exception("Abruf der Preisseiten fehlgeschlagen")

    def wait_for_check(self, timeout: float) -> bool:
        thread = self.check_thread
        if thread is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    # ------------------------------------------------------------------ Aktionen
    def act(self, form: dict) -> str:
        """Führt eine Aktion aus und gibt den Meldungscode zurück. ``ValueError`` = Eingabe
        abgelehnt, ``KeyError`` = unbekannte Aktion."""
        action = form.get("aktion", "")
        if action not in ("bestaetigen", "speichern", "website", "api", "loeschen", "preischeck"):
            raise KeyError(action)
        if action == "preischeck":
            return self.start_check()
        gid, shown = form.get("gruppe", ""), form.get("stand", "")
        with self.write_lock:
            cfg, conn = self.load()
            try:
                pflege = T.Pflege(cfg, conn, at=self.today())
                if action == "bestaetigen":
                    pflege.confirm(gid, form.get("notiz", ""), expected=shown)
                    code = "bestaetigt"
                elif action == "speichern":
                    pflege.set_price(gid, form)
                    code = "gespeichert"
                elif action == "website":
                    pflege.adopt_website(gid, expected=shown)
                    code = "website"
                elif action == "api":
                    pflege.use_api(gid, expected=shown)
                    code = "api"
                else:
                    if not pflege.undo(form.get("eintrag", "")):
                        return "unbekannt"
                    code = "geloescht"
            finally:
                conn.close()
        self.on_change()
        return code

    # --------------------------------------------------------------------- Seite
    def page(self, message: str = "", error: str = "", form: dict | None = None) -> str:
        cfg, conn = self.load()
        try:
            gruppen = T.groups(conn, cfg, at=self.today())
        finally:
            conn.close()
        snap = T.latest_snapshot(cfg)
        n = T.counts(gruppen)
        out = ['<!doctype html><html lang="de"><head><meta charset="utf-8">',
               '<meta name="viewport" content="width=device-width, initial-scale=1">',
               f"<title>Ladetarife</title><style>{STYLE}</style></head><body><main>",
               "<h1>Ladetarife</h1>",
               '<nav><a href="bericht/">Bericht zur Auslastung</a>'
               '<a href="tarife_lokal.json">Lokale Änderungen herunterladen</a></nav>']
        if error:
            out.append(f'<p class="msg err" role="alert">{esc(error)}</p>')
        elif message:
            out.append(f'<p class="msg" role="status">{esc(message)}</p>')
        if cfg.local_error:
            out.append(f'<p class="msg err">{esc(cfg.local_error)}</p>')
        out.append(
            "<p>Alle Preise gelten <b>ad hoc</b> – ohne Abo und ohne Konto, bezahlt mit Karte, "
            "TWINT oder QR-Code – in CHF inkl. MWST.</p>")
        if not gruppen:
            out.append("<p><b>Noch keine Ladepunkte erfasst.</b> Der Collector holt den Katalog "
                       "beim Start; bitte in ein paar Minuten neu laden.</p>")
        else:
            out.append(
                f"<p>{n['gruppen']} Tarifgruppen: {n['api']} aus der BFE-API, "
                f"{n['bestaetigt']} bestätigt, <b>{n['zu_pruefen']} zu prüfen</b>, "
                f"<b>{n['fehlen']} ohne Preis</b>.</p>")
        out.append(self._check_form(snap))
        for states, title, lead in SECTIONS:
            part = [g for g in gruppen if g["state"] in states]
            if not part:
                continue
            out.append(f'<h2>{esc(title)} ({len(part)})</h2><p class="muted small">{esc(lead)}</p>')
            out.extend(self._group(g, (form or {}) if (form or {}).get("gruppe") == g["id"] else None)
                       for g in part)
        out.append(self._history(cfg))
        out.append("</main></body></html>")
        return "".join(out)

    def _hidden(self, action: str, **extra) -> str:
        fields = {"csrf": self.token, "aktion": action, **extra}
        return "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">'
                       for k, v in fields.items())

    def _check_form(self, snap) -> str:
        if snap:
            errors = []
            for key, r in snap[1].items():
                name = esc(r.get("operator") or key)
                if r.get("error"):
                    errors.append(f"{name} ({esc(r['error'])})")
                elif r.get("failed"):       # letzter Abruf misslungen, alter Stand gilt weiter
                    errors.append(f"{name} (es gilt der Stand vom "
                                  f"{esc(_ch_date(r.get('fetched_at')))})")
            info = f"Preisseiten der Betreiber zuletzt abgerufen am {esc(_ch_date(snap[0]))}."
            if errors:
                info += (' <span class="muted">Zuletzt nicht lesbar: ' + "; ".join(errors)
                         + ".</span>")
        else:
            info = "Die Preisseiten der Betreiber wurden noch nicht abgerufen."
        return (f'<form method="post" action="aktion" class="row"><p class="small">{info}</p>'
                f'{self._hidden("preischeck")}'
                '<button class="plain" type="submit">Preisseiten jetzt abrufen</button></form>')

    def _group(self, g: dict, form: dict | None) -> str:
        state = g["state"]
        meta = " · ".join(p for p in (
            f"{g['distance_m']} m" if g["distance_m"] is not None else "",
            f"{len(g['evse_ids'])} Ladepunkt{'e' if len(g['evse_ids']) != 1 else ''}",
            g["power"], g["operator"], "Nahbereich" if g["is_focus"] else "") if p)
        out = [f'<article id="{esc(g["id"])}"><h3>{esc(g["site_name"])} '
               f'<span class="badge b-{esc(state)}">{esc(STATE_LABEL[state])}</span></h3>',
               f'<p class="muted small">{esc(g["address"])}<br>{esc(meta)}</p>']
        if g["tariff"]:
            out.append(f'<p class="price">{esc(g["tariff"])}</p>')
            facts = []
            if g["valid_from"]:
                facts.append(f"gültig ab {esc(_ch_date(g['valid_from']))}")
            if g["verified_on"]:
                facts.append(f"{esc(ACTION_LABEL.get(g['action'], 'bestätigt'))} am "
                             f"{esc(_ch_date(g['verified_on']))}"
                             + (f" ({esc(g['verified_note'])})" if g["verified_note"] else ""))
            elif g["confidence"]:
                facts.append(f"Belastbarkeit {esc(g['confidence'])}")
            if facts:
                out.append(f'<p class="small muted">{" · ".join(facts)}</p>')
        else:
            out.append('<p class="price">kein Preis bekannt</p>')
        if g["source"]:
            link = (f' <a href="{esc(g["url"])}" target="_blank" rel="noopener noreferrer">'
                    f'Preisseite öffnen</a>') if g["url"] else ""
            out.append(f'<p class="small">Quelle: {esc(g["source"])}{link}</p>')
        if g["note"]:
            out.append(f'<p class="small">Hinweis: {esc(g["note"])}</p>')
        if g["kind"] == "manual" and g["api_tariff"]:
            lead = ("Die BFE-API meldet für einen Teil dieser Ladepunkte:" if not g["api_all"]
                    else "<b>Die BFE-API meldet einen anderen Preis:</b>" if g["api_conflict"]
                    else "Die BFE-API meldet denselben Preis:")
            out.append(f'<p class="small">{lead} {esc(g["api_tariff"])}. Solange ein Preis '
                       "erfasst ist, gilt der erfasste.</p>")
        if g["kind"] != "manual" and g["action"] == "api":
            out.append('<p class="small muted">Sie haben den Preis der BFE-API gewählt; der früher '
                       f'recherchierte Preis ist aufgehoben ({esc(_ch_date(g["verified_on"]))}).</p>')
        for w in g["website"]:
            name = next((f[1] for f in T.FIELDS if f[0] == w["field"]), w["field"])
            if w["status"] == "abweichung":
                text = (f'<b>Website zeigt {esc(_fmt(w["value"]))}</b> statt '
                        f'{esc(_fmt(g["values"].get(w["field"])))} ({esc(name)}).')
            elif w["status"] == "bekannt":
                text = (f'Website zeigt {esc(_fmt(w["value"]))} ({esc(name)}) – Sie haben '
                        "bewusst einen anderen Preis erfasst.")
            elif w["status"] == "ok":
                text = f'Website zeigt denselben Preis ({esc(name)}: {esc(_fmt(w["value"]))}).'
            elif w["status"] == "fehler":
                text = f"Website konnte nicht gelesen werden ({esc(name)})."
            else:
                text = f"Website noch nicht abgerufen ({esc(name)})."
            out.append(f'<p class="small">{text}</p>')

        deviation = any(w["status"] == "abweichung" for w in g["website"])
        if deviation and g["kind"] == "manual":
            out.append('<form method="post" action="aktion" class="row">'
                       f'{self._hidden("website", gruppe=g["id"], stand=g["stand"])}'
                       '<button type="submit">Website-Preis übernehmen (gültig ab heute)</button>'
                       "</form>")
        if g["kind"] == "manual" and g["api_all"]:
            out.append('<form method="post" action="aktion" class="row">'
                       f'{self._hidden("api", gruppe=g["id"], stand=g["stand"])}'
                       '<button type="submit" class="plain">Preis der BFE-API verwenden</button>'
                       "</form>")
        if g["kind"] == "manual" and state in ("ungeprueft", "abweichung"):
            out.append(
                '<form method="post" action="aktion" class="row">'
                f'{self._hidden("bestaetigen", gruppe=g["id"], stand=g["stand"])}'
                '<div class="f"><label>Wo geprüft? (freiwillig)'
                '<input type="text" name="notiz" maxlength="200" '
                'placeholder="z.B. Display an der Station"></label></div>'
                f'<button type="submit">{"Erfassten Preis bestätigen" if deviation else "Preis stimmt – bestätigen"}'
                "</button></form>")
        out.append(self._price_form(g, form))
        if g["local_id"]:
            out.append('<form method="post" action="aktion" class="row">'
                       f'{self._hidden("loeschen", eintrag=g["local_id"])}'
                       '<button class="plain" type="submit">Diese Änderung zurücknehmen</button></form>')
        ids = ", ".join(f"<code>{esc(e)}</code>" for e in g["evse_ids"])
        out.append(f'<details><summary class="small">Ladepunkte (EVSE-IDs)</summary>'
                   f'<p class="small">{ids}</p></details></article>')
        return "".join(out)

    def _price_form(self, g: dict, form: dict | None) -> str:
        has_price = g["tariff"] is not None
        title = "Preis ändern" if has_price else "Preis erfassen"
        out = [f'<details{" open" if form is not None else ""}><summary>{title}</summary>'
               '<form method="post" action="aktion">'
               f'{self._hidden("speichern", gruppe=g["id"])}<div class="row">']
        for key, name, unit, _lo, _hi in T.FIELDS:
            value = form.get(key, "") if form is not None else (
                _fmt(g["values"][key]) if key in g["values"] else "")
            out.append(f'<div class="f"><label>{esc(name)} ({esc(unit)})'
                       f'<input type="text" inputmode="decimal" name="{key}" '
                       f'value="{esc(value)}" autocomplete="off"></label></div>')
        date = form.get("valid_from", "") if form is not None else self.today()
        hint = ("Datum, ab dem der Preis gilt. War der bisherige Preis von Anfang an falsch, "
                f"das bisherige Datum eintragen ({esc(_ch_date(g['valid_from']))})."
                if g["valid_from"] else "Datum, ab dem der Preis gilt (z.B. heute).")
        source = form.get("source", "") if form is not None else ""
        url = form.get("url", "") if form is not None else g["url"]
        note = form.get("note", "") if form is not None else ""
        out.append(
            f'<div class="f"><label>Gültig ab<input type="date" name="valid_from" '
            f'value="{esc(date)}" required></label></div></div>'
            f'<p class="small muted">{hint} Leere Felder = keine solche Gebühr.</p>'
            '<div class="row"><div class="f wide"><label>Quelle (z.B. «App, 29.11.2026» oder '
            '«Display an der Station»)'
            f'<input type="text" name="source" maxlength="{T.MAX_SOURCE}" value="{esc(source)}">'
            '</label></div><div class="f wide"><label>Link zur Preisangabe (freiwillig)'
            f'<input type="text" name="url" maxlength="{T.MAX_URL}" value="{esc(url)}">'
            '</label></div><div class="f wide"><label>Bemerkung (freiwillig)'
            f'<input type="text" name="note" maxlength="{T.MAX_NOTE}" value="{esc(note)}">'
            '</label></div></div><div class="row"><button type="submit">Preis speichern</button>'
            "</div></form></details>")
        return "".join(out)

    def _history(self, cfg) -> str:
        entries = T.history(cfg)
        if not entries:
            return ""
        out = [f"<h2>Lokale Änderungen ({len(entries)})</h2>"
               '<p class="muted small">Alles, was auf dieser Seite erfasst wurde. Eine '
               "zurückgenommene Änderung stellt den Stand davor wieder her.</p><table>"]
        for e in entries:
            prices = ", ".join(f"{name}: {_fmt(e[key])} {unit}" for key, name, unit, _a, _b in T.FIELDS
                               if e.get(key) is not None) or "es gilt der Preis der BFE-API"
            out.append(
                f'<tr><td class="small">{esc(_ch_date(e.get("_at")))}</td>'
                f'<td class="small"><b>{esc(e.get("site", ""))}</b><br>'
                f'{esc(ACTION_LABEL.get(e.get("_action"), e.get("_action")))} · '
                f'gültig ab {esc(_ch_date(e.get("valid_from")))} · {esc(prices)}</td>'
                '<td><form method="post" action="aktion">'
                f'{self._hidden("loeschen", eintrag=e.get("_id", ""))}'
                '<button class="plain" type="submit">zurücknehmen</button></form></td></tr>')
        out.append("</table>")
        return "".join(out)


# ---------------------------------------------------------------------------- Server

class Handler(BaseHTTPRequestHandler):
    server_version = "ladestatistik-admin"
    sys_version = ""
    protocol_version = "HTTP/1.0"
    timeout = 30        # eine hängende Verbindung blockiert keinen Thread auf Dauer

    @property
    def app(self) -> App:
        return self.server.app

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    # ------------------------------------------------------------------ Antworten
    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8",
              csp: str = CSP_PAGE, headers: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", csp)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _plain(self, code: int, text: str) -> None:
        self._send(code, text.encode("utf-8"), "text/plain; charset=utf-8")

    def _allowed(self) -> bool:
        if "*" in self.app.allow or self.client_address[0] in self.app.allow:
            return True
        self._plain(403, "Zugriff nur über Home Assistant.")
        return False

    def _guarded(self, fn) -> None:
        try:
            fn()
        except (ConnectionError, TimeoutError) as exc:
            log.debug("Verbindung abgebrochen bei %s: %r", self.command, exc)
        except Exception:  # noqa: BLE001 - nie eine halbe Antwort schicken
            log.exception("Fehler bei %s %s", self.command, self.path.partition("?")[0])
            try:
                self._plain(500, "Interner Fehler – Details im Protokoll des Add-ons.")
            except OSError:
                pass

    def do_GET(self):
        self._guarded(self._get)

    def do_POST(self):
        self._guarded(self._post)

    do_HEAD = do_GET

    # ------------------------------------------------------------------------ GET
    def _get(self):
        if not self._allowed():
            return
        path, _, query = self.path.partition("?")
        if path == "/":
            code = urllib.parse.parse_qs(query).get("ok", [""])[0]
            self._send(200, self.app.page(message=MESSAGES.get(code, "")).encode("utf-8"))
        elif path == "/tarife_lokal.json":
            # die Datei selbst, auch wenn sie beschädigt ist: der Download ist die Sicherung
            journal = config.load(self.app.cfg_path).local_file
            body = (journal.read_bytes() if journal.is_file() else
                    json.dumps({"version": 1, "entries": []}, indent=1).encode("utf-8"))
            self._send(200, body, TYPES[".json"], headers={
                "Content-Disposition": 'attachment; filename="tarife_lokal.json"'})
        elif path.startswith("/bericht/"):
            self._report(path[len("/bericht/"):])
        else:
            self._plain(404, "Nicht gefunden.")

    def _report(self, rel: str) -> None:
        base = config.load(self.app.cfg_path).report_dir.resolve()
        rel = urllib.parse.unquote(rel)
        try:
            target = (base / rel).resolve() if rel else base / "index.html"
        except (OSError, ValueError):
            target = None
        if target is None or base not in target.parents or not target.is_file():
            self._plain(404, "Nicht gefunden.")
            return
        ctype = TYPES.get(target.suffix.lower(), "application/octet-stream")
        self._send(200, target.read_bytes(), ctype, csp=CSP_REPORT)

    # ----------------------------------------------------------------------- POST
    def _post(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > 16 * MAX_BODY:
            self.close_connection = True
            self._plain(413, "Anfrage zu gross.")
            return
        # Erst den (begrenzten) Inhalt abholen, dann antworten: Schliesst der Server mit
        # ungelesenen Daten, bricht die Verbindung ab, bevor die Antwort ankommt.
        raw = self.rfile.read(length)
        if not self._allowed():
            return
        if length > MAX_BODY:
            self._plain(413, "Anfrage zu gross.")
            return
        if self.path.partition("?")[0] != "/aktion":
            self._plain(404, "Nicht gefunden.")
            return
        form = {k: v[-1] for k, v in urllib.parse.parse_qs(
            raw.decode("utf-8", "replace"), keep_blank_values=True).items()}
        if not hmac.compare_digest(form.get("csrf", "").encode(), self.app.token.encode()):
            self._plain(403, "Formular abgelaufen – bitte die Seite neu laden.")
            return
        try:
            code = self.app.act(form)
        except KeyError:
            self._plain(400, "Unbekannte Aktion.")
            return
        except ValueError as exc:
            self._send(400, self.app.page(error=str(exc), form=form).encode("utf-8"))
            return
        anchor = form.get("gruppe", "")
        target = f"./?ok={code}" + (f"#{urllib.parse.quote(anchor)}" if anchor else "")
        self._send(303, b"", headers={"Location": target})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    app: App


def make_server(cfg_path, host: str = "127.0.0.1", port: int = 8100,
                allow=(INGRESS_PROXY,), on_change=None, fetch=None, today=None) -> Server:
    httpd = Server((host, port), Handler)
    httpd.app = App(cfg_path, allow, on_change=on_change, fetch=fetch, today=today)
    return httpd


def serve(cfg_path, host: str = "127.0.0.1", port: int = 8100, allow=(INGRESS_PROXY,)) -> None:
    httpd = make_server(cfg_path, host, port, allow=allow)
    log.info("Verwaltungsseite: http://%s:%d/ (erlaubt: %s)", host, port, ", ".join(sorted(allow)))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
