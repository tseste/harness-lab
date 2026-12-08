#!/bin/sh
# Usage: curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh
set -eu
command -v python3 >/dev/null 2>&1 || { echo "Python 3.11 or newer is required." >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "curl is required." >&2; exit 1; }
exec python3 - "$@" <<'PY'
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote

if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 or newer is required.")
arguments = sys.argv[1:]
if len(arguments) > 1 or (arguments and not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+|[0-9a-fA-F]{40}", arguments[0])):
    raise SystemExit("Usage: sh install.sh [vMAJOR.MINOR.PATCH | FULL_40_HEX_COMMIT]")
prefix = Path(os.environ.get("HARNESS_LAB_PREFIX", "~/.local")).expanduser().resolve()
owned, link = prefix / "lib/harness-lab", prefix / "bin/harness-lab"

def check_launcher():
    if link.exists() or link.is_symlink():
        if not link.is_symlink() or not link.resolve().is_relative_to(owned):
            raise ValueError(f"Existing command preserved: {link}. Choose HARNESS_LAB_PREFIX or remove it yourself.")

repository = "tseste/harness-lab"
api = f"https://api.github.com/repos/{repository}"
environment = None
try:
    check_launcher()
    with tempfile.TemporaryDirectory(prefix="harness-lab-") as temporary:
        temporary = Path(temporary)

        def fetch(url, destination):
            result = subprocess.run([
                "curl", "--silent", "--show-error", "--location", "--proto", "=https",
                "--proto-redir", "=https", "--tlsv1.2", "--output", str(destination),
                "--write-out", "%{http_code}", url,
            ], check=True, capture_output=True, text=True)
            return result.stdout.strip()

        def api_json(url, *, allow_missing=False):
            destination = temporary / "response.json"
            status = fetch(url, destination)
            if allow_missing and status == "404":
                return None
            if status != "200":
                raise ValueError(f"GitHub request failed (HTTP {status}): {url}")
            return json.loads(destination.read_text())

        ref = arguments[0] if arguments else None
        if ref is None:
            release = api_json(f"{api}/releases/latest", allow_missing=True)
            ref = release["tag_name"] if release is not None else "main"
            if release is None:
                print("No published release; using main.", flush=True)
        if not isinstance(ref, str) or not ref:
            raise ValueError("GitHub returned an invalid release tag.")
        commit = api_json(f"{api}/commits/{quote(ref, safe='')}")["sha"]
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("GitHub did not resolve the ref to a full commit.")
        if re.fullmatch(r"[0-9a-fA-F]{40}", ref) and commit != ref.lower():
            raise ValueError("Resolved commit differs from the requested commit.")
        print(f"Installing {ref} at commit {commit}", flush=True)
        archive = temporary / "harness-lab.tar.gz"
        status = fetch(f"https://github.com/{repository}/archive/{commit}.tar.gz", archive)
        if status != "200":
            raise ValueError(f"Source archive download failed (HTTP {status}).")
        owned.mkdir(parents=True, exist_ok=True)
        environment = Path(tempfile.mkdtemp(prefix="install.", dir=owned))
        subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True)
        subprocess.run([str(environment / "bin/python"), "-m", "pip", "install",
                        "--disable-pip-version-check", f"{archive}[eval]"], check=True)
        subprocess.run([str(environment / "bin/harness-lab"), "--version"], check=True)
        link.parent.mkdir(parents=True, exist_ok=True)
        staged = link.with_name(f".harness-lab-{os.getpid()}")
        try:
            staged.symlink_to(environment / "bin/harness-lab")
            check_launcher()
            staged.replace(link)
        finally:
            staged.unlink(missing_ok=True)
        environment = None
        print(f"Installed {ref} at commit {commit}\nCommand: {link}")
        if str(link.parent) not in os.get_exec_path():
            print(f'Add to PATH: export PATH="{link.parent}:$PATH"')
except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
    raise SystemExit(f"Installation failed: {error}") from error
finally:
    if environment is not None:
        shutil.rmtree(environment, ignore_errors=True)
PY
