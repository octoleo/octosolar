"""XDG locations and the small set of operator-controlled settings."""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import stat
import tomllib

from . import catalog


def xdg(kind: str) -> Path:
    root = Path(os.environ.get(f"XDG_{kind}_HOME", ""))
    if not root.is_absolute():
        root = Path.home() / {"CACHE": ".cache", "STATE": ".local/state", "CONFIG": ".config"}[kind]
    return root


def config_dir() -> Path:
    return xdg("CONFIG") / "octosolar"


def state_dir() -> Path:
    return xdg("STATE") / "octosolar"


def _section(data, key, names):
    values = data.get(key, {})
    if not isinstance(values, dict) or values.keys() - set(names.split()):
        raise ValueError(f"invalid [{key}] table, supported keys are {names}")
    return values


def _path(value):
    if isinstance(value, (str, Path)) and Path(value).is_absolute():
        return Path(value)
    raise ValueError("paths in config.toml must be absolute")


def _positive(value, key):
    if type(value) is not int or not 1 <= value <= 2**31 - 1:
        raise ValueError(f"{key} must be a positive integer")
    return value


def _flag(value, key):
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be true or false")
    return value


@dataclass(frozen=True)
class Config:
    solar: Path
    weather: Path
    directory: Path
    interval: int = 10
    solar_max_age: int = 15
    weather_max_age: int = 30
    recording: bool = True
    retention_days: int = 30
    live: bool = False
    limits: dict = field(default_factory=dict)
    cerbo: dict = field(default_factory=dict)

    def check_live(self):
        if not self.live or not self.limits:
            raise ValueError("live operation requires control.live = true and explicit [limits]")
        if not self.cerbo:
            raise ValueError("configure [cerbo] before enabling live control")
        path = config_dir() / "config.toml"
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("live configuration must be a user-owned file without group or other write access")
        if load() != self:
            raise ValueError("configuration changed, restart to apply the reviewed settings")


def load() -> Config:
    try:
        with (config_dir() / "config.toml").open("rb") as source:
            data = tomllib.load(source)
    except FileNotFoundError:
        data = {}
    if data.keys() - {"monitor", "recording", "cerbo", "control", "limits"}:
        raise ValueError("unknown configuration section")
    monitor = _section(data, "monitor", "solar weather interval solar_max_age weather_max_age")
    rec = _section(data, "recording", "enabled retention_days directory")
    control = _section(data, "control", "live")
    cerbo = _section(data, "cerbo", "host portal_id ca_file password_file timeout port")
    if cerbo:
        for key in ("host", "portal_id"):
            if not isinstance(cerbo.get(key), str) or not cerbo[key].strip():
                raise ValueError(f"cerbo.{key} is required")
        for key in ("password_file", "ca_file"):
            if key in cerbo:
                cerbo[key] = _path(cerbo[key])
        if _positive(cerbo.get("port", 443), "port") > 65535:
            raise ValueError("invalid Cerbo port")
        if _positive(cerbo.get("timeout", 5), "timeout") > 60:
            raise ValueError("cerbo.timeout must be at most 60 seconds")
    limits = data.get("limits", {})
    if not isinstance(limits, dict):
        raise ValueError("expected a [limits] table")
    for name, pair in limits.items():
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(f"limits.{name} requires [minimum, maximum]")
        for value in pair:
            catalog.validate(name, value)
        if pair[0] > pair[1]:
            raise ValueError(f"limits.{name} minimum exceeds maximum")
    cache = xdg("CACHE")
    return Config(
        solar=_path(monitor.get("solar", cache / "octovicon/status.json")),
        weather=_path(monitor.get("weather", cache / "octoecon/status.json")),
        directory=_path(rec.get("directory", state_dir() / "recordings")),
        interval=_positive(monitor.get("interval", 10), "interval"),
        solar_max_age=_positive(monitor.get("solar_max_age", 15), "solar_max_age"),
        weather_max_age=_positive(monitor.get("weather_max_age", 30), "weather_max_age"),
        recording=_flag(rec.get("enabled", True), "recording.enabled"),
        retention_days=_positive(rec.get("retention_days", 30), "retention_days"),
        live=_flag(control.get("live", False), "control.live"),
        limits=limits,
        cerbo=cerbo,
    )


def initialize(host=None, portal_id=None) -> Path:
    """Create a private, dry-only configuration without overwriting any user edits."""
    if bool(host) != bool(portal_id):
        raise ValueError("provide both --host and --portal-id")
    directory = config_dir()
    (directory / "rules").mkdir(parents=True, mode=0o700, exist_ok=True)
    path = directory / "config.toml"
    connection = ("[cerbo]\nhost = " + json.dumps(host) + "\nportal_id = " + json.dumps(portal_id)
                  if host else '# [cerbo]\n# host = "cerbo.local"\n# portal_id = "YOUR_GX_PORTAL_ID"')
    content = f"""# Start with offline replay and dry runs. Restart after editing.
[monitor]
interval = 10
solar_max_age = 15
weather_max_age = 30

[recording]
enabled = true
retention_days = 30

{connection}

[control]
live = false

[limits]
# No permitted writes until you specify your own inclusive bounds.
# For example, minimum_soc_percent = [40, 50] permits a saved reserve of 40–50%.
"""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                   encoding="utf-8") as stream:
        stream.write(content)
    return path
