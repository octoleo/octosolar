"""OctoSolar command line."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from . import __version__, catalog, config, recording, report, rules, runtime
from .control import Controller
from .files import exclusive
from .mqtt import Cerbo, CerboError

UNIT = "octosolar.service"


def duration(text):
    match = re.fullmatch(r"([1-9][0-9]{0,8})([smhd]?)", text)
    if not match:
        raise argparse.ArgumentTypeError("expected a duration such as 30s, 10m, 24h or 2d")
    return int(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[match[2]]


def parser():
    cli = argparse.ArgumentParser(prog="octosolar", description="Weather-aware supervision of Victron ESS.")
    cli.add_argument("--version", action="version", version=f"OctoSolar {__version__}")
    cmd = cli.add_subparsers(dest="command", required=True)
    init = cmd.add_parser("init", help="create user settings and an empty rules directory")
    init.add_argument("--host")
    init.add_argument("--portal-id")
    inspect = cmd.add_parser("inspect", help="explore actual measurements or available GX controls")
    inspect.add_argument("source", choices=["solar", "weather", "cerbo"])
    rule = cmd.add_parser("rule", help="list, enable or disable rules")
    sub = rule.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    for action in ("enable", "disable"):
        sub.add_parser(action).add_argument("name", help="rule name without .py")
    check = cmd.add_parser("validate", help="check the syntax and signature of installed rules")
    run = cmd.add_parser("run", allow_abbrev=False, help="record and evaluate every interval, dry run by default")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="use local files only")
    mode.add_argument("--live", action="store_true", help="apply authorized settings to the configured Cerbo")
    run.add_argument("--once", action="store_true", help="perform a single dry run")
    rec = cmd.add_parser("record", help="record a separate file without running rules")
    rec.add_argument("--duration", type=duration, required=True, help="for example 24h")
    replay = cmd.add_parser("replay", help="evaluate an existing JSONL recording offline")
    replay.add_argument("--summary", action="store_true", help="summarize decisions and blocked frames")
    share = cmd.add_parser("share", help="write a reduced local review copy without device IDs")
    for operation in (replay, share):
        operation.add_argument("file", type=Path)
    for operation in (rec, share):
        operation.add_argument("--output", type=Path, required=True, help="new JSONL file")
    for operation in (check, run, replay):
        operation.add_argument("--rule", metavar="NAME", help="select one rule, even if disabled, offline only")
    for operation in (inspect, run, replay):
        operation.add_argument("--json", action="store_true", help="machine-readable output")
    connect = cmd.add_parser("connect", allow_abbrev=False, help="verify a GX session and read the saved target")
    connect.add_argument("--reset-auth", action="store_true")
    connect.add_argument("--trust-new-certificate", action="store_true")
    cmd.add_parser("release-override", help="clear a matching temporary override after interruption")
    cmd.add_parser("status", help="show service state and the last evaluation")
    for action in ("start", "stop", "restart", "enable", "disable"):
        service = cmd.add_parser(action, help=f"{action} the systemd user service")
        if action in ("enable", "disable"):
            service.add_argument("--now", action="store_true")
    cmd.add_parser("logs", help="show service logs").add_argument("-f", "--follow", action="store_true")
    return cli


def _status():
    try:
        state = subprocess.run(["systemctl", "--user", "is-active", UNIT], capture_output=True, text=True)
        print(f"User service: {state.stdout.strip() or 'unavailable'}")
    except FileNotFoundError:
        print("User service unavailable")
    directory = config.state_dir()
    if (directory / "grid-override.json").exists():
        print("Grid override recorded. Verify the active setting on the GX.")
    try:
        result = json.loads((directory / "status.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        print("No evaluation yet.")
        return 1
    try:
        report.show(result)
        return int(bool(result["errors"]))
    except (KeyError, TypeError, AttributeError):
        raise ValueError("invalid status.json") from None


def dispatch(args):
    command = args.command
    if command == "init":
        print(f"Created {config.initialize(args.host, args.portal_id)}")
        return 0
    if command == "status":
        return _status()
    if command == "logs":
        return subprocess.call(["journalctl", "--user", "--unit", UNIT] + (["--follow"] if args.follow else []))
    if command in ("start", "stop", "restart", "enable", "disable"):
        options = ["--now"] if getattr(args, "now", False) else []
        return subprocess.call(["systemctl", "--user", command, *options, UNIT])
    if command == "rule":
        if args.action == "list":
            for path in runtime.selected(all_rules=True):
                print(f"{path.stem}  {'enabled' if rules.is_enabled(path) else 'disabled'}")
        else:
            rules.set_enabled(config.config_dir() / "rules", args.name, args.action == "enable")
            print(f"{args.name} {args.action}d")
        return 0
    if command == "share":
        return runtime.share(args.file, args.output)

    settings = config.load()
    if command == "validate":
        paths = runtime.selected(args.rule, all_rules=True)
        for path in paths:
            try:
                rules.validate(path)
            except ValueError as exc:
                raise ValueError(f"{path.name}: {exc}") from exc
        print(f"Configuration valid. Checked {len(paths)} rules.")
        return 0
    if command == "inspect":
        frame = runtime.capture(settings)
        problems = recording.issues(frame, settings.solar_max_age, settings.weather_max_age)
        return report.inspect(args.source, frame, problems, settings, args.json)
    if command == "run":
        return runtime.run(settings, args)
    if command == "record":
        return runtime.record(settings, args.output, args.duration)
    if command == "replay":
        return runtime.replay(settings, args)
    if not settings.cerbo:
        raise ValueError("configure the [cerbo] host and portal_id first")
    if command == "connect":
        with Cerbo(**settings.cerbo, reset_auth=args.reset_auth,
                   trust_new_certificate=args.trust_new_certificate) as gx:
            value = gx.read(catalog.PROPERTIES["saved_grid_setpoint_w"].path)
            if type(value) not in (int, float):
                raise CerboError("could not verify the GX saved grid target")
            print(f"GX connection verified. Saved grid target {value} W. No settings changed.")
        return 0
    if command == "release-override":
        with exclusive(), Cerbo(**settings.cerbo) as gx:
            Controller(settings, gx).recover()
        print("Confirmed that the recorded override is no longer active.")
        return 0
    raise ValueError("unknown command")


def main(argv=None):
    try:
        return dispatch(parser().parse_args(argv))
    except (ValueError, OverflowError, RecursionError) as exc:
        print(f"octosolar: {exc}", file=sys.stderr)
        return 2
    except (CerboError, OSError) as exc:
        print(f"octosolar: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
