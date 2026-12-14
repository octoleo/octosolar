"""Exercise real rules and CLI files without permissions to contact a GX."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from octosolar import config, files
from octosolar.__main__ import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class CommandTests(unittest.TestCase):
    def setUp(self):
        root = self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {f"XDG_{k}_HOME": str(root / k)
                                                 for k in ("CONFIG", "CACHE", "STATE")}))
        self.enterContext(patch("octosolar.runtime.Cerbo", side_effect=AssertionError("unexpected live access")))
        self.call("init")
        self.cfg = config.config_dir() / "config.toml"
        self.directory = self.cfg.parent / "rules"
        frame = json.loads((EXAMPLES / "day.jsonl").read_text().splitlines()[0])
        stamp = files.now().isoformat()
        for key, path in (("solar", config.load().solar), ("weather", config.load().weather)):
            snapshot = frame[key]
            snapshot["timestamp_utc"] = stamp
            snapshot["connection"]["last_success_utc"] = stamp
            snapshot["connection"]["portal_id"] = "private-id"
            files.save(path, snapshot)

    def call(self, *args, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(arg) for arg in args])
        self.assertEqual(code, expected, (out.getvalue(), err.getvalue()))
        return out.getvalue()

    def install(self, name, target):
        path = self.directory / f"{name}.py"
        path.write_text("def evaluate(solar, weather, cerbo):\n"
                        f"    cerbo.propose('minimum_soc_percent', {target}, 'test')\n")
        self.call("rule", "enable", name)
        return path

    def test_controller_exploration_and_defaults(self):
        self.assertEqual(self.cfg.stat().st_mode & 0o777, 0o600)
        self.call("init", expected=1)
        self.assertEqual(config.load().interval, 10)
        self.assertEqual(config.load().retention_days, 30)
        for key, field in (("solar", "solar.dashboard.battery.soc_percent"),
                           ("weather", "weather.dashboard.solar.radiation_w_m2"),
                           ("cerbo", "grid_setpoint_w")):
            self.assertIn(field, json.loads(self.call("inspect", key, "--json"))["fields"])
        self.call("run", "--live", expected=2)
        self.call("run", "--live", "--once", expected=2)
        self.call("run", "--live", "--rule", "other", expected=2)
        self.call("validate", "--rule", "../escape", expected=2)

    def test_proposals_collide_or_coalesce_before_any_control(self):
        self.install("one", 35)
        self.install("two", 35)
        result = json.loads(self.call("run", "--once", "--json"))
        self.assertEqual(result["proposals"][0]["rules"], ["one", "two"])
        self.assertEqual(len(result["proposals"]), 1)
        self.install("two", 36)
        result = json.loads(self.call("run", "--once", "--json", expected=1))
        self.assertEqual(result["status"], "blocked")
        self.assertIn("conflict", result["errors"][0])
        self.assertFalse(result["writes"])
        self.call("rule", "disable", "two")
        self.cfg.write_text(self.cfg.read_text() + "\nminimum_soc_percent = [40, 80]\n")
        result = json.loads(self.call("run", "--once", "--json", expected=1))
        self.assertIn("outside site limits", result["errors"][0])

    def test_daily_capture_replay_and_review_never_connect(self):
        self.install("reserve", 45)
        self.call("run", "--once", "--json")
        source, = config.load().directory.glob("*.jsonl")
        before = source.read_bytes()
        self.assertIn(b"private-id", before)
        config.load().solar.unlink()
        config.load().weather.unlink()
        output = self.root / "review.jsonl"
        self.call("share", source, "--output", output)
        self.call("share", source, "--output", output, expected=1)
        self.assertNotIn("private-id", output.read_text())
        self.assertEqual(before, source.read_bytes())
        replay = json.loads(self.call("replay", output, "--json"))
        self.assertEqual(replay["mode"], "replay")
        self.assertEqual(replay["proposals"][0]["value"], 45)
        self.assertFalse(replay["writes"])
        counts = json.loads(self.call("replay", output, "--summary", "--json"))
        self.assertEqual(counts["status"], {"proposed": 1})

    def test_isolated_preview_during_service_leaves_daily_files_untouched(self):
        self.install("reserve", 40)
        self.call("rule", "disable", "reserve")
        with files.exclusive():
            preview = self.call("run", "--once", "--rule", "reserve", "--json")
            self.assertEqual(json.loads(preview)["mode"], "dry-run")
            self.assertFalse(config.load().directory.exists())
            self.assertFalse((config.state_dir() / "status.json").exists())

    def test_manual_record_does_not_overwrite_or_enable_auto_collection(self):
        self.cfg.write_text("[recording]\nenabled=false\n")
        target = self.root / "manual.jsonl"
        self.call("record", "--duration", "1s", "--output", target)
        self.assertEqual(len(target.read_text().splitlines()), 1)
        self.call("record", "--duration", "1s", "--output", target, expected=1)
        self.call("run", "--once")
        self.assertFalse(config.load().directory.exists())
