#!/bin/sh
# Usage: curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh
set -eu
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
helper=https://raw.githubusercontent.com/tseste/harness-lab/main/scripts/install.py
case "$0" in
    install.sh|*/install.sh)
        if [ -f "$(dirname "$0")/scripts/install.py" ]; then
            helper="$(dirname "$0")/scripts/install.py"
        fi ;;
esac
HARNESS_LAB_UV="$uv_command" "$uv_command" run --isolated --no-project --python '>=3.11' "$helper" "$@"
