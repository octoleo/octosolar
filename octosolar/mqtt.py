"""Authenticated local Venus OS MQTT, available only to the trusted controller."""
# Venus login and WebSocket flow adapted from OctoViCon, Copyright (c) 2026
# OctoLeo (MIT). See packaging/LICENSE.

import getpass
from http.client import HTTPSConnection
from http.cookies import SimpleCookie
import json
import math
import os
import re
import stat
import sys
from threading import Event, Lock
import time
from urllib.parse import urlencode

from . import catalog
from .config import config_dir, xdg
from .files import now, save
from .gx_tls import prepare_tls, safe_directory


class CerboError(RuntimeError):
    """The requested GX operation could not be verified."""


def _secret(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), encoding="utf-8") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise CerboError(f"Expected a private file owned by this account (chmod 600): {path}")
        data = f.read(16385)
        if len(data) > 16384:
            raise CerboError(f"Unexpectedly large credential file: {path}")
        return data


def _valid(value):
    return value is None or type(value) in (int, str) or (type(value) is float and math.isfinite(value))


class Cerbo:
    """One portal-bound synchronous command stream. Never queue or retry writes."""

    def __init__(self, host, portal_id, password_file=None, *, ca_file=None, port=443, timeout=5,
                 trust_new_certificate=False, reset_auth=False):
        if not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9.:-]{1,253}", host):
            raise CerboError("Enter the bare GX hostname or IP address")
        if not isinstance(portal_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", portal_id):
            raise CerboError("An exact GX portal ID is required")
        if type(port) is not int or not 1 <= port <= 65535 or type(timeout) is not int or not 1 <= timeout <= 60:
            raise CerboError("Invalid GX port or timeout (1–60 seconds)")
        self.host, self.portal_id, self.port = host, portal_id, port
        self.timeout = timeout
        self.password_file, self.ca_file = password_file, ca_file
        self.replace, self.reset = trust_new_certificate, reset_auth
        self._client = None
        self._signal = Event()
        self._gate = Lock()
        self._error = None
        self._target = None
        self._last_keepalive = None

    def _request(self, path, context, *, cookie=None, password=None):
        # No redirects or proxies. A successful GX login sets a cookie on a 302.
        conn = HTTPSConnection(self.host, self.port, timeout=self.timeout, context=context)
        try:
            if password is None:
                conn.request("GET", path, headers={"Cookie": cookie})
            else:
                body = urlencode({"username": "remoteconsole", "password": password})
                conn.request("POST", path, body, {"Content-Type": "application/x-www-form-urlencoded"})
            with conn.getresponse() as response:
                cookies = SimpleCookie()
                for item in response.headers.get_all("Set-Cookie", []):
                    cookies.load(item)
                session = cookies.get("VENUS_SESSION_ID")
                return response.status, session.value if session else None
        finally:
            conn.close()

    def _session(self, context, path, changed):
        identity = dict(type="venus_session", host=self.host, port=self.port, portal_id=self.portal_id,
                        tls_fingerprint=getattr(context, "octosolar_pin", None))

        def valid(token):
            if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token) or ";" in token:
                return False
            status, _ = self._request("/auth/test.php", context, cookie="VENUS_SESSION_ID=" + token)
            if status >= 500:
                raise CerboError(f"GX session validation failed (HTTP {status})")
            return status == 200

        if self.reset or changed:
            path.unlink(missing_ok=True)
        if path.exists():
            auth = json.loads(_secret(path))
            if (isinstance(auth, dict) and all(auth.get(k) == v for k, v in identity.items())
                    and valid(auth.get("session_cookie"))):
                return auth["session_cookie"]
        if self.password_file:
            password = _secret(self.password_file).rstrip("\r\n")
        elif sys.stdin.isatty():
            password = getpass.getpass(f"GX password for {self.host}: ")
        else:
            raise CerboError("GX login required. Run octosolar connect in a terminal first")
        if not password:
            raise CerboError("No GX password supplied")
        status, token = self._request("/auth/login.php?page=/", context, password=password)
        if status not in (200, 302, 303) or not valid(token):
            raise CerboError(f"GX web login failed (HTTP {status})")
        save(path, dict(identity, session_cookie=token, created_utc=now().isoformat()))
        return token

    def __enter__(self):
        try:
            from paho.mqtt import client as mqtt
        except ImportError:
            raise CerboError("Install python3-paho-mqtt for Cerbo access") from None
        try:
            cache = xdg("CACHE") / "octosolar"
            cache.mkdir(mode=0o700, parents=True, exist_ok=True)
            safe_directory(cache)
            auth = cache / "auth.json"
            trust = config_dir() / "trusted-certificates"
            context, changed = prepare_tls(self.host, trust, ca_file=self.ca_file, port=self.port,
                                           timeout=self.timeout, replace=self.replace, has_session=auth.exists())
            token = self._session(context, auth, changed)
            self._connect(mqtt, context, token)
            return self
        except (ValueError, OSError) as exc:
            self.close()
            raise CerboError(f"GX connection failed: {exc}") from None
        except CerboError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            # Never include an HTTP response, credentials or headers in logs.
            raise CerboError(f"GX connection failed ({type(exc).__name__})") from None

    def _connect(self, mqtt, context, token):
        class DirectClient(mqtt.Client):
            def _get_proxy(self):
                return None  # Paho otherwise consults the MQTT proxy environment.

        options = {}
        if hasattr(mqtt, "CallbackAPIVersion"):
            options["callback_api_version"] = mqtt.CallbackAPIVersion.VERSION2
        self._client = client = DirectClient(protocol=mqtt.MQTTv311, transport="websockets",
                                              reconnect_on_failure=False, **options)
        authority = f"[{self.host}]" if ":" in self.host else self.host
        if self.port != 443:
            authority += f":{self.port}"
        client.ws_set_options(path="/websocket-mqtt", headers={
            "Origin": f"https://{authority}", "Cookie": "VENUS_SESSION_ID=" + token,
        })
        client.tls_set_context(context)
        client.on_connect = self._connected
        client.on_disconnect = self._disconnected
        client.on_subscribe = self._subscribed
        client.on_message = self._message
        self._signal.clear()
        self._error = self._last_keepalive = None
        if client.connect(self.host, self.port, keepalive=max(self.timeout, 5)) or client.loop_start():
            raise CerboError("Unable to start GX MQTT connection")
        self._wait("connection")

    def _connected(self, client, userdata, flags, rc, properties=None):
        if rc != 0:
            self._error = "GX MQTT connection refused"
        self._signal.set()

    def _disconnected(self, *args):
        self._error = "GX disconnected"
        self._signal.set()

    def _subscribed(self, client, userdata, mid, granted, properties=None):
        if not granted or granted[0] != 0:
            self._error = "GX MQTT subscription refused"
        self._signal.set()

    def _message(self, client, userdata, message):
        with self._gate:
            if (message.topic == self._target and not message.retain
                    and message.timestamp >= self._requested):
                self._target = None
                self._payload = message.payload
                self._signal.set()

    def _wait(self, operation, deadline=None):
        remaining = self.timeout if deadline is None else max(0, deadline - time.monotonic())
        if not self._error and not self._signal.wait(remaining):
            # An absent guard topic ends this cycle. Keep the transport usable
            # for an ownership check and release on a different topic.
            if operation.startswith("read of "):
                raise CerboError(f"GX {operation} timed out")
            self._error = f"GX {operation} timed out"
        if self._error:
            raise CerboError(self._error)

    def _publish(self, action, path, payload):
        if self._client is None or self._error:
            raise CerboError(self._error or "GX is not connected")
        info = self._client.publish(f"{action}/{self.portal_id}/{path}", payload=payload, qos=0, retain=False)
        if info.rc:
            raise CerboError(f"GX publish failed for {path}")

    @staticmethod
    def _check_path(path):
        if not isinstance(path, str) or not re.fullmatch(r"[A-Za-z0-9_]+/[0-9]+(?:/[A-Za-z0-9_-]+)+", path):
            raise CerboError("Expected an exact service/instance/path suffix")

    def read(self, path, *, deadline=None):
        """Synchronize with the broker, request the present value and skip retained messages."""
        self._check_path(path)
        if deadline is None:
            deadline = time.monotonic() + self.timeout
        if self._client is None or self._error:
            raise CerboError(self._error or "GX is not connected")
        if self._last_keepalive is None or time.monotonic() - self._last_keepalive >= 30:
            self._publish("R", "keepalive", '{"keepalive-options":["suppress-republish"]}')
            self._last_keepalive = time.monotonic()
        topic = f"N/{self.portal_id}/{path}"
        # SUBACK is a barrier between any queued notifications and this new read.
        self._signal.clear()
        if self._client.subscribe(topic, qos=0)[0]:
            raise CerboError("GX subscription failed")
        self._wait("subscription", deadline)
        try:
            with self._gate:
                self._signal.clear()
                self._payload = None
                self._publish("R", path, b"")
                self._requested = time.monotonic()
                self._target = topic
            self._wait(f"read of {path}", deadline)
            value = json.loads(self._payload)["value"]
        except (KeyError, TypeError, ValueError, RecursionError):
            raise CerboError(f"Missing or invalid GX reply for {path}") from None
        finally:
            with self._gate:
                self._target = None
        if not _valid(value):
            raise CerboError(f"Unexpected GX value for {path}")
        return value

    def write(self, path, value):
        """Send one change and require an independent read of the resulting value."""
        self._check_path(path)
        name = next((key for key, prop in catalog.PROPERTIES.items()
                     if prop.writable and prop.path == path), None)
        if not name:
            raise CerboError("GX path is not an approved writable setting")
        if name != "grid_setpoint_w" or value is not None:
            try:
                value = catalog.wire_value(name, value)
            except ValueError as exc:
                raise CerboError(str(exc)) from None
        deadline = time.monotonic() + self.timeout
        self._publish("W", path, json.dumps({"value": value}, allow_nan=False))
        # D-Bus updates may lag the first read. Retry only the read, never the write.
        while True:
            confirmed = self.read(path, deadline=deadline)
            if confirmed == value:
                return confirmed
            if time.monotonic() + 0.2 >= deadline:
                raise CerboError(f"GX readback mismatch for {path}: requested {value}, observed {confirmed}")
            time.sleep(0.1)

    def close(self):
        client, self._client = self._client, None
        if client is not None:
            client.disconnect()
            client.loop_stop()

    def __exit__(self, *args):
        self.close()
