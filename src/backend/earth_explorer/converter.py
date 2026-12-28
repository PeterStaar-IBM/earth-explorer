"""The worker process that converts documents with Docling, one at a time: python -m earth_explorer.converter.

Docling runs here, and not in the backend: a conversion can take minutes, use much memory, or stop the process on
a bad file. The backend (workers.py) starts this process, sends one request as a JSON line on stdin, and reads one
answer as a JSON line on stdout. The process stops when its stdin closes, so it stops with the backend.

A request: {"id": <number>, "source": <path>, "format": <name in formats.py>, "target": <path of the DCLX to write>,
            "model": {"preset", "engine", "repo", "revision"}, only for a PDF or an image with a VLM}
An answer: {"id": <the request's>, "ok": true, "title", "pages", "texts", "tables", "status", "warnings",
            "original_sha256", "original_bytes", "docling", "docling_core", and how it was made: "pipeline", "model",
            "model_repo", "model_revision", "engine", "engine_version", "reported"},
            or {"id", "ok": false, "error": <a sentence>, "code": <only for some errors, such as model_changed>}
Only answers go to stdout; anything else written there goes to stderr, the worker's log.
"""

import hashlib
import json
import os
import shutil
import sys
import zipfile
from functools import cache
from importlib import metadata
from pathlib import Path
from typing import Any

from earth_explorer.formats import GROUP_OF, PAGES, TEXT

# The parts of a DCLX that are not the original document.
ARCHIVE_PARTS = ("[Content_Types].xml", "document.xml", "source-metadata.xml")
ARCHIVE_FOLDERS = ("_rels/", "pages/", "assets/", "audio/", "video/")
# Limits of a DCLX that is read: its number of parts and their unpacked size.
MAX_ARCHIVE_PARTS = 20_000
MAX_ARCHIVE_BYTES = 2_000_000_000
MAX_WARNINGS = 20


class ConversionError(Exception):
    """A conversion that failed, with a sentence for the user. code: what the job does with it, such as
    model_changed, which needs review."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


MODEL_CHANGED = ("The weights of the model changed, or are gone, since the overview: {repo} at {revision} is not in "
                 "the cache. Add it again to see the model in an overview.")


def package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


# Page images for the viewer, at 1.5 times 72 dots per inch.
PAGE_IMAGE_SCALE = 1.5


@cache
def converter_for(name: str) -> Any:
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter

    if GROUP_OF.get(name) != PAGES:
        return DocumentConverter(allowed_formats=[InputFormat(name)])
    # PDFs and images: the layout and table models from the folder that setup filled, without a network.
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import ImageFormatOption, PdfFormatOption

    from earth_explorer.pdf_models import models_dir

    options = PdfPipelineOptions(
        artifacts_path=models_dir(), generate_page_images=True, images_scale=PAGE_IMAGE_SCALE, do_ocr=True,
        do_table_structure=True,
    )
    option = PdfFormatOption if name == "pdf" else ImageFormatOption
    return DocumentConverter(allowed_formats=[InputFormat(name)], format_options={InputFormat(name): option(pipeline_options=options)})


def check_archive(path: Path) -> zipfile.ZipFile:
    """Opens a DCLX, and checks that it has a document and stays inside the limits."""
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as error:
        raise ConversionError("This is not a DocLang archive (DCLX): it is not a valid zip file.") from error
    entries = archive.infolist()
    if len(entries) > MAX_ARCHIVE_PARTS or sum(entry.file_size for entry in entries) > MAX_ARCHIVE_BYTES:
        archive.close()
        raise ConversionError("This DocLang archive is too large to read.")
    if "document.xml" not in archive.namelist():
        archive.close()
        raise ConversionError("This DocLang archive has no document.xml.")
    return archive


def original_in(path: Path) -> tuple[str, int]:
    """The SHA-256 and size of the original document inside a DCLX."""
    with check_archive(path) as archive:
        originals = [
            entry for entry in archive.infolist()
            if entry.filename not in ARCHIVE_PARTS and not entry.filename.startswith(ARCHIVE_FOLDERS) and not entry.is_dir()
        ]
        if len(originals) != 1:
            raise ConversionError("The converted document has no original inside.")
        digest = hashlib.sha256()
        with archive.open(originals[0]) as part:
            for block in iter(lambda: part.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest(), originals[0].file_size


def extract_original(path: Path, folder: Path) -> Path:
    """Copies the original document out of a DCLX into folder, with its own file name. For /library reconvert."""
    with check_archive(path) as archive:
        originals = [
            entry for entry in archive.infolist()
            if entry.filename not in ARCHIVE_PARTS and not entry.filename.startswith(ARCHIVE_FOLDERS) and not entry.is_dir()
        ]
        if len(originals) != 1:
            raise ConversionError("This document has no original inside, so it can't be converted again.")
        # Only the name: a name in the archive can't write outside the folder.
        target = folder / (Path(originals[0].filename).name or "original")
        with archive.open(originals[0]) as part, target.open("wb") as file:
            shutil.copyfileobj(part, file, 1 << 20)
        return target


def file_digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest(), path.stat().st_size


def title_of(document: Any, source: Path) -> str:
    """The document's own title: its title item, else its first heading, else the file name without extension."""
    from docling_core.types.doc.document import SectionHeaderItem, TitleItem

    for item, _ in document.iterate_items():
        if isinstance(item, TitleItem) and item.text.strip():
            return item.text.strip()[:300]
    for item, _ in document.iterate_items():
        if isinstance(item, SectionHeaderItem) and item.text.strip():
            return item.text.strip()[:300]
    return source.stem


