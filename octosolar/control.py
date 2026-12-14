"""The only path from proposals to authorized, verified ESS changes."""

import json
import sys

from . import catalog, recording
from .config import state_dir
from .files import audit, now, save
from .mqtt import CerboError


GRID = "grid_setpoint_w"


class GuardError(CerboError):
    """A normal reason to abstain, e.g. a scheduled charge window."""


def _require(condition, message):
    if not condition:
        raise GuardError(message)


def _read(gx, name):
    value = gx.read(catalog.PROPERTIES[name].path)
    if value is None and name == GRID:
        return None
    _require(type(value) in (float, int), f"{name}: missing or invalid GX value")
    return value


def _verify_inputs(config, frame):
    problems = recording.issues(dict(frame, timestamp_utc=now().isoformat()),
                                config.solar_max_age, config.weather_max_age)
    _require(not problems, f"monitor data no longer current: {problems}")
    source = frame["solar"]["connection"]
    _require(source.get("portal_id") == config.cerbo["portal_id"],
             "OctoViCon and the configured GX have different portal IDs")


def _native_checks(gx, targets):
    """Leave scheduling, BatteryLife and fast power regulation with native ESS."""
    for name, allowed in (
        ("grid_source", (1,)), ("hub4_mode", (1, 2)), ("dynamic_ess_mode", (0,)),
        ("scheduled_charge", (0,)), ("load_shedding_active", (0,)),
    ):
        value = _read(gx, name)
        _require(value in allowed, f"native ESS unavailable or busy: {name}={value}")
    for name, neutral in (("force_charge", 0), ("feed_in_override", 0), ("discharge_override_w", -1)):
        _require(_read(gx, name) == neutral, f"another ESS override is active: {name}")
    target = targets.get(GRID, 0)
    if target >= 0:
        return
    _require(_read(gx, "battery_life_state") in (2, 3, 4, 10), "ESS reserve protection active")
    cap = _read(gx, "max_feed_in_power_w")
    _require(cap == -1 or -target <= cap, "requested export exceeds the GX feed-in limit")
    soc = _read(gx, "soc_percent")
    floor = _read(gx, "active_soc_limit_percent")
    minimum = _read(gx, "minimum_soc_percent")
    _require(0 <= minimum <= 100 and 0 <= floor <= 100 and
             max(floor, minimum, targets.get("minimum_soc_percent", 0)) < soc <= 100,
             "insufficient battery reserve for the requested export")


class Controller:
    """Track only the volatile target that this instance requested."""

    def __init__(self, config, gx, *, stop=None):
        self.stop = stop
        self.config = config
        self.gx = gx
        self.marker = state_dir() / "grid-override.json"
        self.owner = {key: config.cerbo[key] for key in ("host", "portal_id")}
        self.owner["port"] = config.cerbo.get("port", 443)
        self.owned = None
        self.previous = None

    def recover(self):
        """An explicit operator action after a crash. Never clear a different value."""
        data = json.loads(self.marker.read_text(encoding="utf-8"))
        _require(isinstance(data, dict) and data.get("cerbo") == self.owner,
                 "pending override belongs to another Cerbo")
        catalog.validate(GRID, data.get("value"))
        self.owned = data["value"]
        if data.get("previous") is not None:
            catalog.validate(GRID, data["previous"])
            self.previous = data["previous"]
        self.release()

    def _write(self, name, previous, value):
        prop = catalog.PROPERTIES[name]
        details = dict(name=name, previous=previous, value=value, cerbo=self.owner)
        def log(event, **extra):
            try:
                audit(event, **details, **extra)
            except OSError as exc:
                # Losing the log disk must not prevent a verified release.
                if name != GRID or value is not None:
                    raise
                print(f"Cannot log override release ({event}): {exc}", file=sys.stderr)

        log("requested")
        try:
            actual = self.gx.write(prop.path, value)
            _require(actual == value, f"{name} readback mismatch")
        except (CerboError, OSError) as exc:
            log("unconfirmed", error=str(exc))
            raise
        log("verified")
        return dict(name=name, previous=previous, value=actual, verified=True)

    def release(self):
        if self.owned is None:
            return None
        observed = _read(self.gx, GRID)
        result = None
        if observed is not None and observed in (self.owned, self.previous):
            result = self._write(GRID, observed, None)
        elif observed is not None:
            audit("ownership-lost", cerbo=self.owner, expected=self.owned, observed=observed)
            self.marker.unlink(missing_ok=True)
            self.owned = None
            raise CerboError("grid override changed elsewhere, leaving the other value untouched")
        self.marker.unlink(missing_ok=True)
        self.owned = None
        return result

    def apply(self, frame, report):
        """Validate the entire group before dispatch. Stop on any incomplete write."""
        self.config.check_live()
        _require(report["mode"] == "live", "refusing a dry run or replay")
        if report["errors"]:
            released = self.release()
            if released:
                report["writes"].append(released)
            return
        targets = {}
        for request in report["proposals"]:
            name, value = request["name"], request["value"]
            bounds = self.config.limits.get(name)
            wire = catalog.wire_value(name, value)
            _require(bounds and bounds[0] <= wire <= bounds[1], f"{name} not permitted at this site")
            _require(name not in targets, f"duplicate target: {name}")
            targets[name] = wire
        if not targets and self.owned is None:
            return
        _verify_inputs(self.config, frame)
        current = _read(self.gx, GRID)
        _require(current == self.owned, "the grid override is controlled elsewhere")
        if targets:
            _native_checks(self.gx, targets)
        observed = catalog.current(frame["solar"])
        for name in targets:
            if name != GRID:
                _require(_read(self.gx, name) == observed[name], f"{name} changed since capture")
        if GRID not in targets and self.owned is not None:
            released = self.release()
            if released:
                report["writes"].append(released)

        # Settings first. Check the effective reserve again before requesting export.
        for name in sorted(targets, key=lambda item: item == GRID):
            value = targets[name]
            before = current if name == GRID else observed[name]
            if before == value:
                continue
            if name == GRID and len(targets) > 1:
                _native_checks(self.gx, targets)
            _require(_read(self.gx, name) == before, f"{name} changed during verification")
            _verify_inputs(self.config, frame)
            self.config.check_live()
            _require(self.stop is None or not self.stop.is_set(), "controller stopping")
            if name == GRID:
                # A disconnect during a change can leave either our old target
                # or the new one in effect. Preserve both until readback.
                save(self.marker, {"cerbo": self.owner, "value": value, "previous": before})
                self.previous, self.owned = before, value
            report["writes"].append(self._write(name, before, value))
            if name == GRID:
                self.previous = None
                save(self.marker, {"cerbo": self.owner, "value": value})
        report["status"] = "verified" if report["writes"] else "unchanged"
