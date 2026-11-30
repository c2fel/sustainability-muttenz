"""Home-Assistant-Add-on: Supervisor-Skript und Add-on-Beschreibung passen zum Programm."""
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ladestatistik import admin, cli

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "deploy" / "homeassistant-addon" / "ladestatistik"


def load_supervisor(tmp: str):
    """supervisor.py als Modul laden, mit Daten- und Konfigurationsordner unter ``tmp``."""
    env = {"ADDON_DATA": str(Path(tmp, "data")), "ADDON_CONFIG": str(Path(tmp, "config"))}
    with mock.patch.dict(os.environ, env):
        spec = importlib.util.spec_from_file_location("addon_supervisor", ADDON / "supervisor.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class FakeProc:
    def __init__(self, returncode=None):
        self.returncode = returncode

    def poll(self):
        return self.returncode


class SupervisorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sup = load_supervisor(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_service_is_a_command_the_program_knows(self):
        parser = cli.build_parser()
        self.assertEqual(set(self.sup.SERVICES), {"collect", "serve", "admin"})
        for name, args in self.sup.SERVICES.items():
            parsed = parser.parse_args(["-c", "config.toml", *args])
            self.assertEqual(parsed.cmd, name)

    def test_admin_listens_for_the_ingress_proxy_only(self):
        parsed = cli.build_parser().parse_args(["-c", "c", *self.sup.SERVICES["admin"]])
        self.assertEqual((parsed.host, parsed.port), ("0.0.0.0", 8100))
        self.assertEqual(parsed.allow, [admin.INGRESS_PROXY])

    def watch(self, procs, steps):
        """Lässt die Überwachung über ``steps`` (Zeitpunkte) laufen; gibt die Mocks zurück."""
        self.sup.procs.clear()
        self.sup.procs.update(procs)
        retry = {}
        with mock.patch.object(self.sup, "start_service") as one, \
                mock.patch.object(self.sup, "start_services") as all_, \
                mock.patch.object(self.sup, "stop_services") as stop, \
                mock.patch.object(self.sup, "log"), mock.patch.object(self.sup.time, "sleep"):
            for now in steps:
                self.sup.watch_services(now, retry)
        return one, all_, stop

    def test_admin_page_may_fail_without_stopping_the_recording(self):
        self.assertEqual(self.sup.OPTIONAL, {"admin"})
        procs = {"collect": FakeProc(), "serve": FakeProc(), "admin": FakeProc(2)}
        one, all_, stop = self.watch(procs, [1000.0, 1030.0])
        one.assert_not_called()                              # noch in der Wartezeit
        all_.assert_not_called()
        stop.assert_not_called()
        one, all_, stop = self.watch(procs, [1000.0, 1061.0])
        one.assert_called_once_with("admin")                 # nur dieser Dienst
        all_.assert_not_called()
        stop.assert_not_called()

    def test_a_dead_collector_restarts_everything(self):
        procs = {"collect": FakeProc(1), "serve": FakeProc(), "admin": FakeProc()}
        one, all_, stop = self.watch(procs, [1000.0])
        stop.assert_called_once()
        all_.assert_called_once()
        one.assert_not_called()

    def test_running_services_are_left_alone(self):
        procs = {"collect": FakeProc(), "serve": FakeProc(), "admin": FakeProc()}
        one, all_, stop = self.watch(procs, [1000.0, 2000.0])
        for m in (one, all_, stop):
            m.assert_not_called()

    def test_price_pages_are_not_fetched_again_after_every_restart(self):
        day = 24 * 3600
        self.assertEqual(self.sup.first_check_delay(float("inf")), 180)      # noch nie
        self.assertEqual(self.sup.first_check_delay(30 * 3600), 180)         # überfällig
        self.assertEqual(self.sup.first_check_delay(2 * 3600), day - 2 * 3600)
        self.assertEqual(self.sup.first_check_delay(day - 10), 180)

    @unittest.skipUnless(shutil.which("git"), "git wird für diesen Test benötigt")
    def test_changed_repository_option_reaches_an_existing_checkout(self):
        app = str(self.sup.APP)
        subprocess.run(["git", "init", "-q", app], check=True)
        subprocess.run(["git", "-C", app, "remote", "add", "origin", "https://example.org/alt.git"],
                       check=True)
        self.sup.opts["repository"] = "https://example.org/neu.git"
        with mock.patch.object(self.sup, "log"):
            self.sup.sync_remote()
            self.sup.sync_remote()                           # zweimal: bleibt, wie es ist
        self.assertEqual(self.sup.git("remote", "get-url", "origin"), "https://example.org/neu.git")

    def test_sync_remote_without_a_checkout_does_nothing(self):
        self.sup.sync_remote()
        self.assertFalse(self.sup.APP.exists())

    def test_snapshot_age_reads_the_newest_file(self):
        self.assertEqual(self.sup.snapshot_age(), float("inf"))
        folder = Path(self.tmp.name, "config", "data", "pricewatch")
        folder.mkdir(parents=True)
        (folder / "2026-11-29.json").write_text("{}")
        self.assertLess(self.sup.snapshot_age(), 60)


class AddonFilesTest(unittest.TestCase):
    def setUp(self):
        self.config = (ADDON / "config.yaml").read_text(encoding="utf-8")

    def value(self, key):
        m = re.search(rf"^{key}:\s*(.+?)\s*$", self.config, flags=re.M)
        return m.group(1).strip('"') if m else None

    def test_ingress_points_at_the_admin_page(self):
        self.assertEqual(self.value("ingress"), "true")
        self.assertEqual(self.value("ingress_port"), "8100")
        self.assertTrue(self.value("panel_title"))
        self.assertTrue(self.value("panel_icon").startswith("mdi:"))

    def test_only_the_read_only_web_root_is_published(self):
        ports = re.findall(r"^\s+(\d+)/tcp:\s*(\d+)\s*$", self.config, flags=re.M)
        self.assertEqual(ports, [("8099", "8099")])

    def test_version_follows_the_program(self):
        import ladestatistik
        self.assertEqual(self.value("version"), ladestatistik.__version__)

    def test_install_files_exist(self):
        for name in ("config.yaml", "build.yaml", "Dockerfile", "supervisor.py"):
            self.assertTrue((ADDON / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
