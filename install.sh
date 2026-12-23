#!/bin/sh
# Usage: curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh
set -eu
usage() {
    echo "Usage: install.sh [vMAJOR.MINOR.PATCH|COMMIT]"
    echo "Without a revision, install the latest release or fall back to main."
}
invalid_revision() {
    echo "Revision must be vMAJOR.MINOR.PATCH or a full 40-hex commit." >&2
    exit 2
}
case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    --) shift ;;
esac
revision=${1:-}
commit=
if [ "$#" -gt 1 ]; then
    usage >&2
    exit 2
fi
if [ "$#" -eq 1 ]; then
    case "$revision" in
        *[!0-9a-fA-F.v]*) invalid_revision ;;
    esac
    if printf '%s\n' "$revision" | LC_ALL=C grep -Eq '^[0-9a-fA-F]{40}$'; then
        commit=$(printf '%s' "$revision" | LC_ALL=C tr 'A-F' 'a-f')
    elif ! printf '%s\n' "$revision" | LC_ALL=C grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$'; then
        invalid_revision
    fi
fi
command -v curl >/dev/null 2>&1 || { echo "curl is required." >&2; exit 1; }
uv_command=$(command -v uv || true)
temporary_uv=
temporary_uv_identity=
cleanup() {
    cleanup_status=$?
    trap - 0
    if [ -n "$temporary_uv_identity" ] && [ ! -L "$temporary_uv" ]; then
        (
            CDPATH= cd -P "$temporary_uv" || exit
            [ "$(pwd -P)" = "$temporary_uv" ] || exit
            [ "$(ls -di .)" = "$temporary_uv_identity" ] || exit
            rm -f ./uv ./uvx ./uv-installer.sh
            [ ! -L "$temporary_uv" ] || exit
            [ "$(CDPATH= cd -P "$temporary_uv" && ls -di .)" = "$temporary_uv_identity" ] || exit
            rmdir "$temporary_uv" 2>/dev/null || :
        ) || :
    fi
    exit "$cleanup_status"
}
trap cleanup 0
trap 'exit 1' HUP INT TERM
if [ -z "$uv_command" ]; then
    temporary_parent=${TMPDIR:-/tmp}
    case "$temporary_parent" in
        /*) ;;
        *) temporary_parent="$(pwd -P)/$temporary_parent" ;;
    esac
    temporary_parent=$(CDPATH= cd -P "$temporary_parent" && pwd -P)
    temporary_uv=$(mktemp -d "$temporary_parent/harness-lab-uv.XXXXXXXX")
    temporary_uv_identity=$(CDPATH= cd -P "$temporary_uv" && ls -di .)
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        https://github.com/astral-sh/uv/releases/latest/download/uv-installer.sh \
        --output "$temporary_uv/uv-installer.sh"
    TMPDIR="$temporary_uv" UV_UNMANAGED_INSTALL="$temporary_uv" \
        UV_INSTALLER_GITHUB_BASE_URL=https://github.com sh "$temporary_uv/uv-installer.sh"
    uv_command="$temporary_uv/uv"
fi
if [ -z "$commit" ]; then
    commit=$("$uv_command" run --isolated --no-project --python '>=3.11' python - "$revision" <<'PY'
import json
import re
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


def github(path):
    request = Request(
        f"https://api.github.com/repos/tseste/harness-lab/{path}",
        headers={"User-Agent": "harness-lab-installer"},
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


try:
    revision = sys.argv[1]
    if not revision:
        try:
            revision = github("releases/latest")["tag_name"]
        except HTTPError as error:
            if error.code != 404:
                raise
            revision = "main"
            print("No published release; using main.", file=sys.stderr)
    commit = github(f"commits/{quote(revision, safe='')}")["sha"]
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("GitHub did not return a full commit.")
    print(commit)
except (OSError, ValueError, KeyError, TypeError) as error:
    sys.exit(f"Revision lookup failed: {error}")
PY
    )
fi
helper="https://raw.githubusercontent.com/tseste/harness-lab/$commit/scripts/install.py"
HARNESS_LAB_UV="$uv_command" "$uv_command" run --isolated --no-project --python '>=3.11' "$helper" "$commit"
