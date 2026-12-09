"""Trusted pytest bootstrap and the Oracle tasks' isolated JSON API adapter.

This file is mounted into both jails. Only the ``worker`` entry point imports
submitted Python; that jail has no verifier, JUnit output, or verifier process.
"""
from __future__ import annotations

import contextlib
import importlib
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import tempfile
import time
import types

LIMIT = 4 * 1024 * 1024
GROUP_TIMEOUT_SECONDS = 120
TRUSTED_OVERHEAD_SECONDS = 30
ORACLE_APIS = {
    "serving-rpc-v1": ("serving_gate", "evaluate_serving_window"),
    "feature-parity-rpc-v1": ("feature_parity", "build_feature_parity_report"),
    "monitoring-rpc-v1": ("monitoring_gate", "evaluate_observability_window"),
}
COMMON_FUNCTIONS = ("describe_contract", "summarize_records")
CONSTANTS = ("STAGE", "REPO_KEY", "REQUIRED_FIELDS", "NUMERIC_FIELDS", "TIMESTAMP_FIELD",
             "ID_FIELD", "PRIMARY_METRIC_FIELD", "EXTRA_CONTRACT", "DEFAULT_THRESHOLDS")


class SubmissionFailure(AssertionError):
    """The submitted API failed, timed out, or returned unsupported data."""


class GraderFailure(RuntimeError):
    """A trusted launcher or interpreter failed before importing the submission."""


def _encode(value):
    encoded = json.dumps(value, allow_nan=False, separators=(",", ":")).encode() + b"\n"
    if len(encoded) > LIMIT:
        raise ValueError("Application JSON exceeds the 4 MiB limit")
    return encoded


def _reject_constant(value):
    raise ValueError(f"Unsupported JSON constant: {value}")


def _worker(mode):
    # This handshake precedes all submission imports. Its absence is a trusted
    # interpreter/sandbox fault, rather than a failed application import.
    protocol = sys.stdout.buffer
    protocol.write(_encode({"worker_protocol": 1}))
    protocol.flush()
    module_name, entry_point = ORACLE_APIS[mode]
    functions = (*COMMON_FUNCTIONS, entry_point)
    sys.path.insert(0, "/workspace")
    with contextlib.redirect_stdout(sys.stderr):
        try:
            module = importlib.import_module(f"mlops_bench_contracts.{module_name}")
            ready = {"ready": True, "functions": {name: callable(getattr(module, name, None)) for name in functions}}
        except BaseException as error:
            module = None
            ready = {"ready": False, "error": f"{type(error).__name__}: {error}"}
    protocol.write(_encode(ready))
    protocol.flush()
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            with contextlib.redirect_stdout(sys.stderr):
                if module is None:
                    raise RuntimeError(ready["error"])
                if request["operation"] == "get" and request["name"] in CONSTANTS:
                    value = getattr(module, request["name"])
                elif request["operation"] == "call" and request["name"] in functions:
                    value = getattr(module, request["name"])(*request["args"], **request["kwargs"])
                else:
                    raise ValueError("Unsupported Oracle task API request")
            response = _encode({"ok": True, "value": value})
        except BaseException as error:
            response = _encode({"ok": False, "error": f"{type(error).__name__}: {error}"})
        protocol.write(response)
        protocol.flush()


