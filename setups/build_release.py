#!/usr/bin/env python3
"""Build local release assets; uploading or publishing is a separate action."""

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    subprocess.run([sys.executable, str(ROOT / "setups/build.py"), "--check"], check=True)
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        subprocess.run([sys.executable, "setup.py", "sdist", "--dist-dir", temporary], cwd=ROOT, check=True)
        archives = list(Path(temporary).glob("*.tar.gz"))
        if len(archives) != 1:
            raise SystemExit("Expected exactly one source release archive.")
        archive = args.output / "harness-lab.tar.gz"
        shutil.copyfile(archives[0], archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (args.output / "SHA256SUMS").write_text(f"{digest}  harness-lab.tar.gz\n")
    shutil.copyfile(ROOT / "install.sh", args.output / "install.sh")
    print(f"Built {archive} and SHA256SUMS; nothing was published.")


if __name__ == "__main__":
    main()
