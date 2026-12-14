"""Human and machine-readable views of the same decisions."""

from collections import Counter
from dataclasses import asdict
import json
from keyword import iskeyword

from . import catalog


def emit(data):
    print(json.dumps(data, allow_nan=False, separators=(",", ":")), flush=True)


def _value(value):
    return "unknown" if value is None else str(value)


def show(report, as_json=False):
    if as_json:
        emit(report)
        return
    lines = [f"{report['timestamp_utc']}  {report['mode']}  {report['status']}"]
    for name, result in report["rules"].items():
        lines.append(f"  {name}")
        for field, value in result["inputs"].items():
            lines.append(f"    {field} = {json.dumps(value)}")
        for note in result["notes"]:
            lines.append(f"    {json.dumps(note, ensure_ascii=False)}")
    for target in report["proposals"]:
        policy = "saved" if target["persistent"] else "temporary"
        if not target["site_limits"]:
            policy += ", no site permission"
        lines.append(f"  Request {target['name']}  {_value(target['previous'])} → "
                     f"{target['value']} {target['unit']}  ({policy})  "
                     f"{json.dumps(target['reason'], ensure_ascii=False)}")
    for error in report["errors"]:
        lines.append(f"  Blocked  {json.dumps(error, ensure_ascii=False)}")
    for write in report["writes"]:
        value = "released" if write["value"] is None else write["value"]
        lines.append(f"  Verified  {write['name']} = {value}")
    print("\n".join(lines), flush=True)


def _flatten(path, obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            dotted = key.isidentifier() and not iskeyword(key) and key not in ("get", "items", "values")
            suffix = "." + key if dotted else "[" + json.dumps(key) + "]"
            yield from _flatten(path + suffix, value)
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            yield from _flatten(f"{path}[{i}]", value)
    else:
        yield path, obj


def inspect(source, frame, problems, config, as_json):
    if source == "cerbo":
        current = catalog.current(frame["solar"])
        data = {name: dict(asdict(prop), writable=prop.writable, value=current[name],
                           site_limits=config.limits.get(name))
                for name, prop in catalog.PROPERTIES.items()}
    else:
        data = dict(_flatten(source, frame[source]))
    relevant = "solar" if source == "cerbo" else source
    problem = problems.get(relevant)
    if as_json:
        emit({"source": source, "problem": problem, "fields": data})
    else:
        if problem:
            print(f"Observation unavailable or stale ({problem})")
        for key, value in data.items():
            if source == "cerbo":
                access = "proposable" if value["writable"] else "read-only"
                print(f"{key:30} {_value(value['value']):>10}  {value['unit']:5} "
                      f"{access:10}  {value['description']}")
            else:
                print(f"{key:60}  {json.dumps(value, ensure_ascii=False)}")
    return int(bool(problem) and source != "cerbo")


class Summary:
    def __init__(self):
        self.counts = Counter()
        self.properties = Counter()
        self.errors = Counter()

    def add(self, report):
        self.counts[report["status"]] += 1
        self.errors.update(report["errors"])
        if not report["errors"]:
            self.properties.update(p["name"] for p in report["proposals"])

    def display(self, as_json):
        data = {"frames": self.counts.total(), "status": dict(self.counts),
                "proposed_by_property": dict(self.properties), "errors": dict(self.errors.most_common(20))}
        if as_json:
            emit(data)
        else:
            print(json.dumps(data, indent=2))
