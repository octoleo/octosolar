"""Controller against a synthetic GX with real TLS, HTTP and MQTT traffic."""

from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gx_sim import PORTAL, start_peer
from octosolar.catalog import PROPERTIES
from octosolar.config import initialize, load, state_dir
from octosolar.control import Controller
from octosolar.files import exclusive
from octosolar.mqtt import Cerbo, CerboError


@unittest.skipUnless(importlib.util.find_spec("paho") and shutil.which("openssl"),
                     "needs python3-paho-mqtt and openssl")
class ControlIntegrationTests(unittest.TestCase):
    def test_ess_checks_setting_changes_and_override_release(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(home / "config"),
                                    XDG_CACHE_HOME=str(home / "cache"), XDG_STATE_HOME=str(home / "state")))
        server, cert = start_peer(self, home)
        values = {
            "grid_source": 1, "grid_setpoint_w": None, "hub4_mode": 1, "dynamic_ess_mode": 0,
            "scheduled_charge": 0, "load_shedding_active": 0, "force_charge": 0,
            "feed_in_override": 0, "discharge_override_w": -1, "battery_life_state": 2,
            "max_feed_in_power_w": 1000, "soc_percent": 97.4, "active_soc_limit_percent": 40,
            "minimum_soc_percent": 40, "saved_grid_setpoint_w": -100,
            "dc_feed_in_excess": 1, "ac_prevent_feedback": 0,
        }
        server.values = {PROPERTIES[k].path: v for k, v in values.items()}
        password = home / "gx-password"
        password.write_text("local + test")
        password.chmod(0o600)
        initialize().write_text(f"""
[cerbo]
host = "localhost"
portal_id = "{PORTAL}"
port = {server.server_port}
password_file = "{password}"
ca_file = "{cert}"
[control]
live = true
[limits]
grid_setpoint_w = [-500, 100]
minimum_soc_percent = [40, 60]
""")
        config = load()
        now = datetime.now(timezone.utc).isoformat()
        frame = {
            "schema_version": 1, "timestamp_utc": now, "errors": {},
            "solar": {
                "schema_version": 3, "timestamp_utc": now,
                "connection": {"connected": True, "portal_id": "another-gx"},
                "dashboard": {"ess": {"battery_life": {"minimum_soc_limit_percent": 40}}},
            },
            "weather": {
                "schema_version": 1, "timestamp_utc": now,
                "connection": {"connected": True, "stale": False,
                               "last_success_utc": now, "stale_after_seconds": 30},
                "dashboard": {"solar": {"radiation_w_m2": 700}},
            },
        }
        report = {"mode": "live", "errors": [], "writes": [], "proposals": [
            {"name": "grid_setpoint_w", "value": -350},
            {"name": "minimum_soc_percent", "value": 45},
        ]}
        grid = PROPERTIES["grid_setpoint_w"].path
        reserve = PROPERTIES["minimum_soc_percent"].path
        with exclusive(), Cerbo(**config.cerbo) as gx:
            controller = Controller(config, gx)
            with self.assertRaises(CerboError):
                controller.apply(frame, report)
            self.assertFalse(server.messages)
            frame["solar"]["connection"]["portal_id"] = PORTAL
            controller.apply(frame, report)
            self.assertEqual(server.values[grid], -350)
            self.assertEqual(server.values[reserve], 45)
            self.assertTrue(controller.marker.exists())

            idle = {"mode": "live", "errors": [], "writes": [], "proposals": []}
            controller.apply(frame, idle)
            self.assertIsNone(server.values[grid])
            self.assertFalse(controller.marker.exists())
            self.assertEqual(server.values[PROPERTIES["saved_grid_setpoint_w"].path], -100)

        writes = [(topic, json.loads(data)["value"]) for topic, data in server.messages
                  if topic.startswith("W/")]
        self.assertEqual(writes, [(f"W/{PORTAL}/{reserve}", 45.0),
                                  (f"W/{PORTAL}/{grid}", -350.0),
                                  (f"W/{PORTAL}/{grid}", None)])
        log = (state_dir() / "changes.jsonl").read_text()
        self.assertNotIn("local + test", log)
        self.assertEqual([json.loads(row)["event"] for row in log.splitlines()],
                         ["requested", "verified"] * 3)
