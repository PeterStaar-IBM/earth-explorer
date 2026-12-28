"""A small client of Docling Serve's asynchronous API (plan of the library, §4.4), for the jobs.

The job saves the task id as soon as the server accepts a file, so that after a restart it asks for that task again
instead of sending the file twice. Docling's own client can't continue a task from a saved id, so this client uses
the four endpoints directly: /v1/convert/file/async, /v1/status/poll/{task}, /v1/result/{task} and /version.

The key goes in X-Api-Key, and never into an error or a log.
"""

import json
import mimetypes
import threading
import time
from pathlib import Path
from typing import Any

import httpx

# Docling's JSON with the images inside it, and pictures of the pages for the viewer (as in the app: scale 1.5).
OPTIONS = {
    "to_formats": "json", "image_export_mode": "embedded", "include_images": "true",
    "include_page_images": "true", "images_scale": "1.5", "do_ocr": "true", "do_table_structure": "true",
    "abort_on_error": "false",
}
CONNECT_SECONDS = 10.0
READ_SECONDS = 120.0
# How long one poll waits on the server for a change.
POLL_WAIT_SECONDS = 5.0
MAX_RESULT_BYTES = 1_000_000_000


class ServeError(Exception):
    """A conversion on Docling Serve that failed, with a sentence for the user."""


class ServeUnreachable(ServeError):
    """The server did not answer: the job tries again later."""


class NotSent(ServeUnreachable):
    """The request could not connect or was explicitly rate limited."""


class Rejected(ServeError):
    """The server explicitly refused the request."""


class TaskGone(ServeError):
    """The server does not know the task, such as after it restarted: send the file again."""


