#!/usr/bin/env python3
"""Refresh or check manifest hashes after regenerating canonical role files."""

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def encoded(value):
    return (json.dumps(value, indent=2) + "\n").encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = ROOT / "setups/manifest.json"
    manifest = json.loads(path.read_bytes())
    desired = {}
    for item in manifest["shared_files"]:
        item["sha256"] = hashlib.sha256((ROOT / item["source"]).read_bytes()).hexdigest()
    for item in manifest["harnesses"].values():
        host_path = ROOT / item["manifest"]
        host = json.loads(host_path.read_bytes())
        for asset in host["files"]:
            asset["sha256"] = hashlib.sha256((ROOT / asset["source"]).read_bytes()).hexdigest()
        desired[host_path] = encoded(host)
        item["sha256"] = hashlib.sha256(desired[host_path]).hexdigest()
    desired[path] = encoded(manifest)
    for destination, content in desired.items():
        if args.check:
            if destination.read_bytes() != content:
                raise SystemExit(f"Stale manifest hashes: {destination.relative_to(ROOT)}; run python setups/build.py")
        else:
            destination.write_bytes(content)
    print("Verified published manifest hashes." if args.check else "Updated published manifest hashes.")


if __name__ == "__main__":
    main()
