"""Exercise the same isolated worker used by dry runs and live operation."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import textwrap
import unittest
from unittest.mock import patch

from octosolar import rules


class RulesTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.directory / "day-1.py"
        self.frame = {
            "timestamp_utc": "2026-12-14T07:04:01Z",
            "solar": {"dashboard": {"battery": {"soc_percent": 98.3}}},
            "weather": {"sensors": {"ch_soil": [{"humidity": 0}]}, "temperature": None},
            "current": {"minimum_soc_percent": 30},
        }

    def write(self, code):
        self.path.write_text(textwrap.dedent(code), encoding="utf-8")

    def test_enabling_binds_approval_to_specific_bytes(self):
        self.write("def evaluate(solar, weather, cerbo): pass")
        self.assertEqual(rules.discover(self.directory, enabled_only=False), [self.path])
        self.assertEqual(rules.discover(self.directory), [])
        rules.set_enabled(self.directory, "day-1", True)
        self.assertEqual(rules.discover(self.directory), [self.path])
        self.assertEqual((self.directory / ".enabled/day-1").stat().st_mode & 0o777, 0o600)
        self.assertFalse(rules.evaluate(self.path, [self.frame], require_enabled=True)[0]["error"])
        self.write("def evaluate(solar, weather, cerbo): cerbo.note('new')")
        self.assertFalse(rules.is_enabled(self.path))
        with self.assertRaises(ValueError):
            rules.evaluate(self.path, [self.frame], require_enabled=True)
        self.assertEqual(rules.evaluate(self.path, [self.frame])[0]["notes"], ["new"])
        rules.set_enabled(self.directory, self.path.stem, True)
        rules.set_enabled(self.directory, self.path.stem, False)
        self.assertFalse(rules.is_enabled(self.path))

    def test_replay_uses_recorded_clock_and_fresh_rule_state(self):
        self.write("""
            import math
            from datetime import timedelta
            history = []
            def evaluate(solar, weather, cerbo):
                history.append(cerbo.now)
                cerbo.note(str(len(history)))
                if weather.get("temperature") is None and weather.get("absent") is None:
                    cerbo.note((cerbo.now + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S %Z"))
                if weather.sensors["ch_soil"][0].humidity == 0:
                    soc = math.floor(solar.dashboard.battery.soc_percent)
                    cerbo.propose("minimum_soc_percent", cerbo.current("minimum_soc_percent"), "keep")
                    cerbo.propose("grid_setpoint_w", 100 - soc)
        """)
        values = rules.evaluate(self.path, [self.frame] * 65)
        self.assertEqual(len(values), 65)
        for value in values:
            self.assertIsNone(value["error"])
            self.assertEqual(value["notes"], ["1", "2026-12-14 09:04:01 UTC"])
            self.assertEqual(value["inputs"]["solar.dashboard.battery.soc_percent"], 98.3)
            self.assertEqual(value["inputs"]["weather.sensors.ch_soil[0].humidity"], 0)
            self.assertEqual(value["inputs"]["cerbo.current.minimum_soc_percent"], 30)
            self.assertEqual(value["proposals"], [
                {"name": "minimum_soc_percent", "value": 30, "reason": "keep"},
                {"name": "grid_setpoint_w", "value": 2, "reason": ""},
            ])

    def test_missing_field_cancels_all_proposals_for_the_sample(self):
        self.write("""
            def evaluate(solar, weather, cerbo):
                cerbo.propose("minimum_soc_percent", 30)
                cerbo.note(str(solar.dashboard.battery.mistyped))
        """)
        result = rules.evaluate(self.path, [self.frame])[0]
        self.assertIn("solar.dashboard.battery.mistyped", result["error"])
        self.assertEqual(result["proposals"], [])

    def test_validate_and_enable_decline_invalid_rules(self):
        for code in (
            "def evaluate(solar, weather, cerbo):",
            "def evaluate(solar, weather): pass",
            "async def evaluate(solar, weather, cerbo): pass",
            "def evaluate(solar, weather, cerbo): yield 10",
            "import socket\ndef evaluate(solar, weather, cerbo): pass",
        ):
            self.write(code)
            with self.subTest(code=code), self.assertRaises(ValueError):
                rules.set_enabled(self.directory, self.path.stem, True)
            self.assertFalse(rules.is_enabled(self.path))
        with self.assertRaises(ValueError):
            rules.set_enabled(self.directory, "../day-1", True)
        self.path.unlink()
        self.path.symlink_to(self.directory / "other.py")
        with self.assertRaises(ValueError):
            rules.validate(self.path)

    def test_kernel_isolation_denies_file_and_socket_access(self):
        # Probe the kernel policy directly without relying on restricted builtins.
        worker = Path(rules.__file__).resolve().with_name("worker.py")
        script = textwrap.dedent("""
            import errno, runpy, socket, sys
            runpy.run_path(sys.argv[1])["isolate"]()
            for operation in (lambda: open("/dev/null", "rb"), socket.socket):
                try:
                    operation()
                except PermissionError as exc:
                    assert exc.errno == errno.EPERM
                else:
                    raise AssertionError("worker has unexpected system access")
        """)
        subprocess.run([sys.executable, "-I", "-S", "-c", script, str(worker)], timeout=5, check=True)

    def test_broken_worker_output_cannot_pass_as_a_proposal(self):
        self.write("def evaluate(solar, weather, cerbo): pass")
        def fake_worker(*args, stdout, **kwargs):
            stdout.write(b'[{"inputs":{},"proposals":[{"name":"x","value":1e500,"reason":""}],'
                         b'"notes":[],"error":null}]')
            return subprocess.CompletedProcess(args, 0)
        with patch("subprocess.run", side_effect=fake_worker), self.assertRaises(ValueError):
            rules.evaluate(self.path, [self.frame])
