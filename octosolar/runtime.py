"""Foreground collection, offline replay and explicit live operation."""

from contextlib import contextmanager, ExitStack
from itertools import batched
import os
import signal
from threading import Event
import time

from . import engine, recording, report, rules
from .config import config_dir, state_dir
from .control import Controller, GuardError
from .files import exclusive, now, save
from .mqtt import Cerbo, CerboError


def selected(name=None, *, all_rules=False):
    paths = rules.discover(config_dir() / "rules", enabled_only=not (all_rules or name))
    if name is not None:
        paths = [path for path in paths if path.stem == name]
        if not paths:
            raise ValueError(f"unknown rule {name!r}, use 'octosolar rule list'")
    return paths


@contextmanager
def stopping():
    stop = Event()
    previous = {sig: signal.signal(sig, lambda *_: stop.set())
                for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield stop
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def capture(config):
    return recording.capture(config.solar, config.weather, now())


def _new_file(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))


def record(config, path, seconds):
    _new_file(path)
    with stopping() as stop:
        end = time.monotonic() + seconds
        count = 0
        while not stop.is_set() and time.monotonic() < end:
            due = time.monotonic() + config.interval
            recording.append(path, capture(config))
            count += 1
            stop.wait(max(0, min(due, end) - time.monotonic()))
    print(f"Recorded {count} observations in {path}")
    return 0


def share(source, output):
    _new_file(output)
    for frame in recording.replay(source):
        recording.append(output, recording.redact(frame))
    print(f"Created {output}. Review timestamps and household activity before sharing.")
    return 0


def replay(config, args):
    paths = selected(args.rule)
    if not paths:
        raise ValueError("no rules enabled, select one using --rule NAME")
    summary = report.Summary()
    for batch in batched(recording.replay(args.file), 64):
        for result in engine.plan(config, paths, batch, "replay"):
            if args.summary:
                summary.add(result)
            else:
                report.show(result, args.json)
    if args.summary:
        summary.display(args.json)
    return 0


def _dispatch(controller, frame, result):
    try:
        controller.apply(frame, result)
    except GuardError as exc:
        result["status"] = "blocked"
        result["errors"].append(str(exc))
        released = controller.release()
        if released:
            result["writes"].append(released)
        if result["writes"] and any(item["value"] is not None for item in result["writes"]):
            raise CerboError("part of a group changed, inspect the GX before resuming") from exc


def _tick(config, args, controller, stop):
    frame = capture(config)
    if config.recording:
        recording.daily(config.directory, frame, config.retention_days)
    mode = "live" if controller else "dry-run"
    result = engine.plan(config, selected(args.rule), [frame], mode)[0]
    try:
        if controller and not stop.is_set():
            _dispatch(controller, frame, result)
    except (CerboError, OSError, ValueError) as exc:
        result["status"] = "failed"
        result["errors"].append(str(exc))
        raise
    finally:
        save(state_dir() / "status.json", result)
        report.show(result, args.json)
    return 1 if result["errors"] else 0


def _finish(controller):
    try:
        controller.release()
    except (OSError, CerboError) as exc:
        if controller.marker.exists():
            raise CerboError(f"Cannot confirm grid override release ({exc}). Check the GX now "
                             "and use 'octosolar release-override' after restoring access.") from exc
        raise


def run(config, args):
    if args.live and (args.once or args.rule is not None):
        raise ValueError("--live requires continuous operation with the enabled rule set")
    with exclusive(optional=args.once) as owner, stopping() as stop, ExitStack() as stack:
        if not owner:
            # A one-off preview must not compete with the service for its files.
            result = engine.plan(config, selected(args.rule), [capture(config)], "dry-run")[0]
            report.show(result, args.json)
            return int(bool(result["errors"]))
        controller = None
        if args.live:
            config.check_live()
            if not selected():
                raise ValueError("enable at least one reviewed rule before running live")
            if (state_dir() / "grid-override.json").exists():
                raise ValueError("unresolved grid override, inspect the GX and use release-override")
            gx = stack.enter_context(Cerbo(**config.cerbo))
            controller = Controller(config, gx, stop=stop)
            stack.callback(_finish, controller)
        while not stop.is_set():
            due = time.monotonic() + config.interval
            status = _tick(config, args, controller, stop)
            if args.once:
                return status
            wait = due - time.monotonic()
            stop.wait(wait if wait > 0 else config.interval)
    return 0
