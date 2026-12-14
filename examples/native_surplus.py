"""Replay example for a site with an explicit zero feed-in limit.

Both proposals change saved settings. Neither can guarantee zero export.
"""


def evaluate(solar, weather, cerbo):
    if solar.dashboard.system.active_source_code != 1:
        cerbo.note("Grid unavailable")
        return
    if cerbo.current("max_feed_in_power_w") != 0:
        cerbo.note("No explicit zero feed-in limit")
        return

    dc = cerbo.current("dc_feed_in_excess")
    ac = cerbo.current("ac_prevent_feedback")
    if dc not in (0, 1) or ac not in (0, 1):
        cerbo.note("Cannot check both native surplus switches")
        return

    if dc == 1:
        cerbo.propose("dc_feed_in_excess", 0, reason="Disable DC surplus at a zero cap")
    if ac == 0:
        cerbo.propose("ac_prevent_feedback", 1, reason="Prevent AC surplus at a zero cap")
    if dc == 0 and ac == 1:
        cerbo.note("Both switches already restrict surplus feed-in")
