"""Whether the requests of an analysis job fit in its models, before Start (plan of the agents, §5 and §7).

The scan has each step make its request, as it does when the job runs, but nothing is sent: the request is only measured. What
a step takes from the steps before it isn't there yet, so for those the size is the least, or not known. The app saves the sizes
with the limits of the models then. Start compares them with the limits as they are now.

A size is an estimate (model_limits.py), so only what can't fit holds a job back. Nothing is made shorter to fit.
"""

from collections.abc import Callable, Mapping
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from earth_explorer.analysis_operations import Operation, Stage, Unit
from earth_explorer.model_limits import MESSAGE_TOKENS, Limits, Size, budget, size_of

# Of the saved form. A plan of another version says nothing.
VERSION = 1
# What a request gets longer by when its answer can't be used: that answer and what is wrong with it (Caller.ask).
REPAIR_TOKENS = 5_000 // 3 + 2 * MESSAGE_TOKENS
# What a step gets in the place of an image, which would take long to read. Each image counts for the same.
NO_IMAGE = {"image": "data:image/png;base64,", "width": 0, "height": 0}


class Asked(Exception):
    """A step made its request."""

    def __init__(self, size: Size) -> None:
        super().__init__()
        self.size = size


class Measured(SimpleNamespace):
    """What a step gets in the place of its Context."""
    looked_back = False

    @property
    def results(self) -> list[Any]:
        self.looked_back = True
        return []


def request_size(operation: Operation, unit: Unit, **about: Any) -> tuple[Size | None, bool]:
    """How long the request of a step is, without what earlier steps will find, and whether it uses that. None when that decides
    everything. about: index, request, source, path and complete, as its Context has them."""
    stage = operation.stage_of(unit.stage, unit.selector)

    async def ask(messages: list[dict[str, Any]], _read: Any) -> Any:
        raise Asked(size_of(messages))

    async def local(work: Callable[..., Any], *values: Any) -> Any:
        return NO_IMAGE if stage.images else work(*values)

    context = Measured(
        operation=operation, part="read", ask=ask, local=local,
        image=lambda picture, _name: {"type": "image_url", "image_url": {"url": picture["image"]}}, **about)
    step = operation.run(context, unit)
    try:
        # It never waits for anything: asking ends it.
        step.send(None)
    except Asked as asked:
        return asked.size, context.looked_back
    except Exception:
        return None, True  # It needs what is only there when the job runs.
    finally:
        step.close()
    return None, True


def limits_as_values(limits: Limits) -> dict[str, int | None]:
    return {"configured": limits.configured, "loaded": limits.loaded, "output": limits.output}


class Sizes:
    """What the scan finds, by the name of each stage."""

    def __init__(self, operation: Operation, limits: Mapping[str, Limits]) -> None:
        self.operation, self.limits = operation, limits
        self.stages: dict[str, dict[str, Any]] = {}

    def add(self, unit: Unit, size: Size | None, later: bool, window: int | None = None) -> None:
        """later: the step also gets what earlier steps found. window: the characters of its window, when they are fewer than
        usual."""
        stage = self.operation.stage_of(unit.stage, unit.selector)
        if not stage.role:
            return
        found = self.stages.setdefault(stage.name, {
            "steps": 0, "measured": 0, "text": 0, "images": 0, "output": 0, "later": False, "too_long": 0, "first": None, "window": None})
        found["output"] = max(found["output"], stage.output_tokens)
        if window:
            found["window"] = min(found["window"] or window, window)
        found["steps"] += 1
        found["later"] |= later
        if size is None:
            return
        found["measured"] += 1
        found["text"], found["images"] = max(found["text"], size.text), max(found["images"], size.images)
        if state_of(stage, size, self.limits[stage.role]) == "too_large":
            found["too_long"] += 1
            found["first"] = found["first"] or unit.label

    def fits(self, unit: Unit, size: Size | None) -> bool:
        """Whether a smaller window would not help: it fits, or nobody knows."""
        stage = self.operation.stage_of(unit.stage, unit.selector)
        return not stage.least_output or size is None or state_of(stage, size, self.limits[stage.role]) in ("fits", "unknown")

    def saved(self) -> dict[str, Any]:
        return {"version": VERSION, "limits": {role: limits_as_values(each) for role, each in self.limits.items()}, "stages": self.stages}


def state_of(stage: Stage, size: Size, limits: Limits) -> str:
    """As in Budget. tight: also when only the correction of an answer may not fit."""
    found = budget(limits, size, needed=stage.output_tokens)
    if found.possible and stage.repairs:
        again = budget(limits, Size(size.text + REPAIR_TOKENS, size.images), needed=stage.output_tokens)
        return found.state if again.state == found.state else "tight"
    return found.state


