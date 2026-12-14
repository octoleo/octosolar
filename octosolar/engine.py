"""The same planning path runs for dry runs, recorded observations and live control."""

from . import catalog, recording, rules


def _proposal(report, config, current, rule, request):
    name, value = request["name"], request["value"]
    try:
        catalog.validate(name, value)
    except ValueError as exc:
        report["errors"].append(f"{rule}: {exc}")
        return
    prop = catalog.PROPERTIES[name]
    bounds = config.limits.get(name)
    if bounds and not bounds[0] <= value <= bounds[1]:
        report["errors"].append(f"{rule}: {name} outside site limits {bounds}")
    if not bounds and report["mode"] == "live":
        report["errors"].append(f"{name} is not authorized in [limits]")
    for previous in report["proposals"]:
        if previous["name"] == name:
            if previous["value"] != value:
                report["errors"].append(f"conflict on {name}: {previous['value']} versus {value}")
            else:
                previous["rules"].append(rule)
            return
    report["proposals"].append({
        "name": name, "value": value, "previous": current[name], "unit": prop.unit,
        "persistent": prop.persistent, "rules": [rule], "site_limits": bounds,
        "reason": request["reason"],
    })


def plan(config, paths, frames, mode):
    """Never invoke user code on disconnected, stale or malformed observations."""
    reports = []
    good = []
    for frame in frames:
        problems = recording.issues(frame, config.solar_max_age, config.weather_max_age)
        report = {
            "mode": mode, "timestamp_utc": frame["timestamp_utc"], "rules": {},
            "proposals": [], "errors": [f"{k}: {v}" for k, v in problems.items()],
            "writes": [],
        }
        reports.append(report)
        if not problems:
            good.append((dict(frame, current=catalog.current(frame["solar"])), report))

    if good:
        samples = [pair[0] for pair in good]
        for path in paths:
            try:
                results = rules.evaluate(path, samples, require_enabled=mode == "live")
            except (ValueError, OSError) as exc:
                for _, report in good:
                    report["errors"].append(f"{path.stem}: {exc}")
                continue
            for (sample, report), result in zip(good, results, strict=True):
                report["rules"][path.stem] = result
                if result["error"]:
                    report["errors"].append(f"{path.stem}: {result['error']}")
                for request in result["proposals"]:
                    _proposal(report, config, sample["current"], path.stem, request)
    for report in reports:
        report["status"] = ("blocked" if report["errors"] else
                            "proposed" if report["proposals"] else "idle")
    return reports
