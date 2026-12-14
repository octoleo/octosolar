"""Single writer for the controller and private, atomic local state."""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .config import state_dir


def now():
    return datetime.now(timezone.utc)


@contextmanager
def exclusive(*, optional=False):
    directory = state_dir()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if optional:
                yield False
                return
            raise ValueError("another OctoSolar process is running, stop it or use replay") from None
        yield True
    finally:
        os.close(fd)


def save(path, obj):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as out:
        try:
            json.dump(obj, out, allow_nan=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def audit(event, **fields):
    """Log intent before dispatch and the confirmed result separately."""
    path = state_dir() / "changes.jsonl"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_APPEND | os.O_CREAT
    with os.fdopen(os.open(path, flags, 0o600), "a", encoding="utf-8") as stream:
        record = {"timestamp_utc": now().isoformat(), "event": event, **fields}
        stream.write(json.dumps(record, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
