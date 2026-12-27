"""The worker process of Docling, as the backend sees it: started, given one file at a time, and ended when needed.

converter.py runs in the worker. Here the backend starts it, sends it a request, and waits for the answer with a
time limit and a watch on its memory. When the worker takes too long, uses too much memory, or stops, it is ended
(with any programs that it started), and the next file starts a new one. The worker gets no tokens or keys of the
app: only the environment that Docling needs.
"""

import json
import os
import selectors
import signal
import subprocess
import sys
import time
from pathlib import Path
from threading import Lock
from typing import Any

# The folder that has the package earth_explorer, so that python -m earth_explorer.converter finds it.
BACKEND = Path(__file__).resolve().parent.parent
COMMAND = (sys.executable, "-m", "earth_explorer.converter")
# What the worker may see of the backend's environment.
KEPT_VARIABLES = (
    "PATH", "HOME", "USER", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT",
    "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "HF_HOME", "HF_HUB_OFFLINE", "OMP_NUM_THREADS",
)
KEPT_PREFIXES = ("DOCLING_",)
MEMORY_LIMIT = 6 * 1024 ** 3
# The most bytes of stdout that are kept while the answer to one file is awaited.
MAX_ANSWER = 64 * 1024 ** 2
# How often the time and the memory of the worker are checked, in seconds.
CHECK_EVERY = 0.5


class ConversionFailed(Exception):
    """A file that could not be converted, with a sentence for the user. The worker goes on with the next file."""


class WorkerStopped(ConversionFailed):
    """The worker stopped on a file, or was ended because of a limit."""


def worker_environment() -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if name in KEPT_VARIABLES or name.startswith(KEPT_PREFIXES)}
    # The models come from the folder that setup filled: the worker never downloads them.
    return {**kept, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}


def memory_of(group: int) -> int:
    """The memory in use by a process and the programs that it started (its process group), in bytes."""
    try:
        listed = subprocess.run(("ps", "-A", "-o", "pgid=,rss="), capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    total = 0
    for line in listed.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == str(group) and parts[1].isdigit():
            total += int(parts[1]) * 1024
    return total


class Worker:
    def __init__(self, command: tuple[str, ...] = COMMAND, memory_limit: int = MEMORY_LIMIT) -> None:
        self.command = command
        self.memory_limit = memory_limit
        self.process: subprocess.Popen[str] | None = None
        # The number of the last request, and what was read of stdout after the last answer.
        self.requests = 0
        self.unread = b""
        # One file at a time.
        self.lock = Lock()

    def start(self) -> subprocess.Popen[str]:
        if self.process is None or self.process.poll() is not None:
            self.unread = b""
            self.process = subprocess.Popen(
                self.command, cwd=BACKEND, env=worker_environment(), text=True, bufsize=1,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
                # Its own process group, so that ending it also ends what it started.
                start_new_session=True,
            )
        return self.process

    def convert(self, source: Path, format_name: str, target: Path, seconds: float,
                web_page: bool = False) -> dict[str, Any]:
        """Converts one file; web_page for HTML from an address. Raises ConversionFailed with a sentence when it
        can't."""
        with self.lock:
            process = self.start()
            self.requests += 1
            request = {"id": self.requests, "source": str(source), "format": format_name, "target": str(target),
                       "web_page": web_page}
            try:
                process.stdin.write(json.dumps(request) + "\n")
                process.stdin.flush()
            except OSError:
                self.end()
                raise WorkerStopped("Docling stopped before it could read this file.") from None
            answer = self.wait_for_answer(process, self.requests, seconds)
        if not answer.pop("ok", False):
            raise ConversionFailed(answer.get("error") or "Docling could not read this file.")
        return answer

    def wait_for_answer(self, process: subprocess.Popen[str], number: int, seconds: float) -> dict[str, Any]:
        """The answer to request number. A line on stdout that is not that answer, such as a log line or the answer
        to an earlier request, goes to the log and is never taken for it."""
        started = time.monotonic()
        stream = process.stdout.fileno()
        with selectors.DefaultSelector() as selector:
            selector.register(stream, selectors.EVENT_READ)
            while True:
                while b"\n" in self.unread:
                    line, self.unread = self.unread.split(b"\n", 1)
                    answer = answer_of(line, number)
                    if answer is not None:
                        return answer
                if selector.select(CHECK_EVERY):
                    chunk = os.read(stream, 65536)
                    if not chunk:
                        self.end()
                        raise WorkerStopped("Docling stopped on this file.")
                    self.unread += chunk
                    if len(self.unread) > MAX_ANSWER:
                        self.end()
                        raise WorkerStopped("Docling wrote more than the app reads for one file, and was stopped.")
                    continue
                if time.monotonic() - started > seconds:
                    self.end()
                    raise WorkerStopped(f"Docling took more than {limit_text(seconds)} on this file, and was stopped.")
                if memory_of(process.pid) > self.memory_limit:
                    self.end()
                    raise WorkerStopped(
                        f"Docling used more than {self.memory_limit // 1024 ** 3} GB of memory on this file, "
                        "and was stopped.")

    def end(self) -> None:
        """Ends the worker and the programs that it started."""
        process, self.process = self.process, None
        self.unread = b""
        if process is None:
            return
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        process.wait()
        for stream in (process.stdin, process.stdout):
            try:
                stream.close()
            except OSError:
                pass

    def close(self) -> None:
        """At the end of the backend: closing stdin stops the worker; it is ended if it doesn't."""
        process = self.process
        if process is not None and process.poll() is None:
            try:
                process.stdin.close()
                process.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.end()


def answer_of(line: bytes, number: int) -> dict[str, Any] | None:
    """The answer in line when it is the one to request number; else None, and the line goes to the log."""
    try:
        answer = json.loads(line)
    except ValueError:
        answer = None
    if isinstance(answer, dict) and answer.get("id") == number:
        answer.pop("id")
        return answer
    text = line.decode("utf-8", "replace").strip()
    if text:
        print(f"Docling worker, not an answer to request {number}: {text[:500]}", file=sys.stderr, flush=True)
    return None


def limit_text(seconds: float) -> str:
    return f"{seconds / 60:g} minutes" if seconds >= 120 else f"{seconds:g} seconds"
