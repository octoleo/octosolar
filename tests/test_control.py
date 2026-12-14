"""Exercise the real dispatcher, state files and audit with an in-memory GX."""

from dataclasses import replace
from datetime import timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from octosolar import catalog, config, files
from octosolar.control import Controller
from octosolar.mqtt import CerboError


GRID = "grid_setpoint_w"
RESERVE = "minimum_soc_percent"


class Gateway:
    def __init__(self):
        self.values = {
            GRID: None, RESERVE: 30, "dc_feed_in_excess": 0, "ac_prevent_feedback": 1,
            "grid_source": 1, "hub4_mode": 1, "dynamic_ess_mode": 0, "scheduled_charge": 0,
            "load_shedding_active": 0, "force_charge": 0, "feed_in_override": 0,
            "discharge_override_w": -1, "battery_life_state": 10, "max_feed_in_power_w": 500,
            "soc_percent": 95, "active_soc_limit_percent": 35,
        }
        self.names = {prop.path: key for key, prop in catalog.PROPERTIES.items()}
        self.writes = []
        self.reject = None

    def read(self, path):
        return self.values[self.names[path]]

    def write(self, path, value):
        name = self.names[path]
        self.writes.append((name, value))
        if self.reject == name:
            raise CerboError("GX readback unavailable")
        self.values[name] = value
        return value


def proposals(**targets):
    return {"mode": "live", "errors": [], "writes": [],
            "proposals": [dict(name=key, value=value) for key, value in targets.items()]}


class ControlTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(root / "cfg"),
                                    XDG_STATE_HOME=str(root / "state"), XDG_CACHE_HOME=str(root / "cache")))
        path = config.initialize("cerbo.local", "demo")
        path.write_text("""[cerbo]
host = "cerbo.local"
portal_id = "demo"
[control]
live = true
[limits]
grid_setpoint_w = [-750, 250]
minimum_soc_percent = [30, 70]
dc_feed_in_excess = [0, 1]
""")
        self.enterContext(files.exclusive())
        self.config = config.load()
        self.gx = Gateway()
        self.controller = Controller(self.config, self.gx)
        stamp = files.now().isoformat()
        self.frame = {
            "schema_version": 1, "timestamp_utc": stamp, "errors": {},
            "solar": {"schema_version": 3, "timestamp_utc": stamp,
                      "connection": {"connected": True, "portal_id": "demo"},
                      "dashboard": {"ess": {"battery_life": {"minimum_soc_limit_percent": 30},
                                            "overvoltage_feed_in": 0, "prevent_feedback": 1}}},
            "weather": {"schema_version": 1, "timestamp_utc": stamp,
                        "connection": {"connected": True, "stale": False,
                                       "last_success_utc": stamp, "stale_after_seconds": 30},
                        "dashboard": {"solar": {"radiation_w_m2": 860}}},
        }

    def test_no_dispatch_from_replay_dry_runs_or_unapproved_targets(self):
        reports = [dict(proposals(grid_setpoint_w=-100), mode=m) for m in ("replay", "dry-run")]
        reports.extend([proposals(minimum_soc_percent=45, ac_prevent_feedback=0),
                        proposals(minimum_soc_percent=45, grid_setpoint_w=-751)])
        for report in reports:
            with self.subTest(report=report), self.assertRaises(CerboError):
                self.controller.apply(self.frame, report)
        self.assertEqual(self.gx.writes, [])

    def test_wrong_portal_and_expired_inputs_stop_dispatch(self):
        connection = self.frame["solar"]["connection"]
        with patch.dict(connection, portal_id="different"), self.assertRaises(CerboError):
            self.controller.apply(self.frame, proposals(minimum_soc_percent=40))
        expired = (files.now() - timedelta(minutes=1)).isoformat()
        for section in ("solar", "weather"):
            with self.subTest(section=section), patch.dict(self.frame[section], timestamp_utc=expired):
                with self.assertRaises(CerboError):
                    self.controller.apply(self.frame, proposals(grid_setpoint_w=-100))
        self.assertEqual(self.gx.writes, [])

    def test_reject_entire_group_if_a_guard_or_input_changes(self):
        for key, value in (
            ("grid_source", 2), ("hub4_mode", 3), ("dynamic_ess_mode", 1),
            ("scheduled_charge", 1), ("load_shedding_active", 1),
            ("force_charge", 1), ("feed_in_override", 2), ("discharge_override_w", 500),
            ("battery_life_state", 5), ("max_feed_in_power_w", 99), ("soc_percent", 41),
            ("active_soc_limit_percent", 99), ("active_soc_limit_percent", None),
            (GRID, 0), (RESERVE, 32),
        ):
            with self.subTest(key=key, value=value), patch.dict(self.gx.values, {key: value}):
                with self.assertRaises(CerboError):
                    self.controller.apply(self.frame, proposals(grid_setpoint_w=-100, minimum_soc_percent=41))
        self.assertEqual(self.gx.writes, [])

    def test_settings_before_override_then_skip_unchanged_values(self):
        plan = proposals(grid_setpoint_w=-100, minimum_soc_percent=40)
        self.controller.apply(self.frame, plan)
        self.assertEqual(self.gx.writes, [(RESERVE, 40.0), (GRID, -100.0)])
        self.assertEqual([w["name"] for w in plan["writes"]], [RESERVE, GRID])
        self.frame["solar"]["dashboard"]["ess"]["battery_life"]["minimum_soc_limit_percent"] = 40
        again = proposals(grid_setpoint_w=-100, minimum_soc_percent=40)
        self.controller.apply(self.frame, again)
        self.assertEqual(again["writes"], [])
        self.assertEqual(len(self.gx.writes), 2)
        self.controller.apply(self.frame, proposals())
        self.assertEqual(self.gx.writes[-1], (GRID, None))
        self.assertEqual(self.gx.values[RESERVE], 40)
        self.assertFalse(self.controller.marker.exists())

    def test_partial_failure_is_audited_without_attempting_the_grid_target(self):
        self.gx.reject = "dc_feed_in_excess"
        report = proposals(grid_setpoint_w=-100, minimum_soc_percent=40, dc_feed_in_excess=1)
        with self.assertRaises(CerboError):
            self.controller.apply(self.frame, report)
        self.assertEqual(self.gx.writes, [(RESERVE, 40), ("dc_feed_in_excess", 1)])
        self.assertEqual([w["name"] for w in report["writes"]], [RESERVE])
        audit = config.state_dir() / "changes.jsonl"
        events = [json.loads(line)["event"] for line in audit.read_text().splitlines()]
        self.assertEqual(events, ["requested", "verified", "requested", "unconfirmed"])

    def test_blocked_cycle_releases_matching_override_only(self):
        self.controller.apply(self.frame, proposals(grid_setpoint_w=0))
        self.frame["weather"]["connection"]["stale"] = True
        self.controller.apply(self.frame, dict(proposals(), errors=["weather stale"]))
        self.assertEqual(self.gx.writes, [(GRID, 0), (GRID, None)])
        self.assertFalse(self.controller.marker.exists())

    def test_recovery_checks_identity_and_ownership(self):
        self.controller.apply(self.frame, proposals(grid_setpoint_w=-150))
        other = replace(self.config, cerbo=dict(self.config.cerbo, port=8443))
        with self.assertRaises(CerboError):
            Controller(other, self.gx).recover()
        self.assertTrue(self.controller.marker.exists())
        self.gx.values[GRID] = -125
        with self.assertRaises(CerboError):
            Controller(self.config, self.gx).recover()
        self.assertEqual(self.gx.writes, [(GRID, -150)])
        self.assertEqual(self.gx.values[GRID], -125)

    def test_recovery_clears_the_owned_value_after_restart(self):
        self.controller.apply(self.frame, proposals(grid_setpoint_w=-150))
        Controller(self.config, self.gx).recover()
        self.assertEqual(self.gx.writes, [(GRID, -150), (GRID, None)])
        self.assertFalse(self.controller.marker.exists())

    def test_failed_update_can_release_the_previous_verified_override(self):
        self.controller.apply(self.frame, proposals(grid_setpoint_w=-100))
        self.gx.reject = GRID
        with self.assertRaises(CerboError):
            self.controller.apply(self.frame, proposals(grid_setpoint_w=-200))
        self.assertEqual(self.gx.values[GRID], -100)
        self.gx.reject = None
        self.controller.release()
        self.assertEqual(self.gx.writes, [(GRID, -100), (GRID, -200), (GRID, None)])
        self.assertFalse(self.controller.marker.exists())

    def test_recovery_after_failed_update_can_release_the_previous_override(self):
        self.controller.apply(self.frame, proposals(grid_setpoint_w=-100))
        self.gx.reject = GRID
        with self.assertRaises(CerboError):
            self.controller.apply(self.frame, proposals(grid_setpoint_w=-200))
        self.gx.reject = None
        Controller(self.config, self.gx).recover()
        self.assertIsNone(self.gx.values[GRID])
        self.assertFalse(self.controller.marker.exists())

    def test_verified_update_forgets_prior_value_on_manual_takeover(self):
        self.controller.apply(self.frame, proposals(grid_setpoint_w=-100))
        self.controller.apply(self.frame, proposals(grid_setpoint_w=-200))
        self.gx.values[GRID] = -100
        with self.assertRaises(CerboError):
            Controller(self.config, self.gx).recover()
        self.assertEqual(self.gx.writes, [(GRID, -100), (GRID, -200)])
        self.assertEqual(self.gx.values[GRID], -100)

    def test_config_changes_disarm_the_running_controller(self):
        path = config.config_dir() / "config.toml"
        path.write_text(path.read_text().replace("live = true", "live = false"))
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            self.controller.apply(self.frame, proposals(grid_setpoint_w=-100))
        self.assertFalse(self.gx.writes)

    def test_log_failure_prevents_new_changes_but_never_prevents_release(self):
        self.controller.apply(self.frame, proposals(grid_setpoint_w=-100))
        with patch("octosolar.control.audit", side_effect=OSError("no space")), patch("sys.stderr"):
            self.controller.release()
            with self.assertRaises(OSError):
                self.controller.apply(self.frame, proposals(minimum_soc_percent=50))
        self.assertEqual(self.gx.writes, [(GRID, -100), (GRID, None)])
        self.assertFalse(self.controller.marker.exists())
