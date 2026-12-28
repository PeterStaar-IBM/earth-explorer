"""Docling's vision-language models (plan of Docling's models, step 3): the presets, the engine that the app chooses,
and what counts as downloaded. The platform, the installed versions and the Hugging Face cache are faked; the presets
are Docling's own."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from earth_explorer import vlm_models
from earth_explorer.vlm_models import Choice, Unavailable, choose

V2 = "ibm-granite/granite-docling-v2-2b"
COMMIT = "1a542535" + "0" * 32
OTHER = "9" * 40


class VlmModelsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name)
        for target, value in ((vlm_models, "hub_cache"), (vlm_models, "apple_silicon")):
            patcher = mock.patch.object(target, value)
            self.addCleanup(patcher.stop)
            setattr(self, value, patcher.start())
        self.hub_cache.return_value = self.cache
        self.apple_silicon.return_value = True
        self.versions = {"mlx": "0.8.6", "transformers": "5.27.1"}
        patcher = mock.patch.object(vlm_models, "installed_version", side_effect=lambda engine: self.versions[engine])
        patcher.start()
        self.addCleanup(patcher.stop)

    def download(self, repo, commit=COMMIT, shards=None, missing=(), ref="main"):
        """A snapshot as huggingface_hub writes it: refs/main, and snapshots/<commit> with the files."""
        folder = self.cache / f"models--{repo.replace('/', '--')}"
        files = folder / "snapshots" / commit
        files.mkdir(parents=True)
        if ref:
            (folder / "refs").mkdir(exist_ok=True)
            (folder / "refs" / ref).write_text(commit)
        (files / "config.json").write_text("{}")
        if shards:
            (files / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {
                f"layer.{index}": name for index, name in enumerate(shards)}}))
            for name in shards:
                if name not in missing:
                    (files / name).write_bytes(b"w")
        else:
            (files / "model.safetensors").write_bytes(b"w")
        return folder

    def test_names_as_the_cli_writes_them_and_wrong_names(self):
        self.download(V2)
        self.assertEqual(choose("granite-docling-v2-2b").preset, "granite_docling_v2_2b")
        with self.assertRaisesRegex(Unavailable, "no model preset granite_dockling. Did you mean granite_docling"):
            choose("granite_dockling")

    def test_versions_are_compared_without_packaging(self):
        # A plain install has no packaging: the numbers at the start of a version are compared.
        at_least = vlm_models.version_at_least
        self.assertTrue(at_least("5.27.1", "5.23"))
        self.assertTrue(at_least("5.23", "5.23.0"))
        self.assertTrue(at_least("0.10.0", "0.8.6"))
        self.assertFalse(at_least("0.8.5", "0.8.6"))
        self.assertFalse(at_least("4.57.1", "5.0"))
        self.assertTrue(at_least("5.27.1rc2", "5.27"))
        self.assertTrue(at_least("5.0", None))
        self.assertFalse(at_least(None, "1"))

    def test_presets_that_run_elsewhere_are_refused(self):
        with self.assertRaisesRegex(Unavailable, "deepseek_ocr runs on a server, not in the app"):
            choose("deepseek_ocr")
        with self.assertRaisesRegex(Unavailable, "dots_ocr runs on vLLM, not in the app"):
            choose("dots_ocr")
        self.apple_silicon.return_value = False
        with self.assertRaisesRegex(Unavailable, "gemma_12b needs MLX, which runs only on a Mac"):
            choose("gemma_12b")

    def test_mlx_on_a_mac_with_transformers_as_the_fallback(self):
        self.download(V2)
        found = choose("granite_docling_v2_2b")
        self.assertEqual((found.engine, found.repo, found.revision, found.install), ("mlx", V2, COMMIT, False))
        self.assertEqual((found.fallback.engine, found.fallback.install), ("transformers", False))
        self.assertEqual(found.request(), {"preset": "granite_docling_v2_2b", "engine": "mlx", "repo": V2,
                                           "revision": COMMIT})
        # mlx-vlm missing or older than the preset needs: the job installs it.
        for version in (None, "0.7.0"):
            self.versions["mlx"] = version
            found = choose("granite_docling_v2_2b")
            self.assertEqual((found.engine, found.install, found.needs_version), ("mlx", True, "0.8.1"))
        # Without transformers 5.23, there is no fallback that can stand in for MLX.
        self.versions["transformers"] = "4.57.6"
        self.assertIsNone(choose("granite_docling_v2_2b").fallback)

    def test_the_engine_follows_the_weights_and_the_platform(self):
        # granite_docling has its own repository for MLX: only the transformers weights are there.
        self.download("ibm-granite/granite-docling-258M")
        self.assertEqual(choose("granite_docling").engine, "transformers")
        self.download("ibm-granite/granite-docling-258M-mlx")
        self.assertEqual((choose("granite_docling").engine, choose("granite_docling").repo),
                         ("mlx", "ibm-granite/granite-docling-258M-mlx"))
        self.apple_silicon.return_value = False
        self.assertEqual(choose("granite_docling").engine, "transformers")

    def test_what_counts_as_downloaded(self):
        with self.assertRaisesRegex(Unavailable, "not downloaded: run npm run setup -- --vlm granite_docling_v2_2b"):
            choose("granite_docling_v2_2b")
        # A shard that the index lists is missing.
        folder = self.download(V2, shards=["model-1.safetensors", "model-2.safetensors"],
                               missing=["model-2.safetensors"])
        with self.assertRaisesRegex(Unavailable, "not downloaded"):
            choose("granite_docling_v2_2b")
        (folder / "snapshots" / COMMIT / "model-2.safetensors").write_bytes(b"w")
        # A stray download that stopped does not count against a complete snapshot.
        (folder / "blobs").mkdir()
        (folder / "blobs" / "abc.incomplete").write_bytes(b"")
        self.assertEqual(choose("granite_docling_v2_2b").revision, COMMIT)
        # refs/main names a commit whose snapshot is not there.
        (folder / "refs" / "main").write_text(OTHER)
        with self.assertRaisesRegex(Unavailable, "not downloaded"):
            choose("granite_docling_v2_2b")

    def test_a_saved_commit_is_found_without_refs(self):
        self.download(V2, ref=None)
        self.assertEqual(vlm_models.snapshot(V2, COMMIT)[0], COMMIT)
        self.assertIsNone(vlm_models.snapshot(V2, "main"))
        self.assertIsNone(vlm_models.snapshot(V2, OTHER))


    def test_the_limits_of_one_file_follow_the_weights(self):
        # Plan of Docling's models, §3.3: memory and time for one file, from the size of the weights in the cache.
        self.download(V2)
        (self.cache / f"models--{V2.replace('/', '--')}" / "snapshots" / COMMIT / "model.safetensors").write_bytes(
            b"w" * (2 * 1024 ** 2))
        gb = 2 / 1024
        mlx = {"preset": "granite_docling_v2_2b", "engine": "mlx", "repo": V2, "revision": COMMIT}
        least = 1024 ** 3
        with mock.patch.object(vlm_models, "physical_memory", return_value=64 * 1024 ** 3):
            self.assertEqual(vlm_models.memory_limit(mlx, least), 3 * 2 * 1024 ** 2 + vlm_models.MEMORY_MARGIN)
            # Never less than the standard pipeline's, and never more than a share of the computer's memory.
            self.assertEqual(vlm_models.memory_limit(mlx, 50 * 1024 ** 3), 50 * 1024 ** 3)
        with mock.patch.object(vlm_models, "physical_memory", return_value=4 * 1024 ** 3):
            self.assertEqual(vlm_models.memory_limit(mlx, least), 3 * 1024 ** 3)
        self.assertEqual(vlm_models.seconds_for(mlx, None), vlm_models.UNKNOWN_PAGES_SECONDS)
        self.assertEqual(vlm_models.seconds_for(mlx, 1), vlm_models.LEAST_SECONDS)
        self.assertAlmostEqual(vlm_models.seconds_for(mlx, 1000), 3 * (20 + 15 * gb + 1000 * (1.7 + 0.95 * gb)))
        transformers = {**mlx, "engine": "transformers"}
        self.assertGreater(vlm_models.seconds_for(transformers, 1000), 2 * vlm_models.seconds_for(mlx, 1000))
        # Weights that are gone: the limits of a model of no size, as the conversion fails on them anyway.
        gone = {**mlx, "revision": OTHER}
        self.assertEqual(vlm_models.memory_limit(gone, least), max(least, vlm_models.MEMORY_MARGIN))


    def test_the_installation_with_the_uv_that_runs_the_app(self):
        # uv run gives the backend the path of its uv in UV; the check runs in a new process.
        script = self.cache / "uv"
        log = self.cache / "uv.log"
        script.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\n[ -f {self.cache}/fail ] && "
                          "{ echo 'error: Failed to fetch: no network' >&2; exit 2; }\nexit 0\n")
        script.chmod(0o755)
        with mock.patch.dict(os.environ, {"UV": str(script)}):
            (self.cache / "fail").write_text("")
            self.assertEqual(vlm_models.install("transformers", "5.23.0"),
                             "uv could not install it: error: Failed to fetch: no network")
            (self.cache / "fail").rename(self.cache / "works")
            # The check finds the version that a new process imports (none in a plain install, without the group vlm).
            if vlm_models.checked_version("transformers"):
                self.assertIsNone(vlm_models.install("transformers", "5.0"))
            else:
                self.assertEqual(vlm_models.install("transformers", "5.0"),
                                 "transformers is not importable after the installation, and 5.0 is needed.")
            self.assertIn("is needed", vlm_models.install("transformers", "99"))
        self.assertIn("sync --project", log.read_text())
        self.assertIn("--locked --inexact --group vlm", log.read_text())
        with mock.patch.dict(os.environ, {"UV": "", "PATH": ""}):
            self.assertEqual(vlm_models.install("transformers", None), "uv is not on PATH.")


    def test_the_check_after_the_installation_imports_the_engine(self):
        # Implementation review 3: an engine whose module is there, with its metadata, but that fails to import
        # (such as a broken native library) is not ready.
        packages = self.cache / "site"
        for name in ("docling_parse", "pypdfium2", "mlx_vlm"):
            (packages / name).mkdir(parents=True)
            (packages / name / "__init__.py").write_text("")
        (packages / "mlx_vlm-0.8.6.dist-info").mkdir()
        (packages / "mlx_vlm-0.8.6.dist-info" / "METADATA").write_text("Metadata-Version: 2.1\nName: mlx-vlm\nVersion: 0.8.6\n")
        with mock.patch.dict(os.environ, {"PYTHONPATH": str(packages)}):
            self.assertEqual(vlm_models.checked_version("mlx"), "0.8.6")
            (packages / "mlx_vlm" / "__init__.py").write_text("raise ImportError('libmlx.dylib not found')\n")
            self.assertIsNone(vlm_models.checked_version("mlx"))

    def test_what_can_run_here_for_services_and_the_completion(self):
        ids = ("smoldocling", "granite_docling_v2_2b", "glm_ocr", "granite_docling_v2_500m", "dots_ocr")
        ready = {"smoldocling": Choice("smoldocling", "transformers", "r", "1" * 40),
                 "granite_docling_v2_2b": Choice("granite_docling_v2_2b", "mlx", "r", "1" * 40, install=True),
                 "glm_ocr": Choice("glm_ocr", "mlx", "r", "1" * 40),
                 "granite_docling_v2_500m": Choice("granite_docling_v2_500m", "mlx", "r", "1" * 40, install=True)}

        def choose(name):
            if name not in ready:
                raise Unavailable("Not downloaded.")
            return ready[name]

        with mock.patch.object(vlm_models, "preset_ids", return_value=ids), \
                mock.patch.object(vlm_models, "choose", side_effect=choose):
            found = vlm_models.here()
        # The default first, then the other Granite Docling v2 model, then in Docling's order.
        self.assertEqual([(item["preset"], item["engine"], item["install"]) for item in found["presets"]],
                         [("granite_docling_v2_500m", "mlx", True), ("granite_docling_v2_2b", "mlx", True),
                          ("smoldocling", "transformers", False), ("glm_ocr", "mlx", False)])
        self.versions["mlx"] = None
        self.assertEqual(vlm_models.mlx_text(), "MLX: not installed — installed by the first job with --model")
        self.versions["mlx"] = "0.8.6"
        self.assertEqual(vlm_models.mlx_text(), "MLX: ready (mlx-vlm 0.8.6)")
        self.apple_silicon.return_value = False
        self.assertEqual(vlm_models.mlx_text(), "MLX: not used on this computer")


if __name__ == "__main__":
    unittest.main()
