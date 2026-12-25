"""Christmas Frost Rush — FastAPI router for the STC employee portal.

Plug-in usage (in the portal's main app):

    from frost_rush import create_frost_rush_router, ensure_indexes
    from app.auth import get_current_user      # your existing JWT dependency
    from app.db import get_db                  # returns the Motor database

    app.include_router(create_frost_rush_router(get_current_user, get_db))

    @app.on_event("startup")
    async def _frost_rush_indexes():
        await ensure_indexes(<motor database>)

No new credentials: every endpoint uses the portal's own `get_current_user`.
"""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .course import CFG, LEVELS, LEVEL_NAMES, TOTAL_LEGS, generate_course, leg_at, leg_index, legs_in
from .validation import validate_run

SESSIONS = "frost_rush_sessions"
RUNS = "frost_rush_runs"                 # every submission, including rejected ones and why
PLAYERS = "frost_rush_players"           # one row per employee: campaign total + checkpoint progress
LEG_BEST = "frost_rush_leg_best"         # one row per employee per checkpoint leg
# (v5 used frost_rush_best / frost_rush_level_best: they are left untouched and no longer read)

# A leg is ~5 minutes; the next leg's session is fetched while the current one is played.
SESSION_TTL = timedelta(minutes=90)
MAX_SESSIONS_PER_10_MIN = 60


def _now() -> datetime:
    # naive UTC, matching what Motor returns by default
    return datetime.now(timezone.utc).replace(tzinfo=None)


# The December 2026 competition closed on Christmas evening (20:45 IST = 15:15 UTC).
# FROST_RUSH_END in .env still overrides this if it is set.
COMPETITION_END_DEFAULT = "2026-12-25T15:15:00"


def _parse_env_date(name: str) -> Optional[datetime]:
    v = os.getenv(name)
    if not v and name == "FROST_RUSH_END":
        v = COMPETITION_END_DEFAULT
    if not v:
        return None
    return datetime.fromisoformat(v).replace(tzinfo=None)


def employee_from_user(user: Any) -> dict:
    """Map the portal's user object to what the leaderboard needs.
    Adjust the field names here if your user documents use different keys."""
    u = user if isinstance(user, dict) else getattr(user, "__dict__", {}) or {}
    if hasattr(user, "model_dump"):
        u = user.model_dump()
    uid = u.get("_id") or u.get("id") or u.get("user_id") or u.get("email")
    if uid is None:
        raise HTTPException(401, "Unknown employee")
    name = u.get("name") or u.get("full_name") or u.get("username") or str(u.get("email", "Employee")).split("@")[0]
    dept = u.get("department") or u.get("team") or u.get("dept") or ""
    return {"user_id": str(uid), "name": str(name), "department": str(dept)}


class FinishIn(BaseModel):
    collected: list[int] = Field(default_factory=list, max_length=3000)
    distance: float
    duration: float
    completed: bool
    client_score: Optional[int] = None
    end_reason: Optional[str] = Field(default=None, max_length=16)
    version: Optional[int] = None
    level: Optional[int] = None          # informational: the server uses the session's level and leg
    leg: Optional[int] = None


class SessionIn(BaseModel):
    level: int = 1
    leg: int = 1


async def ensure_indexes(db) -> None:
    await db[SESSIONS].create_index([("user_id", 1), ("created_at", -1)])
    await db[SESSIONS].create_index("expires_at", expireAfterSeconds=24 * 3600)
    await db[RUNS].create_index([("user_id", 1), ("created_at", -1)])
    await db[PLAYERS].create_index([("best_score", -1), ("best_at", 1)])
    await db[PLAYERS].create_index([("department", 1), ("best_score", -1)])
    await db[LEG_BEST].create_index([("user_id", 1), ("g", 1)])


def _levels_cleared(legs_cleared: int) -> int:
    n = 0
    left = legs_cleared
    for row in LEVELS:
        if left >= row[0]:
            n += 1
            left -= row[0]
        else:
            break
    return n


