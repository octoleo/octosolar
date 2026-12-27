# OctoSolar

OctoSolar evaluates Python rules against local OctoViCon and OctoECon readings.
It records observations, replays them for analysis and can request changes
to supported Victron ESS settings on a Cerbo GX. Dry run is the default.

> [!WARNING]
> With great power comes great responsibility. An incorrect rule can discharge
> your battery, export power unexpectedly or damage equipment. You are responsible
> for your rules, installation, operating limits and permission to export.
> Review code, run simulations and verify behaviour on your installation before
> enabling writes. The authors provide no warranty and accept no liability for
> damage caused by misconfiguration or misuse to the extent permitted by law.
> See the [Apache 2.0 license](LICENSE).

## Start with a day of observations

Run OctoSolar as the same desktop user as
[OctoViCon](https://github.com/octoleo/octovicon) and
[OctoECon](https://github.com/octoleo/octoecon). It reads their two local
files every 10 seconds by default.

- `${XDG_CACHE_HOME:-$HOME/.cache}/octovicon/status.json` supplies energy, battery and ESS data.
- `${XDG_CACHE_HOME:-$HOME/.cache}/octoecon/status.json` supplies weather observations and sensor health.

The first useful question is what native ESS already does during strong sun,
passing clouds and high loads. You can record and review those conditions
without enabling any rules or signing in to the GX. OctoSolar uses measured
weather. It does not fetch a forecast.

### Install on Ubuntu

Build from a checkout on Ubuntu 24.04 Noble or 26.04 Resolute.

```bash
bash scripts/build-deb.sh
sudo apt install "./dist/octosolar_$(cat VERSION)_all.deb"
```

For updates through the signed
[OctoLeo APT feed](https://get.vastdevelopmentmethod.com/assets/install.html?owner=octoleo),
configure it once per machine. From a trusted checkout,
`sudo bash scripts/configure-vdm-apt.sh` verifies the signing key and sets
the native architecture automatically.

Even for a package marked `all`, use the native architecture shown by
`dpkg --print-architecture`. On amd64, check the OctoLeo entry in
`/etc/apt/sources.list.d/` to avoid requests for the `i386` index.
Keep the existing suite and keyring and use only one source.

- In the website’s `.sources` block, add `Architectures: amd64` above `Signed-By:` if missing.
- In `gitea.list`, put `arch=amd64` before `signed-by=` inside the brackets on the OctoLeo line.

Then run `sudo apt update && sudo apt install octosolar`.

For a source checkout, use `./bin/octosolar` with Python 3.12 or newer,
libseccomp2, and python3-paho-mqtt for GX access.

### Start recording

With both monitors running, use these commands as your normal user.

```bash
octosolar init
octosolar inspect solar
octosolar inspect weather
octosolar inspect cerbo
octosolar run --once --dry-run --json
octosolar enable --now
octosolar status
```

The packaged service runs in dry mode when you log in. It records even
with no rules enabled. An existing configuration is never overwritten by
`init`. The `inspect cerbo` command uses the local snapshot and catalogue.
It does not send device requests.

Automatic files use UTC dates and a configurable 30-day retention period.
A daily file contains up to 8,640 pairs at the default interval. Plan for
disk use based on your own file sizes. Outages are recorded too.

| User file | Purpose |
| --- | --- |
| `~/.config/octosolar/config.toml` | Polling, retention, optional Cerbo identity and site limits |
| `~/.config/octosolar/rules/*.py` | User-authored Python rules |
| `~/.local/state/octosolar/recordings/octosolar-YYYY-MM-DD.jsonl` | Automatic paired observations |
| `~/.local/state/octosolar/status.json` | Last decision report, inputs, reasons and any verified writes |
| `~/.local/state/octosolar/changes.jsonl` | Private audit of live requests and confirmations |

Absolute XDG config, cache and state variables override the default directories.
See [recording and replay](docs/recording.md) for retention settings and
manual recordings.

## Write a rule or ask an agent

A rule receives `solar`, `weather` and `cerbo`. The first two expose the
monitor data. The third provides captured settings, a clock and a way to
request changes. This observation rule only records what it finds.

```python
def evaluate(solar, weather, cerbo):
    soc = solar.dashboard.battery.soc_percent
    light = weather.dashboard.solar.radiation_w_m2
    if soc is None or light is None:
        cerbo.note("Missing SOC or sunlight")
        return
    cerbo.note(f"Battery {soc}% under {light} W/m²")
```

Try the [offline walkthrough](docs/example.md) with the eight supplied
observations, including examples that propose a saved battery reserve and
two native ESS switches. No physical gateway is needed. The examples are
also installed under `/usr/share/doc/octosolar/examples/`.

For an agent, start with [AGENTS.md](AGENTS.md) and the operating limits
you have verified. A useful first request is the following.

> Review this reduced recording for times when the battery discharged during
> export. Compare solar production, load and measured sunlight. Explain what
> native ESS is already handling. Write a rule that reports those intervals
> without changing anything, include boundary tests and show the replay results.

Use the [rule guide](docs/rules.md), [solar fields](docs/solar.md),
[weather fields](docs/weather.md) and [Cerbo catalogue](docs/cerbo.md).
Rules run in separate resource-limited processes without direct device or
filesystem access. Review the code before approving it.

### Test a rule before enabling it

These commands use the installed observation example. A single dry preview
can run alongside the service. It leaves the running service's files alone.

```bash
rules="${XDG_CONFIG_HOME:-$HOME/.config}/octosolar/rules"
cp -i /usr/share/doc/octosolar/examples/weather_signal.py "$rules/"
octosolar validate --rule weather_signal
octosolar run --dry-run --once --rule weather_signal --json
octosolar replay /usr/share/doc/octosolar/examples/day.jsonl --rule weather_signal --summary
octosolar rule enable weather_signal
octosolar rule list
```

An edited rule needs approval again. Use `octosolar rule disable weather_signal`
to stop evaluating it. Rule approval alone never turns on live control.

### Compare the whole rule set

```bash
octosolar record --duration 24h --output monday.jsonl
octosolar replay monday.jsonl --summary
octosolar replay monday.jsonl --json > monday-decisions.jsonl
octosolar share monday.jsonl --output monday-review.jsonl
```

Replay uses each captured timestamp. It shows which requests the rules would
have made. It cannot predict how the physical installation would have reacted.
The share command creates a local numerical extract without device names,
addresses or portal IDs. Inspect it before sending it to anyone. Keep raw
recordings, login files and unreviewed reports private.

## Cerbo GX operation

OctoSolar follows OctoViCon's HTTPS login and verified MQTT over WebSocket
flow with its own private session and certificate pins. It can request a
temporary grid target, a saved minimum SOC and the native AC and DC surplus
settings. It never replaces the saved grid target. The GX retains native ESS
regulation. A negative grid target can discharge the battery.

Read [connection and certificate verification](docs/connection.md) and
[live operation and recovery](docs/live.md) before considering writes.
Live operation requires explicit property limits, a configuration opt-in
and a separate live command. Multiple writes can partially succeed.
A connection failure can leave a grid override active. Do not rely on
automatic expiry. Verify actual behaviour and recovery on your equipment.

## Maintenance

Use `man octosolar`, `octosolar logs --follow` and `octosolar restart`.
Before removal, stop any live session and verify the GX settings. Run
`octosolar disable --now` and `sudo apt remove octosolar`. Your rules,
recordings and user settings remain on disk.

Run `python3 -m unittest discover -s tests -v` with OpenSSL, libseccomp2
and Paho installed. Integration tests use a simulated local GX. GitHub Actions
builds one package and tests APT installation, systemd operation, replay
and removal on both Ubuntu versions. A separate manual publication workflow
on `main` uses the `vdm-packages` environment, `VDM_PACKAGES_USER` variable
and `VDM_PACKAGES_TOKEN` secret to publish the tested package and verify the
signed feed before creating the GitHub release.
