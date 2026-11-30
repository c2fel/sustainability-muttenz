"""Verwaltungsseite (Home-Assistant-Ingress): Tarife pflegen und Bericht anzeigen."""
import json
import re
import socket
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from ladestatistik import admin
from tarif_fixture import HEUTE, Umgebung


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Server:
    """Verwaltungsserver auf einem freien Port; ``changed`` zählt die Neuberechnungen."""

    def __init__(self, u, allow=("127.0.0.1",), fetch=None):
        self.u = u
        self.changed = []
        self.httpd = admin.make_server(u.cfg_path, "127.0.0.1", 0, allow=allow,
                                       on_change=lambda: self.changed.append(1),
                                       fetch=fetch, today=lambda: HEUTE)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def request(self, path, data=None, method=None):
        body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
        req = urllib.request.Request(self.base + path, data=body, method=method)
        try:
            r = self.opener.open(req, timeout=10)
            return r.status, r.headers, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode("utf-8", "replace")

    def page(self):
        code, _, body = self.request("/")
        assert code == 200, code
        return body

    def token(self):
        return re.search(r'name="csrf" value="([^"]+)"', self.page()).group(1)

    def group_id(self, evse_id):
        from ladestatistik import tarifpflege
        return next(g["id"] for g in tarifpflege.groups(self.u.conn, self.u.cfg(), at=HEUTE)
                    if evse_id in g["evse_ids"])

    def stand(self, evse_id):
        from ladestatistik import tarifpflege
        return next(g["stand"] for g in tarifpflege.groups(self.u.conn, self.u.cfg(), at=HEUTE)
                    if evse_id in g["evse_ids"])

    def post(self, **form):
        form.setdefault("csrf", self.httpd.app.token)
        return self.request("/aktion", form)

    def act(self, aktion, evse_id, **form):
        """Aktion auf einer Gruppe, mit dem Stand, den die Seite gerade zeigt."""
        return self.post(aktion=aktion, gruppe=self.group_id(evse_id), stand=self.stand(evse_id),
                         **form)


