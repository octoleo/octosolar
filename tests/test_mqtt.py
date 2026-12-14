"""Exercise authenticated MQTT over TLS and WebSocket without touching a device."""

from contextlib import redirect_stderr
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from octosolar.mqtt import Cerbo, CerboError
from gx_sim import PORTAL, start_peer

SETPOINT = "hub4/0/Overrides/Setpoint"
DEPENDENCIES = importlib.util.find_spec("paho") and shutil.which("openssl")


@unittest.skipUnless(DEPENDENCIES, "needs python3-paho-mqtt and openssl")
class GXTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(self.home / "config"),
                                     XDG_CACHE_HOME=str(self.home / "cache")))
        self.enterContext(patch.object(sys.stdin, "isatty", return_value=False))
        self.server, self.ca = start_peer(self, self.home)
        self.server.values[SETPOINT] = None
        self.password = self.home / "gx-password"
        self.password.write_text("local + test\n")
        self.password.chmod(0o600)
        self.auth = self.home / "cache/octosolar/auth.json"

    def gx(self, **options):
        return Cerbo("localhost", PORTAL, port=self.server.server_port, timeout=1, **options)

    def test_request_write_readback_and_release(self):
        with self.gx(password_file=self.password, ca_file=self.ca) as gx:
            self.assertIsNone(gx.read(SETPOINT))
            self.assertEqual(gx.write(SETPOINT, -50.0), -50.0)
            self.assertIsNone(gx.write(SETPOINT, None))
            self.server.ignore_writes = True
            with self.assertRaisesRegex(CerboError, "mismatch"):
                gx.write(SETPOINT, -100)
        self.assertEqual([json.loads(p) for k, p in self.server.messages if k.startswith("W/")],
                         [{"value": -50.0}, {"value": None}, {"value": -100}])
        self.assertEqual(self.server.messages[0][0], f"R/{PORTAL}/keepalive")
        self.assertEqual(self.server.messages[-1], (f"R/{PORTAL}/{SETPOINT}", b""))
        self.assertEqual(set(self.server.subscriptions), {f"N/{PORTAL}/{SETPOINT}"})

    def test_delayed_write_and_catalog_boundaries(self):
        with self.gx(password_file=self.password, ca_file=self.ca) as gx:
            for path, value in (("system/0/Dc/Battery/Soc", 100),
                                ("settings/0/Settings/CGwacs/AcPowerSetPoint", 1),
                                ("settings/0/Settings/CGwacs/PreventFeedback", None),
                                ("settings/0/Settings/CGwacs/PreventFeedback", 2),
                                (SETPOINT, False)):
                with self.subTest(path=path, value=value), self.assertRaises(CerboError):
                    gx.write(path, value)
            self.server.delay_write = True
            self.assertEqual(gx.write(SETPOINT, -75), -75.0)
        writes = [payload for topic, payload in self.server.messages if topic.startswith("W/")]
        self.assertEqual(len(writes), 1)
        self.assertIsInstance(json.loads(writes[0])["value"], float)

    def test_disappearing_and_retained_topics_are_not_valid_nulls(self):
        with self.gx(password_file=self.password, ca_file=self.ca) as gx:
            with self.assertRaisesRegex(CerboError, "invalid GX reply"):
                gx.read("system/0/Removed")
            with self.assertRaises(CerboError):
                gx.read("system/+/Ac/Power")
            with self.assertRaises(CerboError):
                gx.write(SETPOINT, True)
            self.server.retained = True
            with self.assertRaisesRegex(CerboError, "timed out"):
                gx.read(SETPOINT)
        self.assertFalse(any(topic.startswith("W/") for topic, _ in self.server.messages))

    def test_login_refused_or_insecure_password_file(self):
        self.password.chmod(0o644)
        with self.assertRaisesRegex(CerboError, "chmod 600"):
            with self.gx(password_file=self.password, ca_file=self.ca):
                self.fail("accepted readable password")
        self.assertEqual(self.server.posts, 0)
        self.password.chmod(0o600)
        self.password.write_text("wrong_password")
        with self.assertRaisesRegex(CerboError, "login failed") as err:
            with self.gx(password_file=self.password, ca_file=self.ca):
                self.fail("login accepted")
        self.assertNotIn("wrong_password", str(err.exception))
        self.assertFalse(self.auth.exists())

    def test_refused_subscription(self):
        self.server.deny = True
        with self.gx(password_file=self.password, ca_file=self.ca) as gx:
            with self.assertRaisesRegex(CerboError, "subscription refused"):
                gx.read(SETPOINT)

    def test_first_use_pin_and_private_session_reuse(self):
        # No unattended enrollment, even with a ready password file.
        with self.assertRaises(CerboError):
            with self.gx(password_file=self.password):
                self.fail("accepted unverified certificate")
        self.assertEqual(self.server.posts, 0)
        with patch.object(sys.stdin, "isatty", return_value=True), redirect_stderr(io.StringIO()), \
                patch.object(sys.stdin, "readline", return_value="yes\n"), \
                patch("getpass.getpass", return_value="local + test") as password:
            with self.gx() as gx:
                self.assertIsNone(gx.read(SETPOINT))
        password.assert_called_once()
        self.assertEqual(self.auth.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("local + test", self.auth.read_text())
        with self.gx() as gx:
            self.assertIsNone(gx.read(SETPOINT))
        self.assertEqual(self.server.posts, 1)

        pin = next((self.home / "config/octosolar/trusted-certificates").glob("*.sha256"))
        pin.write_text("0" * 64 + "\n")
        for options in ({}, {"trust_new_certificate": True}):
            with self.assertRaises(CerboError):
                with self.gx(password_file=self.password, **options):
                    self.fail("accepted a changed fingerprint without interactive approval")
        self.assertEqual(self.server.posts, 1)
        with patch.object(sys.stdin, "isatty", return_value=True), redirect_stderr(io.StringIO()), \
                patch.object(sys.stdin, "readline", return_value="yes\n"):
            with self.gx(trust_new_certificate=True, password_file=self.password):
                pass
        self.assertEqual(self.server.posts, 2)
        with self.gx(reset_auth=True, password_file=self.password):
            pass
        self.assertEqual(self.server.posts, 3)

    def test_missing_guard_topic_still_allows_override_cleanup(self):
        with self.gx(password_file=self.password, ca_file=self.ca) as gx:
            self.assertEqual(gx.write(SETPOINT, -50), -50)
            with self.assertRaisesRegex(CerboError, "timed out"):
                gx.read("system/0/LoadShedding/Active")
            self.assertEqual(gx.read(SETPOINT), -50)
            self.assertIsNone(gx.write(SETPOINT, None))
