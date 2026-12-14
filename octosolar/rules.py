"""Discover and approve rules, then evaluate each in a separate Linux worker."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryFile

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_WORKER = Path(__file__).resolve().with_name("worker.py")


def _marker(path):
    if not _NAME.fullmatch(path.stem) or path.suffix != ".py":
        raise ValueError(f"invalid rule filename {path.name!r}")
    directory = path.parent / ".enabled"
    if directory.is_symlink():
        raise ValueError(f"refusing symlink {directory}")
    return directory / path.stem


def _read(path, limit):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError(f"{path} is not a regular file")
            data = stream.read(limit + 1)
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc.strerror}") from exc
    if len(data) > limit:
        raise ValueError(f"{path} exceeds {limit} bytes")
    return data


def _approved(marker, data):
    return marker.exists() and _read(marker, 65) == sha256(data).hexdigest().encode() + b"\n"


def is_enabled(path: Path) -> bool:
    marker = _marker(path)
    return marker.exists() and _approved(marker, _read(path, 65536))


def discover(directory: Path, *, enabled_only: bool = True) -> list[Path]:
    """Ignore hidden files. An edited rule needs explicit approval again."""
    if not directory.exists():
        return []
    candidates = sorted(p for p in directory.iterdir() if p.suffix == ".py" and _NAME.fullmatch(p.stem))
    return [path for path in candidates if not enabled_only or is_enabled(path)]


def set_enabled(directory: Path, name: str, enabled: bool) -> None:
    if not _NAME.fullmatch(name):
        raise ValueError("use a rule name without its directory or .py suffix")
    path = directory / (name + ".py")
    marker = _marker(path)
    if not enabled:
        marker.unlink(missing_ok=True)
        return
    data = _read(path, 65536)
    _run(data, [])
    marker.parent.mkdir(mode=0o700, exist_ok=True)
    with NamedTemporaryFile(dir=marker.parent, delete=False) as out:
        try:
            out.write(sha256(data).hexdigest().encode() + b"\n")
            out.close()
            os.replace(out.name, marker)
        finally:
            Path(out.name).unlink(missing_ok=True)


def _scalar(value):
    return (value is None or type(value) in (bool, int)
            or (type(value) is float and math.isfinite(value)))


def _valid(result):
    # Treat every byte sent by user code as untrusted. Only the controller
    # can resolve target names, enforce bounds or initiate an actual write.
    if not isinstance(result, dict) or result.keys() != {"inputs", "notes", "proposals", "error"}:
        return False
    inputs, notes = result["inputs"], result["notes"]
    proposals, error = result["proposals"], result["error"]
    if not (isinstance(inputs, dict) and isinstance(notes, list) and isinstance(proposals, list)):
        return False
    if error is not None and (not isinstance(error, str) or not error or proposals):
        return False
    if any(not isinstance(note, str) for note in notes):
        return False
    if any(not (_scalar(value) or isinstance(value, str)) for value in inputs.values()):
        return False
    return all(isinstance(p, dict) and p.keys() == {"name", "value", "reason"}
               and isinstance(p["name"], str) and isinstance(p["reason"], str)
               and _scalar(p["value"]) for p in proposals)


def _run(data, frames):
    source = json.dumps(data.decode("utf-8")).encode()
    payload = b'{"source":' + source + b',"frames":[' + b",".join(frames) + b"]}"
    # File size is kernel-limited in the worker. A pipe with capture_output
    # could grow without bound if a faulty rule flooded standard output.
    with TemporaryFile() as output:
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(_WORKER)], cwd="/",
                input=payload, stdout=output, stderr=subprocess.DEVNULL,
                env={"LC_ALL": "C.UTF-8", "TZ": "UTC"}, timeout=5, check=False,
            )
        except subprocess.TimeoutExpired:
            raise ValueError("rule exceeded the wall time limit") from None
        if proc.returncode == 2:
            raise ValueError("cannot isolate rules, check libseccomp2 and kernel support")
        if proc.returncode:
            raise ValueError(f"rule worker failed or exceeded resource limits ({proc.returncode})")
        output.seek(0)
        try:
            reply = json.loads(output.read(1024 * 1024 + 1))
        except (ValueError, RecursionError):
            raise ValueError("invalid rule worker output") from None
    if isinstance(reply, dict) and isinstance(reply.get("error"), str):
        raise ValueError(reply["error"][:512])
    if not isinstance(reply, list) or len(reply) != len(frames) or not all(map(_valid, reply)):
        raise ValueError("invalid rule worker result, check proposal types")
    return reply


def validate(path: Path) -> None:
    """Check syntax and the evaluate signature without importing user code."""
    _marker(path)
    _run(_read(path, 65536), [])


def evaluate(path: Path, frames: list[dict], *, require_enabled: bool = False) -> list[dict]:
    """Evaluate in batches. For live operation check the bytes actually sent."""
    marker = _marker(path)
    data = _read(path, 65536)
    if require_enabled and not _approved(marker, data):
        raise ValueError(f"{path.stem} is disabled or has changed")
    results, batch, size = [], [], 0
    for frame in frames:
        sample = {key: frame[key] for key in ("timestamp_utc", "solar", "weather", "current")}
        encoded = json.dumps(sample, allow_nan=False, separators=(",", ":")).encode()
        # A dashboard with many devices can be much larger than a typical sample.
        if batch and (len(batch) == 64 or size + len(encoded) > 4 * 1024 * 1024):
            results.extend(_run(data, batch))
            batch, size = [], 0
        batch.append(encoded)
        size += len(encoded)
    if batch:
        results.extend(_run(data, batch))
    return results