def stage_in(operation: Operation, name: str, found: dict[str, Any]) -> Stage:
    """A stage with the most that an answer in this job needs."""
    return replace(operation.stage(name), output_tokens=found["output"]) if found.get("output") else operation.stage(name)


def usable(plan: dict[str, Any] | None) -> bool:
    return bool(plan) and plan.get("version") == VERSION


def what_blocks(operation: Operation, plan: dict[str, Any] | None, limits: Mapping[str, Limits], names: Mapping[str, str]) -> str | None:
    """Why no step of one kind can run with these limits, for people, or None. Then the job can't do what it says."""
    for name, found in plan["stages"].items() if usable(plan) else ():
        stage = stage_in(operation, name, found)
        size = Size(found["text"], found["images"])
        verdict = budget(limits[stage.role], size, needed=stage.output_tokens)
        # How many are too long is known for the limits of the scan. With other limits only the longest one is.
        same = limits_as_values(limits[stage.role]) == plan["limits"].get(stage.role)
        all_of_them = found["too_long"] == found["steps"] if same else found["steps"] == 1 and found["measured"] == 1
        if verdict.state == "no_output" or verdict.state == "too_large" and all_of_them:
            return verdict.problem(f"“{stage.title}”", names[stage.role]) + (
                "" if verdict.state == "no_output" else " Choose a model with a longer context in /model, or load this one with more.")
    return None


def what_changed(operation: Operation, plan: dict[str, Any] | None, limits: Mapping[str, Limits], names: Mapping[str, str]) -> str | None:
    """Why the overview no longer holds, or None. A limit that somebody set counts always. How a server has a model loaded changes
    all the time, so it counts only when a request may not fit in it."""
    for role, before in plan["limits"].items() if usable(plan) else ():
        now = limits_as_values(limits[role])
        if (now["configured"], now["output"]) != (before["configured"], before["output"]):
            return f"The limits of {names[role]} changed since the overview was made."
        if now["loaded"] == before["loaded"]:
            continue
        for name, found in plan["stages"].items():
            stage = stage_in(operation, name, found)
            if stage.role == role and found["measured"]:
                size = Size(found["text"], found["images"])
                then = state_of(stage, size, Limits(configured=before["configured"], output=before["output"], loaded=before["loaded"]))
                if {then, state_of(stage, size, limits[role])} - {"fits", "unknown"}:
                    return f"{names[role]} is loaded with another context since the overview was made."
    return None


def lines(operation: Operation, plan: dict[str, Any] | None, names: Mapping[str, str]) -> list[str]:
    """What the overview says of it."""
    if not usable(plan) or not plan["stages"]:
        return []
    said = []
    by_name: dict[str, dict[str, Any]] = {}
    for role, limits in plan["limits"].items():
        if any(operation.stage(name).role == role for name in plan["stages"]):
            by_name[names[role]] = limits
    for name, limits in by_name.items():
        known = [f"{limits['loaded']:,} tokens as it is loaded now" if limits["loaded"] else None,
                 f"{limits['configured']:,} as set in /model" if limits["configured"] else None]
        context = " and ".join(filter(None, known))
        said.append((f"The context of {name}: {context}." if context else
                     f"The context of {name} is not known, so the app can't say whether everything fits.")
                    + (f" It writes at most {limits['output']:,} tokens." if limits["output"] else ""))
    for name, found in plan["stages"].items():
        stage = stage_in(operation, name, found)
        limits = Limits(**{key: plan["limits"][stage.role][key] for key in ("configured", "loaded", "output")})
        size = Size(found["text"], found["images"])
        if not found["measured"]:
            said.append(f"{stage.title}: how long its requests are shows when the job runs. At most {stage.input_characters:,} characters.")
            continue
        about = budget(limits, size, needed=stage.output_tokens)
        less = (f" It reads in parts of about {found['window']:,} characters, smaller than usual, so that they fit: that takes more requests."
                if found.get("window") else "")
        text = (f"{stage.title}: the longest request has {'at least ' if found['later'] else ''}about {about.input:,} tokens (an estimate)"
                f"{', with what earlier steps find on top' if found['later'] else ''}, and {stage.output_tokens:,} for the answer.{less}")
        state = state_of(stage, size, limits)
        if found["too_long"]:
            text += (f" {found['too_long']:,} of {found['steps']:,} {stage.unit[1]} can't fit, such as {found['first']}: they fail without being sent. "
                     "Choose a model with a longer context, or load this one with more.")
        elif state == "tight":
            text += " It may not fit."
        said.append(text)
    return said
