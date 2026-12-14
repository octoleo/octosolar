# Try the rules offline

[day.jsonl](../examples/day.jsonl) contains eight independent, synthetic
observations in UTC. Choose your own site limits. The example numbers only
illustrate decisions. Both control examples change saved ESS settings if separately
authorized for live use. Disabling a rule does not undo a saved change.

With OctoSolar installed, run this from the repository root. The subshell
uses a temporary profile and never enables the control examples.

```bash
(
    set -eu
    profile=$(mktemp -d)
    trap 'rm -rf -- "$profile"' EXIT
    export XDG_CONFIG_HOME="$profile"
    rules="$XDG_CONFIG_HOME/octosolar/rules"
    mkdir -p -m 700 "$rules"
    cp examples/*.py "$rules/"
    for name in weather_signal weather_reserve native_surplus; do
        octosolar validate --rule "$name"
        octosolar replay examples/day.jsonl --rule "$name" --json
    done
)
```

## Expected results

- [weather_signal](../examples/weather_signal.py) reads weather alone and
  only adds notes. At 12:00 the sensor is missing. At 20:00 it measures zero.
- [weather_reserve](../examples/weather_reserve.py) combines battery charge
  and irradiance. At 11:00 it proposes raising the configured minimum from
  30% to 40% in weak light. At 11:30 the saved minimum already meets the
  target. The rule never lowers the reserve. It skips strong light, zero
  light, charge outside 40–60% and missing measurements.
- [native_surplus](../examples/native_surplus.py) reads the solar system
  alone. At 15:00 an explicit zero feed-in cap coincides with both native
  surplus switches permitting feed-in. It proposes `dc_feed_in_excess = 0`
  and `ac_prevent_feedback = 1`. At 20:00 both switches already restrict
  feed-in. Changing these switches alone cannot guarantee zero export.

Expect zero writes for every row. Each evaluation uses the settings in that
row. A proposed change never carries over into the next sample. Even a
single passing cloud can satisfy a light threshold. Review your own
[recordings](recording.md) before adopting a policy.

## Try the observation rule with your monitors

With both monitors running, copy only the note-taking example to your
normal profile. Preserve any existing rule with the same name.

```bash
rules="${XDG_CONFIG_HOME:-$HOME/.config}/octosolar/rules"
mkdir -p -m 700 "$rules"
cp -i examples/weather_signal.py "$rules/"
octosolar run --dry-run --once --rule weather_signal --json
```

After reviewing the file, `octosolar rule enable weather_signal` approves it
for regular evaluation. Use `octosolar rule disable weather_signal` to stop
including it. See the [rule guide](rules.md) for the approval process.

## Ask an agent to review the results

Provide the rule file, the intended behaviour and a checked copy of the
replay report. Try asking the agent to review each decision.

> Read AGENTS.md, docs/rules.md and docs/cerbo.md. Compare each proposal
> with the recorded inputs and my operating constraints. Identify unexpected
> actions, missed conditions and missing data. Supply a revised rule and
> tests for the boundaries. Leave the rule disabled and do not change my GX.
