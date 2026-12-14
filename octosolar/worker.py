"""Private subprocess for one Python rule. Never import rule code in the controller."""

import builtins
import ctypes as c
import datetime
import errno
from inspect import CO_ASYNC_GENERATOR, CO_COROUTINE, CO_GENERATOR, CO_VARARGS, CO_VARKEYWORDS
import json
import math
import resource
import sys
import time
from types import SimpleNamespace

# Action codes from Linux seccomp.h. Allow only computation and writing the
# result. The parent closes unrelated descriptors and bounds the output file.
_ALLOW = 0x7FFF0000
_DENY = 0x00050000 | errno.EPERM


def isolate():
    for limit, maximum in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_CPU, 2),
        (resource.RLIMIT_AS, 256 * 1024 * 1024),
        (resource.RLIMIT_FSIZE, 1024 * 1024),
    ):
        resource.setrlimit(limit, (maximum, maximum))

    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [c.c_uint32]
    lib.seccomp_init.restype = c.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
    lib.seccomp_rule_add.argtypes = [c.c_void_p, c.c_uint32, c.c_int, c.c_uint]
    lib.seccomp_load.argtypes = [c.c_void_p]
    lib.seccomp_release.argtypes = [c.c_void_p]
    lib.seccomp_release.restype = None
    context = lib.seccomp_init(_DENY)
    if not context:
        raise RuntimeError("cannot initialize seccomp")
    try:
        for call in (b"brk", b"mmap", b"munmap", b"mremap", b"madvise",
                     b"futex", b"rt_sigreturn", b"write", b"exit", b"exit_group"):
            number = lib.seccomp_syscall_resolve_name(call)
            if number == -1 or lib.seccomp_rule_add(context, _ALLOW, number, 0):
                raise RuntimeError("cannot construct seccomp filter")
        if lib.seccomp_load(context):
            raise RuntimeError("cannot load seccomp filter")
    finally:
        lib.seccomp_release(context)


def _import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and name == "math":
        return math
    if level == 0 and name == "datetime":
        return datetime
    if level == 0 and name == "time":
        # datetime.strftime delegates formatting to the time module.
        return SimpleNamespace(strftime=time.strftime)
    raise ImportError("only math and datetime are available")


# This small vocabulary catches accidental I/O. Process isolation above is
# the security boundary, independent of which Python features a rule uses.
_BUILTINS = {
    name: getattr(builtins, name)
    for name in """
        abs all any bool dict divmod enumerate filter float int isinstance len
        list map max min next pow range reversed round set sorted str sum tuple zip
        Exception ValueError TypeError KeyError AssertionError
    """.split()
}
_BUILTINS["__import__"] = _import


class Snapshot:
    """A JSON object with attribute and item access, recording the values used."""

    __slots__ = ("_data", "_path", "_inputs")

    def __init__(self, data, path, inputs):
        self._data = data
        self._path = path
        self._inputs = inputs

    def _read(self, value, path):
        if isinstance(value, dict):
            return Snapshot(value, path, self._inputs)
        if isinstance(value, list):
            return tuple(self._read(v, f"{path}[{i}]") for i, v in enumerate(value))
        self._inputs[path] = value
        return value

    def __getitem__(self, key):
        path = f"{self._path}.{key}"
        if key not in self._data:
            raise KeyError(f"missing field {path}")
        return self._read(self._data[key], path)

    __getattr__ = __getitem__

    def get(self, key, default=None):
        if key in self._data:
            return self[key]
        self._inputs[f"{self._path}.{key}"] = None
        return default

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def items(self):
        for key in self:
            yield key, self[key]

    def values(self):
        for key in self:
            yield self[key]


class Cerbo:
    """Collect requests for the controller without any device access."""

    def __init__(self, frame, result):
        self.now = datetime.datetime.fromisoformat(frame["timestamp_utc"])
        if self.now.tzinfo is None:
            raise ValueError("timestamp_utc must include a timezone")
        self.now = self.now.astimezone(datetime.timezone.utc)
        self._current = Snapshot(frame["current"], "cerbo.current", result["inputs"])
        self._result = result

    def current(self, name):
        return self._current.get(name)

    def note(self, text):
        if not isinstance(text, str):
            raise TypeError("note must be a string")
        self._result["notes"].append(text)

    def propose(self, name, value, reason=""):
        if not isinstance(name, str) or not isinstance(reason, str):
            raise TypeError("proposal name and reason must be strings")
        self._result["proposals"].append({"name": name, "value": value, "reason": reason})


def _load(code):
    # Fresh globals on every evaluation, even during a multi-frame replay.
    scope = {"__builtins__": _BUILTINS.copy(), "__name__": "rule",
             "Snapshot": Snapshot, "Cerbo": Cerbo}
    exec(code, scope)
    fn = scope.get("evaluate")
    unsupported = CO_VARARGS | CO_VARKEYWORDS | CO_GENERATOR | CO_COROUTINE | CO_ASYNC_GENERATOR
    if (not isinstance(fn, type(_load)) or fn.__code__.co_argcount != 3
            or fn.__code__.co_varnames[:3] != ("solar", "weather", "cerbo")
            or fn.__code__.co_kwonlyargcount
            or fn.__code__.co_flags & unsupported):
        raise ValueError("expected a regular def evaluate(solar, weather, cerbo)")
    return fn


def _error(exc):
    location = ""
    if isinstance(exc, SyntaxError):
        location = f"line {exc.lineno}: "
    tb = exc.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == "<rule>":
            location = f"line {tb.tb_lineno}: "
        tb = tb.tb_next
    return f"{location}{type(exc).__name__}: {exc}"[:512]


def _evaluate(code, frame):
    result = {"proposals": [], "inputs": {}, "notes": [], "error": None}
    try:
        solar = Snapshot(frame["solar"], "solar", result["inputs"])
        weather = Snapshot(frame["weather"], "weather", result["inputs"])
        cerbo = Cerbo(frame, result)
        if _load(code)(solar, weather, cerbo) is not None:
            raise TypeError("use cerbo.propose() and return no value")
    except Exception as exc:
        result["proposals"] = []
        result["error"] = _error(exc)
    return result


def main():
    request = json.load(sys.stdin)
    sys.stdin.close()
    try:
        isolate()
    except (OSError, ValueError, RuntimeError, AttributeError):
        return 2
    try:
        code = compile(request["source"], "<rule>", "exec", dont_inherit=True)
        if not request["frames"]:
            _load(code)
        reply = [_evaluate(code, frame) for frame in request["frames"]]
    except Exception as exc:
        reply = {"error": _error(exc)}
    json.dump(reply, sys.stdout, allow_nan=False, separators=(",", ":"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
