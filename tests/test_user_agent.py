import tempfile
import unittest
from pathlib import Path

import ladestatistik
from ladestatistik import config


class UserAgentTest(unittest.TestCase):
    def tearDown(self):
        ladestatistik.set_contact("")

    def test_default_names_only_the_program(self):
        ua = ladestatistik.user_agent()
        self.assertTrue(ua.startswith("ladestatistik/"))
        for wort in ("github", "http", "@", "muttenz"):
            self.assertNotIn(wort, ua.lower())

    def test_contact_is_opt_in_through_the_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "config.toml")
            p.write_text('[collector]\nuser_agent_contact = "https://example.org/projekt"\n',
                         encoding="utf-8")
            config.load(p)
            self.assertIn("(+https://example.org/projekt)", ladestatistik.user_agent())
            p.write_text("[collector]\n", encoding="utf-8")
            config.load(p)
            self.assertNotIn("example.org", ladestatistik.user_agent())

    def test_contact_cannot_inject_header_lines(self):
        ladestatistik.set_contact("https://example.org/\r\nX-Evil: 1")
        self.assertNotIn("\n", ladestatistik.user_agent())
        self.assertNotIn("\r", ladestatistik.user_agent())


if __name__ == "__main__":
    unittest.main()
