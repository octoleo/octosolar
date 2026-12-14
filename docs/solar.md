# Solar fields for Python rules

`solar` is the [OctoViCon 3.0.1 status object](https://github.com/octoleo/octovicon/blob/29a010d8468a0548dfc19cbcdb55362c8360ce84/src/octovicon.py#L1360-L1597), schema 3. Its default source is `${XDG_CACHE_HOME:-$HOME/.cache}/octovicon/status.json`. Use these commands to discover what your installation actually reports.

```bash
octosolar inspect solar
octosolar inspect solar --json
```

Read a field with its full Python path in [a rule](rules.md). This example only records a note.

```python
def evaluate(solar, weather, cerbo):
    soc = solar.dashboard.battery.soc_percent
    reserve = solar.dashboard.ess.battery_life.minimum_soc_limit_percent
    if soc is None or reserve is None:
        cerbo.note("Missing SOC or configured reserve")
        return
    cerbo.note(f"SOC {soc}%, configured reserve {reserve}%")
```

Use [the Cerbo catalogue](cerbo.md) for proposals. A readable field alone never implies write access. [Weather fields](weather.md) describe the independent station input.

## Start with these readings

| Python path | Unit | Interpretation |
| --- | --- | --- |
| `solar.dashboard.battery.soc_percent` | % | Reported state of charge, 0 to 100 |
| `solar.dashboard.battery.soh_percent` | % | State of health, when reported |
| `solar.dashboard.power_flow.battery_power_w` | W | Positive charging, negative discharging |
| `solar.dashboard.power_flow.grid_power_w` | W | Positive import, negative export. May represent L1 only |
| `solar.dashboard.power_flow.solar_total_power_w` | W | Sum of available AC and DC solar production |
| `solar.dashboard.power_flow.home_load_w` | W | AC consumption, with output-only fallback |
| `solar.dashboard.system.active_source_code` | integer | 1 indicates grid. Other inputs require separate handling |
| `solar.dashboard.ess.ac_power_setpoint_w` | W | Saved target. A negative target requests export |
| `solar.dashboard.ess.battery_life.minimum_soc_limit_percent` | % | Configured minimum SOC while the grid is available |
| `solar.dashboard.ess.battery_life.state_code` | integer | Native BatteryLife or SOC guard state |
| `solar.dashboard.hub4.pv_power_limiter_active` | flag | PV limiter indication when the service is present |

### Avoid four common mistakes

1. **Treating zero as proof of a measurement.** The producer can substitute 0 W for missing grid, battery or home-load totals. Positive and negative split fields can also default to 0. Some totals include only available components. Preserve `None` and cross-check a site-specific source before drawing conclusions.
2. **Treating L1 as the site total.** In the [synthetic upstream fixture](https://github.com/octoleo/octovicon/blob/29a010d8468a0548dfc19cbcdb55362c8360ce84/tests/fixtures/cerbo-snapshot.json), L1 is −220 W, L2 is +270 W and L3 is +80 W. The summary shows −220 W while the three-phase total and meter both show +130 W. Identify the entrance meter and its phase coverage. Never add two meters that measure the same power.
3. **Confusing the saved minimum with the active reserve.** BatteryLife can raise the working minimum. The GX's actual `/Control/ActiveSocLimit` is absent from this snapshot schema. Do not reconstruct it from the saved settings. Use the [native ESS safeguards](cerbo.md).
4. **Inferring spare power from sunlight alone.** The power values are observations, potentially sampled at different times. A requested export can draw from the battery. Check actual grid flow, battery direction, load and PV behaviour over time. [Replay](recording.md) evaluates decisions against recorded inputs and cannot predict a new physical response.

## Reading conventions

Fields below are relative to the named object. For example, `soc_percent` under `solar.dashboard.battery` means `solar.dashboard.battery.soc_percent`. Dynamic instance IDs are **strings**. Read optional objects with `.get()`, then check for `None`. For example, this fragment reports each meter without assuming an instance number.

```python
for instance, meter in solar.dashboard.grid.meters.items():
    watts = meter.get("power_w")
    if watts is not None:
        cerbo.note(f"Meter {instance} reported {watts} W")
```

A measurement is normally an integer or float. Check for unexpected types if a device reports a raw value. An absent measurement usually appears as `None` or an absent record. A flag is typically 0 or 1 and some devices send booleans. Codes are numeric enums. Labels, names and IDs are usually strings. Count fields are integers.

| Field suffix | Unit |
| --- | --- |
| `_w`, `_va`, `_kwh` | Watts, volt-amperes, kilowatt-hours |
| `_v`, `_a`, `_ah`, `_hz` | Volts, amperes, ampere-hours, hertz |
| `_percent`, `_percentage`, `_c` | Percent, percent, °C |
| `_seconds`, `_bytes` | Seconds, bytes |

`power_factor` is dimensionless. `alarms_active` is a sequence of active alarm names. Direction labels apply a ±5 W idle band. Use numeric fields for exact comparisons.

### Snapshot and connection

| Object | Fields | Meaning |
| --- | --- | --- |
| `solar` | `schema_version`, `timestamp_utc` | Integer schema number and UTC file publication time as an ISO string |
| `solar.connection` | `connected` | Boolean MQTT connection flag |
| `solar.connection` | `host`, `url`, `portal_id` | GX host, WebSocket endpoint and installation identifier |
| `solar.connection` | `message_count`, `topic_count`, `service_counts` | Message and topic counts plus counts by service type |
| `solar.connection` | `raw_output_enabled`, `raw_output_file` | Diagnostic flag and optional local path |

A fresh file can contain older MQTT values. The monitor's per-topic timestamps live outside this schema. Connection status and file age cannot establish individual sensor freshness. Treat site identifiers, notification details and local paths as private when sharing observations.

### System and power flow

`solar.dashboard.system` contains `state_code`, `state_name`, `active_source_code`, `active_source_name`, `connected` and `buzzer_state`. The source codes recognized by this producer are 0 unavailable, 1 grid, 2 generator, 3 shore and 240 inverting. The system state falls back to a battery state when the system state is missing. The system connection flag is separate from the monitor's MQTT connection.

| Field in `solar.dashboard.power_flow` | Meaning |
| --- | --- |
| `solar_total_power_w`, `solar_dc_mppt_power_w`, `solar_ac_pv_inverter_power_w` | Combined solar and its DC and AC components |
| `solar_ac_pv_on_grid_power_w`, `solar_ac_pv_on_output_power_w`, `solar_ac_pv_on_genset_power_w` | AC PV by connection point |
| `home_load_w`, `home_load_on_output_w`, `home_load_on_input_w` | Consumption total and output/input components |
| `grid_power_w`, `grid_import_power_w`, `grid_export_power_w`, `grid_direction` | Signed grid power, nonnegative magnitudes and import/export/idle label |
| `battery_power_w`, `battery_charge_power_w`, `battery_discharge_power_w`, `battery_direction` | Signed system battery power, nonnegative magnitudes and charging/discharging/idle label |
| `inverter_charger_power_w`, `inverter_charger_charge_power_w`, `inverter_charger_discharge_power_w`, `inverter_charger_direction` | Same convention for inverter/charger DC power |

### Battery

| Fields in `solar.dashboard.battery` | Meaning |
| --- | --- |
| `name`, `service_id`, `active_bms_instance` | Selected battery and BMS identification |
| `soc_percent`, `soh_percent`, `installed_capacity_ah`, `time_to_go_seconds` | Charge, health, capacity and estimated runtime |
| `voltage_v`, `current_a`, `power_w`, `temperature_c`, `state_code` | Active battery values with system fallbacks |
| `charge_power_w`, `discharge_power_w`, `direction` | Nonnegative magnitudes and direction |
| `charge_voltage_v` | Charge voltage from the system service |
| `limits.low_voltage_v`, `limits.max_charge_current_a`, `limits.max_charge_voltage_v`, `limits.max_discharge_current_a` | Reported operating limits |
| `batteries` | Per-instance battery map |

The producer uses specific battery and VE.Bus instances as fallbacks. Verify that the selected service matches your installation. `battery.power_w` can use the active battery's own reading while `power_flow.battery_power_w` uses the system measurement or a voltage × current estimate.

### Grid, production and loads

| Object under `solar.dashboard` | Fields | Meaning |
| --- | --- | --- |
| `grid` | `power_w`, `import_power_w`, `export_power_w`, `direction` | Same grid summary and phase caveat as `power_flow` |
| `grid` | `voltage_v`, `current_a`, `frequency_hz`, `power_factor`, `energy_forward_kwh`, `energy_reverse_kwh` | L1 voltage/current and grid service measurements |
| `grid` | `phases`, `meters` | System grid phases and individual meters |
| `solar` | `total_power_w`, `dc_mppt_power_w`, `dc_mppt_current_a`, `ac_pv_inverter_power_w` | Total, DC PV and AC PV, e.g. `solar.dashboard.solar.total_power_w` |
| `solar` | `ac_pv_on_grid_power_w`, `ac_pv_on_output_power_w`, `ac_pv_on_genset_power_w` | AC PV by connection point |
| `solar` | `pv_inverter_power_w`, `solar_charger_power_w` | Inverter readings and linked charger yield sums. These can overlap the totals |
| `solar` | `pv_inverters`, `solar_chargers` | Per-instance device maps |
| `loads` | `home_load_w`, `consumption_on_input_w`, `consumption_on_output_w` | Total and per-side loads |
| `loads` | `consumption_phases`, `consumption_on_input_phases`, `consumption_on_output_phases` | Phase maps |

### AC and DC

`solar.dashboard.ac` has these phase maps.

- `active_input_phases`, `grid_phases`, `genset_phases`
- `consumption_phases`, `consumption_on_input_phases`, `consumption_on_output_phases`
- `pv_on_grid_phases`, `pv_on_output_phases`, `pv_on_genset_phases`

A phase map only includes observed phases, keyed by `L1`, `L2` or `L3`. Each phase can contain `voltage_v`, `voltage_line_to_line_v`, `current_a`, `power_w`, `apparent_va`, `frequency_hz`, `power_factor`, `energy_forward_kwh` and `energy_reverse_kwh`. For instance, `solar.dashboard.ac.grid_phases.L1.power_w` is L1 only.

`solar.dashboard.dc` has the following readings.

| Fields | Meaning |
| --- | --- |
| `system_power_w`, `battery_voltage_v`, `battery_current_a`, `battery_power_w` | DC system and battery |
| `vebus_power_w`, `vebus_current_a`, `inverter_charger_power_w`, `inverter_charger_current_a` | VE.Bus and inverter/charger, which may use the same source |
| `charger_power_w`, `alternator_power_w`, `fuel_cell_power_w` | Other DC sources |

### ESS and BatteryLife

| Fields in `solar.dashboard.ess` | Meaning |
| --- | --- |
| `mode`, `battery_use` | GX Hub4 mode and battery-use codes |
| `run_without_grid_meter`, `grid_meter_required` | Meter configuration flags |
| `ac_power_setpoint_w`, `ac_input_limit_a`, `ac_export_limit_w`, `max_feed_in_power_w` | Saved target and configured limits |
| `max_charge_power_w`, `max_discharge_power_w`, `max_charge_percentage`, `max_discharge_percentage` | Power and percentage ceilings as supplied by the GX |
| `prevent_feedback`, `overvoltage_feed_in` | AC PV feedback blocking and DC PV excess feed-in flags. Their polarities differ |
| `pv_power_setpoint_offset_w` | PV setpoint offset |
| `battery_life.state_code`, `battery_life.state_name` | Native state and the monitor's display label |
| `battery_life.minimum_soc_limit_percent`, `battery_life.soc_limit_percent` | Configured minimum and BatteryLife's stored limit |
| `battery_life.flags`, `battery_life.discharged_time` | Bit mask and upstream discharge timestamp in Unix seconds |

Prefer the native state code. OctoViCon 3.0.1 labels code 10 incorrectly. Victron's [BatteryLife implementation](https://github.com/victronenergy/dbus-systemcalc-py/blob/274cf3271d9bf538f5f498c1057e8c38879bd6e1/delegates/batterylife.py) groups 10–12 under SOC guard, the optimized mode without BatteryLife. The [VE.Bus ESS manual](https://www.victronenergy.com/upload/documents/Energy_Storage_System/6292-ESS_Design_and_Installation_Manual_-_VE_Bus-pdf-en.pdf#page=20) explains how active and configured limits differ.

| Code | Native meaning |
| --- | --- |
| 0, 1 | Disabled, restart |
| 2, 3, 4 | BatteryLife default, absorption, float |
| 5, 6, 7, 8 | Discharged, force charge, sustain, low-SOC charge |
| 9 | Keep batteries charged |
| 10, 11, 12 | SOC guard default, discharged, low-SOC charge |

`solar.dashboard.hub4` may be an empty object. Where supported, it has `product_name`, `max_charge_power_w`, `max_discharge_power_w`, `pv_disable`, `pv_power_limiter_active`, `alarms_active` and `overrides`. The override object has `setpoint_w`, `feed_in_excess`, `force_charge`, `max_charge_power_w` and `max_discharge_power_w`. A missing or null override in a file cannot establish exclusive ownership of a GX setting. Read `cerbo.current("grid_setpoint_w")` for the observed temporary override and `cerbo.current("saved_grid_setpoint_w")` for the stored target.

## Per-device fields

Every map below starts at `solar.dashboard` and uses a **string instance key** for its records. Every record has `name` and `product_name`. The fields in a row are additional fields on one record. For example, after checking that the instance exists, use `solar.dashboard.grid.meters["40"].power_w` for instance 40. The number 40 is only an example from the synthetic fixture.

### Battery and grid devices

| Instance map | Fields | Meaning |
| --- | --- | --- |
| `battery.batteries` | `connected`, `soc_percent`, `soh_percent`, `voltage_v`, `current_a`, `temperature_c` | Device state and measurements |
| `battery.batteries` | `power_w`, `charge_power_w`, `discharge_power_w`, `direction` | Signed DC power and positive magnitudes |
| `battery.batteries` | `installed_capacity_ah`, `capacity_ah`, `low_voltage_limit_v`, `max_charge_current_a`, `max_charge_voltage_v`, `max_discharge_current_a`, `alarms_active` | Capacity, reported limits and alarms |
| `grid.meters` | `connected`, `power_w`, `import_power_w`, `export_power_w`, `direction` | Meter total or sum of available phases, signed and split |
| `grid.meters` | `voltage_v`, `current_a`, `neutral_current_a`, `frequency_hz`, `power_factor` | L1 voltage and current, neutral and meter data |
| `grid.meters` | `energy_forward_kwh`, `energy_reverse_kwh`, `number_of_phases`, `phases`, `alarms_active` | Meter counters, phase count, phase map and alarms |

### PV devices

| Instance map | Fields | Meaning |
| --- | --- | --- |
| `solar.pv_inverters` | `connected`, `status_code`, `status_name`, `position`, `fronius_device_type`, `measurement_model`, `limiter_model` | Connection, status, location and model codes |
| `solar.pv_inverters` | `power_w`, `voltage_v`, `current_a`, `frequency_hz`, `energy_forward_kwh` | AC power, L1 electrical quantities, frequency and generation counter |
| `solar.pv_inverters` | `max_power_w`, `power_limit_w`, `number_of_phases`, `phases` | Capacity, limit and phase data |
| `solar.solar_chargers` | `connected`, `state_code`, `state_name`, `mode` | Charger state, label and operating mode |
| `solar.solar_chargers` | `pv_voltage_v`, `battery_voltage_v`, `battery_temperature_c`, `charge_current_a` | PV input and battery output |
| `solar.solar_chargers` | `yield_power_w`, `link_yield_power_w`, `calculated_charge_power_w` | Device yield, linked yield and voltage × current. These may overlap |
| `solar.solar_chargers` | `yield_today_kwh`, `yield_yesterday_kwh`, `max_power_today_w`, `max_power_yesterday_w`, `max_pv_voltage_today_v`, `max_battery_current_today_a` | Daily counters and peaks |
| `solar.solar_chargers` | `charge_current_limit_a`, `battery_voltage_setting_v` | Reported charger settings |

### VE.Bus

Each instance in `solar.dashboard.vebus` has the following additional fields.

| Fields | Meaning |
| --- | --- |
| `state_code`, `state_name`, `soc_percent`, `alarms_active` | State, SOC and alarm names |
| `dc_voltage_v`, `dc_current_a`, `dc_temperature_c`, `dc_power_w`, `dc_charge_power_w`, `dc_discharge_power_w`, `dc_direction` | DC quantities, signed power and split |
| `active_input_power_w`, `output_power_w`, `active_input`, `output` | AC totals and phase maps |
| `current_limit_a`, `number_of_phases`, `nominal_inverter_power_w`, `ac_in_1_available`, `ignore_ac_in_1` | Input limit, phase count, nominal rating and AC input flags |
| `hub4_ac_power_setpoint_w`, `hub4_max_feed_in_power_w` | Device L1 values. Keep these distinct from site-wide ESS settings |
| `battery_low_voltage_v`, `battery_max_charge_current_a`, `battery_max_charge_voltage_v`, `battery_max_discharge_current_a` | Reported battery operating limits |
| `energy.ac_in_1_to_ac_out_kwh`, `energy.ac_in_1_to_inverter_kwh`, `energy.ac_out_to_ac_in_1_kwh`, `energy.inverter_to_ac_in_1_kwh`, `energy.inverter_to_ac_out_kwh`, `energy.out_to_inverter_kwh` | Cumulative energy transfers in the named directions |

### Other device maps

| Instance map | Fields | Meaning |
| --- | --- | --- |
| `chargers` | `mode`, `state_code`, `state_name`, `current_limit_a`, `dc0_current_a`, `dc1_current_a`, `dc2_current_a` | Mode, state, AC current limit and individual DC outputs |
| `inverters` | `mode`, `state`, `voltage_v`, `current_a`, `power_w` | Standalone inverter mode, state and L1 output |
| `temperatures` | `temperature_c`, `raw_value`, `raw_unit`, `status`, `temperature_type` | Temperature, original measurement and sensor codes |
| `tanks` | `level_percent`, `remaining`, `capacity`, `fluid_type`, `status` | Fill level, quantities in device units, fluid and state codes |
| `gensets` | `running_by_state`, `state`, `status`, `power_w`, `voltage_v`, `current_a` | Running condition and generator power, with L1 electrical data |

`solar.dashboard.devices` is a sequence of summaries. Each contains `service_type`, `instance`, `name`, `product_name`, `connected`, `power_w` and `state_name`. The last three can be absent as measurements even when a device has detailed readings. Use this list for discovery, then consult the corresponding map.

| `service_type` in `devices` | Instance map under `solar.dashboard` |
| --- | --- |
| `battery` | `battery.batteries` |
| `grid` | `grid.meters` |
| `pvinverter` | `solar.pv_inverters` |
| `solarcharger` | `solar.solar_chargers` |
| `vebus` | `vebus` |
| `charger` | `chargers` |
| `inverter` | `inverters` |
| `temperature` | `temperatures` |
| `tank` | `tanks` |
| `genset` | `gensets` |

## Diagnostics and aliases

| Object under `solar.dashboard` | Fields | Meaning |
| --- | --- | --- |
| `platform` | `product_name`, `model`, `serial_number`, `unique_id` | Device identity, potentially private |
| `platform` | `firmware_version`, `firmware_build`, `available_firmware_version`, `gui_version` | Installed and available versions |
| `platform` | `data_partition_error`, `data_partition_full_error`, `mqtt_gxdbus_connected`, `mqtt_gxrpc_connected`, `wifi_state`, `wifi_signal_strength`, `ethernet_gateway_enabled` | Storage and network indicators in native units |
| `logger` | `buffer_count`, `buffer_error_state`, `buffer_free_disk_space_bytes`, `storage_mount_state` | Optional logger buffer and storage details |
| `logger` | `vrm_connection_error`, `vrm_connection_error_message`, `vrm_time_last_contact` | VRM error, message and last upstream contact |
| `notifications` | `number_of_notifications`, `number_of_active_notifications`, `number_of_active_alarms`, `number_of_active_warnings`, `number_of_active_informations`, `number_of_unacknowledged_alarms` | Counts by activity and severity |
| `notifications` | `items`, `active_items` | Map by notification ID and sequence of active entries |
| `io` | `digital_inputs`, `adc_inputs` | Maps by device ID. Remaining fields depend on the hardware |

Each notification can include `active`, `acknowledged`, `silenced`, `type_code`, `type_name`, `alarm_value`, `datetime`, `description`, `device_name`, `service`, `trigger` and `value`. Use `solar.dashboard.notifications["items"]` because `.items()` is also a mapping method.

`solar.dashboard.extra` repeats selected readings for convenience. Avoid double counting these aliases.

| Source | Keys under `solar.dashboard.extra` |
| --- | --- |
| ESS | `ess_ac_power_setpoint_w`, `ess_ac_input_limit_a`, `ess_ac_export_limit_w`, `ess_max_feed_in_power_w` |
| BatteryLife | `ess_battery_life_state_code`, `ess_battery_life_state_name`, `ess_battery_life_soc_limit_percent`, `ess_battery_life_minimum_soc_percent` |
| Hub4 | `hub4_max_discharge_power_w`, `hub4_pv_power_limiter_active` |
| Platform and VRM | `platform_firmware_version`, `platform_model`, `vrm_connection_error`, `vrm_connection_error_message` |

The exact shape is defined by OctoViCon's [device formatters](https://github.com/octoleo/octovicon/blob/29a010d8468a0548dfc19cbcdb55362c8360ce84/src/octovicon.py#L918-L1359) and [dashboard builder](https://github.com/octoleo/octovicon/blob/29a010d8468a0548dfc19cbcdb55362c8360ce84/src/octovicon.py#L1360-L1597). Recheck device-specific fields with `octosolar inspect solar` whenever the monitor or firmware changes.