def _position(legs_cleared: int) -> dict:
    """Where the employee continues: the checkpoint after the last one reached."""
    if legs_cleared >= TOTAL_LEGS:
        return {"level": len(LEVELS), "leg": LEVELS[-1][0], "finished": True}
    lv, lg = leg_at(legs_cleared + 1)
    return {"level": lv, "leg": lg, "finished": False}


async def _rank_of(db, p: dict) -> int:
    higher = await db[PLAYERS].count_documents({"best_score": {"$gt": p["best_score"]}})
    tied_earlier = await db[PLAYERS].count_documents({"best_score": p["best_score"], "best_at": {"$lt": p["best_at"]}})
    return higher + tied_earlier + 1


def _best_out(p: Optional[dict]) -> Optional[dict]:
    if not p:
        return None
    lc = p.get("legs_cleared", 0)
    return {"score": p.get("best_score", 0), "gifts": p.get("best_gifts", 0), "stars": p.get("best_stars", 0),
            "runs": p.get("runs", 0), "legs_cleared": lc, "levels_cleared": _levels_cleared(lc)}


async def _progress(db, user_id: str, player: Optional[dict]) -> dict:
    lc = (player or {}).get("legs_cleared", 0)
    rows = {}
    async for lb in db[LEG_BEST].find({"user_id": user_id}):
        rows[(lb["level"], lb["leg"])] = lb
    levels = []
    for n, row in enumerate(LEVELS, start=1):
        legs = row[0]
        first = leg_index(n, 1)
        cleared_here = max(0, min(legs, lc - first + 1))
        best = [rows[(n, j)].get("best_score", 0) if (n, j) in rows else 0 for j in range(1, legs + 1)]
        levels.append({"level": n, "name": LEVEL_NAMES[n - 1], "legs": legs, "cleared": cleared_here,
                       "completed": cleared_here >= legs, "unlocked": lc + 1 >= first,
                       "best_score": sum(best), "leg_best": best})
    return {"legs_cleared": lc, "total_legs": TOTAL_LEGS, "levels_cleared": _levels_cleared(lc),
            "unlocked": _levels_cleared(lc) + 1 if lc < TOTAL_LEGS else len(LEVELS),
            "next": _position(lc), "levels": levels}