def counts(document: Any) -> dict[str, Any]:
    return {"pages": len(document.pages) or None, "texts": len(document.texts), "tables": len(document.tables)}


@cache
def vlm_converter(preset: str, engine: str, repo: str, revision: str) -> Any:
    """One converter for PDFs and images with a VLM preset, so that a PDF and then an image load the model once. The
    engine is the app's choice, never Docling's automatic one, and the weights are the exact commit that the job saved
    (plan of Docling's models, §3.3)."""
    from docling.backend.image_backend import ImageDocumentBackend
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import VlmConvertOptions, VlmPipelineOptions
    from docling.datamodel.stage_model_specs import EngineModelConfig
    from docling.datamodel.vlm_engine_options import MlxVlmEngineOptions, TransformersVlmEngineOptions
    from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
    from docling.pipeline.vlm_pipeline import VlmPipeline

    from earth_explorer.vlm_models import engine_type

    options = VlmConvertOptions.from_preset(preset)
    # A copy: the change of the weights stays in this converter.
    spec = options.model_spec = options.model_spec.model_copy(deep=True)
    kind = engine_type(engine)
    current = spec.engine_overrides.get(kind)
    spec.engine_overrides[kind] = (current.model_copy(update={"repo_id": repo, "revision": revision}) if current
                                   else EngineModelConfig(repo_id=repo, revision=revision))
    options.engine_options = MlxVlmEngineOptions() if engine == "mlx" else TransformersVlmEngineOptions()
    pipeline = VlmPipelineOptions(vlm_options=options, generate_page_images=True, images_scale=PAGE_IMAGE_SCALE)
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.IMAGE],
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_cls=VlmPipeline, pipeline_options=pipeline),
            # As Docling's command line: an image is read as one page.
            InputFormat.IMAGE: ImageFormatOption(pipeline_cls=VlmPipeline, pipeline_options=pipeline,
                                                 backend=ImageDocumentBackend),
        },
    )


def made_by(name: str, model: dict[str, str] | None = None) -> dict[str, Any]:
    """How the app converts a format, as a version records it (plan of Docling's models, §3.6)."""
    group = GROUP_OF.get(name)
    if group == PAGES and model:
        from earth_explorer.vlm_models import installed_version

        return {"pipeline": "vlm", "model": model["preset"], "model_repo": model["repo"],
                "model_revision": model["revision"], "engine": model["engine"],
                "engine_version": installed_version(model["engine"]), "reported": "app"}
    if group == "doclang":
        return {"pipeline": "import", "reported": "app"}
    if group == PAGES:
        from earth_explorer.pdf_models import LAYOUT, revision_of

        return {"pipeline": "standard", "model_repo": LAYOUT.replace("--", "/", 1), "model_revision": revision_of(LAYOUT),
                "reported": "app"}
    return {"pipeline": "simple", "reported": "app"}


