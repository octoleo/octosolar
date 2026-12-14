"""VE.Bus ESS properties shared by rule evaluation and the trusted GX controller."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Property:
    path: str                 # MQTT suffix after the GX portal ID
    unit: str
    description: str
    source: str | None = None  # relative to the OctoViCon dashboard
    persistent: bool = False
    bounds: tuple[int, int] | None = None

    @property
    def writable(self) -> bool:
        return self.bounds is not None


_CGWACS = "settings/0/Settings/CGwacs/"
_OVERRIDES = "hub4/0/Overrides/"

# Keep the volatile override separate from the operator's persistent baseline.
# Bounds describe the protocol domain only. A site's limits are usually much narrower.
PROPERTIES = {
    "grid_setpoint_w": Property(
        _OVERRIDES + "Setpoint", "W", "Grid override, positive imports, negative exports",
        "hub4.overrides.setpoint_w", bounds=(-2**31, 2**31 - 1)),
    "minimum_soc_percent": Property(
        _CGWACS + "BatteryLife/MinimumSocLimit", "%", "Configured ESS minimum state of charge",
        "ess.battery_life.minimum_soc_limit_percent", persistent=True, bounds=(0, 100)),
    "dc_feed_in_excess": Property(
        _CGWACS + "OvervoltageFeedIn", "flag", "DC-coupled PV surplus, 1 allows feed-in",
        "ess.overvoltage_feed_in", persistent=True, bounds=(0, 1)),
    "ac_prevent_feedback": Property(
        _CGWACS + "PreventFeedback", "flag", "AC-coupled PV surplus, 1 prevents feed-in",
        "ess.prevent_feedback", persistent=True, bounds=(0, 1)),
    "saved_grid_setpoint_w": Property(
        _CGWACS + "AcPowerSetPoint", "W", "Saved grid target used without an override",
        "ess.ac_power_setpoint_w", persistent=True),
    "max_feed_in_power_w": Property(
        _CGWACS + "MaxFeedInPower", "W", "System feed-in limit, -1 means no configured cap",
        "ess.max_feed_in_power_w", persistent=True),
    "hub4_mode": Property(
        _CGWACS + "Hub4Mode", "code", "1 phase compensation, 2 individual phases, 3 external",
        "ess.mode", persistent=True),
    "battery_life_state": Property(
        _CGWACS + "BatteryLife/State", "code", "BatteryLife or SOC guard state",
        "ess.battery_life.state_code"),
    "active_soc_limit_percent": Property(
        "system/0/Control/ActiveSocLimit", "%", "Active ESS state of charge limit"),
    "soc_percent": Property(
        "system/0/Dc/Battery/Soc", "%", "Battery state of charge", "battery.soc_percent"),
    "grid_source": Property(
        "system/0/Ac/ActiveIn/Source", "code", "Active AC input, 1 is grid",
        "system.active_source_code"),
    "pv_limiter_active": Property(
        "hub4/0/PvPowerLimiterActive", "flag", "PV feed-in limiting is active",
        "hub4.pv_power_limiter_active"),
    "force_charge": Property(
        _OVERRIDES + "ForceCharge", "flag", "Forced charging override, 0 is neutral",
        "hub4.overrides.force_charge"),
    "feed_in_override": Property(
        _OVERRIDES + "FeedInExcess", "code", "0 use settings, 1 restrict, 2 permit",
        "hub4.overrides.feed_in_excess"),
    "discharge_override_w": Property(
        _OVERRIDES + "MaxDischargePower", "W", "Maximum discharge override, -1 is neutral",
        "hub4.overrides.max_discharge_power_w"),
    "dynamic_ess_mode": Property(
        "settings/0/Settings/DynamicEss/Mode", "code", "Dynamic ESS mode, 0 is off",
        persistent=True),
    "scheduled_charge": Property(
        "system/0/Control/ScheduledCharge", "flag", "Scheduled charging is active"),
    "load_shedding_active": Property(
        "system/0/LoadShedding/Active", "code", "Load shedding state, 0 is inactive"),
}


def current(solar: dict) -> dict[str, int | float | None]:
    """Return the observed values only. Missing guard topics need a live GX read."""
    result = {}
    for name, prop in PROPERTIES.items():
        value = solar.get("dashboard")
        if prop.source is not None:
            for part in prop.source.split("."):
                value = value.get(part) if isinstance(value, dict) else None
        numeric = type(value) is int or (type(value) is float and isfinite(value))
        result[name] = value if prop.source is not None and numeric else None
    return result


def validate(name: str, value) -> None:
    """Check a proposal before any device path is used. Never coerce strings or booleans."""
    if not isinstance(name, str) or name not in PROPERTIES:
        raise ValueError(f"unknown Cerbo property {name!r}")
    prop = PROPERTIES[name]
    if prop.bounds is None:
        raise ValueError(f"{name} is read-only")
    if type(value) is not int and not (prop.unit != "flag" and type(value) is float
                                       and value.is_integer()):
        raise ValueError(f"{name} requires a whole number in {prop.unit}")
    low, high = prop.bounds
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high} ({prop.unit})")


def wire_value(name: str, value) -> float | int:
    """Match the double or integer D-Bus type used by Venus OS."""
    validate(name, value)
    return value if PROPERTIES[name].unit == "flag" else float(value)
