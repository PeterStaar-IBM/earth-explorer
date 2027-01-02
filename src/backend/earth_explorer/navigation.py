"""Where show_view can go: a view left of the chat, with a filter or one thing open in it.

The backend checks the destination and looks up what it names. The app opens it, unless the user went elsewhere
meanwhile (navigator.js). Going somewhere reads nothing, and starts nothing.
"""

from typing import Any

from earth_explorer.assets import REFERENCE, STRUCTURED, UNSTRUCTURED, reference
from earth_explorer.jobs import STATES
from earth_explorer.permissions import Permissions
from earth_explorer.settings import AppError

# Each view: what it is, its arguments, and the tools of who may go there. One of them is enough.
VIEWS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "collections": ("the collections, or one with collection_id", ("collection_id",),
                    ("list_collections", "propose_collection_description", "propose_collection_change")),
    "jobs": ("the background jobs, those in a state, or one with job", ("state", "job"), ("list_jobs",)),
    "library": ("the documents, or one with document, and then maybe one picture or table of it",
                ("document", "picture", "table"), ("read_document",)),
    "assets": ("the saved tables, or one with asset", ("asset",), ("query_tables",)),
    "globe": ("the globe as it is", (), ("show_place", "show_markers", "draw_circle", "show_picture_places", "clear_map")),
}
ARGUMENTS: dict[str, dict[str, Any]] = {
    "collection_id": {"type": "string", "description": "The full UUID of a collection"},
    "state": {"type": "string", "enum": list(STATES),
              "description": "Only jobs in this state. Without it, all jobs. running doesn't include scanning and waiting_for_start"},
    "job": {"type": "string", "description": "One job: its number such as 3, or its UUID"},
    "document": {"type": "string", "description": "A document_id such as 3f0c1a2b_v1"},
    "picture": {"type": "integer", "description": "With document: the number of a picture in it"},
    "table": {"type": "integer", "description": "With document: the number of a table in it"},
    "asset": {"type": "string", "description": "An asset_id of a table, such as 3f0c1a2b_v1"},
}


def views_for(allowed: Permissions | None) -> list[str]:
    """The views that fit what the agent works with. The globe shows nothing that is secret, so it is there if nothing else is."""
    return [view for view, (_, _, tools) in VIEWS.items() if allowed is None or any(map(allowed.allows, tools))] or ["globe"]


def properties(_box: Any, allowed: Permissions | None) -> dict[str, Any]:
    views = views_for(allowed)
    return {
        "view": {"type": "string", "enum": views, "description": "; ".join(f"{view}: {VIEWS[view][0]}" for view in views)},
        **{name: ARGUMENTS[name] for view in views for name in VIEWS[view][1]},
    }


def destination(box: Any, arguments: dict[str, Any], allowed: Permissions | None) -> tuple[dict[str, Any], str]:
    """The checked destination, for the app, and its name, for the chat. Looks things up: call it outside the event loop."""
    given = {name: value for name, value in arguments.items() if value is not None and value != ""}
    view = given.pop("view", None)
    views = views_for(allowed)
    if not isinstance(view, str) or view not in views:
        raise AppError(f"view must be one of {', '.join(views)}.")
    wrong = [name for name in given if name not in VIEWS[view][1]]
    if wrong:
        raise AppError(f"{wrong[0][:80]} is not for the view {view}. It takes {', '.join(VIEWS[view][1]) or 'nothing else'}.")
    if view == "collections" and "collection_id" in given:
        found = box.collections.live(given["collection_id"]) if box.collections is not None else None
        if not found:
            raise AppError("There is no collection with this collection_id. Give its full UUID.")
        return {"view": view, "collection_id": found["id"]}, f"Collection “{found['name']}”"
    if view == "jobs":
        return job_destination(box, given)
    if view == "library" and given:
        return document_destination(box, given)
    if view == "assets" and given:
        asset, version = version_of(box, given["asset"], STRUCTURED, "table", "asset")
        return {"view": view, "asset": reference(asset, version)}, f"Table “{asset['title']}”"
    return {"view": view}, {"collections": "Collections", "library": "Library", "assets": "Assets", "globe": "Globe"}[view]


def job_destination(box: Any, given: dict[str, Any]) -> tuple[dict[str, Any], str]:
    from earth_explorer.tools import found_job  # It needs this.

    if box.jobs is None:
        raise AppError("Background jobs are not available.")
    if "job" in given:
        if "state" in given:
            raise AppError("Give job for one job, or state for the list, not both.")
        number = found_job(box, given["job"])
        return {"view": "jobs", "job": number}, f"Job #{number}"
    if "state" not in given:
        return {"view": "jobs"}, "Jobs"
    if given["state"] not in STATES:
        raise AppError(f"state must be one of {', '.join(STATES)}.")
    return {"view": "jobs", "state": given["state"]}, f"Jobs: {given['state'].replace('_', ' ')}"


def document_destination(box: Any, given: dict[str, Any]) -> tuple[dict[str, Any], str]:
    from earth_explorer.screen_context import has_part  # It needs the tools, which need this.

    if "document" not in given or ("picture" in given and "table" in given):
        raise AppError("Give document, and at most one picture or table of it.")
    asset, version = version_of(box, given["document"], UNSTRUCTURED, "document", "document")
    where, name = {"view": "library", "document": reference(asset, version)}, f"“{asset['title']}”"
    for kind in ("picture", "table"):
        if kind in given:
            number = given[kind]
            if type(number) is not int or number < 1 or not has_part(box, asset, version, kind, number):
                raise AppError(f"This version of the document has no {kind} {str(number)[:20]}.")
            return {**where, kind: number}, f"{kind.capitalize()} {number} of {name}"
    return where, name


def version_of(box: Any, wanted: Any, kind: str, word: str, argument: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Exactly this version: never the newest in its place."""
    found = box.assets.resolve(wanted, kind) if isinstance(wanted, str) and REFERENCE.fullmatch(wanted) else None
    if not found:
        raise AppError(f"There is no such {word}. Give {argument} with its version, such as 3f0c1a2b_v1.")
    return found
