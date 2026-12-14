# Cerbo GX property reference

This catalogue targets a VE.Bus system running native Victron ESS. The GX
continues to regulate the inverter. OctoSolar can request a grid target,
adjust the configured reserve or change the native surplus PV switches.
It never selects External Control, edits BatteryLife state or commands an
individual inverter phase.

Run `octosolar inspect cerbo` to review property names. In a Python rule,
`cerbo.current(name)` reads the captured value. A missing measurement is
`None`. A zero can be a real setting. Do not use `value or default` to
choose between the two.

```python
def evaluate(solar, weather, cerbo):
    base = cerbo.current("saved_grid_setpoint_w")
    override = cerbo.current("grid_setpoint_w")
    if base is None:
        cerbo.note("Saved grid target unavailable")
        return
    cerbo.note(f"Saved target {base} W, observed override {override}")
```

A rule calls `cerbo.propose(name, value, reason)` to submit a request.
It has no access to MQTT. The trusted controller checks the proposal against
the property catalogue and the operator's permitted range. Consult the
[live control guide](live.md) before allowing any changes.

## Properties that accept proposals

| Rule name | Values and effect | Retention on the GX |
| --- | --- | --- |
| `grid_setpoint_w` | Whole watts. Positive requests grid import, negative requests export, zero targets net balance. | Volatile override |
| `minimum_soc_percent` | Whole percentage points, 0–100. Configured ESS reserve while the grid is available. | Saved setting |
| `dc_feed_in_excess` | Integer 1 allows DC-coupled solar surplus feed-in. Integer 0 turns this feature off. | Saved setting |
| `ac_prevent_feedback` | Integer 1 prevents AC-coupled solar surplus feed-in. Integer 0 allows it. | Saved setting |

For watts and percentages, a calculation returning `40.0` is acceptable.
Convert fractional results deliberately before proposing them. Use integer
flags, never Python booleans or strings. The two switches have **opposite
polarity**. The names reflect Victron's underlying settings.

Every live property requires its own inclusive range in `[limits]`.
Choose bounds appropriate to the installation. A narrower range can permit
only one direction, for example `ac_prevent_feedback = [1, 1]` can only
request that the AC surplus feature be disabled.

### Choosing the right control

- **Use native ESS surplus feed-in first.** If the system already exports
  excess PV appropriately, leave the target alone. Turning the surplus
  switches off does not guarantee zero export. Check the existing target,
  meter location, inverter capabilities, configured cap and permitted grid
  connection. AC-coupled PV limiting requires compatible equipment.
- **A negative target can discharge a battery.** Sunlight alone does not
  establish spare electrical power. Compare actual production, load,
  battery power, meter flow and reserve. Confirm site limits independently.
- **Preserve the operator's baseline.** The grid override is one system
  target on compatible Venus OS 3.50+ VE.Bus installations. Phase regulation
  remains with the GX. The saved target stays separate. A zero override
  requests zero watts. Clearing an owned override uses a verified null
  value, which allows ESS to resume its saved target. Rules cannot send
  null. A missing snapshot field alone cannot prove that an override is free.
- **Plan for connection loss.** Volatility offers no guaranteed expiry
  interval. Do not rely on loss of MQTT contact to clear a change. Verify
  the target and the physical meter independently after interruption.
  Saved settings can survive restarts. Avoid writing them on every poll.
- **Respect BatteryLife.** The active reserve can exceed the configured
  minimum. Changing the configured percentage is not a command to change
  the battery management system's physical limits.

## Observations and live checks

The table gives the field in OctoViCon's `solar.dashboard`. Some
controller checks require a fresh GX read because the OctoViCon snapshot
does not include the field. Those values are unknown during ordinary
file-only replay. Do not infer permission from a missing value.

