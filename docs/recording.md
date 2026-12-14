# Recording and replay

To test a rule against yesterday's clouds, record both monitors together and
replay the file with the rule installed. Each row represents what OctoSolar
could see at one point in time. Replay evaluates decisions using the recorded
clock and never writes to the Cerbo. It cannot predict how a proposed setting
would have changed the battery charge or the next meter reading.

## Automatic collection

While `octosolar run` is running, the default settings collect a pair every
10 seconds and keep 30 UTC days. These sections of
`~/.config/octosolar/config.toml` control collection and freshness.

```toml
[monitor]
interval = 10
solar_max_age = 15
weather_max_age = 30

[recording]
enabled = true
retention_days = 30
```

The default directory is `${XDG_STATE_HOME:-$HOME/.local/state}/octosolar/recordings`.
Use an absolute `directory` under `[recording]` to choose another location.
An absolute `XDG_CONFIG_HOME` replaces `~/.config`. Restart the monitor
after changing settings. Set `enabled = false` to stop automatic recording.
This leaves existing files in place.

Each day starts a new `octosolar-YYYY-MM-DD.jsonl` at midnight UTC. On a
successful daily write, OctoSolar removes its own marked files older than
the retention window. With `retention_days = 2`, today and yesterday remain.
Keep any long-term copies outside the automatic directory. Manual recordings
are exempt. New recording directories use mode 0700 and files use 0600.

At a 10-second interval a full day has up to 8,640 rows. Multiply the average
line size by this count and by the retention period to budget disk space.
A 10 KiB average uses about 84 MiB per day, or 2.5 GiB over 30 days.
Large installations can produce substantially larger snapshots.

## Collect a specific period

```bash
octosolar record --duration 24h --output monday.jsonl
octosolar replay monday.jsonl
```

For a shorter test, record a cloud passage or a sudden load change. Include
examples at night, under sustained sun and around the battery reserve. Compare
the proposals against what ESS already did. Use `cerbo.now` for time-dependent
rules, so replay sees the same UTC time as the original capture.

## Understand a row

The recording format is UTF-8 JSON Lines, one JSON object per line. Use
`head -n 1 monday.jsonl | jq .` to inspect one locally.

| Field | Meaning |
| --- | --- |
| `schema_version` | Recording schema 1 |
| `timestamp_utc` | Capture time on the OctoSolar host |
| `solar` | Complete OctoViCon status object, including reported ESS settings |
| `weather` | Complete OctoECon status object, including reported sensor channels |
| `errors` | Read errors keyed by source. An unreadable source has an empty object for that row. |
| `_octosolar_daily` | Private retention marker on automatic files |

The input files update independently. Their own timestamps can differ. A
recent file cannot establish the age of each underlying radio or MQTT message.
The publication age must be below the configured limit, and a timestamp
more than two seconds ahead of the capture clock is rejected. OctoSolar
checks OctoViCon schema 3 and OctoECon schema 1, the connection flags and
the presence of a dashboard. It also checks the weather stale flag and
last successful observation time against the shorter of the two weather
freshness limits. A measured zero stays zero. A missing reading stays missing.

Replay checks freshness against the capture time using the current settings.
Incomplete monitor pairs are retained to make outages visible. Replay reports
the file and line of any malformed record. If an interrupted write left an
incomplete trailing row after complete rows, replay warns and skips that tail.
The next append repairs the interrupted tail. Each input snapshot is limited
to 2 MiB and a recording row to 6 MiB.

## Share measurements for review

```bash
octosolar share monday.jsonl --output monday-review.jsonl
head -n 1 monday-review.jsonl | jq .
```

The share command creates a **local** file with selected numerical battery,
power flow, ESS, system, override and weather fields, connection health and
timestamps. It excludes portal IDs, addresses, device and sensor names,
optional sensor groups and arbitrary messages. Check the result before
giving it to an agent. Energy use and timestamps can still reveal household
activity. Replay rules that depend on omitted fields against the original
private file.

For a focused review, ask the agent to identify intervals of battery
discharge during export, compare them with changes in sunlight and load,
and propose a rule plus test cases. Supply operating constraints separately.
A recorded export level alone cannot establish the permitted export limit.
