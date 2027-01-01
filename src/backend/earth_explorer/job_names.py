"""A name for a job that people can read, such as "Carbonate reservoir field reports" for the folder update111.

When a scan ends, the model of the task Name jobs (/model) proposes one, by default the chat model in use, if it runs on this computer and the job is not a dry run, from what
the job holds: the last name of each folder or file
that was given, and the names of up to 40 files, never the folders they are in (as everything a model reads of a job,
review L5). Without a model, or when it doesn't answer, the name says the same in plain words: "8 PDFs from update111".
The name is only for people: the commands take the job's number or UUID.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from typing import Any

import httpx

from earth_explorer import formats, models
from earth_explorer.jobs import last_name
from earth_explorer.model_slots import slots

MAX_FILES = 40
MAX_LENGTH = 80
SECONDS = 60
# How long a name waits for its turn at the server.
WAIT_SECONDS = 600
MAX_TOKENS = 2000
INSTRUCTIONS = (
    "You name background jobs that add documents to a library. Answer with one short title of at most 8 words that "
    "says what the documents are about, such as 'Carbonate reservoir field reports' or 'Tarim Basin papers, 2019'. "
    "Use the names of the folder and the files. No quotes, no period, nothing else."
)


def facts(db: Any, job_no: int) -> dict[str, Any] | None:
    """What a name of a library_add job is made from: the given folders and files (last names), the files to add
    and their formats."""
    roots = [last_name(row[0]) for row in db.execute(
        "SELECT locator FROM library_add_roots WHERE job_no = ? ORDER BY ordinal", (job_no,))]
    rows = db.execute("""
        SELECT i.relative_path, i.format FROM library_add_items i
        JOIN job_items j ON j.job_no = i.job_no AND j.ordinal = i.ordinal
        WHERE i.job_no = ? AND j.state != 'skipped' ORDER BY i.ordinal""", (job_no,)).fetchall()
    if not roots or not rows:
        return None
    return {"roots": roots, "files": [last_name(row[0]) for row in rows[:MAX_FILES]], "count": len(rows),
            "formats": Counter(row[1] for row in rows if row[1])}


def plain_name(found: dict[str, Any]) -> str:
    """The name without a model: "8 PDFs from update111", "3 files from report.pdf and 2 more"."""
    kinds = found["formats"]
    if len(kinds) == 1:
        [(format_name, count)] = kinds.items()
        what = formats.describe(format_name)["name"]
        # "8 PDFs", but "3 Markdown files".
        what = f"{count:,} {what}{'' if count == 1 else 's'}" if what.isupper() else \
            f"{count:,} {what} file{'' if count == 1 else 's'}"
    else:
        what = f"{found['count']:,} file{'s' if found['count'] != 1 else ''}"
    roots = found["roots"]
    where = roots[0] + (f" and {len(roots) - 1} more" if len(roots) > 1 else "")
    return f"{what} from {where}"[:MAX_LENGTH]


def cleaned(answer: str) -> str | None:
    """The first line of the answer, without thinking, quotes, a final period or a "Title:" in front."""
    text = models.split_thinking(answer)[1] if "<think>" in answer else answer
    line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    line = re.sub(r"^(title|name)\s*:\s*", "", line, flags=re.IGNORECASE).strip(" \"'“”*`").rstrip(".")
    return line[:MAX_LENGTH].strip() or None


async def ask_model(found: dict[str, Any]) -> str | None:
    """The name that the model of this task proposes, or None: no model, or no usable answer in time."""
    try:
        document = models.read_document()[1]
        chosen = models.resolve_task(document, "name_jobs")
        if not chosen:
            return None
        server, model = chosen.server, chosen.model
        # The names of the files stay on this computer: a chat model elsewhere doesn't get them, even after Start,
        # as nothing in the overview asks for that (implementation review 1). Ollama passes a model whose name ends in
        # "cloud", such as gpt-oss:120b-cloud, on to its own servers, though its address is this computer's.
        if not models.runs_here(server, model):
            return None
        files = ", ".join(found["files"]) + (f", and {found['count'] - len(found['files'])} more"
                                             if found["count"] > len(found["files"]) else "")
        messages = [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": f"Folder or file given: {', '.join(found['roots'])}\n"
                                        f"{found['count']} files: {files}"},
        ]
        limits = models.limits_of(document, server, model, chosen.name)
        # Little thinking: a name needs none, and a model that thinks long may use up its tokens before it answers.
        # A server that doesn't know reasoning_effort gets the request again without it.
        body = {"model": model, "messages": messages, "stream": False, limits.field: min(MAX_TOKENS, limits.output or MAX_TOKENS),
                "reasoning_effort": "low"}
        # A question in the chat goes first, and so does what a job asks the same server.
        async with asyncio.timeout(WAIT_SECONDS):
            await slots.enter(models.endpoint_of(server, model), chat=False)
        try:
            return await answer_of(server, body)
        finally:
            slots.leave(models.endpoint_of(server, model), chat=False)
    except (models.ModelError, httpx.HTTPError, TimeoutError, KeyError, IndexError, TypeError, ValueError):
        return None


async def answer_of(server: models.Server, body: dict[str, Any]) -> str | None:
    async with httpx.AsyncClient() as client:
        for ask in (body, {key: value for key, value in body.items() if key != "reasoning_effort"}):
            response = await client.post(f"{server.url}/chat/completions", headers=server.headers, json=ask,
                                         follow_redirects=False, timeout=SECONDS)
            if response.status_code != 400:
                break
    if not response.is_success:
        return None
    return cleaned(response.json()["choices"][0]["message"].get("content") or "")


def name_for(found: dict[str, Any]) -> str:
    """The model's name, else the plain one; a dry run always gets the plain one. Runs in a thread of its own."""
    if found.get("dry_run"):
        return plain_name(found)
    return asyncio.run(ask_model(found)) or plain_name(found)
