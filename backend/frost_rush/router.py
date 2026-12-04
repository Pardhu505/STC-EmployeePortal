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

from .course import CFG, LEVELS, generate_course
from .validation import validate_run

SESSIONS = "frost_rush_sessions"
RUNS = "frost_rush_runs"
BEST = "frost_rush_best"            # one row per employee: campaign total + progress
LEVEL_BEST = "frost_rush_level_best"  # one row per employee per level

# Levels run up to ~8.5 minutes, plus pauses and respawns: give each run room.
SESSION_TTL = timedelta(minutes=90)
MAX_SESSIONS_PER_10_MIN = 40


def _now() -> datetime:
    # naive UTC, matching what Motor returns by default
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_env_date(name: str) -> Optional[datetime]:
    v = os.getenv(name)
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
    collected: list[int] = Field(default_factory=list, max_length=1000)
    distance: float
    duration: float
    completed: bool
    client_score: Optional[int] = None
    end_reason: Optional[str] = Field(default=None, max_length=16)
    version: Optional[int] = None
    level: Optional[int] = None          # informational: the server uses the session's level


class SessionIn(BaseModel):
    level: int = 1


async def ensure_indexes(db) -> None:
    await db[SESSIONS].create_index([("user_id", 1), ("created_at", -1)])
    await db[SESSIONS].create_index("expires_at", expireAfterSeconds=24 * 3600)
    await db[RUNS].create_index([("user_id", 1), ("created_at", -1)])
    await db[BEST].create_index([("best_score", -1), ("best_at", 1)])
    await db[BEST].create_index([("department", 1), ("best_score", -1)])
    await db[LEVEL_BEST].create_index([("user_id", 1), ("level", 1)])


async def _rank_of(db, best: dict) -> int:
    higher = await db[BEST].count_documents({"best_score": {"$gt": best["best_score"]}})
    tied_earlier = await db[BEST].count_documents({"best_score": best["best_score"], "best_at": {"$lt": best["best_at"]}})
    return higher + tied_earlier + 1


def _best_out(b: Optional[dict]) -> Optional[dict]:
    if not b:
        return None
    return {"score": b.get("best_score", 0), "gifts": b.get("best_gifts", 0), "stars": b.get("best_stars", 0),
            "completed": b.get("best_completed", False), "runs": b.get("runs", 0),
            "levels_cleared": b.get("cleared", 0)}


def _unlocked(best: Optional[dict]) -> int:
    """Highest level the employee may play: one past the last level cleared."""
    return min(len(LEVELS), (best or {}).get("cleared", 0) + 1)


async def _progress(db, user_id: str, best: Optional[dict]) -> dict:
    levels = []
    async for lb in db[LEVEL_BEST].find({"user_id": user_id}).sort("level", 1):
        levels.append({"level": lb["level"], "best_score": lb.get("best_score", 0),
                       "gifts": lb.get("best_gifts", 0), "completed": lb.get("completed", False)})
    return {"cleared": (best or {}).get("cleared", 0), "unlocked": _unlocked(best),
            "total_levels": len(LEVELS), "levels": levels}