class _Application:
    def __init__(self, mode):
        self.error = None
        self.deadline = time.monotonic() + TRUSTED_OVERHEAD_SECONDS
        self.functions = dict.fromkeys((*COMMON_FUNCTIONS, ORACLE_APIS[mode][1]), True)
        self.buffer = b""
        self.artifacts = Path(tempfile.mkdtemp(prefix="oracle-app-", dir="/logs"))
        self.log = (self.artifacts / "application.log").open("wb")
        # A second PID/user/mount/network namespace keeps the submission apart
        # from pytest and its reports. Only application artifacts cross back.
        command = ["/driver/bwrap", "--unshare-all", "--die-with-parent", "--new-session",
                   "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr",
                   "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
                   "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev",
                   "--ro-bind", "/opt/harness-python", "/opt/harness-python",
                   "--ro-bind", "/driver/grading.py", "/driver/grading.py",
                   "--ro-bind", "/submission", "/workspace",
                   "--bind", str(self.artifacts), "/tmp", "--chdir", "/workspace", "--clearenv",
                   "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp/home",
                   "--setenv", "LANG", "C.UTF-8", sys.executable, "-I", "-S",
                   "/driver/grading.py", "worker", mode]
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=self.log, bufsize=0)
            os.set_blocking(self.process.stdin.fileno(), False)
            if self._read() != {"worker_protocol": 1}:
                raise SubmissionFailure("Missing application protocol handshake")
        except (OSError, SubmissionFailure) as error:
            self.close()
            raise GraderFailure(f"Application sandbox/interpreter failed before startup: {error}") from error
        # Preserve the existing per-group application budget. Import and every
        # subsequent API request share it, rather than imposing a per-call cap.
        self.deadline = time.monotonic() + GROUP_TIMEOUT_SECONDS
        try:
            ready = self._read()
            if (isinstance(ready, dict) and ready.get("ready") is True
                    and set(ready) == {"ready", "functions"}
                    and isinstance(ready["functions"], dict) and ready["functions"].keys() == self.functions.keys()
                    and all(type(value) is bool for value in ready["functions"].values())):
                self.functions = ready["functions"]
            elif (isinstance(ready, dict) and ready.get("ready") is False
                  and isinstance(ready.get("error"), str)):
                self.error = ready["error"]
            else:
                raise SubmissionFailure("Invalid application startup response")
        except SubmissionFailure as error:
            self.error = str(error)

    def _read(self):
        while b"\n" not in self.buffer:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.process.stdout], [], [], max(remaining, 0))[0]:
                raise SubmissionFailure("Submitted application timed out")
            chunk = os.read(self.process.stdout.fileno(), min(65536, LIMIT + 1 - len(self.buffer)))
            if not chunk:
                raise SubmissionFailure("Submitted application exited without a response")
            self.buffer += chunk
            if len(self.buffer) > LIMIT:
                raise SubmissionFailure("Application response exceeds the 4 MiB limit")
        line, self.buffer = self.buffer.split(b"\n", 1)
        try:
            return json.loads(line, parse_constant=_reject_constant)
        except (ValueError, UnicodeError, RecursionError) as error:
            raise SubmissionFailure("Application returned invalid JSON") from error

    def _send(self, message):
        remaining_message = memoryview(message)
        while remaining_message:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [self.process.stdin], [], max(remaining, 0))[1]:
                raise SubmissionFailure("Submitted application timed out receiving an API request")
            try:
                written = os.write(self.process.stdin.fileno(), remaining_message[:65536])
            except BlockingIOError:
                continue
            remaining_message = remaining_message[written:]

    def request(self, operation, name, args=(), kwargs=None):
        if self.error:
            raise SubmissionFailure(self.error)
        try:
            message = _encode({"operation": operation, "name": name, "args": args, "kwargs": kwargs or {}})
            self._send(message)
            response = self._read()
            if (not isinstance(response, dict) or type(response.get("ok")) is not bool
                    or set(response) != ({"ok", "value"} if response["ok"] else {"ok", "error"})):
                raise SubmissionFailure("Application returned an invalid API response")
        except (OSError, ValueError, RecursionError, SubmissionFailure) as error:
            self.error = str(error)
            raise SubmissionFailure(self.error) from error
        if not response["ok"]:
            # A normal call exception must not poison independent later tests.
            raise SubmissionFailure(str(response["error"]))
        return response["value"]

    def copy_artifact(self, output_path):
        # The worker's /tmp and pytest's /tmp are different filesystems. Read
        # emitted bytes without following application-controlled links, then
        # copy only the path that trusted test code requested.
        relative = output_path.relative_to("/tmp")
        descriptor = os.open(self.artifacts, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in relative.parts[:-1]:
                nested = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = nested
            file_descriptor = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                      dir_fd=descriptor)
            with os.fdopen(file_descriptor, "rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise SubmissionFailure("Application artifact must be a regular file")
                content = source.read(LIMIT + 1)
            if len(content) > LIMIT:
                raise SubmissionFailure("Application artifact exceeds the 4 MiB limit")
        except OSError as error:
            # Missing output remains missing so the frozen test observes it.
            if isinstance(error, FileNotFoundError):
                output_path.unlink(missing_ok=True)
                return
            raise SubmissionFailure(f"Cannot read application artifact: {error}") from error
        finally:
            os.close(descriptor)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(content)

    def close(self):
        if hasattr(self, "process"):
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
        self.log.close()
        # Keep application stderr and artifacts beside verifier logs for review.


class _OracleModule(types.ModuleType):
    def __init__(self, name, application):
        super().__init__(name)
        self._application = application

    def __getattr__(self, name):
        if name in CONSTANTS:
            return self._application.request("get", name)
        if name not in self._application.functions:
            raise AttributeError(name)
        if not self._application.functions[name]:
            return None

        def call(*args, **kwargs):
            if name == "summarize_records" and args:
                args = (list(args[0]), *args[1:])
            output_path = kwargs.get("output_path")
            if output_path is not None:
                output_path = Path(output_path)
                if not output_path.is_absolute() or ".." in output_path.parts or not output_path.is_relative_to("/tmp"):
                    raise GraderFailure("Oracle verifier output_path must be an absolute path beneath /tmp")
                kwargs["output_path"] = str(output_path)
            value = self._application.request("call", name, args, kwargs)
            if not isinstance(value, dict):
                raise SubmissionFailure(f"{name} must return a dictionary")
            if output_path is not None:
                self._application.copy_artifact(output_path)
            return value

        return call


def _verify(mode, purelib, arguments):
    # -I -S prevents startup hooks, cwd imports, and environment paths. Import
    # pytest from its declared runtime before allowing compatibility imports.
    sys.path.insert(0, purelib)
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    sys.dont_write_bytecode = True
    import pytest
    application = None
    try:
        if mode in ORACLE_APIS:
            application = _Application(mode)
            module_name, _ = ORACLE_APIS[mode]
            package = types.ModuleType("mlops_bench_contracts")
            package.__path__ = []
            proxy = _OracleModule(f"{package.__name__}.{module_name}", application)
            setattr(package, module_name, proxy)
            sys.modules[package.__name__] = package
            sys.modules[proxy.__name__] = proxy
        elif mode == "pytest":
            # User-defined verifiers may intentionally import submitted Python.
            # This compatibility mode does not isolate it from their assertions.
            sys.path.insert(0, "/workspace")
        elif mode != "data-only":
            raise GraderFailure(f"Unknown grading mode: {mode}")
        return pytest.main(arguments)
    finally:
        if application is not None:
            application.close()


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        _worker(sys.argv[2])
    elif sys.argv[1] == "verify":
        raise SystemExit(_verify(sys.argv[2], sys.argv[3], sys.argv[4:]))
    else:
        raise SystemExit("Unknown trusted grading entry point")
