import importlib.util
import socket
import struct
import threading
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "hoval_probe", Path(__file__).resolve().parent.parent / "tools" / "hoval_probe.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)

# simulierte Register des Gateways
REGS = {1477: 0xFFEC,            # -2.0 °C (S16)
        18726: 37,               # Modulation 37 %
        1507: 0x0001, 1508: 0x86A0}  # 100'000 h (U32: High-Wort, Low-Wort)


class FakeGateway(threading.Thread):
    """Antwortet auf Funktionscode 03; unbekannte Register -> Exception 2."""

    def __init__(self):
        super().__init__(daemon=True)
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.functions = []

    def run(self):
        conn, _ = self.srv.accept()
        self.srv.close()
        with conn:
            while True:
                hdr = conn.recv(7)
                if len(hdr) < 7:
                    return
                tid, _pid, length, unit = struct.unpack(">HHHB", hdr)
                fc, addr, count = struct.unpack(">BHH", conn.recv(length - 1))
                self.functions.append(fc)
                if all(a in REGS for a in range(addr, addr + count)):
                    data = b"".join(struct.pack(">H", REGS[a]) for a in range(addr, addr + count))
                    pdu = struct.pack(">BB", fc, len(data)) + data
                else:
                    pdu = struct.pack(">BB", fc | 0x80, 2)
                conn.sendall(struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu)


class ProbeTest(unittest.TestCase):
    def test_read_and_decode(self):
        gw = FakeGateway()
        gw.start()
        with socket.create_connection(("127.0.0.1", gw.port), timeout=2) as s:
            raw, value = probe.decode(probe.read_holding(s, 1, 1, 1477, 1), "S16", 1)
            self.assertEqual((raw, value), (-20, -2.0))
            self.assertEqual(probe.decode(probe.read_holding(s, 2, 1, 18726, 1), "U8", 0), (37, 37))
            self.assertEqual(probe.decode(probe.read_holding(s, 3, 1, 1507, 2), "U32", 0)[0], 100000)
            with self.assertRaises(probe.ModbusError) as ctx:
                probe.read_holding(s, 4, 1, 1528, 1)
            self.assertIn("Exception 2", str(ctx.exception))
        self.assertEqual(set(gw.functions), {3})  # nur lesen

    def test_register_list_is_unique_and_read_only(self):
        regs = [r[0] for r in probe.REGISTERS + probe.CONFIG_REGISTERS]
        self.assertEqual(len(regs), len(set(regs)))
        self.assertLessEqual(len(regs), 70)  # ein Durchlauf gut 1 min bei 1 s Pause

    def test_s8_decoding(self):
        self.assertEqual(probe.decode([0xFFF4], "S8", 0)[0], -12)  # vorzeichenerweitert
        self.assertEqual(probe.decode([0x00F4], "S8", 0)[0], -12)  # nur Low-Byte
        self.assertEqual(probe.decode([5], "S8", 0)[0], 5)