def create_frost_rush_router(get_current_user: Callable, get_db: Callable,
                             prefix: str = "/api/games/frost-rush") -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["games: frost-rush"])

    @router.get("/me")
    async def me(user=Depends(get_current_user), db=Depends(get_db)):
        emp = employee_from_user(user)
        best = await db[BEST].find_one({"_id": emp["user_id"]})
        rank = await _rank_of(db, best) if best and best.get("best_score", 0) > 0 else None
        return {"employee": {"name": emp["name"], "department": emp["department"]},
                "best": _best_out(best), "rank": rank,
                "progress": await _progress(db, emp["user_id"], best),
                "config": {"version": CFG["VERSION"], "levels": len(LEVELS)}}

    @router.post("/sessions")
    async def new_session(body: Optional[SessionIn] = None, user=Depends(get_current_user), db=Depends(get_db)):
        emp = employee_from_user(user)
        level = (body.level if body else 1)
        if not 1 <= level <= len(LEVELS):
            raise HTTPException(400, f"There are {len(LEVELS)} levels")
        best = await db[BEST].find_one({"_id": emp["user_id"]})
        if level > _unlocked(best):
            raise HTTPException(403, f"Level {level} is locked: clear level {level - 1} first")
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
            "level": level, "created_at": now, "expires_at": now + SESSION_TTL, "status": "open",
        })
        return {"session_id": sid, "seed": seed, "version": CFG["VERSION"], "level": level,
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

        level = sess.get("level", 1)
        course = generate_course(sess["seed"], level)
        elapsed = (now - sess["created_at"]).total_seconds()
        verdict = validate_run(course, body.model_dump(), elapsed)

        run_doc = {
            "session_id": session_id, "user_id": emp["user_id"], "name": emp["name"], "department": emp["department"],
            "level": level,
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
        lvl_id = f"{uid}:{level}"
        lvl = await db[LEVEL_BEST].find_one({"_id": lvl_id})
        new_best = in_window and (lvl is None or res["score"] > lvl.get("best_score", 0))
        if new_best:
            await db[LEVEL_BEST].update_one({"_id": lvl_id}, {"$set": {
                "user_id": uid, "level": level, "best_score": res["score"], "best_gifts": res["gifts"],
                "best_stars": res["stars"] + res["orns"], "best_at": now,
                "completed": bool(body.completed) or bool(lvl and lvl.get("completed"))}}, upsert=True)
        elif in_window and body.completed and lvl and not lvl.get("completed"):
            await db[LEVEL_BEST].update_one({"_id": lvl_id}, {"$set": {"completed": True}})

        # campaign total = best score on every level played
        total = gifts = stars = 0
        async for lb in db[LEVEL_BEST].find({"user_id": uid}):
            total += lb.get("best_score", 0); gifts += lb.get("best_gifts", 0); stars += lb.get("best_stars", 0)

        best = await db[BEST].find_one({"_id": uid})
        upd: dict[str, Any] = {"$set": {"name": emp["name"], "department": emp["department"], "updated_at": now},
                               "$inc": {"runs": 1}}
        if in_window and (best is None or total > best.get("best_score", 0)):
            upd["$set"].update({"best_score": total, "best_gifts": gifts, "best_stars": stars, "best_at": now})
        elif best is None:
            upd["$set"].update({"best_score": 0, "best_gifts": 0, "best_stars": 0, "best_at": now})
        unlocked_now = False
        if in_window and body.completed and level == (best or {}).get("cleared", 0) + 1:
            upd["$max"] = {"cleared": level}          # sessions only exist for unlocked levels
            unlocked_now = level < len(LEVELS)
        await db[BEST].update_one({"_id": uid}, upd, upsert=True)
        best = await db[BEST].find_one({"_id": uid})
        rank = await _rank_of(db, best)
        return {"accepted": True, "score": res["score"], "gifts": res["gifts"], "stars": res["stars"] + res["orns"],
                "level": level, "completed": body.completed, "new_best": new_best,
                "unlocked": _unlocked(best), "unlocked_now": unlocked_now,
                "best": _best_out(best), "rank": rank, "flags": verdict.flags, "ranked": in_window}

    @router.get("/leaderboard")
    async def leaderboard(limit: int = Query(50, ge=1, le=200), department: Optional[str] = None,
                          user=Depends(get_current_user), db=Depends(get_db)):
        emp = employee_from_user(user)
        q: dict[str, Any] = {"best_score": {"$gt": 0}}
        if department:
            q["department"] = department
        cur = db[BEST].find(q).sort([("best_score", -1), ("best_at", 1)]).limit(limit)
        entries = []
        rank = 0
        async for b in cur:
            rank += 1
            entries.append({"rank": rank, "name": b.get("name", "Employee"), "department": b.get("department", ""),
                            "best_score": b["best_score"], "gifts": b.get("best_gifts", 0),
                            "stars": b.get("best_stars", 0), "completed": b.get("best_completed", False),
                            "levels_cleared": b.get("cleared", 0), "is_me": b["_id"] == emp["user_id"]})
        mine = await db[BEST].find_one({"_id": emp["user_id"]})
        me_out = None
        if mine and mine.get("best_score", 0) > 0:
            me_out = {"rank": await _rank_of(db, mine), "name": emp["name"], "department": emp["department"],
                      "best_score": mine["best_score"], "gifts": mine.get("best_gifts", 0),
                      "levels_cleared": mine.get("cleared", 0)}
        total = await db[BEST].count_documents({"best_score": {"$gt": 0}})
        return {"entries": entries, "me": me_out, "total_players": total, "updated_at": _now().isoformat() + "Z"}

    return router
