# Weather fields for Python rules

`weather` is the [OctoECon 0.1.0 status object](https://github.com/octoleo/octoecon/tree/267495f9dd0a630e3393912d17b8b218c6b64ae7/octoecon), schema 1. It reports local observations. It supplies no forecast or predicted solar production.

```bash
octosolar inspect weather
octosolar inspect weather --json
```

Use the normalized `dashboard` fields for comparisons. In a [rule](rules.md), Python `None` means unavailable. A measured `0` is meaningful, including at night. This diagnostic rule records a note without requesting a change.

```python
def evaluate(solar, weather, cerbo):
    light = weather.dashboard.solar.radiation_w_m2
    production = solar.dashboard.power_flow.solar_total_power_w
    if light is None or production is None:
        cerbo.note("Missing irradiance or measured production")
        return
    cerbo.note(f"Measured {light} W/m² and {production} W of PV production")
```

Irradiance in W/m² measures incident sunlight per unit area. PV production in W measures electrical power. A direct subtraction or a fixed ratio cannot establish spare export capacity. Compare observations with [actual system data](solar.md) during [replay](recording.md).

## Quality and timing

The default input is `${XDG_CACHE_HOME:-$HOME/.cache}/octoecon/status.json`. A poll can fail while the file still contains the last successful readings. Check connection and age when reviewing recordings. A recent response dates the gateway observation and gives no guarantee of when each radio sensor transmitted.

| Python path | Type | Meaning |
| --- | --- | --- |
| `weather.schema_version` | integer | Expected value 1 |
| `weather.timestamp_utc` | UTC string | File publication time |
| `weather.observed_utc` | UTC string or None | Receipt of the last usable response |
| `weather.connection.connected` | boolean | Successful poll and monitor connection state |
| `weather.connection.last_attempt_utc`, `weather.connection.last_success_utc` | UTC strings or None | Latest request and last successful observation |
| `weather.connection.stale`, `weather.connection.stale_after_seconds` | boolean, integer | Freshness at publication and expiry in seconds |
| `weather.connection.consecutive_failures`, `weather.connection.last_error` | integer, string or None | Failed polls since success and latest error |
| `weather.connection.host`, `weather.connection.port`, `weather.connection.model` | string, integer, optional string | Gateway metadata, potentially identifying |
| `weather.available` | object of booleans | One flag per dashboard group. True means at least one field was present in the last usable observation |

For example, `weather.available.solar` can be true when only UV is available. Test the exact field required. A stopped monitor cannot update its stale flag. OctoSolar checks observation age against the capture clock, including on replay.

## Normalized weather

Each path below starts with `weather.dashboard.`. Values are numbers (Python integers or floats) or `None` unless marked as text. The six group names also work under `weather.available`.

| Path after `weather.dashboard.` | Unit | Meaning |
| --- | --- | --- |
| `solar.radiation_w_m2` | W/m² | Irradiance. Select W/m² at the gateway for this reading |
| `solar.illuminance_lux` | lux | Illuminance when the gateway reports light in photometric units |
| `solar.uv_index` | index | UV index, a separate sensor field |
| `outdoor.temperature_c`, `indoor.temperature_c` | °C | Air temperature |
| `outdoor.humidity_percent`, `indoor.humidity_percent` | % | Relative humidity from 0 to 100 |
| `outdoor.dew_point_c`, `outdoor.feels_like_c` | °C | Dew point and feels-like reading |
| `outdoor.apparent_temperature_c`, `outdoor.wind_chill_c`, `outdoor.heat_index_c` | °C | Distinct temperature indices supplied by the gateway |
| `outdoor.vpd_kpa` | kPa | Vapour pressure deficit |
| `wind.speed_kmh`, `wind.gust_kmh`, `wind.daily_max_kmh` | km/h | Speed, gust and daily maximum |
| `wind.direction_degrees`, `wind.direction_10min_degrees` | degrees | Current and 10-minute bearings, 0 to 360 |
| `wind.direction` | text | 16-point compass direction such as `SW` |
| `rain.source` | text | `piezoRain` or `rain` for the gauge supplying this series |
| `rain.rate_mm_h` | mm/h | Rain rate |
| `rain.event_mm`, `rain.daily_mm`, `rain.last_24h_mm` | mm | Current event, station day and trailing 24 hours |
| `rain.weekly_mm`, `rain.monthly_mm`, `rain.yearly_mm`, `rain.total_mm` | mm | Accumulations over the indicated periods and gauge total |
| `pressure.absolute_hpa`, `pressure.relative_hpa` | hPa | Absolute and relative pressure |

OctoECon prefers the piezoelectric gauge when any of its rain readings are available. It leaves gaps in that series empty instead of mixing gauges. Compare `rain.source` before comparing accumulations across observations.

## Optional sensor records

`weather.sensors` maps each reported group to a sequence of records. An absent group can be read with `.get()`. Select by channel or sensor ID because list positions can change. For example, this fragment finds channel 2 even if another channel went offline.

```python
for probe in weather.sensors.get("ch_soil", ()):
    if str(probe.get("channel")) == "2":
        humidity = probe.get("humidity")
        if humidity is not None:
            cerbo.note(f"Soil channel 2 reported {humidity}")
```

These records preserve native strings and numbers. A humidity value might be `"43%"`, a temperature might be a string with a separate `unit`, and a placeholder can become `None`. Check the physical unit and parse explicitly before comparing. Fields may include `channel`, `name`, `unit`, `battery`, `signal`, `rssi`, `voltage`, `ws85_ver`, `ws85cap_volt`, `ws90_ver` and `ws90cap_volt`. Battery codes are sensor-specific. Never treat a raw code as a percentage without verifying its scale.

| Group under `weather.sensors` | Possible record fields | Description |
| --- | --- | --- |
| `common_list`, `rain`, `piezoRain` | `id` and health fields | Health attached to a weather measurement |
| `wh25` | `intemp`, `inhumi`, `abs`, `rel`, `CO2`, `CO2_24H` | Indoor sensor and pressure |
| `lightning` | `distance`, `date`, `timestamp`, `count` | Last strike details and strike count |
| `console` | `console_batt_volt`, `console_ext_volt` | Console supply readings |
| `ch_aisle`, `ch_temp` | `temp`, plus `humidity` for `ch_aisle` | Additional temperature probes |
| `ch_soil`, `ch_leaf` | `humidity` | Soil moisture or leaf wetness |
| `ch_ec` | `ec`, `temp`, `humidity` | Conductivity, temperature and moisture |
| `ch_leak` | `status` | Leak status |
| `ch_lds` | `air`, `depth`, `total_heat`, `total_height` | Level sensor readings |
| `co2` | `temp`, `humidity`, `CO2`, `CO2_24H` and particle fields | Air quality |
| `ch_pm25` | Particle fields | Particulate monitors |
| `wqt01` | `ec`, `temp`, `toc`, `turb`, `cod`, `tds`, `CO2`, `co2`, `stat`, `stat1`, `stat2` | Water quality |

Particle fields start with `PM1`, `PM4`, `PM10` or `PM25`. Each may also have a `_24H`, `_RealAQI` or `_24HAQI` suffix. For instance, `PM25_24HAQI` is a daily air quality index, distinct from a particulate concentration.
