"""Docling's vision-language models (VLM) for PDFs and images (plan of Docling's models, §3.1 and §3.2).

A preset of Docling, such as granite_docling_v2_2b, names a model and the engines that can run it. The app runs a
preset only on this computer, with MLX or transformers, and chooses the engine itself: MLX on a Mac with Apple
Silicon when the preset has an MLX export, else transformers. Docling's own automatic choice would fall back to
transformers without a word.

A job saves its choice when it scans: the preset, the engine, the repository and the exact commit of the weights in
the Hugging Face cache. The worker then loads that commit offline, so what the overview showed is what runs.

`npm run setup -- --vlm <preset>` installs the dependency group vlm and runs this module, which downloads the
weights for the engine that will be used. The worker never downloads.
"""

import difflib
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import sys
from dataclasses import asdict, dataclass
from functools import cache
from pathlib import Path
from typing import Any

SETUP = "npm run setup -- --vlm"
DEFAULT = "granite_docling_v2_500m"
ENGINES = ("mlx", "transformers")
# The packages that each engine needs, besides Docling's PDF backend. The group vlm installs them all.
PACKAGES = {
    "mlx": ("mlx_vlm",),
    "transformers": ("transformers", "torch", "accelerate"),
}
BACKEND = ("docling_parse", "pypdfium2")
# The distribution of each engine, for its version.
DISTRIBUTIONS = {"mlx": "mlx-vlm", "transformers": "transformers"}
COMMIT = re.compile(r"[0-9a-f]{40}")
# The longest wait for the check that an engine imports, in a new process: importing torch or MLX takes seconds.
CHECK_SECONDS = 120


# The limits of one file with a VLM (plan §3.3). Memory: the weights, three times, and room for the pages, at most a
# share of the computer's memory. Time: the pages at the rate of the engine, with a margin, and at least the limit of
# the standard pipeline; a fixed limit when the pages are not known.
MEMORY_PER_WEIGHT = 3
MEMORY_MARGIN = 4 * 1024 ** 3
MEMORY_SHARE = 0.75
TIME_MARGIN = 3
LEAST_SECONDS = 600
UNKNOWN_PAGES_SECONDS = 3600
# Seconds for each page: a base and a share for each GB of weights, as measured in step 4 on an Apple M-series
# computer with granite_docling_v2_500m (1.07 GB) and granite_docling_v2_2b (5.0 GB): with MLX 2.7 and 6.4 s a page,
# with transformers 28.7 and 115.6 s. Loading took up to 15 s for each GB.
SECONDS_PER_PAGE = {"mlx": (1.7, 0.95), "transformers": (5.0, 22.0)}
SECONDS_TO_LOAD = (20.0, 15.0)


class Unavailable(Exception):
    """Why a preset can't run in the app, with a sentence for the user."""


@dataclass(frozen=True)
class Choice:
    """What a job runs a preset with (plan §3.1). install: the engine's packages are missing or too old, and the job
    installs the group vlm first. fallback: the transformers choice, if MLX can't be installed."""

    preset: str
    engine: str
    repo: str
    revision: str
    install: bool = False
    needs_version: str | None = None
    fallback: "Choice | None" = None

    def request(self) -> dict[str, str]:
        """What the worker gets: the choice without the installation."""
        return {"preset": self.preset, "engine": self.engine, "repo": self.repo, "revision": self.revision}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalized(name: str) -> str:
    """A preset as the CLI writes it, granite-docling-v2-2b, is granite_docling_v2_2b."""
    return name.strip().lower().replace("-", "_")


@cache
def preset_ids() -> tuple[str, ...]:
    from docling.datamodel.pipeline_options import VlmConvertOptions

    return tuple(VlmConvertOptions.list_preset_ids())


def spec_of(preset: str) -> tuple[Any, str]:
    """The model spec of a preset, and the kind of its engine options: auto, mlx, transformers, vllm or api."""
    from docling.datamodel.pipeline_options import VlmConvertOptions

    options = VlmConvertOptions.from_preset(preset)
    kind = type(options.engine_options).__name__.removesuffix("VlmEngineOptions").lower()
    return options.model_spec, {"autoinline": "auto"}.get(kind, kind)


def engine_type(engine: str) -> Any:
    from docling.datamodel.vlm_engine_options import VlmEngineType

    return {"mlx": VlmEngineType.MLX, "transformers": VlmEngineType.TRANSFORMERS}[engine]


