"""Formats, conversion with Docling, and the worker process (plan of the library, §3 and §4.3)."""

import hashlib
import os
import sys
import tempfile
import textwrap
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import samples
from earth_explorer import formats, pdf_models, vlm_models, workers
from earth_explorer.converter import ConversionError, convert_file, made_by, original_in
from earth_explorer.formats import GROUPS, TEXT, detect, formats_named
from earth_explorer.settings import AppError
from earth_explorer.workers import ConversionFailed, Worker, WorkerStopped


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class FormatTest(Folder):
    def test_every_text_format_has_a_sample_that_is_detected(self):
        # A format is enabled only with a sample that converts (test below).
        self.assertEqual(sorted(GROUPS[TEXT]), sorted(samples.MAKERS))
        for name in samples.MAKERS:
            with self.subTest(name):
                self.assertEqual(detect(samples.make(self.folder, name)).format, name)

    def test_files_that_are_not_documents(self):
        cases = {
            "code.py": b"print(1)\n", "other.json": b'{"a": 1}', "other.xml": b'<?xml version="1.0"?><root/>',
            "archive.zip": b"PK\x03\x04", "noext": b"just some text\n",
        }
        for name, content in cases.items():
            (self.folder / name).write_bytes(content)
        self.assertEqual(detect(self.folder / "code.py").reason, ".py")
        self.assertEqual(detect(self.folder / "other.json").reason, ".json (not a Docling document)")
        self.assertIsNone(detect(self.folder / "other.xml").format)
        self.assertEqual(detect(self.folder / "archive.zip").reason, ".zip")
        self.assertEqual(detect(self.folder / "noext").reason, "no extension")

    def test_formats_by_their_first_bytes(self):
        (self.folder / "scan").write_bytes(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        self.assertEqual(detect(self.folder / "scan").format, "pdf")
        (self.folder / "REPORT.PDF").write_bytes(b"%PDF-1.4\n")
        self.assertEqual(detect(self.folder / "REPORT.PDF").format, "pdf")
        (self.folder / "kept.dclx").write_bytes(b"PK")
        self.assertEqual(detect(self.folder / "kept.dclx").format, "dclx")
        # A Word file with the wrong extension is still read as what it is.
        samples.docx(self.folder / "real.docx")
        (self.folder / "real.docx").rename(self.folder / "misnamed.dotx")
        self.assertEqual(detect(self.folder / "misnamed.dotx").format, "docx")

    def test_names_in_only_and_skip(self):
        self.assertEqual(formats_named(["pdf", "DOCX"]), {"pdf", "docx"})
        self.assertEqual(formats_named(["markdown", ".md"]), {"md"})
        self.assertEqual(formats_named([".txt"]), {"md", "xml_uspto"})
        self.assertEqual(formats_named(["opendocument"]), {"odt", "ods", "odp"})
        self.assertEqual(formats_named(["image"]), {"image"})
        with self.assertRaisesRegex(AppError, "Unknown format: zipper, .foo"):
            formats_named(["zipper", ".foo", "pdf"])

    def test_the_backend_starts_without_docling(self):
        # Docling loads only when a format is needed, not at the start of the backend.
        script = "import sys, earth_explorer.formats, earth_explorer.workers; print('docling' in sys.modules)"
        import subprocess

        found = subprocess.run((sys.executable, "-c", script), cwd=workers.BACKEND, capture_output=True, text=True)
        self.assertEqual(found.stdout.strip(), "False", found.stderr)


class ConvertTest(Folder):
    def check_archive(self, target, source):
        with zipfile.ZipFile(target) as archive:
            self.assertIn("document.xml", archive.namelist())
        self.assertEqual(original_in(target)[0], hashlib.sha256(source.read_bytes()).hexdigest())

    def test_every_text_format_converts_with_its_original_inside(self):
        for name in GROUPS[TEXT]:
            with self.subTest(name):
                source = samples.make(self.folder, name)
                target = self.folder / f"{name}.dclx"
                found = convert_file(source, name, target)
                self.check_archive(target, source)
                self.assertEqual(found["status"], "success")
                self.assertEqual((found["original_bytes"], found["warnings"]), (source.stat().st_size, []))
                self.assertGreater(found["texts"] + found["tables"], 0)
                self.assertTrue(found["docling"] and found["docling_core"])

    def test_titles_and_tables(self):
        docx = convert_file(samples.make(self.folder, "docx"), "docx", self.folder / "a.dclx")
        self.assertEqual((docx["title"], docx["tables"]), (samples.TITLE, 1))
        # Without a title or a heading, the name of the file.
        csv = convert_file(samples.make(self.folder, "csv"), "csv", self.folder / "b.dclx")
        self.assertEqual((csv["title"], csv["tables"]), ("areas", 1))

    def test_doclang_and_docling_files(self):
        source = samples.make(self.folder, "md")
        convert_file(source, "md", self.folder / "notes.dclx")
        # A DCLX is kept as it is.
        kept = convert_file(self.folder / "notes.dclx", "dclx", self.folder / "kept.dclx")
        self.assertEqual((self.folder / "kept.dclx").read_bytes(), (self.folder / "notes.dclx").read_bytes())
        self.assertEqual((kept["title"], kept["tables"]), (samples.TITLE, 1))
        self.assertEqual(kept["original_sha256"], hashlib.sha256((self.folder / "notes.dclx").read_bytes()).hexdigest())
        # Docling JSON and DCLG are saved as DCLX, with the file as the original.
        from docling.document_converter import DocumentConverter

        document = DocumentConverter().convert(source).document
        document.save_as_json(self.folder / "notes.json")
        document.save_as_doclang(self.folder / "notes.dclg")
        for name, file_name in (("json_docling", "notes.json"), ("xml_doclang", "notes.dclg")):
            with self.subTest(name):
                self.assertEqual(detect(self.folder / file_name).format, name)
                found = convert_file(self.folder / file_name, name, self.folder / f"{name}.dclx")
                self.check_archive(self.folder / f"{name}.dclx", self.folder / file_name)
                self.assertEqual(found["title"], samples.TITLE)

    def test_damaged_files(self):
        (self.folder / "broken.dclx").write_bytes(b"not a zip")
        with self.assertRaisesRegex(ConversionError, "could not be read: .*zip"):
            convert_file(self.folder / "broken.dclx", "dclx", self.folder / "x.dclx")
        with zipfile.ZipFile(self.folder / "empty.dclx", "w") as archive:
            archive.writestr("other.txt", "x")
        with self.assertRaisesRegex(ConversionError, "not contain document.xml"):
            convert_file(self.folder / "empty.dclx", "dclx", self.folder / "y.dclx")
        (self.folder / "broken.docx").write_bytes(b"PK\x03\x04 not really")
        with self.assertRaisesRegex(ConversionError, "Docling could not read this file"):
            convert_file(self.folder / "broken.docx", "docx", self.folder / "z.dclx")
        self.assertFalse((self.folder / "z.dclx").exists())
        # Without Docling's models, a PDF is refused before Docling reads it.
        with mock.patch.object(pdf_models, "missing", return_value="PDFs and images need Docling's models."), \
                self.assertRaisesRegex(ConversionError, "need Docling's models"):
            convert_file(self.folder / "broken.docx", "pdf", self.folder / "z.dclx")
        with self.assertRaisesRegex(ConversionError, "can't read audio files yet"):
            convert_file(self.folder / "broken.docx", "audio", self.folder / "z.dclx")

    def test_a_model_whose_weights_are_gone_needs_review(self):
        # The job saved the exact weights: when they are not in the cache, Docling is not asked, and the standard
        # pipeline is not used in their place (plan of Docling's models, §3.3). Its models are not needed either.
        model = {"preset": "granite_docling_v2_2b", "engine": "mlx", "repo": "ibm-granite/granite-docling-v2-2b",
                 "revision": "1" * 40}
        with mock.patch.object(vlm_models, "hub_cache", return_value=self.folder), \
                mock.patch.object(pdf_models, "missing", return_value="PDFs and images need Docling's models."), \
                self.assertRaises(ConversionError) as failed:
            convert_file(self.folder / "broken.docx", "pdf", self.folder / "z.dclx", model=model)
        self.assertEqual(failed.exception.code, "model_changed")
        self.assertIn("ibm-granite/granite-docling-v2-2b at 111111111111 is not in the cache", str(failed.exception))
        with mock.patch.object(vlm_models, "installed_version", return_value="0.8.6"):
            self.assertEqual(made_by("pdf", model), {
                "pipeline": "vlm", "model": "granite_docling_v2_2b", "model_repo": "ibm-granite/granite-docling-v2-2b",
                "model_revision": "1" * 40, "engine": "mlx", "engine_version": "0.8.6", "reported": "app"})
        # A model is only for PDFs and images.
        self.assertEqual(made_by("docx", model), {"pipeline": "simple", "reported": "app"})


class WorkerTest(Folder):
    def fake(self, body, memory_limit=workers.MEMORY_LIMIT):
        """A worker that runs body for each request instead of Docling."""
        script = self.folder / "fake_worker.py"
        script.write_text(textwrap.dedent('''
            import json, os, subprocess, sys, time
            for line in sys.stdin:
                request = json.loads(line)
            ''') + textwrap.indent(textwrap.dedent(body), "    "))
        worker = Worker((sys.executable, str(script)), memory_limit)
        self.addCleanup(worker.close)
        return worker

    def test_the_real_worker_converts_a_file(self):
        worker = Worker()
        self.addCleanup(worker.close)
        source = samples.make(self.folder, "docx")
        found = worker.convert(source, "docx", self.folder / "report.dclx", 120)
        self.assertEqual((found["title"], found["tables"]), (samples.TITLE, 1))
        self.check_digest(found, source)
        # The same process converts the next file, and a failed file doesn't stop it.
        first = worker.process.pid
        (self.folder / "broken.docx").write_bytes(b"PK\x03\x04")
        with self.assertRaisesRegex(ConversionFailed, "Docling could not read this file"):
            worker.convert(self.folder / "broken.docx", "docx", self.folder / "broken.dclx", 120)
        worker.convert(samples.make(self.folder, "md"), "md", self.folder / "notes.dclx", 120)
        self.assertEqual(worker.process.pid, first)
        # Closing its stdin stops it.
        process = worker.process
        worker.close()
        self.assertIsNotNone(process.poll())

    def check_digest(self, found, source):
        self.assertEqual(found["original_sha256"], hashlib.sha256(source.read_bytes()).hexdigest())

    def test_a_worker_that_stops_is_started_again(self):
        worker = self.fake('''
            if request["source"].endswith("crash"):
                os._exit(3)
            print(json.dumps({"id": request["id"], "ok": True, "title": request["source"]}), flush=True)
            ''')
        with self.assertRaisesRegex(WorkerStopped, "Docling stopped on this file"):
            worker.convert(Path("crash"), "docx", Path("x"), 10)
        self.assertEqual(worker.convert(Path("fine"), "docx", Path("x"), 10)["title"], "fine")

    def test_a_line_that_is_not_the_answer_is_never_taken_for_it(self):
        # In job 2 of 2026-12-27, a log line of docling_ibm_models on stdout was read as an answer
        # (JSONDecodeError), and every later file got the answer of the file before it ("The file changed").
        worker = self.fake('''
            print("2026-12-27 10:43:58,123 MatchingPostProcessor WARNING  5 cells were dropped", flush=True)
            print(json.dumps({"id": request["id"] - 1, "ok": True, "title": "an old answer"}))
            print("[1, 2]")
            print(json.dumps({"id": request["id"], "ok": True, "title": request["source"]}), flush=True)
            print("after the answer", flush=True)
            ''')
        for name in ("a.pdf", "b.pdf", "c.pdf"):
            self.assertEqual(worker.convert(Path(name), "pdf", Path("x"), 10)["title"], name)

    def test_the_worker_writes_only_answers_to_stdout(self):
        script = self.folder / "noisy_worker.py"
        script.write_text(textwrap.dedent('''
            import logging, os, sys
            sys.path.insert(0, os.getcwd())  # The worker runs in the folder of the package.
            from earth_explorer import converter
            # As docling_ibm_models does: a handler on sys.stdout, made after the worker started.
            def noisy(request):
                handler = logging.StreamHandler(sys.stdout)
                logging.getLogger("noisy").addHandler(handler)
                logging.getLogger("noisy").warning("a log line")
                print("a print")
                os.write(1, b"a write to the file descriptor\\n")
                return {"ok": True, "title": request["source"]}
            converter.answer = noisy
            converter.main()
            '''))
        worker = Worker((sys.executable, str(script)))
        self.addCleanup(worker.close)
        with mock.patch.object(workers, "answer_of", wraps=workers.answer_of) as read:
            self.assertEqual(worker.convert(Path("a.pdf"), "pdf", Path("x"), 30)["title"], "a.pdf")
            self.assertEqual(worker.convert(Path("b.pdf"), "pdf", Path("x"), 30)["title"], "b.pdf")
        # Two lines on stdout: the two answers.
        self.assertEqual(read.call_count, 2)

    def test_one_set_of_models_at_a_time(self):
        # Plan of Docling's models, §3.3: the worker is ended when the next PDF or image needs other models, in both
        # directions, and kept for the same models and for formats that load none.
        worker = self.fake('''
            print(json.dumps({"id": request["id"], "ok": True, "pid": os.getpid(), "model": request.get("model")}),
                  flush=True)
            ''')
        v2 = {"preset": "granite_docling_v2_2b", "engine": "mlx", "repo": "ibm-granite/granite-docling-v2-2b",
              "revision": "1" * 40}
        other = {**v2, "revision": "2" * 40}

        def run(name, model=None):
            found = worker.convert(Path(f"x.{name}"), name, Path("x"), 10, model=model)
            return found["pid"], found["model"]

        standard, _ = run("pdf")
        self.assertEqual(run("image")[0], standard)
        first, sent = run("pdf", v2)
        self.assertNotEqual(first, standard)
        self.assertEqual(sent, v2)
        self.assertEqual(run("image", v2)[0], first)
        self.assertEqual(run("docx")[0], first)
        second = run("pdf", other)[0]
        self.assertNotEqual(second, first)
        self.assertNotEqual(run("pdf")[0], second)

    def test_a_limit_of_memory_for_one_file_and_the_code_of_a_failure(self):
        worker = self.fake('''
            if request["source"] == "big":
                time.sleep(30)
            print(json.dumps({"id": request["id"], "ok": False, "error": "Gone.", "code": "model_changed"}), flush=True)
            ''')
        with self.assertRaises(ConversionFailed) as failed:
            worker.convert(Path("small"), "pdf", Path("x"), 10)
        self.assertEqual((str(failed.exception), failed.exception.code), ("Gone.", "model_changed"))
        with self.assertRaisesRegex(WorkerStopped, "used more than 0 GB of memory"):
            worker.convert(Path("big"), "pdf", Path("x"), 20, memory_limit=1024)

    def test_the_time_limit_ends_the_worker_and_what_it_started(self):
        worker = self.fake('''
            child = subprocess.Popen((sys.executable, "-c", "import time; time.sleep(60)"))
            print(child.pid, file=sys.stderr, flush=True)
            open(request["target"], "w").write(str(child.pid))
            time.sleep(60)
            ''')
        started = time.monotonic()
        with self.assertRaisesRegex(WorkerStopped, "took more than 1 seconds"):
            worker.convert(Path("slow"), "docx", self.folder / "child.pid", 1)
        self.assertLess(time.monotonic() - started, 10)
        child = int((self.folder / "child.pid").read_text())
        for _ in range(50):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            self.fail("the program that the worker started still runs")

    def test_the_memory_limit(self):
        worker = self.fake('''
            time.sleep(30)
            ''', memory_limit=1024)
        with self.assertRaisesRegex(WorkerStopped, "used more than 0 GB of memory"):
            worker.convert(Path("big"), "docx", Path("x"), 20)

    def test_the_worker_gets_no_keys_of_the_app(self):
        worker = self.fake('''
            print(json.dumps({"id": request["id"], "ok": True, "names": sorted(os.environ)}), flush=True)
            ''')
        secrets = {"EARTH_EXPLORER_TOKEN": "t", "EARTH_EXPLORER_WEB_SEARCH_KEY": "k", "OPENAI_API_KEY": "o",
                   "DOCLING_ARTIFACTS_PATH": "/models", "HOME": os.environ.get("HOME", "/")}
        with mock.patch.dict(os.environ, secrets):
            names = worker.convert(Path("x"), "docx", Path("x"), 10)["names"]
        self.assertIn("DOCLING_ARTIFACTS_PATH", names)
        for name in ("EARTH_EXPLORER_TOKEN", "EARTH_EXPLORER_WEB_SEARCH_KEY", "OPENAI_API_KEY"):
            self.assertNotIn(name, names)


if __name__ == "__main__":
    unittest.main()
