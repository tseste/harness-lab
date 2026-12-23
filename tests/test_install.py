"""Verify installer pins without invoking a remote installer."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from harness_lab import __version__
from harness_lab.setup import apply_setup

ROOT = Path(__file__).resolve().parents[1]


class InstallTests(unittest.TestCase):
    def test_release_and_package_versions_agree(self):
        manifest = json.loads((ROOT / "builds/staff-engineer/manifest.json").read_bytes())
        package = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        self.assertEqual(__version__, package["version"])
        self.assertEqual("v" + __version__, manifest["release"])

    def test_receipt_records_installed_archive_revision(self):
        revision = "a" * 40
        with tempfile.TemporaryDirectory() as tmp, patch("importlib.metadata.distribution") as dist:
            dist.return_value.read_text.return_value = json.dumps({
                "url": f"https://github.com/tseste/harness-lab/archive/{revision}.tar.gz"})
            receipt = apply_setup(Path(tmp), "codex")
            self.assertEqual(receipt["source_commit"], revision)
            dist.return_value.read_text.return_value = json.dumps({"url": "file:///local/checkout"})
            self.assertIsNone(apply_setup(Path(tmp), "codex").get("source_commit"))

    @unittest.skipIf(os.name == "nt", "POSIX bootstrap")
    def test_streamed_installer_fetches_helper_at_requested_commit(self):
        revision = "a" * 40
        with tempfile.TemporaryDirectory() as tmp:
            uv = Path(tmp) / "uv"
            uv.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            uv.chmod(0o700)
            result = subprocess.run(["sh", "-s", "--", revision], input=(ROOT / "install.sh").read_text(),
                                    text=True, capture_output=True, cwd=tmp,
                                    env={**os.environ, "PATH": tmp + os.pathsep + os.environ["PATH"]})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"/{revision}/scripts/install.py", result.stdout)
            self.assertNotIn("/main/scripts/install.py", result.stdout)

    @unittest.skipIf(os.name == "nt", "POSIX bootstrap")
    def test_release_lookup_pins_both_helper_and_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sitecustomize.py").write_text("""
import io
import urllib.request
def lookup(request, **kwargs):
    if request.full_url.endswith('/releases/latest'):
        return io.BytesIO(b'{"tag_name":"v1.2.3"}')
    assert request.full_url.endswith('/commits/v1.2.3'), request.full_url
    return io.BytesIO(b'{"sha":"' + b'b' * 40 + b'"}')
urllib.request.urlopen = lookup
""")
            uv = root / "uv"
            uv.write_text("""#!/bin/sh
shift 5
if [ "$1" = python ]; then exec "$@"; fi
printf '%s\\n' "$@"
""")
            uv.chmod(0o700)
            for args in ([], ["v1.2.3"]):
                with self.subTest(args=args):
                    result = subprocess.run(["sh", "-s", "--", *args], input=(ROOT / "install.sh").read_text(),
                                            cwd=tmp, capture_output=True, text=True,
                                            env={**os.environ, "PATH": tmp + os.pathsep + os.environ["PATH"],
                                                 "PYTHONPATH": tmp})
                    self.assertEqual(result.returncode, 0, result.stderr)
                    url, commit = result.stdout.splitlines()
                    self.assertEqual(commit, "b" * 40)
                    self.assertTrue(url.endswith(f"/{commit}/scripts/install.py"))