def engines_of(spec: Any, kind: str) -> list[str]:
    """The engines that can run a preset in the app, best first. MLX only on a Mac with Apple Silicon."""
    if kind in ("mlx", "transformers"):
        found = [kind]
    elif kind == "auto":
        found = []
        if spec.has_explicit_engine_export(engine_type("mlx")):
            found.append("mlx")
        if spec.is_engine_supported(engine_type("transformers")):
            found.append("transformers")
    else:
        found = []
    return [engine for engine in found if engine != "mlx" or apple_silicon()]


def apple_silicon() -> bool:
    # MLX runs on the GPU of every Apple Silicon Mac: the platform is enough, without asking PyTorch for MPS.
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def hub_cache() -> Path:
    from huggingface_hub import constants

    return Path(constants.HF_HUB_CACHE)


def snapshot(repo: str, revision: str) -> tuple[str, Path] | None:
    """The commit and the folder of a repository's complete weights in the Hugging Face cache, or None. revision is a
    branch such as main, or a commit. Complete: config.json, and every weight file that the index lists, or one
    .safetensors file. A file is linked into the snapshot only when its download ended, so a stray .incomplete blob,
    such as of a download that stopped, does not count."""
    folder = hub_cache() / f"models--{repo.replace('/', '--')}"
    if COMMIT.fullmatch(revision):
        commit = revision
    else:
        try:
            commit = (folder / "refs" / revision).read_text(encoding="utf-8").strip()
        except OSError:
            return None
    files = folder / "snapshots" / commit
    if not COMMIT.fullmatch(commit) or not (files / "config.json").is_file():
        return None
    indexes = list(files.glob("*.safetensors.index.json"))
    if indexes:
        try:
            needed = set(json.loads(indexes[0].read_text(encoding="utf-8"))["weight_map"].values())
        except (OSError, ValueError, KeyError, AttributeError):
            return None
        if not all((files / name).is_file() for name in needed):
            return None
    elif not any(path.is_file() for path in files.glob("*.safetensors")):
        return None
    return commit, files


def weights_bytes(repo: str, revision: str) -> int:
    """The size of a model's weights in the cache, or 0 when they are not there."""
    found = snapshot(repo, revision)
    if not found:
        return 0
    return sum(path.stat().st_size for path in found[1].iterdir() if path.suffix == ".safetensors" and path.is_file())


def physical_memory() -> int:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return 16 * 1024 ** 3


def memory_limit(model: dict[str, str], least: int) -> int:
    """The memory that the worker may use for one file with this model: least is the limit of the standard
    pipeline."""
    wanted = MEMORY_PER_WEIGHT * weights_bytes(model["repo"], model["revision"]) + MEMORY_MARGIN
    return max(least, min(wanted, int(MEMORY_SHARE * physical_memory())))


def estimate(model: dict[str, str], pages: int) -> float:
    """About how many seconds these pages take with this model, as measured: for the overview."""
    gb = weights_bytes(model["repo"], model["revision"]) / 1024 ** 3
    base, per_gb = SECONDS_PER_PAGE[model["engine"]]
    return SECONDS_TO_LOAD[0] + SECONDS_TO_LOAD[1] * gb + pages * (base + per_gb * gb)


def seconds_for(model: dict[str, str], pages: int | None) -> float:
    """The time that one file may take with this model."""
    if not pages:
        return UNKNOWN_PAGES_SECONDS
    return max(LEAST_SECONDS, TIME_MARGIN * estimate(model, pages))


def serve_seconds(preset: str, pages: int | None) -> float:
    """How long a job waits for Docling Serve to convert a file with a preset: its engine and computer are not known,
    so at the rate of transformers, with the weights of the preset as they are here, or 5 GB."""
    if not pages:
        return UNKNOWN_PAGES_SECONDS
    try:
        spec, _ = spec_of(preset)
        kind = engine_type("transformers")
        size = weights_bytes(spec.get_repo_id(kind), spec.get_revision(kind))
    except Exception:  # A preset that this Docling does not know, or one without transformers weights.
        size = 0
    gb = size / 1024 ** 3 or 5.0
    base, per_gb = SECONDS_PER_PAGE["transformers"]
    load = SECONDS_TO_LOAD[0] + SECONDS_TO_LOAD[1] * gb
    return max(LEAST_SECONDS, TIME_MARGIN * (load + pages * (base + per_gb * gb)))


ENGINE_NAMES = {"mlx": "MLX", "transformers": "transformers"}
# The project whose lock the installation uses: src/backend.
PROJECT = Path(__file__).resolve().parents[1]
INSTALL_SECONDS = 1800


