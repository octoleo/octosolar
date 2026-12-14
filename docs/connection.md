# Connecting OctoSolar to a Cerbo GX

Local inspection of the two status files, dry runs and replay do not require
a GX login. Use the procedure below to verify access before enabling control.

## First connection

1. Use the same GX address and VRM Portal ID as your OctoViCon installation.
   The host and portal ID appear in the `connection` object of its
   `status.json`. Confirm the intended device in Remote Console.
2. Configure OctoSolar's `[cerbo]` section. The example shows a hostname and
   portal ID, which must match your installation.
3. Run `octosolar connect` interactively as the account that will run the
   service. Check the certificate if prompted and enter the GX password.

```toml
[cerbo]
host = "cerbo.local"
portal_id = "abbc01234567"
port = 443
timeout = 5
```

OctoSolar follows the OctoViCon login flow on compatible Venus OS devices.
It authenticates over HTTPS as `remoteconsole`, checks the Venus web session
at `/auth/test.php` and opens MQTT 3.1.1 over `/websocket-mqtt` using WSS.
The endpoint must be available on the GX. No public broker or VRM account
credentials are used.

## Certificate and session handling

- A CA-signed certificate must match the configured hostname. Set `ca_file`
  to an absolute PEM bundle path when using a private CA.
- With a local self-signed GX certificate, OctoSolar displays the SHA-256
  fingerprint. Compare it with a trusted copy from the GX or its administrator.
  Type `yes` only after verifying it. The pinned certificate is checked again
  before transmitting credentials on each connection.
- Approval requires a terminal. If a pinned certificate changes, stop and
  establish why. After independently confirming the replacement, run
  `octosolar connect --trust-new-certificate` and verify both fingerprints.
  A changed identity requires a new login. Explicit CA verification failures
  do not fall back to first-use trust.
- Pins are under `~/.config/octosolar/trusted-certificates/`. The private
  Venus session is stored in `~/.cache/octosolar/auth.json` with mode 0600.
  Absolute XDG config and cache directory settings apply. OctoSolar never
  reads or modifies OctoViCon's pins or session. Exclude session and
  credential files when sharing reports.
- When the session expires, run `octosolar connect` interactively. Use
  `octosolar connect --reset-auth` to discard the previous login explicitly.
  The interactive password is never saved. If unattended renewal is necessary,
  set `password_file` in `[cerbo]` to an absolute path containing only the
  GX password. The file must be a regular file owned by the service user
  with no group or other access (mode 0600). Prefer the interactive flow.

## Control verification

The controller uses the [GX MQTT protocol](https://github.com/victronenergy/dbus-flashmq)
and [documented ESS controls](https://www.victronenergy.com/live/ess:ess_mode_2_and_3).
It subscribes to the specified portal and exact setting, waits for subscription
acknowledgement and requests the current value. A reported JSON `null` can
mean an unset override. Empty messages, retained values and timeouts cannot
confirm a setting.

A control request is sent once without the retain flag. A fresh read must
confirm the requested value. A timeout or mismatch leaves the physical
state uncertain. Inspect Remote Console before continuing. Readback
confirms the GX property only. Always check the actual grid flow and
battery response separately.
