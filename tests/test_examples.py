"""Replay the bundled examples with no local settings or Cerbo access."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from octosolar import config, engine, recording

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ExampleTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            f"XDG_{key}_HOME": str(tmp / key) for key in ("CONFIG", "CACHE", "STATE")
        }))
        self.frames = list(recording.replay(EXAMPLES / "day.jsonl"))

    def replay(self, *names):
        paths = [EXAMPLES / f"{name}.py" for name in names]
        reports = engine.plan(config.load(), paths, self.frames, "replay")
        for report in reports:
            self.assertFalse(report["errors"], report)
            self.assertFalse(report["writes"])
        return reports

    def test_combined_and_native_proposals(self):
        reports = self.replay("weather_reserve", "native_surplus")
        proposals = {
            r["timestamp_utc"][11:16]: {p["name"]: (p["previous"], p["value"])
                                      for p in r["proposals"]}
            for r in reports if r["proposals"]
        }
        self.assertEqual(len(reports), 8)
        self.assertEqual(proposals, {
            "11:00": {"minimum_soc_percent": (30, 40)},
            "15:00": {"dc_feed_in_excess": (1, 0), "ac_prevent_feedback": (0, 1)},
        })
        self.assertTrue(all(p["persistent"] for r in reports for p in r["proposals"]))

    def test_weather_only_distinguishes_missing_and_night(self):
        reports = self.replay("weather_signal")
        self.assertFalse(any(r["proposals"] for r in reports))
        notes = {r["timestamp_utc"][11:16]: r["rules"]["weather_signal"]["notes"] for r in reports}
        self.assertEqual(notes["12:00"], ["No irradiance measurement"])
        self.assertEqual(notes["20:00"], ["Measured zero irradiance"])

    def test_reserve_is_never_lowered_and_unknown_switches_block_the_pair(self):
        for frame in self.frames:
            ess = frame["solar"]["dashboard"]["ess"]
            ess["battery_life"]["minimum_soc_limit_percent"] = 50
            ess["prevent_feedback"] = None
        self.assertFalse(any(r["proposals"] for r in self.replay("weather_reserve", "native_surplus")))
