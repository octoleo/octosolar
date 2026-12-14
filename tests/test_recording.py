"""Exercise recordings against temporary monitor files and a fixed replay clock."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from octosolar.recording import append, capture, daily, issues, redact, replay


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.solar, self.weather = self.directory / "gx.json", self.directory / "ecowitt.json"
        self.now = datetime(2026, 11, 30, 23, 59, 55, tzinfo=timezone.utc)
        stamp = self.now.isoformat()
        self.solar.write_text(json.dumps({
            "schema_version": 3, "timestamp_utc": stamp,
            "connection": {"connected": True, "portal_id": "private"},
            "dashboard": {
                "power_flow": {"grid_power_w": -250},
                "ess": {"ac_power_setpoint_w": -100, "battery_life": {"minimum_soc_limit_percent": 32}},
                "battery": {"soc_percent": 99, "name": "private", "private": 123},
            },
        }))
        self.weather.write_text(json.dumps({
            "schema_version": 1, "timestamp_utc": stamp, "sensors": {"private": []},
            "connection": {"connected": True, "host": "private", "stale": False,
                           "last_success_utc": stamp, "stale_after_seconds": 30},
            "dashboard": {"solar": {"radiation_w_m2": 0, "uv_index": None}},
        }))

    def frame(self, seconds=0):
        return capture(self.solar, self.weather, self.now + timedelta(seconds=seconds))

    def test_roundtrip_and_historical_freshness(self):
        path = self.directory / "monday.jsonl"
        original = [self.frame(s) for s in (0, 15, 30)]
        for row in original:
            append(path, row)
        rows = list(replay(path))
        self.assertEqual(rows, original)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(issues(rows[0]))
        self.assertEqual(set(issues(rows[1])), {"solar"})
        self.assertEqual(set(issues(rows[2], weather_max_age=120)), {"solar", "weather"})

    def test_outages_survive_replay(self):
        self.weather.unlink()
        good = self.frame()
        self.assertEqual(set(issues(good)), {"weather"})
        self.assertEqual(good["solar"]["dashboard"]["power_flow"]["grid_power_w"], -250)
        self.solar.write_text('{"value":NaN}')
        failed = self.frame()
        path = self.directory / "failed.jsonl"
        append(path, failed)
        self.assertEqual(set(issues(next(replay(path)))), {"solar", "weather"})

    def test_disconnection_invalid_schema_and_old_weather(self):
        self.assertEqual(set(issues(self.frame(-10))), {"solar", "weather"})
        row = self.frame()
        row["solar"]["connection"]["connected"] = False
        row["weather"]["connection"]["stale"] = True
        self.assertEqual(set(issues(row)), {"solar", "weather"})
        row = self.frame()
        row["solar"]["schema_version"] = 99
        row["weather"]["connection"]["last_success_utc"] = (self.now - timedelta(minutes=2)).isoformat()
        self.assertEqual(set(issues(row)), {"solar", "weather"})

    def test_midnight_retention_protects_manual_and_unrelated_files(self):
        folder = self.directory / "daily"
        first = daily(folder, self.frame(), 2)
        self.assertEqual(first.name, "octosolar-2026-11-30.jsonl")
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(ValueError):
            append(first, self.frame())
        manual = folder / "octosolar-2025-01-01.jsonl"
        append(manual, self.frame())
        link = folder / "octosolar-2025-01-02.jsonl"
        link.symlink_to(first)
        second = daily(folder, self.frame(10), 2)
        self.assertTrue(first.exists())
        self.assertNotEqual(first, second)
        daily(folder, self.frame(20), 2)
        self.assertEqual(list(replay(second)), [self.frame(10), self.frame(20)])
        daily(folder, self.frame(86410), 2)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists() and manual.exists() and link.is_symlink())
        with self.assertRaises(ValueError):
            daily(folder, self.frame(), 0)

    def test_interrupted_final_write_and_invalid_interior_row(self):
        path = self.directory / "interrupted.jsonl"
        append(path, self.frame())
        with path.open("ab") as stream:
            stream.write(b'{"solar":')
        with self.assertWarns(UserWarning):
            self.assertEqual(list(replay(path)), [self.frame()])
        with self.assertWarns(UserWarning):
            append(path, self.frame(10))
        self.assertEqual(list(replay(path)), [self.frame(), self.frame(10)])
        with path.open("ab") as stream:
            stream.write(b'invalid\n{}\n')
        with self.assertRaisesRegex(ValueError, "jsonl:3:"):
            list(replay(path))

    def test_share_keeps_measurements_and_filters_names_as_well_as_values(self):
        original = self.frame()
        shared = redact(original)
        self.assertNotIn("private", json.dumps(shared))
        self.assertIn("private", json.dumps(original))
        self.assertFalse(issues(shared))
        self.assertEqual(shared["weather"]["dashboard"]["solar"], {"radiation_w_m2": 0, "uv_index": None})
        self.assertEqual(shared["solar"]["dashboard"]["ess"], original["solar"]["dashboard"]["ess"])
