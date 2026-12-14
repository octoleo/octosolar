"""The offline inputs and live writes must describe the same GX property."""

import unittest

from octosolar.catalog import PROPERTIES, current, validate, wire_value


class CatalogTests(unittest.TestCase):
    def test_saved_target_and_effective_reserve_are_separate(self):
        dashboard = {
            "ess": {"ac_power_setpoint_w": -100,
                    "battery_life": {"state_code": 10, "minimum_soc_limit_percent": 30,
                                     "soc_limit_percent": 60}},
            "hub4": {"overrides": {"setpoint_w": 0}},
            "battery": {"soc_percent": 98.5},
            "system": {"active_source_code": 1},
        }
        values = current({"dashboard": dashboard})
        self.assertEqual(values["grid_setpoint_w"], 0)
        self.assertEqual(values["saved_grid_setpoint_w"], -100)
        self.assertEqual(values["minimum_soc_percent"], 30)
        self.assertEqual(values["battery_life_state"], 10)
        self.assertEqual(values["soc_percent"], 98.5)
        self.assertEqual(values["grid_source"], 1)
        self.assertIsNone(values["active_soc_limit_percent"])
        self.assertIsNone(values["dynamic_ess_mode"])
        self.assertEqual(PROPERTIES["grid_setpoint_w"].path, "hub4/0/Overrides/Setpoint")
        self.assertFalse(PROPERTIES["grid_setpoint_w"].persistent)
        self.assertIs(type(wire_value("grid_setpoint_w", -150)), float)
        self.assertIs(type(wire_value("minimum_soc_percent", 30.0)), float)
        del dashboard["hub4"]
        self.assertIsNone(current({"dashboard": dashboard})["grid_setpoint_w"])

    def test_native_feed_in_flags_retain_their_polarity(self):
        observed = current({"dashboard": {"ess": {"prevent_feedback": 0,
                                                   "overvoltage_feed_in": 1}}})
        for name, path, allowed in (("ac_prevent_feedback", "PreventFeedback", 0),
                                    ("dc_feed_in_excess", "OvervoltageFeedIn", 1)):
            with self.subTest(name=name):
                self.assertEqual(observed[name], allowed)
                self.assertEqual(PROPERTIES[name].path, "settings/0/Settings/CGwacs/" + path)
                self.assertTrue(PROPERTIES[name].persistent)
                self.assertIs(type(wire_value(name, allowed)), int)
                self.assertEqual(wire_value(name, allowed), allowed)

    def test_invalid_proposals_never_reach_the_wire(self):
        for name, value in (
            ("minimum_soc_percent", True), ("minimum_soc_percent", 101),
            ("minimum_soc_percent", -1), ("minimum_soc_percent", 30.5),
            ("grid_setpoint_w", None), ("grid_setpoint_w", "0"),
            ("grid_setpoint_w", float("inf")), ("grid_setpoint_w", float("nan")),
            ("grid_setpoint_w", 2**31), ("grid_setpoint_w", -(2**31) - 1),
            ("ac_prevent_feedback", 1.0), ("dc_feed_in_excess", 2),
            ("settings/0/Settings/CGwacs/Hub4Mode", 3),
        ):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                wire_value(name, value)
        for name, prop in PROPERTIES.items():
            if not prop.writable:
                with self.subTest(name=name), self.assertRaises(ValueError):
                    validate(name, 1)

    def test_unknown_input_stays_unknown(self):
        observations = current({"dashboard": {
            "battery": None,
            "ess": {"battery_life": [], "prevent_feedback": False,
                    "overvoltage_feed_in": "1", "ac_power_setpoint_w": float("nan")},
        }})
        self.assertTrue(all(value is None for value in observations.values()))
