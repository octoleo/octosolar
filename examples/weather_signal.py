"""Observation only. A missing light reading is different from zero."""


def evaluate(solar, weather, cerbo):
    light = weather.dashboard.solar.radiation_w_m2
    if light is None:
        cerbo.note("No irradiance measurement")
    elif light == 0:
        cerbo.note("Measured zero irradiance")
    else:
        cerbo.note(f"Measured {light} W/m²")