def locked_version(distribution: str) -> str | None:
    """The version of a package in uv.lock, which the installation installs."""
    try:
        text = (PROJECT / "uv.lock").read_text(encoding="utf-8")
    except OSError:
        return None
    found = re.search(rf'\n\[\[package\]\]\nname = "{re.escape(distribution)}"\nversion = "([^"]+)"', text)
    return found[1] if found else None


def install_text(engine: str) -> str:
    """What the overview says the job installs first: mlx-vlm 0.8.6, for MLX on this Mac."""
    name = DISTRIBUTIONS[engine]
    version = locked_version(name)
    where = "for MLX on this Mac" if engine == "mlx" else "with PyTorch"
    return f"{name}{f' {version}' if version else ''} is installed first, {where}"


def uv_command() -> str | None:
    """The uv that runs the app: uv run gives its path in UV. Another uv on PATH can be older, or another one."""
    import shutil

    return os.environ.get("UV") or shutil.which("uv")


def install(engine: str, needed: str | None) -> str | None:
    """Installs the group vlm from the lock, keeping the other groups (plan §3.2). Returns None when the engine is
    then ready, else why not. The worker must not run during it: the caller ends it first."""
    import subprocess

    uv = uv_command()
    if not uv:
        return "uv is not on PATH."
    try:
        done = subprocess.run([uv, "sync", "--project", str(PROJECT), "--locked", "--inexact", "--group", "vlm"],
                              capture_output=True, text=True, timeout=INSTALL_SECONDS, cwd=PROJECT,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"uv could not install it: {type(error).__name__}."
    if done.returncode:
        last = (done.stderr.strip().splitlines() or ["no message"])[-1]
        return f"uv could not install it: {last[:300]}"
    # Checked in a new process, as the worker will import it: this process may have the old packages loaded.
    found = checked_version(engine)
    if not version_at_least(found, needed):
        return (f"{DISTRIBUTIONS[engine]} is {found or 'not importable'} after the installation, and "
                f"{needed or 'a version'} is needed.")
    return None


def installed_version(engine: str) -> str | None:
    if not all(importlib.util.find_spec(name) for name in (*PACKAGES[engine], *BACKEND)):
        return None
    try:
        return importlib.metadata.version(DISTRIBUTIONS[engine])
    except importlib.metadata.PackageNotFoundError:
        return None


def release(version: str) -> tuple[int, ...]:
    """The numbers at the start of a version, such as (5, 27, 1) for 5.27.1 or 5.27.1rc2: a plain install has no
    packaging to compare versions with."""
    numbers = re.match(r"\d+(?:\.\d+)*", version.strip())
    return tuple(int(number) for number in numbers[0].split(".")) if numbers else ()


def imported_version(engine: str) -> str | None:
    """The engine's version once its packages and the PDF backend import, or None: a package can be there, with its
    metadata, and still fail to import, such as with a broken native library (implementation review 3)."""
    found = installed_version(engine)
    if not found:
        return None
    try:
        for name in (*PACKAGES[engine], *BACKEND):
            importlib.import_module(name)
    except Exception:  # noqa: BLE001 - whatever stops the import means the engine can't run
        return None
    return found


def checked_version(engine: str) -> str | None:
    """imported_version() in a new process, as the worker will import the engine: this process may have the old
    packages loaded, or none of them."""
    import subprocess

    try:
        checked = subprocess.run([sys.executable, "-m", "earth_explorer.vlm_models", "--version", engine],
                                 capture_output=True, text=True, timeout=CHECK_SECONDS, cwd=PROJECT,
                                 stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    importlib.invalidate_caches()
    return checked.stdout.strip().splitlines()[-1] if checked.stdout.strip() else None


def version_at_least(found: str | None, needed: str | None) -> bool:
    if found is None:
        return False
    if needed is None:
        return True
    found_numbers, needed_numbers = release(found), release(needed)
    length = max(len(found_numbers), len(needed_numbers))
    return found_numbers + (0,) * (length - len(found_numbers)) >= needed_numbers + (0,) * (length - len(needed_numbers))


def resolve(name: str) -> str:
    """The preset id of a name, or Unavailable with the closest ids."""
    wanted = normalized(name)
    if wanted in preset_ids():
        return wanted
    close = difflib.get_close_matches(wanted, preset_ids(), n=3)
    hint = f" Did you mean {', '.join(close)}?" if close else f" The presets: {', '.join(preset_ids())}."
    raise Unavailable(f"Docling has no model preset {name}.{hint}")


def choose(name: str) -> Choice:
    """The choice that a job saves for a preset, or Unavailable with the reason and what to do."""
    preset = resolve(name)
    spec, kind = spec_of(preset)
    if kind not in ("auto", "mlx", "transformers"):
        raise Unavailable(f"{preset} runs on {'a server' if kind == 'api' else 'vLLM'}, not in the app.")
    engines = engines_of(spec, kind)
    if not engines:
        raise Unavailable(f"{preset} needs MLX, which runs only on a Mac with Apple Silicon.")
    ready = []
    for engine in engines:
        repo, revision = spec.get_repo_id(engine_type(engine)), spec.get_revision(engine_type(engine))
        found = snapshot(repo, revision)
        if not found:
            continue
        needed = spec.get_engine_config(engine_type(engine)).min_engine_version
        installed = version_at_least(installed_version(engine), needed)
        ready.append(Choice(preset, engine, repo, found[0], install=not installed, needs_version=needed))
    if not ready:
        raise Unavailable(f"The weights of {preset} are not downloaded: run {SETUP} {preset}.")
    best = ready[0]
    if best.engine == "mlx":
        # Only a transformers choice that needs no installation can stand in for MLX that can't be installed.
        fallback = next((choice for choice in ready[1:] if not choice.install), None)
        best = Choice(**{**best.as_dict(), "fallback": fallback})
    return best


def choose_or_reason(name: str) -> tuple[Choice | None, str | None]:
    try:
        return choose(name), None
    except Unavailable as error:
        return None, str(error)


def mlx_text() -> str:
    """The MLX line of /services (plan §3.2)."""
    if not apple_silicon():
        return "MLX: not used on this computer"
    version = installed_version("mlx")
    return f"MLX: ready (mlx-vlm {version})" if version else "MLX: not installed — installed by the first job with --model"


def here() -> dict[str, Any]:
    """The presets that a job can run on this computer, as they are now: their weights are downloaded, and their
    engine is installed or a job installs it. For /services and the completion of --model."""
    try:
        ids = preset_ids()
    except ImportError:
        return {"presets": [], "mlx": mlx_text()}
    presets = []
    for preset in ids:
        try:
            choice = choose(preset)
        except Exception:  # Unavailable, or a preset that this Docling describes in a way that the app can't use.
            continue
        presets.append({"preset": preset, "engine": choice.engine, "install": choice.install})
    # The Granite Docling v2 models first, the default before the larger one; then in Docling's order.
    presets.sort(key=lambda found: (found["preset"] != DEFAULT, not found["preset"].startswith("granite_docling_v2")))
    return {"presets": presets, "mlx": mlx_text()}


def download(name: str) -> tuple[str, str, str, int]:
    """Downloads the weights of a preset for the engine that the app will use. Returns the preset, the engine, the
    commit and the size in bytes. Needs a network: for setup only."""
    from huggingface_hub import snapshot_download

    preset = resolve(name)
    spec, kind = spec_of(preset)
    if kind not in ("auto", "mlx", "transformers"):
        raise Unavailable(f"{preset} runs on {'a server' if kind == 'api' else 'vLLM'}, not in the app.")
    engines = engines_of(spec, kind)
    if not engines:
        raise Unavailable(f"{preset} needs MLX, which runs only on a Mac with Apple Silicon.")
    engine = engines[0]
    repo, revision = spec.get_repo_id(engine_type(engine)), spec.get_revision(engine_type(engine))
    snapshot_download(repo, revision=revision)
    found = snapshot(repo, revision)
    if not found:
        raise Unavailable(f"The download of {repo} is not complete. Run {SETUP} {preset} again.")
    size = sum(path.stat().st_size for path in found[1].rglob("*") if path.is_file())
    return preset, engine, found[0], size


def main() -> None:
    """For setup: python -m earth_explorer.vlm_models [preset]. For a job's check after the installation:
    python -m earth_explorer.vlm_models --version <engine>, which prints the version that imports, or nothing."""
    if sys.argv[1:2] == ["--version"]:
        print(imported_version(sys.argv[2]) or "")
        return
    name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
    try:
        preset, engine, commit, size = download(name)
    except Unavailable as error:
        print(error, file=sys.stderr)
        sys.exit(1)
    print(f"Done: {preset} for {'MLX' if engine == 'mlx' else 'transformers'}, {size / 1024 ** 2:,.0f} MB, "
          f"at commit {commit[:12]}.")


if __name__ == "__main__":
    main()
