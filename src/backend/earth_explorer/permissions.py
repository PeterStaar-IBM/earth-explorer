"""What one question may do: the groups of tools, the record of what is allowed, and the hints that go with it.

A hint names a tool, so it is only given to a model that may use that tool: write it with When. Facts need no When."""

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

# Who calls a tool: an answer in the chat, a job that looks around in documents by itself, or an agent that another
# agent asks. A helper has what the chat has, without what is for the agent that the user asked (Tool.helps).
CHAT, EXPLORE, HELPER = "chat", "explore", "helper"
# The tool with which an agent asks another one. An agent has it when it has agents to ask, whatever its groups are.
ASK_AGENT = "ask_agent"

# What a tool does besides answering. The Tools view shows it.
EFFECTS = {
    "reads": "It only reads.",
    "saves": "It saves tables or documents.",
    "changes": "It changes what is saved, when the answer is complete.",
    "proposes": "It only proposes: you decide with a button.",
    "shows": "It changes what you see.",
    "asks": "Another agent works on it, with its own tools and model.",
}

# What some arguments do, each with its own permission. A tool can be allowed without them.
SAVE_TABLES, EXPORT_TABLES = "tables.save", "documents.export"
GRANTS = {
    SAVE_TABLES: "Save results as a table: of a query, a map or a chart",
    EXPORT_TABLES: "Save a table of a document as a table",
}


@dataclass(frozen=True)
class Group:
    title: str
    tools: tuple[str, ...]


# A tool can be in more than one group.
GROUPS = {
    "catalogue": Group("Catalogue", ("identify", "list_assets")),
    "documents.read": Group("Read documents", ("read_document",)),
    "pictures.maps": Group("Place maps of documents", ("locate_map", "show_picture_places")),
    "pictures.charts": Group("Read charts of documents", ("read_chart",)),
    "materials.read": Group("Read materials of documents", ("read_materials",)),
    "materials.find": Group("Find materials in documents", ("check_molecule", "save_materials")),
    "materials.databases": Group("Databases of materials", ("search_pubchem", "search_crystals")),
    "documents.edit": Group("Edit documents", ("edit_document_metadata",)),
    "documents.analyze": Group("Analyze documents", ("prepare_analysis_job",)),
    "collections.read": Group("Read collections", ("list_collections",)),
    "collections.edit": Group("Edit collections", ("propose_collection_description", "propose_collection_change")),
    "tables.read": Group("Read tables", ("query_tables",)),
    "tables.edit": Group("Edit tables", ("create_table", "edit_table")),
    "charts": Group("Charts", ("make_chart",)),
    "geo.search": Group("Search places", ("search_places", "find_features", "search_wikidata")),
    "geo.calculate": Group("Distances", ("measure_distance",)),
    "wikidata": Group("Wikidata", ("search_wikidata", "query_wikidata")),
    "web": Group("Web", ("search_web", "read_webpage")),
    "globe": Group("Globe", ("show_place", "show_markers", "draw_circle", "show_picture_places", "clear_map")),
    "geo.background": Group("Compare places in the background", ("prepare_agent_task",)),
    "jobs.read": Group("Read jobs", ("list_jobs",)),
    "jobs.manage": Group("Manage jobs", ("propose_job_action",)),
    "navigation": Group("Open views", ("show_view",)),
    "agents": Group("Ask other agents", (ASK_AGENT,)),
}


def groups_of(tool: str) -> tuple[str, ...]:
    return tuple(name for name, group in GROUPS.items() if tool in group.tools)


@dataclass(frozen=True)
class Grant:
    """What someone who asks may use at most. The default is everything."""
    groups: tuple[str, ...] = ("*",)
    include: tuple[str, ...] = ()
    # These are left out last: nothing brings them back.
    exclude: tuple[str, ...] = ()
    grants: frozenset[str] = frozenset(GRANTS)
    # The operations of background jobs, or None for all.
    operations: frozenset[str] | None = None
    # The IDs of the agents that it may ask.
    agents: tuple[str, ...] = ()

    def tools(self, registry: Mapping[str, Any]) -> tuple[str, ...]:
        """The names of the tools, each once, in the order of the registry."""
        if "*" in self.groups:
            wanted = set(registry)
        else:
            wanted = {tool for group in self.groups for tool in GROUPS[group].tools} | set(self.include)
        wanted = wanted | {ASK_AGENT} if self.agents else wanted - {ASK_AGENT}
        return tuple(name for name in registry if name in wanted and name not in self.exclude)


EVERYTHING = Grant()


@dataclass(frozen=True)
class Permissions:
    """What one question may do. Made once, when it is asked: what is switched on later is for the next question."""
    tools: frozenset[str] = frozenset()
    # The arguments that a tool may not get.
    withheld: Mapping[str, frozenset[str]] = MappingProxyType({})
    # The operations of background jobs that it may prepare, or None for all.
    operations: frozenset[str] | None = None
    # The agents that it may ask.
    agents: tuple[str, ...] = ()
    # The versions that it may read, such as 3f0c1a2b_v1, or None for everything in the library.
    resources: frozenset[str] | None = None
    # Why a tool is not there, for the user.
    excluded: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def allows(self, need: str) -> bool:
        """need is a tool, such as query_tables, or one of its arguments, such as query_tables.save_as."""
        tool, _, argument = need.partition(".")
        return tool in self.tools and argument not in self.withheld.get(tool, ())

    def prepares(self, operation: str) -> bool:
        return self.operations is None or operation in self.operations


# The question whose tool runs now. None outside the chat, such as in the forms of the app: then every hint is given.
CURRENT: ContextVar[Permissions | None] = ContextVar("permissions", default=None)


@contextmanager
def asking(permissions: Permissions | None) -> Iterator[None]:
    token = CURRENT.set(permissions)
    try:
        yield
    finally:
        CURRENT.reset(token)


class When:
    """Advice that only holds for who may use all of these tools (or arguments of them)."""

    def __init__(self, needs: str | tuple[str, ...], text: str) -> None:
        self.needs = (needs,) if isinstance(needs, str) else needs
        self.text = text

    def given(self, permissions: Permissions | None) -> str:
        return self.text if permissions is None or all(map(permissions.allows, self.needs)) else ""


Text = str | When | tuple[str | When, ...]


def rendered(value: Any, permissions: Permissions | None, between: str = " ") -> Any:
    """A text, or a schema with texts in it, without the advice that doesn't hold."""
    if isinstance(value, When):
        return value.given(permissions)
    if isinstance(value, tuple):
        return between.join(filter(None, (rendered(part, permissions) for part in value)))
    if isinstance(value, dict):
        return {name: rendered(item, permissions) for name, item in value.items()}
    if isinstance(value, list):
        return [rendered(item, permissions) for item in value]
    return value


NEEDS = re.compile(r"^(- )?\[([a-z_]+(?:\.[a-z_]+)?(?:, [a-z_]+(?:\.[a-z_]+)?)*)\] ")


def advice(text: str) -> tuple[str | When, ...]:
    """The lines of a prompt file. A line that starts with [query_tables, show_markers] is only for who may use both."""
    lines: list[str | When] = []
    for line in text.strip().splitlines():
        needs = NEEDS.match(line)
        lines.append(When(tuple(needs[2].split(", ")), (needs[1] or "") + line[needs.end():]) if needs else line)
    return tuple(lines)


def told(*parts: str | When) -> str:
    """A message of a tool, with the advice that holds for this question."""
    return rendered(parts, CURRENT.get())