def _serve_once(handler):
    """Startet einen Server für genau eine Verbindung; ``handler(conn)`` läuft im Thread."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def run():
        conn, _ = srv.accept()
        srv.close()
        with conn:
            handler(conn)

    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1]


def _frame(tid, value):
    pdu = struct.pack(">BBH", 3, 2, value)
    return struct.pack(">HHHB", tid, 0, len(pdu) + 1, 1) + pdu


class RobustnessTest(unittest.TestCase):
    def test_stale_response_with_other_transaction_id_is_discarded(self):
        def handler(conn):
            conn.recv(12)
            conn.sendall(_frame(1, 111) + _frame(2, 222))  # verspätete Antwort, dann die richtige

        port = _serve_once(handler)
        with socket.create_connection(("127.0.0.1", port), timeout=2) as s:
            self.assertEqual(probe.read_holding(s, 2, 1, 18726, 1), [222])

    def test_run_aborts_after_three_unanswered_requests(self):
        seen = []

        def handler(conn):  # Gateway nimmt Anfragen an, antwortet aber nie
            while True:
                data = conn.recv(12)
                if not data:
                    return
                seen.append(data)

        port = _serve_once(handler)
        todo = [("Messwerte", r) for r in probe.REGISTERS[:10]]
        results, aborted = probe.run("127.0.0.1", port, 1, todo, delay=0, timeout=0.2,
                                     out=lambda *_: None)
        self.assertTrue(aborted)
        self.assertEqual(len(results), 3)
        self.assertEqual(len(seen), 3)  # danach keine weitere Anfrage



class EchoGateway(threading.Thread):
    """Verhält sich wie das TTE-GW vor Ort: unbekannte Adressen liefern keinen Fehler,
    sondern den zuletzt gesendeten Wert noch einmal."""

    def __init__(self, regs):
        super().__init__(daemon=True)
        self.regs = regs
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.requests = 0

    def run(self):
        conn, _ = self.srv.accept()
        self.srv.close()
        last = 0
        with conn:
            while True:
                hdr = conn.recv(7)
                if len(hdr) < 7:
                    return
                tid, _pid, length, unit = struct.unpack(">HHHB", hdr)
                fc, addr, count = struct.unpack(">BHH", conn.recv(length - 1))
                self.requests += 1
                words = [self.regs.get(a, last) for a in range(addr, addr + count)]
                last = words[-1]
                data = b"".join(struct.pack(">H", w) for w in words)
                pdu = struct.pack(">BB", fc, len(data)) + data
                conn.sendall(struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu)


class EchoDetectionTest(unittest.TestCase):
    REGS = {1481: 220, 1499: 550, 18742: 0, 18739: 0}

    def _run(self, todo):
        gw = EchoGateway(self.REGS)
        gw.start()
        results, aborted = probe.run("127.0.0.1", gw.port, 1, [("x", r) for r in todo], delay=0,
                                     timeout=1, out=lambda *_: None, controls=(1481, 1499))
        self.assertFalse(aborted)
        return {r["register"]: r for r in results}, gw

    def test_repeated_value_of_unknown_register_is_flagged(self):
        res, _ = self._run([(1481, "S16", 1, "°C", "Raum normal"),
                            (30615, "S16", 1, "°C", "Heizkennlinie (unbekannt)")])
        self.assertTrue(res[1481]["ok"])
        self.assertFalse(res[30615]["ok"])
        self.assertTrue(res[30615]["echo"])

    def test_two_real_registers_with_equal_values_stay_valid(self):
        res, _ = self._run([(18742, "S16", 1, "°C", "Rücklauf"), (18739, "U8", 0, "%", "Pumpe")])
        self.assertTrue(res[18739]["ok"])
        self.assertEqual(res[18739]["value"], 0)
        self.assertNotIn("echo", res[18739])

    def test_no_extra_requests_when_values_differ(self):
        _, gw = self._run([(1481, "S16", 1, "°C", "a"), (1499, "S16", 1, "°C", "b")])
        self.assertEqual(gw.requests, 2)


class BefundTest(unittest.TestCase):
    def test_befund_lists_status_per_register(self):
        results = [
            {"register": 1477, "name": "Aussen", "unit": "°C", "ok": True, "raw": 80, "value": 8.0},
            {"register": 30615, "name": "Heizkennlinie", "unit": "°C", "ok": False, "echo": True,
             "error": probe.ECHO_TEXT},
            {"register": 1528, "name": "Flamme", "unit": "", "ok": False, "error": "Exception 2: x"},
        ]
        b = probe.befund(results, datum="2026-11-25")
        self.assertEqual(b["datum"], "2026-11-25")
        self.assertEqual(b["register"]["1477"], {"name": "Aussen", "status": "ok", "wert": 8.0,
                                                 "einheit": "°C"})
        self.assertEqual(b["register"]["30615"]["status"], "nicht bereitgestellt")
        self.assertEqual(b["register"]["1528"]["status"], "fehler")


class PackageConsistencyTest(unittest.TestCase):
    """Das HA-Paket darf nur an der Anlage geprüfte Register lesen (und nie schreiben)."""

    def setUp(self):
        self.pkg = (Path(__file__).resolve().parent.parent
                    / "homeassistant" / "packages" / "hoval_tte.yaml").read_text(encoding="utf-8")

    def test_only_registers_verified_at_the_installation(self):
        import json
        import re
        befund = json.loads((Path(__file__).resolve().parent.parent / "homeassistant"
                             / "hoval_geprueft.json").read_text(encoding="utf-8"))
        verified = {int(r) for r, e in befund["register"].items() if e["status"] == "ok"}
        used = {int(a) for a in re.findall(r"^\s+address: (\d+)", self.pkg, re.M)}
        self.assertTrue(used)
        self.assertLessEqual(used, verified, f"nicht an der Anlage geprüft: {sorted(used - verified)}")

    def test_read_only_and_throttled(self):
        import re
        code = "\n".join(line.split("#", 1)[0] for line in self.pkg.splitlines())  # ohne Kommentare
        self.assertNotRegex(code, r"(action|service):\s*modbus\.write")
        self.assertNotRegex(code, r"^\s+(switches|climates|lights|fans|covers):", "keine Schreib-Entities")
        self.assertRegex(self.pkg, r"message_wait_milliseconds: (\d{3,})")
        intervals = [int(x) for x in re.findall(r"scan_interval: (\d+)", self.pkg)]
        self.assertGreaterEqual(min(intervals), 60)
        self.assertLessEqual(sum(60 / i for i in intervals), 6.0)  # Anfragen pro Minute

    def test_boiler_setpoint_is_scaled_in_tenths(self):
        import re
        block = re.search(r"address: 18724\b.*?scan_interval", self.pkg, re.S).group(0)
        self.assertIn("scale: 0.1", block)

    def test_settings_survive_restart(self):
        # "initial:" würde Eingaben (Nennleistung, Gaspreis …) bei jedem HA-Neustart zurücksetzen
        import re
        block = self.pkg[self.pkg.index("\ninput_number:"):self.pkg.index("\ncounter:")]
        self.assertNotRegex(block, r"(?m)^\s+initial:")

    def test_heating_mode_reads_as_running_not_as_hot(self):
        # device_class "heat" zeigt "Heiss/Normal" – gemeint ist "In Betrieb/Ausser Betrieb"
        import re
        block = re.search(r"- name: Hoval Heizbetrieb\n.*?availability", self.pkg, re.S).group(0)
        self.assertIn("device_class: running", block)

    def test_no_fault_when_gateway_reports_65535(self):
        self.assertIn("not in [0, 65535]", self.pkg)

if __name__ == "__main__":
    unittest.main()
