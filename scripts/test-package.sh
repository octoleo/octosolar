#!/usr/bin/env bash
# Exercise APT and a real user service on a clean, disposable Ubuntu runner.
set -Eeuo pipefail
die() { printf 'Package test: %s\n' "$*" >&2; exit 1; }
[[ $# == 1 && $EUID == 0 ]] || die "Usage: sudo $0 path/to/octosolar.deb"
[[ $(cat /proc/1/comm) == systemd ]] || die 'Use a VM booted with systemd.'
deb=$(realpath "$1")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
version=$(<VERSION)
[[ $(dpkg-deb -f "$deb" Package) == octosolar && $(dpkg-deb -f "$deb" Version) == "$version" &&
   $(dpkg-deb -f "$deb" Architecture) == all ]] || die 'Unexpected package identity.'
[[ -z $(dpkg-query -W -f='${db:Status-Abbrev}' octosolar 2>/dev/null) ]] || die 'OctoSolar is already installed.'

user=octosolar-test
home=/home/$user
[[ ! -e $home ]] && ! id "$user" >/dev/null 2>&1 || die "Test user $user already exists."
export DEBIAN_FRONTEND=noninteractive
useradd -m -s /bin/bash "$user"
uid=$(id -u "$user")
as_user() {
    runuser -u "$user" -- env HOME="$home" XDG_RUNTIME_DIR="/run/user/$uid" \
        XDG_CONFIG_HOME="$home/.config" XDG_CACHE_HOME="$home/.cache" XDG_STATE_HOME="$home/.local/state" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" "$@"
}
ctl() { as_user systemctl --user "$@"; }
cleanup() {
    local rc=$?
    trap - EXIT ERR
    set +e
    cd /
    if (( rc )); then journalctl -b --no-pager "_UID=$uid" -n 60; fi
    if (( rc )); then apt-get -qy purge octosolar >/dev/null 2>&1; fi
    loginctl disable-linger "$user"
    loginctl terminate-user "$user"
    systemctl stop "user@$uid.service"
    userdel -r "$user"
    exit "$rc"
}
trap cleanup EXIT
trap 'echo "Package test failed at line $LINENO" >&2' ERR

apt-get -qy install "$deb" man-db bash-completion jq
[[ $(dpkg-query -W -f='${Version}' octosolar) == "$version" ]]
cd "$home"
[[ $(as_user sh -c 'command -v octosolar') == /usr/bin/octosolar ]]
[[ $(as_user octosolar --version) == "OctoSolar $version" ]]
as_user octosolar --help | grep -F 'replay'
as_user env MANPAGER=cat MANWIDTH=100 man octosolar | grep -F 'replay'
as_user bash -ec 'source /usr/share/bash-completion/completions/octosolar; complete -p octosolar'

loginctl enable-linger "$user"
systemctl start "user@$uid.service"
for ((i=0; i<50; i++)); do ctl show-environment >/dev/null 2>&1 && break; sleep 0.2; done
# The runner exports its own XDG directories to systemd. Use the test account for both clients.
ctl set-environment HOME="$home" XDG_RUNTIME_DIR="/run/user/$uid" XDG_CONFIG_HOME="$home/.config" \
    XDG_CACHE_HOME="$home/.cache" XDG_STATE_HOME="$home/.local/state" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus"
unit=octosolar.service
[[ $(realpath "$(ctl show -p FragmentPath --value "$unit")") == "/usr/lib/systemd/user/$unit" ]]
[[ $(ctl is-enabled "$unit" || :) == disabled && $(ctl is-active "$unit" || :) == inactive ]]

# Never contact a device. Feed both monitors' file formats to the installed CLI.
[[ -s /usr/share/doc/octosolar/AGENTS.md && -s /usr/share/doc/octosolar/docs/rules.md ]]
as_user mkdir -p .config/octosolar/rules .cache/octovicon .cache/octoecon
as_user tee .config/octosolar/config.toml >/dev/null <<'CONFIG'
[recording]
retention_days = 7

[limits]
minimum_soc_percent = [35, 50]
CONFIG
as_user tee .config/octosolar/rules/check.py >/dev/null <<'RULE'
def evaluate(solar, weather, cerbo):
    if solar.dashboard.battery.soc_percent > 90 and weather.dashboard.solar.radiation_w_m2 > 500:
        cerbo.propose("minimum_soc_percent", 45, "package test")
RULE
as_user octosolar validate
as_user octosolar rule enable check
now=$(date -u +%FT%TZ)
as_user tee .cache/octovicon/status.json >/dev/null <<SOLAR
{
  "schema_version":3, "timestamp_utc":"$now",
  "connection":{"connected":true,"host":"cerbo.example","portal_id":"test-gx","topic_count":8},
  "dashboard":{
    "system":{"active_source_code":1}, "battery":{"soc_percent":95},
    "power_flow":{"grid_power_w":-100,"battery_power_w":10,"solar_total_power_w":1800},
    "ess":{"ac_power_setpoint_w":-100,"battery_life":{"minimum_soc_limit_percent":30,"state_code":2}}
  }
}
SOLAR
as_user tee .cache/octoecon/status.json >/dev/null <<WEATHER
{
  "schema_version":1, "timestamp_utc":"$now", "observed_utc":"$now",
  "connection":{"connected":true,"last_success_utc":"$now","stale":false,"stale_after_seconds":30},
  "dashboard":{"solar":{"radiation_w_m2":700}}
}
WEATHER

# This rule must propose the same change in the foreground and on offline replay.
check_report() {
    jq -es --arg mode "$1" 'length > 0 and all(.[];
        .mode == $mode and .writes == [] and .errors == [] and
        any(.proposals[]; .name == "minimum_soc_percent" and .value == 45))'
}
as_user octosolar run --dry-run --once --json | check_report dry-run
recordings="$home/.local/state/octosolar/recordings"
recording=$(find "$recordings" -name 'octosolar-*.jsonl' -type f -size +0c -print -quit)
[[ -s $recording && $(stat -c %a "$recording") == 600 ]]
as_user mv "$recording" foreground.jsonl
as_user octosolar enable --now
ctl is-enabled --quiet "$unit"
ctl is-active --quiet "$unit"
for ((i=0; i<50; i++)); do
    recording=$(find "$recordings" -name 'octosolar-*.jsonl' -type f -size +0c -print -quit)
    [[ -s $recording ]] && break
    sleep 0.2
done
[[ -s $recording ]]
as_user octosolar disable --now
[[ $(ctl is-enabled "$unit" || :) == disabled && $(ctl is-active "$unit" || :) == inactive ]]
as_user rm .cache/{octoecon,octovicon}/status.json
as_user octosolar replay "$recording" --json | check_report replay

# Removing an active service must not remove the owner's rules or recordings.
as_user octosolar start
ctl is-active --quiet "$unit"
apt-get -qy remove octosolar
if ctl is-active --quiet "$unit"; then die 'Removal left the user service active.'; fi
[[ ! -e /usr/bin/octosolar && ! -e /usr/lib/octosolar ]]
[[ ! -e /usr/lib/systemd/user/$unit && ! -e /usr/lib/systemd/user-preset/50-octosolar.preset ]]
[[ ! -e /usr/share/man/man1/octosolar.1.gz && ! -e /usr/share/bash-completion/completions/octosolar ]]
apt-get -qy purge octosolar
[[ -s .config/octosolar/config.toml && -s .config/octosolar/rules/check.py && -s $recording ]]
printf 'Package lifecycle passed for OctoSolar %s.\n' "$version"
