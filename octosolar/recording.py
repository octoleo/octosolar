"""Pair local monitor snapshots and stream private, versioned JSON Lines recordings."""

from contextlib import contextmanager
from datetime import date, datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path
import stat
import warnings

# Bound memory even if a status path or a replay file points to the wrong file.
_MAX_SNAPSHOT = 2 * 1024 * 1024
_MAX_LINE = 3 * _MAX_SNAPSHOT


def _timestamp(value) -> datetime:
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    when = datetime.fromisoformat(value)
    if when.utcoffset() is None:
        raise ValueError("timestamp without timezone")
    return when.astimezone(timezone.utc)


def _utc(when: datetime) -> str:
    if when.utcoffset() is None:
        raise ValueError("timestamp without timezone")
    return when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _finite(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("non-finite number")
    return number


def _object(raw: bytes) -> dict:
    obj = json.loads(raw.decode("utf-8"), parse_float=_finite, parse_constant=_finite)
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    return obj


@contextmanager
def _reader(path: Path):
    # Do not let an accidental FIFO path block the control loop.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("expected a regular file")
        yield stream


def _read(path: Path) -> dict:
    with _reader(path) as stream:
        raw = stream.read(_MAX_SNAPSHOT + 1)
    if len(raw) > _MAX_SNAPSHOT:
        raise ValueError("oversized snapshot")
    return _object(raw)


def capture(solar_path: Path, weather_path: Path, now: datetime) -> dict:
    """Keep the other half of a sample when either monitor is unavailable."""
    frame = {"schema_version": 1, "timestamp_utc": _utc(now), "errors": {}}
    for name, path in (("solar", solar_path), ("weather", weather_path)):
        frame[name] = {}
        try:
            frame[name] = _read(path)
        except FileNotFoundError:
            frame["errors"][name] = "snapshot not found"
        except OSError as exc:
            frame["errors"][name] = f"snapshot unavailable ({type(exc).__name__})"
        except (ValueError, RecursionError):
            frame["errors"][name] = "invalid or oversized JSON snapshot"
    return frame


def _check(name, snapshot, when, max_age):
    version = snapshot.get("schema_version")
    if type(version) is not int or version != (3 if name == "solar" else 1):
        return "unsupported snapshot schema"
    connection = snapshot.get("connection")
    if not isinstance(connection, dict) or connection.get("connected") is not True:
        return "monitor disconnected"
    if not isinstance(snapshot.get("dashboard"), dict) or not snapshot["dashboard"]:
        return "missing dashboard"
    if name == "solar" and connection.get("topic_count") == 0:
        return "monitor awaiting first topics"
    times = [snapshot.get("timestamp_utc")]
    if name == "weather":
        if connection.get("stale") is not False:
            return "weather marked stale or missing freshness flag"
        ttl = connection.get("stale_after_seconds")
        if type(ttl) is not int or ttl <= 0:
            return "invalid weather freshness limit"
        max_age = min(ttl, max_age)
        times.append(connection.get("last_success_utc"))
    for value in times:
        try:
            age = (when - _timestamp(value)).total_seconds()
        except (ValueError, OverflowError):
            return "invalid monitor timestamp"
        # The monitors can replace their files just after the capture clock is read.
        if age < -2:
            return "monitor clock in the future"
        if age >= max_age:
            return "stale observation"
    return None


def issues(frame: dict, solar_max_age: int = 15, weather_max_age: int = 30) -> dict[str, str]:
    """Use the capture clock on both live and historical samples."""
    when = _timestamp(frame["timestamp_utc"])
    problems = frame["errors"].copy()
    for name, limit in (("solar", solar_max_age), ("weather", weather_max_age)):
        if name not in problems:
            error = _check(name, frame[name], when, limit)
            if error:
                problems[name] = error
    return problems


def _validate(frame):
    if type(frame.get("schema_version")) is not int or frame["schema_version"] != 1:
        raise ValueError("unsupported recording schema")
    _timestamp(frame.get("timestamp_utc"))
    if not all(isinstance(frame.get(key), dict) for key in ("solar", "weather", "errors")):
        raise ValueError("expected solar, weather and errors objects")
    if any(k not in ("solar", "weather") or not isinstance(v, str)
           for k, v in frame["errors"].items()):
        raise ValueError("invalid monitor errors")


def _parse(line):
    frame = _object(line)
    _validate(frame)
    frame.pop("_octosolar_daily", None)
    return frame


def replay(path: Path):
    """Stream in file order and never silently skip a damaged interior record."""
    with _reader(path) as stream:
        line_no = 0
        while line := stream.readline(_MAX_LINE + 1):
            line_no += 1
            if len(line) > _MAX_LINE:
                raise ValueError(f"{path}:{line_no}: recording row too large")
            try:
                row = _parse(line)
            except (ValueError, RecursionError, OverflowError) as exc:
                if line_no > 1 and not line.endswith(b"\n"):
                    warnings.warn(f"{path}:{line_no}: skipped incomplete final row")
                    break
                raise ValueError(f"{path}:{line_no}: invalid recording row ({exc})") from exc
            yield row
        if not line_no:
            raise ValueError(f"{path}: empty recording")


# Reference a private marker as well as the filename. A manually named recording
# must never become eligible for automatic deletion just because it looks similar.
_DAILY = b'{"_octosolar_daily":true,'


def _repair_tail(stream, size):
    """Recover from interruption between appending JSON and its line delimiter."""
    if os.pread(stream.fileno(), 1, size - 1) == b"\n":
        return
    start = max(0, size - _MAX_LINE - 1)
    stream.seek(start)
    tail = stream.read()
    pos = tail.rfind(b"\n") + 1
    if start and not pos:
        raise ValueError("recording tail too large")
    try:
        _parse(tail[pos:])
    except (ValueError, RecursionError, OverflowError):
        if not pos and not tail.startswith(_DAILY):
            raise ValueError("refusing to truncate an unrecognized file") from None
        warnings.warn("discarding interrupted final recording row")
        stream.truncate(start + pos)
    else:
        stream.write(b"\n")


def _append(path: Path, frame: dict, managed: bool):
    _validate(frame)
    raw = json.dumps(frame, separators=(",", ":"), allow_nan=False).encode()
    line = (_DAILY + raw[1:] if managed else raw) + b"\n"
    if len(line) > _MAX_LINE:
        raise ValueError("recording row too large")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, 0o600), "a+b") as stream:
        fd = stream.fileno()
        fcntl.flock(fd, fcntl.LOCK_EX)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise ValueError(f"{path}: expected an owned regular file")
        if info.st_size:
            if managed != (os.pread(fd, len(_DAILY), 0) == _DAILY):
                raise ValueError(f"{path}: cannot mix automatic and manual recordings")
            if not managed:
                stream.seek(0)
                _parse(stream.readline(_MAX_LINE + 1))
            _repair_tail(stream, info.st_size)
        if info.st_mode & 0o077:
            os.fchmod(fd, 0o600)
        stream.write(line)


