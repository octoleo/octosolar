"""Replay example. A higher saved reserve persists until explicitly changed."""

RESERVE = 40


def evaluate(solar, weather, cerbo):
    soc = solar.dashboard.battery.soc_percent
    light = weather.dashboard.solar.radiation_w_m2
    minimum = cerbo.current("minimum_soc_percent")

    if soc is None or light is None or minimum is None:
        cerbo.note("Missing charge, sunlight or configured reserve")
    elif cerbo.current("grid_source") != 1:
        cerbo.note("Grid unavailable")
    elif not (0 < light <= 150 and RESERVE <= soc <= 60):
        cerbo.note("Outside the example's light or charge range")
    elif minimum >= RESERVE:
        cerbo.note("Existing reserve already meets the target")
    else:
        cerbo.propose("minimum_soc_percent", RESERVE,
                      reason=f"Low light at {light} W/m² with {soc}% charge")