def create_frost_rush_router(get_current_user: Callable, get_db: Callable,
                             prefix: str = "/api/games/frost-rush") -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["games: frost-rush"])

    @router.get("/me")
    async def me(user=Depends(get_current_user), db=Depends(get_db)):
        emp = employee_from_user(user)
        player = await db[PLAYERS].find_one({"_id": emp["user_id"]})
        rank = await _rank_of(db, player) if player and player.get("best_score", 0) > 0 else None
        return {"employee": {"name": emp["name"], "department": emp["department"]},
                "best": _best_out(player), "rank": rank,
                "progress": await _progress(db, emp["user_id"], player),
                "config": {"version": CFG["VERSION"], "levels": [r[0] for r in LEVELS]}}

    @router.post("/sessions")
    async def new_session(body: Optional[SessionIn] = None, user=Depends(get_current_user), db=Depends(get_db)):
        emp = employee_from_user(user)
        level = body.level if body else 1
        leg = body.leg if body else 1
        if not 1 <= level <= len(LEVELS):
            raise HTTPException(400, f"There are {len(LEVELS)} levels")
        if not 1 <= leg <= legs_in(level):
            raise HTTPException(400, f"Level {level} has {legs_in(level)} checkpoints")
        player = await db[PLAYERS].find_one({"_id": emp["user_id"]})
        lc = (player or {}).get("legs_cleared", 0)
        if leg_index(level, leg) > lc + 1:
            nxt = _position(lc)
            raise HTTPException(403, f"Locked: continue from level {nxt['level']} checkpoint {nxt['leg']} first")
        now = _now()
        end = _parse_env_date("FROST_RUSH_END")
        if end and now > end:
            raise HTTPException(403, "The December competition has ended")
        recent = await db[SESSIONS].count_documents({"user_id": emp["user_id"], "created_at": {"$gt": now - timedelta(minutes=10)}})
        if recent >= MAX_SESSIONS_PER_10_MIN:
            raise HTTPException(429, "Too many runs started — take a short break")
        sid = secrets.token_urlsafe(18)
        seed = secrets.randbits(32)
        await db[SESSIONS].insert_one({
            "_id": sid, "user_id": emp["user_id"], "seed": seed, "version": CFG["VERSION"],
            "level": level, "leg": leg, "created_at": now, "expires_at": now + SESSION_TTL, "status": "open",
        })
        return {"session_id": sid, "seed": seed, "version": CFG["VERSION"], "level": level, "leg": leg,
                "expires_in": int(SESSION_TTL.total_seconds())}

    @router.post("/sessions/{session_id}/finish")
    async def finish(session_id: str, body: FinishIn, user=Depends(get_current_user), db=Depends(get_db)):
        emp = employee_from_user(user)
        now = _now()
        # atomically claim the session so it can only be submitted once
        sess = await db[SESSIONS].find_one_and_update(
            {"_id": session_id, "user_id": emp["user_id"], "status": "open"},
            {"$set": {"status": "finishing", "finished_at": now}},
        )
        if not sess:
            raise HTTPException(409, "This run was already submitted or does not belong to you")
        if now > sess["expires_at"]:
            await db[SESSIONS].update_one({"_id": session_id}, {"$set": {"status": "expired"}})
            raise HTTPException(410, "Run session expired")
        if sess.get("version") != CFG["VERSION"]:
            await db[SESSIONS].update_one({"_id": session_id}, {"$set": {"status": "rejected"}})
            return {"accepted": False, "reason": "Game version is out of date — please reload the game"}

        level = sess.get("level", 1)
        leg = sess.get("leg", 1)
        g = leg_index(level, leg)
        course = generate_course(sess["seed"], level, leg)
        elapsed = (now - sess["created_at"]).total_seconds()
        verdict = validate_run(course, body.model_dump(), elapsed)

        run_doc = {
            "session_id": session_id, "user_id": emp["user_id"], "name": emp["name"], "department": emp["department"],
            "level": level, "leg": leg,
            "created_at": now, "accepted": verdict.ok, "reason": verdict.reason, "flags": verdict.flags,
            "distance": int(body.distance), "duration": body.duration, "completed": body.completed,
            "pickups": len(body.collected), "client_score": body.client_score, "end_reason": body.end_reason,
        }
        if not verdict.ok:
            await db[RUNS].insert_one(run_doc)
            await db[SESSIONS].update_one({"_id": session_id}, {"$set": {"status": "rejected"}})
            return {"accepted": False, "reason": verdict.reason}

        res = verdict.result
        run_doc.update({"score": res["score"], "gifts": res["gifts"], "stars": res["stars"] + res["orns"],
                        "max_combo": res["maxCombo"]})
        await db[RUNS].insert_one(run_doc)
        await db[SESSIONS].update_one({"_id": session_id}, {"$set": {"status": "finished"}})

        start = _parse_env_date("FROST_RUSH_START")
        end = _parse_env_date("FROST_RUSH_END")
        in_window = (not start or now >= start) and (not end or now <= end)

        uid = emp["user_id"]
        leg_id = f"{uid}:{level}:{leg}"
        lb = await db[LEG_BEST].find_one({"_id": leg_id})
        new_best = in_window and (lb is None or res["score"] > lb.get("best_score", 0))
        if new_best:
            await db[LEG_BEST].update_one({"_id": leg_id}, {"$set": {
                "user_id": uid, "level": level, "leg": leg, "g": g, "best_score": res["score"],
                "best_gifts": res["gifts"], "best_stars": res["stars"] + res["orns"], "best_at": now,
                "completed": bool(body.completed) or bool(lb and lb.get("completed"))}}, upsert=True)
        elif in_window and body.completed and lb and not lb.get("completed"):
            await db[LEG_BEST].update_one({"_id": leg_id}, {"$set": {"completed": True}})

        # campaign total = best score on every checkpoint leg played
        total = gifts = stars = level_total = 0
        async for row in db[LEG_BEST].find({"user_id": uid}):
            total += row.get("best_score", 0); gifts += row.get("best_gifts", 0); stars += row.get("best_stars", 0)
            if row.get("level") == level:
                level_total += row.get("best_score", 0)

        player = await db[PLAYERS].find_one({"_id": uid})
        lc_before = (player or {}).get("legs_cleared", 0)
        upd: dict[str, Any] = {"$set": {"name": emp["name"], "department": emp["department"], "updated_at": now,
                                        "last_level": level, "last_leg": leg},
                               "$inc": {"runs": 1}}
        if in_window and (player is None or total > player.get("best_score", 0)):
            upd["$set"].update({"best_score": total, "best_gifts": gifts, "best_stars": stars, "best_at": now})
        elif player is None:
            upd["$set"].update({"best_score": 0, "best_gifts": 0, "best_stars": 0, "best_at": now})
        reached = in_window and body.completed and g == lc_before + 1   # sessions only exist for unlocked legs
        if reached:
            upd["$max"] = {"legs_cleared": g}
        elif player is None:
            upd["$set"]["legs_cleared"] = 0
        await db[PLAYERS].update_one({"_id": uid}, upd, upsert=True)
        player = await db[PLAYERS].find_one({"_id": uid})
        lc = player.get("legs_cleared", 0)
        rank = await _rank_of(db, player)
        return {"accepted": True, "score": res["score"], "gifts": res["gifts"], "stars": res["stars"] + res["orns"],
                "level": level, "leg": leg, "legs": legs_in(level), "completed": body.completed,
                "new_best": new_best, "checkpoint": reached, "level_done": bool(body.completed) and leg == legs_in(level),
                "level_total": level_total, "legs_cleared": lc, "next": _position(lc),
                "unlocked": _levels_cleared(lc) + 1 if lc < TOTAL_LEGS else len(LEVELS),
                "best": _best_out(player), "rank": rank, "flags": verdict.flags, "ranked": in_window}

    @router.get("/leaderboard")
    async def leaderboard(limit: int = Query(50, ge=1, le=200), department: Optional[str] = None,
                          user=Depends(get_current_user), db=Depends(get_db)):
        emp = employee_from_user(user)
        q: dict[str, Any] = {"best_score": {"$gt": 0}}
        if department:
            q["department"] = department
        cur = db[PLAYERS].find(q).sort([("best_score", -1), ("best_at", 1)]).limit(limit)

        def entry(p: dict, rank: int) -> dict:
            lc = p.get("legs_cleared", 0)
            pos = _position(lc)
            return {"rank": rank, "name": p.get("name", "Employee"), "department": p.get("department", ""),
                    "best_score": p["best_score"], "gifts": p.get("best_gifts", 0), "stars": p.get("best_stars", 0),
                    "legs_cleared": lc, "levels_cleared": _levels_cleared(lc),
                    "at_level": pos["level"], "at_leg": pos["leg"], "finished": pos["finished"],
                    "runs": p.get("runs", 0), "is_me": p["_id"] == emp["user_id"]}

        entries = []
        rank = 0
        async for p in cur:
            rank += 1
            entries.append(entry(p, rank))
        mine = await db[PLAYERS].find_one({"_id": emp["user_id"]})
        me_out = None
        if mine and mine.get("best_score", 0) > 0:
            me_out = entry(mine, await _rank_of(db, mine))
            me_out["name"] = emp["name"]
            me_out["department"] = emp["department"]
        total = await db[PLAYERS].count_documents({"best_score": {"$gt": 0}})
        return {"entries": entries, "me": me_out, "total_players": total, "total_legs": TOTAL_LEGS,
                "levels": [r[0] for r in LEVELS], "updated_at": _now().isoformat() + "Z"}

    return router