def convert_file(source: Path, name: str, target: Path, web_page: bool = False,
                 model: dict[str, str] | None = None) -> dict[str, Any]:
    """Converts one file to a DCLX at target, with the original inside. Returns what the version records.

    web_page: HTML from an address, of which Docling reads only the content, without menus, as read_webpage does.
    model: for a PDF or an image, the VLM that the job chose (vlm_models.Choice.request()), else the standard pipeline.
    """
    if name == "dclx":
        # Already DocLang: kept as it is, after a check that it opens.
        check_archive(source).close()
        document = load(source, name)
        shutil.copyfile(source, target)
        sha256, size = file_digest(source)
        return {**counts(document), "title": title_of(document, source), "status": "success", "warnings": [],
                "original_sha256": sha256, "original_bytes": size, **versions(), **made_by(name)}
    if GROUP_OF.get(name) not in (TEXT, "doclang", PAGES):
        raise ConversionError(f"Docling in the app can't read {name} files yet.")
    model = model if GROUP_OF.get(name) == PAGES else None
    if model:
        from earth_explorer.vlm_models import snapshot

        if not snapshot(model["repo"], model["revision"]):
            raise ConversionError(MODEL_CHANGED.format(repo=model["repo"], revision=model["revision"][:12]),
                                  "model_changed")
    elif GROUP_OF.get(name) == PAGES:
        from earth_explorer.pdf_models import missing

        if missing():
            raise ConversionError(missing())
    from docling.datamodel.base_models import ConversionStatus

    page = source.read_bytes() if web_page and name == "html" else None
    try:
        if page is not None:
            from io import BytesIO

            from docling.datamodel.base_models import DocumentStream

            from earth_explorer.documents import main_content

            stream = DocumentStream(name=source.name, stream=BytesIO(main_content(page)))
            result = converter_for(name).convert(stream, raises_on_error=False)
        else:
            converter = vlm_converter(**model) if model else converter_for(name)
            result = converter.convert(source, raises_on_error=False)
    except Exception as error:  # Docling has many errors of its own.
        raise ConversionError(f"Docling could not read this file. {str(error)[:300]}") from error
    if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        details = "; ".join(item.error_message for item in result.errors)[:300]
        raise ConversionError(f"Docling could not read this file. {details}".strip())
    document = result.document
    document.save_as_doclang_archive(target, source=source)
    sha256, size = original_in(target)
    if page is not None:
        from earth_explorer.documents import page_title

        title = page_title(page) or title_of(document, source)
    else:
        title = title_of(document, source)
    return {
        **counts(document), "title": title,
        "status": "success" if result.status == ConversionStatus.SUCCESS else "partial",
        "warnings": [item.error_message[:300] for item in result.errors][:MAX_WARNINGS],
        "original_sha256": sha256, "original_bytes": size, **versions(), **made_by(name, model),
    }


def wrap_document(document_json: Path, source: Path, target: Path) -> dict[str, Any]:
    """Writes the DCLX of a document that Docling Serve converted: its Docling JSON, with the original inside, as
    convert_file does. It needs only docling-core, so the job's thread runs it, not the worker."""
    from docling_core.types.doc import DoclingDocument

    try:
        document = DoclingDocument.load_from_json(document_json)
        document.save_as_doclang_archive(target, source=source)
    except Exception as error:  # A document that docling-core can't read or write.
        raise ConversionError(f"Docling Serve sent a document that can't be saved. {str(error)[:300]}") from error
    sha256, size = original_in(target)
    return {**counts(document), "title": title_of(document, source), "original_sha256": sha256,
            "original_bytes": size, "docling_core": package_version("docling-core")}


def load(source: Path, name: str) -> Any:
    try:
        result = converter_for(name).convert(source, raises_on_error=True)
    except Exception as error:
        raise ConversionError(f"Docling could not read this DocLang archive. {str(error)[:300]}") from error
    return result.document


def versions() -> dict[str, str | None]:
    return {"docling": package_version("docling-slim") or package_version("docling"),
            "docling_core": package_version("docling-core")}


def answer(request: dict[str, Any]) -> dict[str, Any]:
    try:
        found = convert_file(Path(request["source"]), request["format"], Path(request["target"]),
                             bool(request.get("web_page")), request.get("model"))
    except ConversionError as error:
        return {"ok": False, "error": str(error), **({"code": error.code} if error.code else {})}
    except Exception as error:  # Anything else is a failed file, not a stopped worker.
        return {"ok": False, "error": f"Docling could not read this file. {type(error).__name__}: {str(error)[:300]}"}
    return {"ok": True, **found}


def answers_channel() -> Any:
    """The stdout of the process, for the answers alone. Anything else that writes to stdout, such as the loggers of
    docling_ibm_models (their handler is on sys.stdout) or a C library, goes to stderr, the worker's log: a stray line
    on stdout was read as an answer, and every later file got the answer of the file before it."""
    channel = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return channel


def main() -> None:
    answers = answers_channel()
    for line in sys.stdin:
        if line.strip():
            request = json.loads(line)
            # The answer names its request, so that the backend never takes it for the answer to another file.
            answers.write(json.dumps({"id": request.get("id"), **answer(request)}) + "\n")
            answers.flush()


if __name__ == "__main__":
    main()
