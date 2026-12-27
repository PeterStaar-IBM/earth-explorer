"""PDFs and images in the app (plan of the library, step 6): Docling's layout and table models, with PyTorch.

They are not installed by default. `npm run setup -- --pdf` installs the dependency group pdf and runs this module,
which downloads the models once, into Docling's own cache. After that, PDFs convert without a network: the worker
reads the models from that folder only.
"""

import importlib.util
import os
import re
import sys
from functools import cache
from pathlib import Path

# What the group pdf installs.
PACKAGES = ("torch", "docling_ibm_models", "docling_parse", "pypdfium2")
# The folders of the models that download_models writes, and that the PDF pipeline needs.
NEEDED = ("docling-project--docling-layout-heron", "docling-project--docling-models")
SETUP = "npm run setup -- --pdf"
# For the time estimate of the overview. Measured in step 6 on an Apple M-series computer: 0.2 to 0.5 s for each page
# (papers with tables, scanned pages with OCR, a newspaper page), and 3 to 10 s to load the models for the first PDF.
SECONDS_PER_PAGE = 0.5
SECONDS_TO_LOAD = 10.0


def models_dir() -> Path:
    """Docling's cache of models, as download_models uses it: ~/.cache/docling/models, or DOCLING_CACHE_DIR."""
    configured = os.getenv("DOCLING_CACHE_DIR")
    return (Path(configured).expanduser() if configured else Path.home() / ".cache" / "docling") / "models"


# The layout model, which a conversion records as the model of the standard pipeline.
LAYOUT = "docling-project--docling-layout-heron"


def revision_of(name: str) -> str | None:
    """The commit of a model's weights in models_dir(), from the note that the download wrote next to them, or None
    when it is not known."""
    note = models_dir() / name / ".cache" / "huggingface" / "download" / "model.safetensors.metadata"
    try:
        commit = note.read_text(encoding="utf-8").partition("\n")[0].strip()
    except OSError:
        return None
    return commit if re.fullmatch(r"[0-9a-f]{40}", commit) else None


@cache
def installed() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in PACKAGES)


def missing() -> str | None:
    """Why the app can't read PDFs and images now, or None when it can."""
    if not installed():
        return f"PDFs and images need Docling's models: run {SETUP}, or use Docling Serve."
    folder = models_dir()
    if not all((folder / name).is_dir() for name in NEEDED):
        return f"Docling's models are not downloaded yet: run {SETUP}."
    return None


def pdf_pages(path: Path) -> int | None:
    """The number of pages of a PDF, or None when it can't be read."""
    try:
        import pypdfium2

        document = pypdfium2.PdfDocument(str(path))
        try:
            return len(document)
        finally:
            document.close()
    except Exception:  # A damaged or encrypted PDF: the conversion says what is wrong.
        return None


def main() -> None:
    """Downloads the models: the layout and table models, and RapidOCR's where macOS's own OCR is not there."""
    if not installed():
        print(f"The packages for PDFs are not installed. Run {SETUP}.", file=sys.stderr)
        sys.exit(1)
    from docling.utils.model_downloader import download_models

    folder = models_dir()
    print(f"Downloading Docling's models for PDFs into {folder} (about 700 MB, once)…")
    download_models(
        folder, progress=True, with_layout=True, with_tableformer=True, with_form_field_classifier=False,
        with_code_formula=False, with_picture_classifier=False, with_rapidocr=sys.platform != "darwin",
    )
    size = sum(path.stat().st_size for name in NEEDED for path in (folder / name).rglob("*") if path.is_file())
    print(f"Done: the models for PDFs take {size / 1024 ** 2:.0f} MB in {folder}.")


if __name__ == "__main__":
    main()