def reason_of(response: httpx.Response) -> str:
    """The reason that the server gave for refusing a request, such as a preset that it does not allow."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return ""
    if isinstance(detail, list):
        detail = "; ".join(str(item.get("msg") if isinstance(item, dict) else item) for item in detail)
    return f" {str(detail)[:400]}" if detail else ""


def enum_values(schema: Any, schemas: dict[str, Any], depth: int = 0) -> set[str]:
    """The values that an OpenAPI schema allows, through $ref, anyOf, oneOf and allOf; empty when it lists none."""
    if not isinstance(schema, dict) or depth > 10:
        return set()
    if "$ref" in schema:
        return enum_values(schemas.get(str(schema["$ref"]).rsplit("/", 1)[-1]), schemas, depth + 1)
    found = {str(value) for value in schema.get("enum") or [] if value is not None}
    for key in ("anyOf", "oneOf", "allOf"):
        for part in schema.get(key) or []:
            found |= enum_values(part, schemas, depth + 1)
    return found


class DoclingServe:
    def __init__(self, url: str, key: str | None) -> None:
        self.url = url.rstrip("/")
        self.client = httpx.Client(
            base_url=self.url, headers={"X-Api-Key": key} if key else {},
            timeout=httpx.Timeout(READ_SECONDS, connect=CONNECT_SECONDS),
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "DoclingServe":
        return self

    def __exit__(self, *_details: Any) -> None:
        self.close()

    def health(self) -> None:
        response = self.request("GET", "/health")
        if not response.is_success:
            raise ServeUnreachable(f"Docling Serve answered with error {response.status_code}.")

    def request(self, method: str, path: str, **arguments: Any) -> httpx.Response:
        try:
            response = self.client.request(method, path, **arguments)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise NotSent("Docling Serve is not reachable.") from None
        except httpx.TimeoutException:
            raise ServeUnreachable("Docling Serve took too long to answer.") from None
        except httpx.HTTPError:
            raise ServeUnreachable("Docling Serve is not reachable.") from None
        if response.status_code in (401, 403):
            raise Rejected("Docling Serve refused the key. Change it in /services.")
        if response.status_code == 429:
            raise NotSent("Docling Serve is busy (error 429).")
        if response.status_code in (502, 503, 504):
            raise ServeUnreachable(f"Docling Serve is busy (error {response.status_code}).")
        return response

    def version(self) -> str | None:
        response = self.request("GET", "/version")
        found = response.json() if response.is_success else {}
        version = found.get("docling") if isinstance(found, dict) else None
        return str(version)[:40] if version else None

    def model_field(self, preset: str) -> str:
        """The form field for a VLM preset, once the server is shown to take it (plan of Docling's models, §3.4).
        Raises Rejected with the reason when it isn't: a server takes an upload with a field that it doesn't know, and
        would convert with its own pipeline. /v1/capabilities says which pipelines and presets are allowed; a server
        without it must at least have the fields in the form of its /openapi.json."""
        response = self.request("GET", "/v1/capabilities")
        if response.is_success:
            found = response.json()
            allowed = ((found.get("pipelines") or {}).get("allowed") or []) if isinstance(found, dict) else []
            stage = ((found.get("stages") or {}).get("vlm_pipeline") or {}) if isinstance(found, dict) else {}
            presets = [item.get("id") for item in stage.get("presets") or [] if isinstance(item, dict)]
            if "vlm" not in allowed:
                raise Rejected("it does not allow the pipeline vlm.")
            if preset not in presets:
                raise Rejected(f"it does not allow the preset {preset}.")
            field = stage.get("option") or "vlm_pipeline_preset"
            return str(field)
        if response.status_code != 404:
            raise ServeError(f"Docling Serve answered with error {response.status_code}.")
        response = self.request("GET", "/openapi.json")
        try:
            schemas = response.json()["components"]["schemas"]
            form = response.json()["paths"]["/v1/convert/file/async"]["post"]["requestBody"]["content"][
                "multipart/form-data"]["schema"]
            fields = schemas[form["$ref"].rsplit("/", 1)[-1]]["properties"] if "$ref" in form else form["properties"]
            pipelines = json.dumps(fields.get("pipeline") or {})
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Rejected("its description does not show a form with a pipeline.") from None
        if '"vlm"' not in pipelines and "ProcessingPipeline" in pipelines:
            pipelines = json.dumps(schemas.get("ProcessingPipeline"))
        if '"vlm"' not in pipelines or "vlm_pipeline_preset" not in fields:
            raise Rejected("its form has no pipeline vlm with a preset.")
        # A form that lists its presets must list this one (implementation review 2). A plain string is taken: the
        # server then refuses an unknown preset at the upload, with 422.
        presets = enum_values(fields["vlm_pipeline_preset"], schemas)
        if presets and preset not in presets:
            raise Rejected(f"it does not allow the preset {preset}.")
        return "vlm_pipeline_preset"

    def submit(self, path: Path, preset: str | None = None, field: str = "vlm_pipeline_preset") -> str:
        """Sends one file; with a VLM preset in the form field that model_field gave. Returns the server's task id."""
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        options = {**OPTIONS, "pipeline": "vlm", field: preset} if preset else OPTIONS
        with path.open("rb") as file:
            response = self.request("POST", "/v1/convert/file/async", data=options,
                                    files={"files": (path.name, file, kind)})
        if response.status_code == 408:
            raise ServeUnreachable("Docling Serve timed out.")
        if 400 <= response.status_code < 500:
            raise Rejected(f"Docling Serve did not take the file (error {response.status_code}).{reason_of(response)}")
        if not response.is_success:
            raise ServeError(f"Unexpected upload response (error {response.status_code}).")
        task = response.json().get("task_id")
        if not isinstance(task, str) or not task.strip():
            raise ServeError("Docling Serve sent an unexpected answer.")
        return task

    def wait(self, task: str, seconds: float, stopped: threading.Event) -> None:
        """Waits until the task is done. Raises ServeError when it failed, or after seconds."""
        end = time.monotonic() + seconds
        while not stopped.is_set():
            response = self.request("GET", f"/v1/status/poll/{task}", params={"wait": POLL_WAIT_SECONDS})
            if response.status_code == 404:
                raise TaskGone("Docling Serve does not know this task any more.")
            if not response.is_success:
                raise ServeError(f"Docling Serve answered with error {response.status_code}.")
            status = response.json().get("task_status")
            if status == "success":
                return
            if status in ("failure", "revoked"):
                raise ServeError("Docling Serve could not convert this file.")
            if time.monotonic() > end:
                raise ServeError(f"Docling Serve took more than {round(seconds / 60)} minutes.")

    def result(self, task: str, target: Path) -> dict[str, Any]:
        """Writes Docling's JSON of a finished task to target. Returns the status and the errors."""
        response = self.request("GET", f"/v1/result/{task}")
        if response.status_code == 404:
            raise TaskGone("Docling Serve does not have the result any more.")
        if not response.is_success:
            raise ServeError(f"Docling Serve answered with error {response.status_code}.")
        if len(response.content) > MAX_RESULT_BYTES:
            raise ServeError("The result of Docling Serve is larger than 1 GB.")
        found = response.json()
        document = (found.get("document") or {}).get("json_content")
        status = found.get("status")
        errors = [str(error.get("error_message") or error)[:300] for error in found.get("errors") or []]
        if not document or status not in ("success", "partial_success"):
            raise ServeError(f"Docling Serve could not convert this file. {'; '.join(errors)}".strip())
        target.write_text(json.dumps(document))
        return {"status": "success" if status == "success" else "partial", "warnings": errors}
