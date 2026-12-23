"""All indexed benchmarks are pinned metadata until explicitly needed."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import shutil
from pathlib import Path
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from harness_lab import evaluation as ev


TASKS = {"api-pagination", "checkout-incident", "training-data-quality", "network-segmentation",
         "release-verification", "serving", "feature-parity", "monitoring-regression",
         "regex-log", "raman-fitting", "constraints-scheduling"}


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.original_env = dict(os.environ)
        self.cache = Path(self.enterContext(tempfile.TemporaryDirectory())) / "cache"
        self.enterContext(patch.dict(os.environ, HARNESS_LAB_CACHE=str(self.cache),
                                     HARNESS_LAB_OFFLINE="1", HARNESS_LAB_INFERENCE_URL=""))

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ev.main(["--harness", "codex", *args]), 0)
        return out.getvalue()

    def test_no_task_payloads_bundled(self):
        for name in TASKS:
            self.assertFalse((ev.DATA / name).exists(), name)
            self.assertTrue((ev.DATA / "index" / "sources" / f"{name}.json").is_file())

    def test_offline_preview_and_cache_miss(self):
        with patch("harness_lab.acquisition.download", side_effect=AssertionError):
            plan = json.loads(self.cli("--perspective", "debugging", "--dry-run"))
            self.assertEqual({row["id"] for row in plan["tasks"]}, {"checkout-incident", "monitoring-regression"})

            self.assertFalse(self.cache.exists())
            for name in sorted(TASKS):
                with self.subTest(name=name), redirect_stderr(io.StringIO()) as error:
                    with self.assertRaises(SystemExit) as exc:
                        self.cli("--task", name, "--fetch-only")
                    self.assertEqual(exc.exception.code, 2)
                    self.assertIn("offline", error.getvalue().lower())
                    self.assertIn(name, error.getvalue())

    def test_invalid_requests_do_not_download(self):
        os.environ["HARNESS_LAB_OFFLINE"] = "0"
        for args in (["--task", "serving"], ["--task", str(self.cache.parent), "--dry-run"],
                     ["--fetch-only", "--dry-run"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), \
                    patch("harness_lab.acquisition.download", side_effect=AssertionError):
                with self.assertRaises(SystemExit) as exc:
                    self.cli(*args)
                self.assertEqual(exc.exception.code, 2)
        self.assertFalse(self.cache.exists())

    def test_untrusted_download_is_never_published(self):
        os.environ["HARNESS_LAB_OFFLINE"] = "0"
        with patch("harness_lab.acquisition.download", return_value=b"unexpected") as download:
            with self.assertRaises(ValueError):
                ev.task_source("regex-log")
            self.assertTrue(download.called)
            for call in download.call_args_list:
                self.assertTrue(call.args[0].startswith(
                    "https://raw.githubusercontent.com/harbor-framework/terminal-bench-2/"
                    "2fd12b88aafdd04a52c298e3940bcb189f9766d6/"))
        self.assertFalse(any(f.is_file() for f in self.cache.rglob("*")))

    def test_warm_cache_cannot_mask_revision_drift(self):
        with patch.dict(os.environ, self.original_env, clear=True):
            original = ev.task_source("checkout-incident")
        shutil.copytree(original["source"], self.cache / original["source"].name)
        registry = ev.load_registry(ev.DATA / "index")
        registry["checkout-incident"]["revision"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "revision"):
            ev.task_source("checkout-incident", registry=registry)

    def test_unsafe_source_path_fails_before_download(self):
        data = self.cache.parent / "data"
        shutil.copytree(ev.DATA / "index", data / "index")
        path = data / "index/sources/api-pagination.json"
        source = ev.read_json(path)
        source["files"][0]["path"] = "../escape"
        ev.write_json(path, source)
        os.environ["HARNESS_LAB_OFFLINE"] = "0"
        with patch.object(ev, "DATA", data), patch("harness_lab.acquisition.download", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                ev.task_source("api-pagination")

    def test_concurrent_fetches_publish_one_complete_task(self):
        with patch.dict(os.environ, self.original_env, clear=True):
            original = ev.task_source("api-pagination")
        entry = original["index"]
        prefix = f"https://raw.githubusercontent.com/tseste/harness-lab/{entry['revision']}/benchmarks/api-pagination/"
        blobs = {prefix + f["path"]: (original["source"] / f["path"]).read_bytes()
                 for f in ev.inventory(original["source"])}
        barrier = Barrier(2, timeout=10)

        def fetch(url):
            if url.endswith("/prompt.md"):
                barrier.wait()
            return blobs[url]

        os.environ["HARNESS_LAB_OFFLINE"] = "0"
        with patch("harness_lab.acquisition.download", side_effect=fetch), ThreadPoolExecutor(2) as pool:
            left, right = pool.map(ev.task_source, ["api-pagination"] * 2)
        self.assertEqual(left["source"], right["source"])
        self.assertEqual(left["inputs"], original["inputs"])
        self.assertEqual(right["inputs"], original["inputs"])
        self.assertEqual(list(self.cache.rglob("prompt.md")), [left["source"] / "prompt.md"])

    def test_only_selected_task_is_fetched_and_rechecked_offline(self):
        # Reuse the pinned source bytes from a real materialization as an offline transport.
        with patch.dict(os.environ, self.original_env, clear=True):
            original = ev.task_source("feature-parity")
        manifest = original["provenance"]
        prefix = "https://raw.githubusercontent.com/oracle-samples/mlops-bench/" + manifest["revision"] + "/"
        blobs = {}
        for file in manifest["files"]:
            path = file["path"]
            url = prefix + (path if path == "LICENSE" else manifest["upstream_path"] + "/" + path)
            blobs[url] = (original["source"] / path).read_bytes()
        os.environ["HARNESS_LAB_OFFLINE"] = "0"
        with patch("harness_lab.acquisition.download", side_effect=blobs.__getitem__) as download:
            self.cli("--fetch-only", "--task", "feature-parity")
            self.assertEqual({call.args[0] for call in download.call_args_list}, set(blobs))
        os.environ["HARNESS_LAB_OFFLINE"] = "1"
        with patch("harness_lab.acquisition.download", side_effect=AssertionError):
            task = ev.task_source("feature-parity")
            self.assertTrue(task["source"].is_relative_to(self.cache))
            self.assertEqual(task["inputs"], original["inputs"])
            (task["verifier"] / "test_f2p.py").write_text("raise AssertionError")
            with self.assertRaises(ValueError):
                ev.task_source("feature-parity")
