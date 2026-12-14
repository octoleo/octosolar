# Writing and testing rules

A rule is a Python file with one entry point, `evaluate(solar, weather, cerbo)`.
It reads a pair of snapshots and can propose several changes. OctoSolar
decides whether any proposal is eligible for a write. Start by checking
the measurements and the rule's decisions in a dry run.

## Write a first rule

Inspect your actual data with `octosolar inspect solar`, `octosolar inspect weather`
and `octosolar inspect cerbo`. The field references describe [OctoViCon](solar.md),
[OctoECon](weather.md) and [Cerbo properties](cerbo.md).

Create the directory for your account.

```bash
rules="${XDG_CONFIG_HOME:-$HOME/.config}/octosolar/rules"
mkdir -p -m 700 "$rules"
```

Save this observation rule as `$rules/daylight.py`. It compares battery charge
and measured irradiance without asking for a device change. The two thresholds
are illustrative.

```python
def evaluate(solar, weather, cerbo):
    soc = solar.dashboard.battery.soc_percent
    light = weather.dashboard.solar.radiation_w_m2
    if soc is None or light is None:
        cerbo.note("Missing charge or irradiance")
        return

    if soc >= 98 and light >= 800:
        cerbo.note(f"High charge and sunlight at {cerbo.now.isoformat()}")
    else:
        cerbo.note("Outside the observation window")
```

Use one regular UTF-8 file per rule, up to 64 KiB. A name starts with a
letter or digit and can include letters, digits, underscores and hyphens,
up to 64 ASCII characters before the `.py` suffix. Use the name without
the suffix in commands.

## Test before enabling

```bash
octosolar validate --rule daylight
octosolar run --once --dry-run --rule daylight --json
octosolar replay monday.jsonl --rule daylight --json
```

Use a [recording](recording.md) you collected for the last command. Validation
loads the file and checks its entry point. A dry run exercises the function
on a sample. Replay checks the same function across recorded samples. It
cannot predict the physical effect a change would have had on later samples.

For the example above, check these cases in the reported inputs and notes.

| Charge | Irradiance | Expected decision |
| --- | --- | --- |
| 98% | 800 W/m² | High charge and sunlight |
| 97.9% | 800 W/m² | Outside the window |
| 99% | 0 W/m² | Outside the window |
| 99% | Missing | Missing charge or irradiance |

All four cases should generate zero proposals. Check the report for errors
and inspect what changed at each boundary. Before sharing it with an agent,
review inputs and messages for personal data. Provide the exact rule,
intended behaviour and a few representative results. An agent can help
compare expectations with the recorded decisions.

## Rule API

| Expression | Behaviour |
| --- | --- |
| `solar.dashboard.battery.soc_percent` | Get a required field. A missing key raises an error with the path. |
| `weather.sensors.get("ch_soil", ())` | Get an optional group. Use the default only if the key is absent. |
| `solar.dashboard.grid.meters["0"]` | Look up a key by string, including a device instance when present. |
| `cerbo.now` | Time of the sample as a timezone-aware Python UTC datetime. |
| `cerbo.current("minimum_soc_percent")` | Observed value or `None` if unavailable. This lookup uses the supplied data. |
| `cerbo.note("reason")` | Record why the rule acted or abstained. |
| `cerbo.propose(name, value, reason="")` | Submit one proposed target using a name and units from the Cerbo reference. |

JSON objects support dot access, square brackets, `.get()`, `.items()`,
`.values()` and iteration over keys. For a key named `items`, use
`obj["items"]`. JSON arrays appear as tuples. JSON null becomes Python
`None`. Test explicitly for `None` so zero readings remain meaningful.
Check for disconnected equipment and missing sensors in the relevant
field reference. Treat both snapshots as read-only.

For a control rule, calculate the desired target from your reviewed policy,
check its units and compare it with the observed setting. This helper
shows how to propose a minimum charge setting once a target has been chosen.

```python
def request_reserve(cerbo, target, reason):
    current = cerbo.current("minimum_soc_percent")
    if current is None:
        cerbo.note("Configured reserve unavailable")
    elif target != current:
        cerbo.propose("minimum_soc_percent", target, reason=reason)
```

Call helpers from `evaluate`. Return no value. Multiple proposals are
possible in a single evaluation. An exception discards that sample's
proposals from this rule. The report includes the rule's accessed scalar
values, notes, proposals and any error. Use explicit notes to explain
conditions that did not match. Check the [Cerbo reference](cerbo.md)
for limits, conflicts and persistence before considering live control.

## Enable or disable

```bash
octosolar rule enable daylight
octosolar rule list
octosolar rule disable daylight
```

New rules begin disabled. An explicit `--rule` selects one for testing.
Enabling records a SHA-256 digest of the validated file in `.enabled/`.
Edited content requires approval again. Disabling removes the approval.
This protects against accidental edits during operation. Anyone who can
modify your account's files can also change approvals. Enabling a rule
and authorizing live operation are separate decisions.

## Execution model

Each sample starts with fresh rule globals. Use `cerbo.now` for time logic,
including during replay. Avoid system time, random choices and module state.
The worker supports Python expressions, functions, loops, comprehensions,
common built-ins such as `min`, `max`, `round`, `abs`, `sum` and `len`,
and imports of `math` and `datetime`. Put helpers in the same file.

The controller launches an isolated Python worker with a minimal environment.
Linux seccomp denies filesystem access, networking and process creation
before the worker loads a rule. An unavailable filter prevents execution.
Each worker handles one rule and up to 64 samples, with limits of 2 CPU
seconds, 5 elapsed seconds, 256 MiB of address space and 1 MiB of output.
Keep notes short. Only the controller can send approved requests to the
Cerbo. Review rule code even when using an isolated worker.
