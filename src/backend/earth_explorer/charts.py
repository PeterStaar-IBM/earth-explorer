"""Charts of a table. DuckDB counts and groups the rows, so the app only draws the few numbers that come out."""

import math
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from earth_explorer.tables import TableError, plain, quoted_name, sandbox, single_select

KINDS = ("histogram", "bar", "line", "scatter")
AGGREGATES = ("count", "sum", "mean", "median", "min", "max")
SQL_AGGREGATES = {"sum": "sum", "mean": "avg", "median": "median", "min": "min", "max": "max"}
NUMBER_TYPE = re.compile(r"^(?:DOUBLE|FLOAT|REAL|DECIMAL|U?(?:BIG|HUGE|SMALL|TINY)?INT|INTEGER)")
INTEGER_TYPE = re.compile(r"^U?(?:BIG|HUGE|SMALL|TINY)?INT|^INTEGER")
TIME_TYPE = re.compile(r"^(?:DATE|TIMESTAMP)")
MAX_BINS = 100
MAX_BARS = 30
DEFAULT_BARS = 15
MAX_LINE_POINTS = 400
MAX_SCATTER_POINTS = 1000
MAX_CONDITION_LENGTH = 1000
# The steps of time for a line with too many points, with their length in days.
TIME_STEPS = (("hour", 1 / 24), ("day", 1), ("week", 7), ("month", 30.44), ("quarter", 91.3), ("year", 365.25))


def find_column(columns: list[dict[str, Any]], name: Any, what: str) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise TableError(f"{what} must be the name of a column.")
    for column in columns:
        if column["name"].casefold() == name.strip().casefold():
            return column
    names = ", ".join(column["name"] for column in columns[:60])
    raise TableError(f"There is no column called {name}. The columns are: {names}.")


def number_of(column: dict[str, Any]) -> str:
    """The column as a number. Text that isn't a number, such as '12 beds', becomes NULL."""
    name = quoted_name(column["name"])
    return f"CAST({name} AS DOUBLE)" if NUMBER_TYPE.match(column["type"]) else f"TRY_CAST({name} AS DOUBLE)"


def time_of(column: dict[str, Any]) -> str:
    """The column as milliseconds since 1970, which JavaScript reads as a date."""
    name = quoted_name(column["name"])
    cast = "CAST" if TIME_TYPE.match(column["type"]) else "TRY_CAST"
    return f"epoch_ms({cast}({name} AS TIMESTAMP))"


def nice_step(rough: float) -> float:
    """A round step near this one, such as 2, 2.5, 5 or 10 times a power of 10."""
    power = 10 ** math.floor(math.log10(rough))
    return next(step * power for step in (1, 2, 2.5, 5, 10) if step * power >= rough * 0.999)


def tidy(value: float) -> float:
    """Takes away the tiny errors of decimal fractions, such as 0.30000000000000004."""
    return float(f"{value:.12g}")


def date_text(milliseconds: float | None) -> str | None:
    if milliseconds is None:
        return None
    moment = datetime.fromtimestamp(milliseconds / 1000, UTC)
    return moment.date().isoformat() if moment.hour == moment.minute == moment.second == 0 else moment.isoformat()


def checked_condition(where: Any) -> str | None:
    """A SQL condition from a model, such as distance_km < 20. It runs in the sandbox."""
    if where in (None, ""):
        return None
    if not isinstance(where, str) or len(where) > MAX_CONDITION_LENGTH:
        raise TableError(f"where must be a SQL condition of at most {MAX_CONDITION_LENGTH} characters.")
    single_select(f"SELECT * FROM t1 WHERE {where}")
    return where.strip()