class AdminTest(unittest.TestCase):
    def setUp(self):
        self.u = Umgebung().__enter__()
        self.s = Server(self.u)

    def tearDown(self):
        self.s.close()
        self.u.__exit__(None, None, None)

    # ------------------------------------------------------------------ Seite
    def test_page_lists_all_groups_with_their_state(self):
        html = self.s.page()
        for text in ("Hauptstrasse 80", "Abt Automobile", "Neue Station", "Eotec AG",
                     "ungeprüft", "fehlt", "BFE-API", "0.48 CHF/kWh", "QR-Code"):
            self.assertIn(text, html)
        self.assertIn('lang="de"', html)

    def test_data_from_outside_is_escaped(self):
        html = self.s.page()
        self.assertNotIn("<b>Test</b>", html)
        self.assertIn("IWB &lt;b&gt;Test&lt;/b&gt;", html)

    def test_all_links_are_relative_for_ingress(self):
        html = self.s.page()
        self.assertEqual(re.findall(r'(?:href|action|src)="/[^"]*"', html), [])
        self.assertIn('action="aktion"', html)
        self.assertIn('href="bericht/"', html)

    def test_security_headers(self):
        _, h, _ = self.s.request("/")
        self.assertEqual(h["Cache-Control"], "no-store")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertIn("script-src 'none'", h["Content-Security-Policy"])
        self.assertIn("form-action 'self'", h["Content-Security-Policy"])

    def test_empty_database_explains_itself(self):
        self.u.conn.execute("DELETE FROM evse")
        self.u.conn.commit()
        self.assertIn("Noch keine Ladepunkte", self.s.page())

    # ------------------------------------------------------------- Zugriffsschutz
    def test_only_the_ingress_proxy_may_connect(self):
        report = self.u.root / "site" / "reports" / "charging"
        (report / "data").mkdir(parents=True)
        (report / "index.html").write_text("<p>bericht</p>", encoding="utf-8")
        (report / "data" / "summary.json").write_text("{}", encoding="utf-8")
        other = Server(self.u, allow=("10.9.9.9",))
        try:
            for path in ("/", "/bericht/", "/bericht/data/summary.json", "/tarife_lokal.json"):
                self.assertEqual(other.request(path)[0], 403, path)
            # mit gültigem Formular-Token und gültigem Stand: die Adresse allein entscheidet
            code, _, _ = other.act("bestaetigen", "CH*IWB*E1")
            self.assertEqual(code, 403)
            self.assertEqual(other.post(aktion="preischeck")[0], 403)
        finally:
            other.close()
        self.assertEqual(self.u.entries(), [])
        self.assertEqual(self.s.act("bestaetigen", "CH*IWB*E1")[0], 303)   # Gegenprobe

    def test_post_needs_the_form_token(self):
        self.assertEqual(self.s.token(), self.s.httpd.app.token)     # steht in der Seite
        for token in ("", "falsch"):
            code, _, _ = self.s.act("bestaetigen", "CH*IWB*E1", csrf=token)
            self.assertEqual(code, 403)
        self.assertEqual(self.u.entries(), [])
        self.assertEqual(self.s.changed, [])

    def test_announced_huge_body_is_refused_without_reading_it(self):
        host, port = self.s.httpd.server_address[:2]
        with socket.create_connection((host, port), timeout=5) as sock:
            sock.sendall(b"POST /aktion HTTP/1.0\r\nContent-Length: 50000000\r\n\r\nabc")
            reply = b""
            while chunk := sock.recv(4096):                  # bis der Server schliesst
                reply += chunk
            reply = reply.decode("latin-1")
        self.assertIn(" 413 ", reply.split("\r\n")[0])

    def test_connections_cannot_be_held_open_forever(self):
        self.assertLessEqual(admin.Handler.timeout, 60)

    def test_a_client_that_hangs_up_is_no_error(self):
        # z.B. der Browser bricht ab: kein Fehlerbericht im Protokoll, keine zweite Antwort
        class Fake:
            command, path, replies = "GET", "/", []

            def _plain(self, code, text):
                self.replies.append(code)

        def hang_up():
            raise ConnectionResetError(104, "Connection reset by peer")

        def broken():
            raise RuntimeError("kaputt")
        fake = Fake()
        with self.assertNoLogs("ladestatistik.admin", level="WARNING"):
            admin.Handler._guarded(fake, hang_up)
        self.assertEqual(fake.replies, [])
        with self.assertLogs("ladestatistik.admin", level="ERROR"):
            admin.Handler._guarded(fake, broken)
        self.assertEqual(fake.replies, [500])

    def test_oversized_and_unknown_requests(self):
        self.assertEqual(self.s.request("/aktion", b"a=" + b"x" * 200_000)[0], 413)
        self.assertEqual(self.s.request("/gibt-es-nicht")[0], 404)
        self.assertEqual(self.s.post(aktion="formatieren")[0], 400)
        self.assertIn(self.s.request("/aktion", method="DELETE")[0], (405, 501))

    # ------------------------------------------------------------------ Aktionen
    def test_confirm_writes_the_journal_and_redirects_relatively(self):
        code, h, _ = self.s.act("bestaetigen", "CH*IWB*E1", notiz="vor Ort")
        self.assertEqual(code, 303)
        self.assertFalse(h["Location"].startswith("/"))
        self.assertFalse(h["Location"].startswith("http"))
        self.assertEqual([e["_action"] for e in self.u.entries()], ["bestaetigt"])
        self.assertEqual(self.s.changed, [1])
        self.assertIn("bestätigt", self.s.page())

    def test_actions_apply_to_what_the_page_showed(self):
        html = self.s.page()
        self.assertIn('name="stand"', html)
        gid, shown = self.s.group_id("CH*IWB*E1"), self.s.stand("CH*IWB*E1")
        self.u.snapshot({"ac.energy": 0.50})                 # ändert sich nach dem Laden
        for form in ({"stand": shown}, {}):                  # veralteter oder fehlender Stand
            code, _, body = self.s.post(aktion="bestaetigen", gruppe=gid, **form)
            self.assertEqual(code, 400)
            self.assertIn("geändert", body)
        self.assertEqual(self.u.entries(), [])
        self.assertEqual(self.s.act("bestaetigen", "CH*IWB*E1")[0], 303)

    def test_save_price_for_an_open_group(self):
        gid = self.s.group_id("CH*ECU*E1")
        code, _, _ = self.s.post(aktion="speichern", gruppe=gid, energy_chf_kwh="0,45",
                                 valid_from=HEUTE, source="eCarUp-App")
        self.assertEqual(code, 303)
        e = self.u.entries()[0]
        self.assertEqual((e["energy_chf_kwh"], e["_action"], e["source"]), (0.45, "ergaenzt", "eCarUp-App"))
        self.assertIn("0.45 CHF/kWh", self.s.page())

    def test_invalid_price_shows_the_reason_and_keeps_the_input(self):
        gid = self.s.group_id("CH*ECU*E1")
        code, _, html = self.s.post(aktion="speichern", gruppe=gid, energy_chf_kwh="viel",
                                    valid_from=HEUTE, source="Meine <Quelle>")
        self.assertEqual(code, 400)
        self.assertIn("keine Zahl", html)
        self.assertIn('value="viel"', html)
        self.assertIn("Meine &lt;Quelle&gt;", html)
        self.assertEqual(self.u.entries(), [])
        self.assertEqual(self.s.changed, [])

    def test_adopt_website_price_and_undo(self):
        self.u.snapshot({"ac.energy": 0.50})
        self.assertIn("Website", self.s.page())
        self.assertEqual(self.s.act("website", "CH*IWB*E1")[0], 303)
        e = self.u.entries()[0]
        self.assertEqual((e["energy_chf_kwh"], e["valid_from"]), (0.50, HEUTE))
        self.assertEqual(self.s.post(aktion="loeschen", eintrag=e["_id"])[0], 303)
        self.assertEqual(self.u.entries(), [])
        self.assertEqual(self.s.changed, [1, 1])

    def test_use_the_api_price(self):
        from ladestatistik import db
        tariff = {"id": "1", "currency": "CHF", "tax_included": "YES", "elements": [
            {"price_components": [{"type": "ENERGY", "price": 0.58, "step_size": 1}]}]}
        db.upsert_tariff(self.u.conn, "CH*IWB*1", tariff, 2)
        for eid in ("CH*IWB*E1", "CH*IWB*E2"):
            db.upsert_evse_tariff(self.u.conn, eid, "CH*IWB*1", 2)
        self.u.conn.commit()
        html = self.s.page()
        self.assertIn("BFE-API meldet einen anderen Preis", html)
        self.assertIn("0.58 CHF/kWh", html)
        self.assertEqual(self.s.act("api", "CH*IWB*E1")[0], 303)
        self.assertEqual([e["_action"] for e in self.u.entries()], ["api"])
        self.assertIn("Preis der BFE-API", self.s.page())

    IWB_051 = {"iwb": {"operator": "IWB", "url": "https://example.org/iwb",
                       "fetched_at": "2026-11-29T20:00:00+00:00", "values": {"ac.energy": 0.51}}}

    def test_price_check_runs_in_the_background_at_most_every_ten_minutes(self):
        calls = []

        def fetch():
            calls.append(1)
            return self.IWB_051
        s = Server(self.u, fetch=fetch)
        try:
            code, h, _ = s.post(aktion="preischeck")
            self.assertEqual(code, 303)
            self.assertIn("ok=gestartet", h["Location"])
            self.assertTrue(s.httpd.app.wait_for_check(5))
            self.assertIn("ok=kuerzlich", s.post(aktion="preischeck")[1]["Location"])
            self.assertEqual(len(calls), 1)
            self.assertIn("0.51", s.page())
            self.assertEqual(s.changed, [1])                 # Kennzahlen danach neu
        finally:
            s.close()

    def test_a_slow_price_check_does_not_block_other_actions(self):
        gate = threading.Event()

        def fetch():
            gate.wait(10)
            return self.IWB_051
        s = Server(self.u, fetch=fetch)
        try:
            t0 = time.monotonic()
            self.assertEqual(s.post(aktion="preischeck")[0], 303)
            self.assertEqual(s.act("bestaetigen", "CH*IWB*E1")[0], 303)   # wartet nicht
            self.assertLess(time.monotonic() - t0, 5)
            self.assertIn("ok=kuerzlich", s.post(aktion="preischeck")[1]["Location"])
        finally:
            gate.set()
            s.httpd.app.wait_for_check(5)
            s.close()

    def test_a_failed_price_check_keeps_the_known_deviation(self):
        from ladestatistik import tarifpflege
        self.u.snapshot({"ac.energy": 0.50})                 # Abweichung ist bekannt

        def fetch():
            return {"iwb": {"operator": "IWB", "url": "https://example.org/iwb",
                            "fetched_at": "2026-11-29T20:00:00+00:00", "error": "URLError('down')"}}
        s = Server(self.u, fetch=fetch)
        try:
            s.post(aktion="preischeck")
            self.assertTrue(s.httpd.app.wait_for_check(5))
            iwb = tarifpflege.groups(self.u.conn, self.u.cfg(), at=HEUTE)[0]
            self.assertEqual((iwb["state"], iwb["website"][0]["value"]), ("abweichung", 0.50))
            self.assertIn("nicht lesbar", s.page())
        finally:
            s.close()

    def test_a_crashing_price_check_is_reported_in_the_log_only(self):
        def fetch():
            raise RuntimeError("kaputt")
        s = Server(self.u, fetch=fetch)
        try:
            with self.assertLogs("ladestatistik.admin", level="ERROR"):
                self.assertEqual(s.post(aktion="preischeck")[0], 303)
                self.assertTrue(s.httpd.app.wait_for_check(5))
            self.assertEqual(s.request("/")[0], 200)
        finally:
            s.close()

    # ------------------------------------------------------------------ Dateien
    def test_report_is_served_below_bericht(self):
        report = self.u.root / "site" / "reports" / "charging"
        (report / "data").mkdir(parents=True)
        (report / "index.html").write_text("<p>bericht</p>", encoding="utf-8")
        (report / "data" / "summary.json").write_text("{}", encoding="utf-8")
        code, h, body = self.s.request("/bericht/")
        self.assertEqual((code, body), (200, "<p>bericht</p>"))
        self.assertTrue(h["Content-Type"].startswith("text/html"))
        self.assertEqual(self.s.request("/bericht/data/summary.json")[0], 200)
        self.assertEqual(self.s.request("/bericht/data/")[0], 404)
        self.assertEqual(self.s.request("/bericht")[0], 404)

    def test_no_file_outside_the_report_is_reachable(self):
        (self.u.root / "site" / "reports" / "charging").mkdir(parents=True)
        for path in ("/bericht/../../../config.toml", "/bericht/..%2f..%2f..%2fconfig.toml",
                     "/bericht/%2e%2e/%2e%2e/%2e%2e/tarife.toml", "/bericht//etc/passwd",
                     "/config.toml", "/data/l.sqlite"):
            code, _, body = self.s.request(path)
            self.assertEqual(code, 404, path)
            self.assertNotIn("manual_file", body)

    def test_journal_download_is_the_file_itself(self):
        self.u.journal.write_text("{kaputt, aber meins", encoding="utf-8")
        with self.assertLogs("ladestatistik.config", level="ERROR"):
            code, _, body = self.s.request("/tarife_lokal.json")
        self.assertEqual((code, body), (200, "{kaputt, aber meins"))

    def test_journal_download(self):
        code, h, body = self.s.request("/tarife_lokal.json")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), {"version": 1, "entries": []})
        self.assertIn("attachment", h["Content-Disposition"])


class DebounceTest(unittest.TestCase):
    def test_many_triggers_during_a_run_cause_one_more_run(self):
        runs, started, gate = [], threading.Event(), threading.Event()

        def work():
            runs.append(1)
            started.set()
            gate.wait(5)
        d = admin.Debounced(work)
        d.trigger()
        self.assertTrue(started.wait(5))
        for _ in range(5):
            d.trigger()                                      # während der erste Lauf noch läuft
        gate.set()
        self.assertTrue(d.wait(5))
        self.assertEqual(len(runs), 2)

    def test_a_failing_run_does_not_end_the_worker(self):
        runs = []

        def work():
            runs.append(1)
            if len(runs) == 1:
                raise RuntimeError("kaputt")
        d = admin.Debounced(work)
        with self.assertLogs("ladestatistik.admin", level="ERROR"):
            d.trigger()
            self.assertTrue(d.wait(5))
        d.trigger()
        self.assertTrue(d.wait(5))
        self.assertEqual(len(runs), 2)


if __name__ == "__main__":
    unittest.main()