| Rule name | OctoViCon field | Interpretation |
| --- | --- | --- |
| `grid_setpoint_w` | `hub4.overrides.setpoint_w` | Temporary target if observed |
| `minimum_soc_percent` | `ess.battery_life.minimum_soc_limit_percent` | Configured reserve |
| `dc_feed_in_excess` | `ess.overvoltage_feed_in` | 1 permits |
| `ac_prevent_feedback` | `ess.prevent_feedback` | 1 prevents |
| `saved_grid_setpoint_w` | `ess.ac_power_setpoint_w` | Persistent grid target, read-only here |
| `max_feed_in_power_w` | `ess.max_feed_in_power_w` | System feed-in cap in watts. −1 indicates no configured cap there. |
| `hub4_mode` | `ess.mode` | 1 phase compensation, 2 individual phases, 3 external control |
| `battery_life_state` | `ess.battery_life.state_code` | Numeric state described below |
| `soc_percent` | `battery.soc_percent` | Battery state of charge |
| `grid_source` | `system.active_source_code` | 1 grid, 2 generator, 3 shore, 240 disconnected |
| `pv_limiter_active` | `hub4.pv_power_limiter_active` | 1 indicates PV feed-in limiting |
| `force_charge` | `hub4.overrides.force_charge` | 0 neutral |
| `feed_in_override` | `hub4.overrides.feed_in_excess` | 0 follow settings, 1 restrict, 2 permit |
| `discharge_override_w` | `hub4.overrides.max_discharge_power_w` | −1 neutral |
| `active_soc_limit_percent` | GX only | Current ESS reserve |
| `dynamic_ess_mode` | GX only | 0 off, 1 automatic, 4 Node-RED |
| `scheduled_charge` | GX only | 1 charging window active |
| `load_shedding_active` | GX only | 0 inactive |

For VE.Bus, BatteryLife states 1–8 represent the BatteryLife algorithm.
State 1 is restart, 2–4 cover normal operation, and 5–8 cover restricted
discharge, force charge, sustain or low SOC charging. State 9 keeps the
batteries charged. States 10–12 represent optimized operation **without**
BatteryLife. Use the numeric code when interpreting recordings. The
BatteryLife `soc_limit_percent` field is an algorithm value and cannot
substitute for the active reserve.

## Source and protocol verification

The exact service suffixes and snapshot fields live in
[`catalog.py`](../octosolar/catalog.py). The catalogue uses the standard GX
instance 0 for `system`, `settings` and `hub4`. Confirm the service
instances and available paths on the target device. MQTT uses native
D-Bus units. Do not apply Modbus register scale factors to these values.

- [Victron ESS Mode 2 control points](https://www.victronenergy.com/live/ess:ess_mode_2_and_3) describes grid target signs and native feed-in controls.
- [Victron GX register and D-Bus mappings](https://github.com/victronenergy/dbus_modbustcp/blob/205bf75ecfc4e6263a3d36db5b5c1ee19f38f74d/attributes.csv) identifies the saved setting and volatile Hub4 override as separate paths.
- [GX feed-in settings](https://github.com/victronenergy/gui-v2/blob/54ea3f95f3b002ec67fac669baf9b0cb658d836f/pages/settings/PageSettingsHub4Feedin.qml) documents the inverted AC switch.
- [Victron BatteryLife delegate](https://github.com/victronenergy/dbus-systemcalc-py/blob/274cf3271d9bf538f5f498c1057e8c38879bd6e1/delegates/batterylife.py) defines state codes and the active reserve.
- [Victron VE.Bus Dynamic ESS delegate](https://github.com/victronenergy/dbus-systemcalc-py/blob/4e685397c92b2002123ac691c0d9623df0f15b73/delegates/dynamicess.py#L474-L478) shows the override values used on deactivation.
- [Victron FlashMQ protocol](https://github.com/victronenergy/dbus-flashmq/tree/88d485fe45a0573940a0d7ab84fa2827a467bb9d) and [JSON conversion](https://github.com/victronenergy/dbus-flashmq/blob/88d485fe45a0573940a0d7ab84fa2827a467bb9d/src/vevariant.cpp#L170-L245) describe typed reads and writes including explicit null.