def make_chart(path: Path, columns: list[dict[str, Any]], request: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Returns the chart for the app, and a summary of what it shows for the model."""
    kind = request.get("type")
    if kind not in KINDS:
        raise TableError(f"type must be one of: {', '.join(KINDS)}.")
    where = checked_condition(request.get("where"))
    source = f"(SELECT * FROM t1 WHERE {where})" if where else "t1"
    x = find_column(columns, request.get("x"), "x")
    y = find_column(columns, request["y"], "y") if request.get("y") else None
    aggregate = request.get("aggregate") or ("count" if not y or kind == "histogram" else "mean")
    if aggregate not in AGGREGATES:
        raise TableError(f"aggregate must be one of: {', '.join(AGGREGATES)}.")
    if aggregate != "count" and not y:
        raise TableError(f"{aggregate} needs a column y to calculate it from.")
    if kind == "scatter" and not y:
        raise TableError("A scatter chart needs the columns x and y.")
    chart: dict[str, Any] = {
        "type": kind, "x": {"name": x["name"]}, "where": where,
        "y": {"name": y["name"] if y and kind != "histogram" else None, "aggregate": None if kind in ("histogram", "scatter") else aggregate},
    }
    with sandbox([path]) as database:
        def one(sql: str, values: list[Any] | None = None) -> tuple[Any, ...]:
            return database.execute(sql, values or []).fetchone()

        def every(sql: str, values: list[Any] | None = None) -> list[tuple[Any, ...]]:
            return database.execute(sql, values or []).fetchall()

        if kind == "histogram":
            summary = histogram(chart, x, source, one, every, request.get("bins"))
        elif kind == "bar":
            summary = bars(chart, x, y, aggregate, source, one, every, request)
        elif kind == "line":
            summary = line(chart, x, y, aggregate, source, one, every)
        else:
            summary = scatter(chart, x, y, columns, source, one, every)
    return plain(chart), plain(summary)


def histogram(chart: dict[str, Any], x: dict[str, Any], source: str, one: Any, every: Any, bins: Any) -> dict[str, Any]:
    value = number_of(x)
    total, filled, used, low, high, mean, median = one(
        f"SELECT count(*), count({quoted_name(x['name'])}), count({value}), min({value}), max({value}), "
        f"avg({value}), median({value}) FROM {source}"
    )
    if not used:
        raise TableError(f"{x['name']} has no numbers{' in these rows' if source != 't1' else ''}. A bar chart counts text values.")
    if bins is not None and (type(bins) is not int or not 1 <= bins <= MAX_BINS):
        raise TableError(f"bins must be a whole number from 1 to {MAX_BINS}.")
    wanted = bins or min(30, max(5, round(math.sqrt(used))))
    width = nice_step((high - low) / wanted) if high > low else 1.0
    if INTEGER_TYPE.match(x["type"]):
        width = float(max(1, math.ceil(width)))
    start = math.floor(low / width) * width
    counts = dict(every(
        f"SELECT CAST(floor(({value} - ?) / ?) AS BIGINT) AS bin, count(*) FROM {source} "
        f"WHERE {value} IS NOT NULL GROUP BY bin", [start, width],
    ))
    chart["bins"] = [
        {"from": tidy(start + number * width), "to": tidy(start + (number + 1) * width), "count": counts.get(number, 0)}
        for number in range(max(counts) + 1)
    ]
    chart.update(rows=total, filled=filled, used=used)
    return {
        "rows": total, "with_a_number": used, "empty": total - filled, "not_a_number": filled - used,
        "min": low, "max": high, "mean": round(mean, 4), "median": median,
        "bins": [[item["from"], item["to"], item["count"]] for item in chart["bins"]],
    }


def bars(chart: dict[str, Any], x: dict[str, Any], y: dict[str, Any] | None, aggregate: str, source: str,
         one: Any, every: Any, request: dict[str, Any]) -> dict[str, Any]:
    limit = request.get("limit") or DEFAULT_BARS
    if type(limit) is not int or not 1 <= limit <= MAX_BARS:
        raise TableError(f"limit must be a whole number from 1 to {MAX_BARS}.")
    order = request.get("order") or "value"
    if order not in ("value", "label"):
        raise TableError("order must be value or label.")
    name = quoted_name(x["name"])
    group = f"CAST({name} AS VARCHAR)"
    measure = "count(*)" if aggregate == "count" else f"{SQL_AGGREGATES[aggregate]}({number_of(y)})"
    total, filled, groups = one(f"SELECT count(*), count({name}), count(DISTINCT {name}) FROM {source}")
    used = filled
    if y:
        used = one(f"SELECT count({number_of(y)}) FROM {source} WHERE {name} IS NOT NULL")[0]
    sort = "value DESC NULLS LAST, label" if order == "value" else "TRY_CAST(label AS DOUBLE) NULLS LAST, label"
    shown = every(
        f"SELECT {group} AS label, {measure} AS value FROM {source} WHERE {name} IS NOT NULL "
        f"GROUP BY label ORDER BY {sort} LIMIT ?", [limit],
    )
    chart["bars"] = [{"label": label, "value": value} for label, value in shown]
    chart.update(rows=total, filled=filled, used=used, groups=groups)
    rest = groups - len(shown)
    if rest:
        chart["other"] = {"groups": rest, "value": None}
        # Counts and sums of the other groups can be added up. An average can't.
        if aggregate in ("count", "sum"):
            everything = one(f"SELECT {measure} FROM {source} WHERE {name} IS NOT NULL")[0] or 0
            chart["other"]["value"] = everything - sum(value or 0 for _, value in shown)
    return {
        "rows": total, "with_a_value": filled, "groups": groups,
        "shown": [[label, value] for label, value in shown], "other": chart.get("other"),
    }


def line(chart: dict[str, Any], x: dict[str, Any], y: dict[str, Any] | None, aggregate: str, source: str,
         one: Any, every: Any) -> dict[str, Any]:
    name = quoted_name(x["name"])
    as_number, as_time = number_of(x), time_of(x)
    if TIME_TYPE.match(x["type"]):
        position, timed = as_time, True
    elif NUMBER_TYPE.match(x["type"]):
        position, timed = as_number, False
    else:
        # Text: use what most values can be read as.
        numbers, times = one(f"SELECT count({as_number}), count({as_time}) FROM {source}")
        position, timed = (as_time, True) if times > numbers else (as_number, False)
    total, filled, used, distinct, low, high = one(
        f"SELECT count(*), count({name}), count({position}), count(DISTINCT {position}), "
        f"min({position}), max({position}) FROM {source}"
    )
    if not used:
        raise TableError(f"{x['name']} has no numbers or dates. A bar chart counts text values.")
    measure = "count(*)" if aggregate == "count" else f"{SQL_AGGREGATES[aggregate]}({number_of(y)})"
    step = None
    if distinct > MAX_LINE_POINTS and timed:
        days = (high - low) / 86_400_000
        step = next((unit for unit, length in TIME_STEPS if days / length <= MAX_LINE_POINTS), "year")
        position = f"epoch_ms(date_trunc('{step}', make_timestamp(CAST({position} AS BIGINT) * 1000)))"
    elif distinct > MAX_LINE_POINTS:
        width = nice_step((high - low) / (MAX_LINE_POINTS / 2))
        step = f"{tidy(width):g}"
        position = f"floor({position} / {width!r}) * {width!r}"
    points = every(
        f"SELECT {position} AS position, {measure} AS value FROM {source} "
        f"WHERE {position} IS NOT NULL GROUP BY position ORDER BY position"
    )
    chart["x"]["time"] = timed
    chart["points"] = [[position, value] for position, value in points]
    chart.update(rows=total, filled=filled, used=used, step=step)
    shown = (lambda value: date_text(value)) if timed else (lambda value: value)
    values = [value for _, value in points if value is not None]
    return {
        "rows": total, "with_a_value": used, "points": len(points), "grouped_by": step,
        "first": [shown(points[0][0]), points[0][1]], "last": [shown(points[-1][0]), points[-1][1]],
        "lowest": min(values, default=None), "highest": max(values, default=None),
    }


def scatter(chart: dict[str, Any], x: dict[str, Any], y: dict[str, Any], columns: list[dict[str, Any]], source: str,
            one: Any, every: Any) -> dict[str, Any]:
    across, up = number_of(x), number_of(y)
    label = next((column for column in columns if column.get("role") == "label"), None)
    label_value = f"CAST({quoted_name(label['name'])} AS VARCHAR)" if label else "NULL"
    total, used, correlation = one(
        f"SELECT count(*), count(*) FILTER ({across} IS NOT NULL AND {up} IS NOT NULL), corr({across}, {up}) FROM {source}"
    )
    if not used:
        raise TableError(f"No row has numbers in both {x['name']} and {y['name']}.")
    points = every(
        f"SELECT * FROM (SELECT {across}, {up}, {label_value} FROM {source} "
        f"WHERE {across} IS NOT NULL AND {up} IS NOT NULL) USING SAMPLE reservoir({MAX_SCATTER_POINTS} ROWS) REPEATABLE (7)"
    )
    chart["points"] = [list(point) for point in points]
    chart.update(rows=total, filled=used, used=used, correlation=correlation)
    return {
        "rows": total, "with_both_numbers": used, "points_drawn": len(points),
        "correlation": None if correlation is None or math.isnan(correlation) else round(correlation, 3),
    }


def selected_rows(columns: list[dict[str, Any]], selection: Any) -> tuple[str, tuple[Any, ...], str]:
    """The rows behind a bar or a bin of a chart, as a SQL condition with its values, and a description."""
    if not isinstance(selection, dict):
        raise TableError("This part of the chart can't be shown.")
    column = find_column(columns, selection.get("column"), "column")
    where = checked_condition(selection.get("where"))
    if isinstance(selection.get("value"), str):
        condition = f"CAST({quoted_name(column['name'])} AS VARCHAR) = ?"
        values: tuple[Any, ...] = (selection["value"],)
        label = f"{column['name']}: {selection['value']}"
    elif all(type(selection.get(edge)) in (int, float) for edge in ("from", "to")):
        condition = f"{number_of(column)} >= ? AND {number_of(column)} < ?"
        values = (selection["from"], selection["to"])
        label = f"{column['name']} {selection['from']:g} to {selection['to']:g}"
    else:
        raise TableError("This part of the chart can't be shown.")
    return (f"({where}) AND {condition}" if where else condition), values, label
