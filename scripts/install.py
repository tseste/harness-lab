"""Resolve a Harness Lab revision, then let uv install and manage the tool."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

REPOSITORY = "tseste/harness-lab"
API = f"https://api.github.com/repos/{REPOSITORY}"
WINDOWS = os.name == "nt"


def github(path):
    request = Request(f"{API}/{path}", headers={"User-Agent": "harness-lab-installer"})
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def resolve(revision):
    if revision is None:
        try:
            revision = github("releases/latest")["tag_name"]
        except HTTPError as error:
            if error.code != 404:
                raise
            revision = "main"
            print("No published release; using main.", flush=True)
    commit = github(f"commits/{quote(revision, safe='')}")["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("GitHub did not return a full commit.")
    if re.fullmatch(r"[0-9a-fA-F]{40}", revision) and commit != revision.lower():
        raise ValueError("Resolved commit differs from the requested commit.")
    return revision, commit


def install(uv, commit, env):
    tool_dir = Path(subprocess.check_output([uv, "tool", "dir"], env=env, encoding="utf-8").strip())
    bin_dir = Path(subprocess.check_output([uv, "tool", "dir", "--bin"], env=env, encoding="utf-8").strip())
    name = "harness-lab.exe" if WINDOWS else "harness-lab"
    launcher = bin_dir / name
    uv_launcher = tool_dir / "harness-lab" / ("Scripts" if WINDOWS else "bin") / name
    legacy_root = Path(env.get("HARNESS_LAB_PREFIX", "~/.local")).expanduser().resolve() / "lib/harness-lab"
    legacy_target = None
    if launcher.exists() or launcher.is_symlink():
        target = launcher.resolve()
        legacy = (not WINDOWS and launcher.is_symlink() and target.name == "harness-lab" and target.parent.name == "bin"
                  and target.parent.parent.name.startswith("install.") and target.parent.parent.parent == legacy_root)
        if WINDOWS:
            attributes = launcher.lstat()
            managed = (stat.S_ISREG(attributes.st_mode) and not launcher.is_symlink() and
                       not (getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT) and
                       uv_launcher.is_file() and launcher.read_bytes() == uv_launcher.read_bytes())
        else:
            managed = launcher.is_symlink() and target == uv_launcher.resolve()
        if legacy:
            legacy_target = launcher.readlink()
        elif not managed:
            raise ValueError(f"Existing command preserved: {launcher}. Choose HARNESS_LAB_PREFIX or remove it yourself.")
    requirement = f"harness-lab[eval] @ https://github.com/{REPOSITORY}/archive/{commit}.tar.gz"
    if legacy_target is not None:
        if not launcher.is_symlink() or launcher.readlink() != legacy_target:
            raise ValueError(f"Command changed during installation; preserved: {launcher}")
        launcher.unlink()
    try:
        subprocess.run([uv, "tool", "install", "--python", ">=3.11", requirement], env=env, check=True)
    except BaseException:
        if legacy_target is not None:
            if launcher.is_symlink() and launcher.resolve() == uv_launcher.resolve():
                launcher.unlink()
            if not launcher.exists() and not launcher.is_symlink():
                launcher.symlink_to(legacy_target)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?", help="vMAJOR.MINOR.PATCH or a full 40-hex commit; default: latest release or main")
    args = parser.parse_args()
    if args.revision and not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+|[0-9a-fA-F]{40}", args.revision):
        parser.error("revision must be vMAJOR.MINOR.PATCH or a full 40-hex commit")
    env = os.environ.copy()
    if prefix := env.get("HARNESS_LAB_PREFIX"):
        prefix = Path(prefix).expanduser().resolve()
        env.update(UV_TOOL_DIR=str(prefix / "lib/harness-lab/tools"), UV_TOOL_BIN_DIR=str(prefix / "bin"))
    uv = env.get("HARNESS_LAB_UV") or shutil.which("uv")
    if not uv:
        parser.error("uv is required; run install.sh or install.ps1 to bootstrap it")
    try:
        revision, commit = resolve(args.revision)
        print(f"Installing {revision} at commit {commit}", flush=True)
        install(uv, commit, env)
        print(f"Installed {revision} at commit {commit}")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Installation failed: {error}\n")


if __name__ == "__main__":
    main()
