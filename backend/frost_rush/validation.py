"""Server-side validation of a Frost Rush run.

The client only reports *what it did* (which item indices it collected, how far it
got, how long it took). The server regenerates the exact course from the session
seed, checks every claim for plausibility, and recomputes the score itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .course import CFG, min_time, score_run

POWERUPS = {"shield", "magnet", "x2"}
MAGNET_SLACK_BEFORE = 2      # metres
MAGNET_SLACK_AFTER = 12      # magnet pulls items up to ~10 m ahead
REACH_AHEAD = 12             # an item can be collected at most this far beyond the final distance
TIME_TOLERANCE = 1.0         # seconds below the theoretical minimum time (frame jitter)
CLOCK_TOLERANCE = 3.0        # seconds of claimed run time beyond the server-measured session age


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    result: dict = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)


def validate_run(course: dict, payload: dict, server_elapsed: float) -> Verdict:
    items = course["items"]
    F = course["finish"]
    T = course["time_limit"]
    flags: list[str] = []

    if payload.get("version") not in (None, CFG["VERSION"]):
        return Verdict(False, "Game version is out of date — please reload the game")

    collected = payload.get("collected")
    if not isinstance(collected, list) or len(collected) > len(items):
        return Verdict(False, "Invalid pickup list")
    if any((not isinstance(i, int)) or isinstance(i, bool) or i < 0 or i >= len(items) for i in collected):
        return Verdict(False, "Unknown pickup")
    if len(set(collected)) != len(collected):
        return Verdict(False, "Duplicate pickup")

    distance = payload.get("distance")
    duration = payload.get("duration")
    completed = payload.get("completed")
    if not isinstance(distance, (int, float)) or isinstance(distance, bool) or not (0 <= distance <= F):
        return Verdict(False, "Invalid distance")
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or not (0 < duration <= T + 0.5):
        return Verdict(False, "Invalid duration")
    if not isinstance(completed, bool):
        return Verdict(False, "Invalid completion flag")
    distance = int(distance)
    duration = float(duration)
    if completed and distance != F:
        return Verdict(False, "Completed runs must reach the clock tower")

    # physics: top speed (on foot, bike, car) is a known function of distance, so there is a hard minimum time
    if duration < min_time(course, distance) - TIME_TOLERANCE:
        return Verdict(False, "Run was faster than physically possible")
    # wall clock: the run cannot take longer than the session has existed
    if duration > server_elapsed + CLOCK_TOLERANCE:
        return Verdict(False, "Run time does not match server clock")

    # every pickup must be on the part of the course actually reached
    picked = [items[i] for i in collected]
    for it in picked:
        if it["d"] > distance + REACH_AHEAD:
            return Verdict(False, "Pickup beyond the distance reached")

    # lane plausibility: without a magnet, two pickups at (almost) the same spot
    # can't be two lanes apart
    magnets = [it["d"] for it in picked if it["kind"] == "magnet"]

    def magnet_active(d: int) -> bool:
        return any(m - MAGNET_SLACK_BEFORE < d <= m + CFG["PU_LEN"] + MAGNET_SLACK_AFTER for m in magnets)

    pts = sorted((it for it in picked if it["kind"] not in POWERUPS), key=lambda it: (it["d"], it["i"]))
    for a, b in zip(pts, pts[1:]):
        if abs(b["d"] - a["d"]) < 1.5 and abs(b["lane"] - a["lane"]) == 2:
            if not (magnet_active(a["d"]) or magnet_active(b["d"])):
                return Verdict(False, "Impossible pickup pattern")

    reason = payload.get("end_reason")
    if reason == "time" and duration < T - 1.0:
        flags.append("early_timeout")

    result = score_run(course, collected, distance, completed, duration)
    client_score = payload.get("client_score")
    if isinstance(client_score, int) and client_score != result["score"]:
        flags.append("score_mismatch")
    return Verdict(True, "", result, flags)
