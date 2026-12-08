#!/bin/sh
# Install a published GitHub Release. Usage: sh install.sh [v0.1.0]
set -eu

release=${1:-latest}
prefix=${HARNESS_LAB_PREFIX:-"$HOME/.local"}
repository=tseste/harness-lab
case "$release" in
    latest) base="https://github.com/$repository/releases/latest/download" ;;
    v[0-9]*)
        case "$release" in *[!A-Za-z0-9._-]*) echo "Invalid release: $release" >&2; exit 1 ;; esac
        base="https://github.com/$repository/releases/download/$release" ;;
    *) echo "Usage: sh install.sh [vVERSION]" >&2; exit 1 ;;
esac
if [ "$#" -gt 1 ]; then echo "Usage: sh install.sh [vVERSION]" >&2; exit 1; fi
command -v python3 >/dev/null 2>&1 || { echo "Python 3.11 or newer is required." >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11 or newer is required.")'
temporary=$(mktemp -d)
environment=
complete=no
cleanup() {
    rm -rf "$temporary"
    if [ "$complete" != yes ] && [ -n "$environment" ]; then rm -rf "$environment"; fi
}
trap cleanup 0
trap 'exit 1' HUP INT TERM
fetch() {
    if command -v curl >/dev/null 2>&1; then
        curl --fail --location --silent --show-error --proto '=https' --tlsv1.2 "$1" --output "$2"
    elif command -v wget >/dev/null 2>&1; then
        wget -q "$1" -O "$2"
    else
        echo "curl or wget is required." >&2; exit 1
    fi
}
fetch "$base/harness-lab.tar.gz" "$temporary/harness-lab.tar.gz"
fetch "$base/SHA256SUMS" "$temporary/SHA256SUMS"
python3 - "$temporary" <<'PY'
import hashlib
from pathlib import Path
import sys
directory = Path(sys.argv[1])
matches = [line.split()[0] for line in (directory / "SHA256SUMS").read_text().splitlines()
           if len(line.split()) == 2 and line.split()[1].lstrip("*") == "harness-lab.tar.gz"]
actual = hashlib.sha256((directory / "harness-lab.tar.gz").read_bytes()).hexdigest()
if matches != [actual]:
    raise SystemExit("Release archive checksum verification failed.")
PY
mkdir -p "$prefix/lib/harness-lab" "$prefix/bin"
environment=$(mktemp -d "$prefix/lib/harness-lab/release.XXXXXXXX")
python3 -m venv "$environment"
"$environment/bin/python" -m pip install --disable-pip-version-check "$temporary/harness-lab.tar.gz[eval]"
"$environment/bin/harness-lab" --version
python3 - "$prefix" "$environment" <<'PY'
from pathlib import Path
import os
import sys
prefix, environment = (Path(value).resolve() for value in sys.argv[1:])
link = prefix / "bin/harness-lab"
owned = prefix / "lib/harness-lab"
if link.exists() or link.is_symlink():
    if not link.is_symlink() or not link.resolve().is_relative_to(owned):
        raise SystemExit(f"Existing command preserved: {link}. Choose HARNESS_LAB_PREFIX or remove it yourself.")
temporary = link.with_name(f".harness-lab-{os.getpid()}")
try:
    temporary.symlink_to(environment / "bin/harness-lab")
    temporary.replace(link)
finally:
    temporary.unlink(missing_ok=True)
PY
complete=yes
echo "Installed $prefix/bin/harness-lab"
case ":$PATH:" in
    *":$prefix/bin:"*) ;;
    *) echo "Add this directory to PATH: $prefix/bin"; echo "  export PATH=\"$prefix/bin:\$PATH\"" ;;
esac
