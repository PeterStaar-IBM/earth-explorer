"""How long the rest of an analysis job takes (plan of the analysis jobs, §5.4).

The work that is left is played through: each piece starts on the first free place of its lane, after the pieces that
it needs. So the time follows how many run at the same time, documents of different length, and a last piece that has
to wait for all others. A piece without a known time gives no answer, never a guess.
"""

from bisect import bisect_right, insort
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

# A piece that runs for longer than it should is expected to take this part of its time more.
FLOOR = 0.1
# From this many pieces without an order between them, the time is their sum over the places.
MOST_PLAYED = 5000


@dataclass(frozen=True)
class Piece:
    """Work that takes one place of its lane. after: the positions of the pieces that it needs, all before it.
    running: for how long it has run already, or None. wait: the seconds until it may start."""
    seconds: float | None
    lane: str
    after: tuple[int, ...] = ()
    running: float | None = None
    wait: float = 0.0


def seconds_left(pieces: Sequence[Piece], places: dict[str, int]) -> float | None:
    """When the last piece ends, or None when the time of a piece is not known."""
    if not pieces:
        return 0.0
    if any(piece.seconds is None for piece in pieces):
        return None
    if len(pieces) > MOST_PLAYED and not any(piece.after for piece in pieces):
        lanes = {piece.lane for piece in pieces}
        return max(max(sum(piece.seconds for piece in pieces if piece.lane == lane) / max(1, places[lane]) for lane in lanes),
                   max(piece.wait + piece.seconds for piece in pieces))
    free = {lane: [0.0] * max(1, count) for lane, count in places.items()}
    ends: list[float] = [0.0] * len(pieces)
    # Those that run have their places already.
    order = sorted(range(len(pieces)), key=lambda number: (pieces[number].running is None, number))
    waiting, played = order, set()
    while waiting:
        later = []
        for number in waiting:
            piece = pieces[number]
            if any(needed not in played for needed in piece.after):
                later.append(number)
                continue
            ready = max(piece.wait, 0.0, *(ends[needed] for needed in piece.after))
            # The place that was free for the shortest time then, so that others can still use the rest.
            lane = free[piece.lane]
            start = max(lane.pop(max(0, bisect_right(lane, ready) - 1)), ready)
            left = piece.seconds
            if piece.running is not None:
                left = max(piece.seconds - piece.running, piece.seconds * FLOOR)
            ends[number] = start + left
            insort(lane, ends[number])
            played.add(number)
        if len(later) == len(waiting):
            raise ValueError("These pieces need each other.")
        waiting = later
    return max(ends)


def typical(samples: Sequence[float]) -> float | None:
    return median(samples) if samples else None
