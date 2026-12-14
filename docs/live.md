# Operating with a Cerbo GX

**Dry runs and replay are the starting point.** Hardware control needs a
separate decision. An accepted GX setting does not prove that the inverter,
battery, grid meter or protection systems will respond as predicted.
OctoSolar cannot establish your permission to export power.

## Before enabling any writes

1. Confirm that your installation uses native VE.Bus ESS, with the correct
   meter, grid code, battery protections and site limits. Check the configured
   reserve, active reserve, export target and native surplus switches in
   Remote Console. Keep a record of the original settings for manual recovery.
2. Check [the four supported controls](cerbo.md). Use the native ESS options
   where possible. Leave fast regulation with the GX. Do not run a competing
   scheduler, grid override or other writer on the same targets.
3. Confirm the [GX identity and login](connection.md) with `octosolar connect`.
   This connection test reads the saved target. It cannot establish write
   permission, the availability of every guard topic or the resulting power flow.
4. Compare actual readings against the entrance meter, inverter and battery
   monitor. OctoViCon can substitute zero for an unavailable power value
   and can show phase L1 ahead of the multi-phase total. A fresh file does
   not prove that each underlying value has just been measured. See the
   [solar reference](solar.md). Never infer spare inverter capacity from
   sunlight alone.
5. Review every enabled rule, its expected changes and its stopping conditions.
   Test clear skies, passing clouds, nighttime, reserve thresholds, loss of
   grid, disconnection and conflicting settings. Replay the **whole enabled
   set** as well as individual rules.

## Authorize only the properties you intend to change

The configuration file is `~/.config/octosolar/config.toml` by default.
Use `octosolar init` once, then edit the existing tables. The following
example keeps live operation off and restricts a possible future write to
a single illustrative reserve value. It is not a recommended battery policy.

```toml
[control]
live = false

[limits]
minimum_soc_percent = [40, 40]
```

Each property needs a two-element inclusive range in native units. Omit any
property you do not want to authorize. No default range permits a write.
A dry run can still show a hypothetical request without permission. Its
`site_limits` field is null. A request outside configured bounds is blocked.
Use `octosolar inspect cerbo --json` to review the catalogue, configured
bounds and current snapshot values together.

```bash
octosolar validate
octosolar rule list
octosolar run --once --dry-run --json
```

## Supervised operation

Only after review, set `live = true` under `[control]`. Stop the automatic
dry-run service, then start a supervised foreground session as the account
that owns the configuration. No live user service is installed by default.

```bash
octosolar disable --now
octosolar run --live
```

Live operation requires an explicitly enabled rule, the exact `--live`
option, a configured GX and site bounds. It rejects `--once` and `--rule`
so that the full set of enabled rules participates in collision checks.
Watch Remote Console and actual power flows during the first changes.
Use Ctrl+C to stop. Return `live` to false and use `octosolar enable --now`
to resume recording in the packaged dry-run service.

Rule enablement is read on each cycle. Editing a file invalidates its approval.
Disabling a rule removes its proposals at the next evaluation. Stop live
operation before editing the configuration. A detected change to the loaded
configuration ends the live run.

## What happens on each cycle

- Both local snapshots must be fresh and connected. Rules may use either
  dataset or both. A missing or stale pair is recorded and blocks evaluation.
  The same file checks apply to replay using each row's captured time.
- A rule error, unknown target, invalid type, unauthorized live target or
  competing values blocks the entire proposed group. Equal requests merge.
  No priority order silently resolves a disagreement.
- Live dispatch compares the GX portal ID with OctoViCon's and checks the
  current data age again. It reads native ESS state from the GX, including
  grid source, Hub4 mode, Dynamic ESS, scheduled charging, load shedding
  and competing overrides. A missing or incompatible required topic prevents
  new changes. This version targets service instance 0 on compatible devices.
- Negative grid targets additionally require a suitable BatteryLife state,
  an acceptable feed-in cap and SOC above the current, active and proposed
  reserves. A negative target can still draw from the battery. Export
  permission and inverter safety limits remain site responsibilities.
- The controller checks saved targets against the snapshot, skips unchanged
  settings and writes persistent changes before a temporary grid target.
  It confirms each setting through a separate MQTT read. **Multiple writes
  are not atomic.** If a later write fails, previous changes can remain.
  Stop and inspect the controller audit and GX before continuing.

## Stop and recover

`grid_setpoint_w` is a temporary override. Propose it on every cycle that
needs it. A missing proposal, blocked cycle or normal shutdown triggers an
attempt to clear the controller's own matching override. A zero proposal
requests zero watts and is different from releasing the target. The saved
grid target is read-only. **Saved changes to minimum SOC and either surplus
switch stay in effect** until changed explicitly.

The controller stores a private recovery record before a grid change.
It checks the configured device and observed override before clearing it.
A different value is left alone. There is no exclusive lock on the GX itself.
Another writer choosing an identical value cannot be distinguished reliably.
Use one controller per installation.

Loss of power, a broken connection or an abrupt process kill can leave an
override active. There is no assumed automatic timeout. Do not rely on
this process for emergency shutoff. Verify a site-specific independent
fallback before unattended use.

1. Check the GX and actual meter first. Resolve any competing writer.
2. Inspect `octosolar status` and `~/.local/state/octosolar/changes.jsonl`.
   Each request has a corresponding verified or unconfirmed event when
   logging succeeds. An unmatched request requires investigation.
3. If a recovery record remains, a new live session is blocked. After
   restoring connectivity and verifying ownership, run
   `octosolar release-override`. This explicit recovery command can clear
   a matching temporary target even with live operation disabled. It never
   resets a saved setting.
4. Check the target, reserve, surplus switches and physical power flows in
   Remote Console. Restore any saved settings deliberately using your
   installation's documented values. Do not resume control until the
   unexpected behaviour is understood.

The audit contains local device identifiers. Keep it private. Use the
[reduced review export](recording.md) to study energy behaviour with an agent.