def append(path: Path, frame: dict):
    """Append to an explicitly chosen recording. Never enroll it in retention."""
    _append(path, frame, managed=False)


def daily(directory: Path, frame: dict, retention_days: int = 30) -> Path:
    """Keep the current UTC day and the preceding retention_days - 1 days."""
    if type(retention_days) is not int or retention_days < 1:
        raise ValueError("retention_days must be a positive integer")
    today = _timestamp(frame["timestamp_utc"]).date()
    path = directory / f"octosolar-{today}.jsonl"
    _append(path, frame, managed=True)
    for old in directory.glob("octosolar-????-??-??.jsonl"):
        try:
            day = date.fromisoformat(old.stem.removeprefix("octosolar-"))
        except ValueError:
            continue
        if (today - day).days < retention_days:
            continue
        try:
            if old.is_symlink() or not old.is_file():
                continue
            with old.open("rb") as stream:
                if stream.read(len(_DAILY)) == _DAILY:
                    old.unlink()
        except FileNotFoundError:
            continue
    return path


# Share only a fixed set of measurements. Dropping identifier *values* alone
# would still expose custom names and device IDs used as JSON keys.
_REVIEW_FIELDS = {
    "solar": {
        "battery": "soc_percent soh_percent power_w current_a voltage_v temperature_c",
        "power_flow": ("battery_power_w home_load_w grid_power_w grid_import_power_w "
                       "grid_export_power_w solar_total_power_w solar_dc_mppt_power_w "
                       "solar_ac_pv_inverter_power_w"),
        "system": "active_source_code state_code connected",
        "ess": ("mode battery_use ac_power_setpoint_w ac_input_limit_a ac_export_limit_w "
                "max_charge_power_w max_discharge_power_w max_feed_in_power_w "
                "max_charge_percentage max_discharge_percentage prevent_feedback overvoltage_feed_in"),
        "ess.battery_life": "state_code minimum_soc_limit_percent soc_limit_percent",
        "hub4": "max_charge_power_w max_discharge_power_w pv_disable pv_power_limiter_active",
        "hub4.overrides": "setpoint_w max_charge_power_w max_discharge_power_w feed_in_excess force_charge",
    },
    "weather": {
        "solar": "radiation_w_m2 illuminance_lux uv_index",
        "outdoor": "temperature_c humidity_percent dew_point_c feels_like_c",
        "indoor": "temperature_c humidity_percent",
        "wind": "speed_kmh gust_kmh direction_degrees daily_max_kmh",
        "rain": "rate_mm_h daily_mm weekly_mm monthly_mm last_24h_mm",
        "pressure": "absolute_hpa relative_hpa",
    }
}


def _copy_time(source, target, key):
    # Broken clocks should appear as missing dates in the review copy.
    try:
        target[key] = _utc(_timestamp(source.get(key)))
    except (ValueError, OverflowError):
        pass


def _review_snapshot(name, snapshot):
    safe = {"dashboard": {}, "connection": {}}
    for group, fields in _REVIEW_FIELDS[name].items():
        source, target = snapshot.get("dashboard"), safe["dashboard"]
        for part in group.split("."):
            if not isinstance(source, dict) or not isinstance(source.get(part), dict):
                break
            source = source[part]
            target = target.setdefault(part, {})
        else:
            for field in fields.split():
                if field in source and (source[field] is None or isinstance(source[field], (int, float))):
                    target[field] = source[field]
    conn = snapshot.get("connection")
    if isinstance(conn, dict):
        for key in ("connected", "topic_count", "stale", "stale_after_seconds", "consecutive_failures"):
            if isinstance(conn.get(key), (int, float)):
                safe["connection"][key] = conn[key]
        _copy_time(conn, safe["connection"], "last_success_utc")
    _copy_time(snapshot, safe, "timestamp_utc")
    if type(snapshot.get("schema_version")) is int:
        safe["schema_version"] = snapshot["schema_version"]
    return safe


def redact(frame: dict) -> dict:
    """Build a smaller, reviewable copy without free text or device identity."""
    return {
        "schema_version": 1,
        "timestamp_utc": _utc(_timestamp(frame["timestamp_utc"])),
        "solar": _review_snapshot("solar", frame["solar"]),
        "weather": _review_snapshot("weather", frame["weather"]),
        "errors": {k: "unavailable" for k in ("solar", "weather") if k in frame["errors"]},
    }
