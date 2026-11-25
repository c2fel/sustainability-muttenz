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
        self.assertLessEqual(len(regs), 60)  # ein Durchlauf < 1 min bei 1 s Pause

    def test_s8_decoding(self):
        self.assertEqual(probe.decode([0xFFF4], "S8", 0)[0], -12)  # vorzeichenerweitert
        self.assertEqual(probe.decode([0x00F4], "S8", 0)[0], -12)  # nur Low-Byte
        self.assertEqual(probe.decode([5], "S8", 0)[0], 5)



class PackageConsistencyTest(unittest.TestCase):
    """Das HA-Paket darf nur Register lesen, die das Prüfskript abdeckt (und nie schreiben)."""

    def setUp(self):
        self.pkg = (Path(__file__).resolve().parent.parent
                    / "homeassistant" / "packages" / "hoval_tte.yaml").read_text(encoding="utf-8")

    def test_registers_covered_by_probe(self):
        import re
        used = {int(a) for a in re.findall(r"^\s+address: (\d+)", self.pkg, re.M)}
        probed = {r[0] for r in probe.REGISTERS}
        self.assertTrue(used)
        self.assertLessEqual(used, probed, f"nicht im Prüfskript: {sorted(used - probed)}")

    def test_read_only_and_throttled(self):
        import re
        code = "\n".join(line.split("#", 1)[0] for line in self.pkg.splitlines())  # ohne Kommentare
        self.assertNotRegex(code, r"(action|service):\s*modbus\.write")
        self.assertNotRegex(code, r"^\s+(switches|climates|lights|fans|covers):", "keine Schreib-Entities")
        self.assertRegex(self.pkg, r"message_wait_milliseconds: (\d{3,})")
        intervals = [int(x) for x in re.findall(r"scan_interval: (\d+)", self.pkg)]
        self.assertGreaterEqual(min(intervals), 60)
        # Anfragen pro Minute (U32 = eine Anfrage mit 2 Registern)
        self.assertLess(sum(60 / i for i in intervals), 8)

if __name__ == "__main__":
    unittest.main()
