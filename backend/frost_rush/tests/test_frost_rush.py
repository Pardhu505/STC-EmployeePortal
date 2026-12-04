"""End-to-end tests for the Frost Rush leaderboard API (version 6: 5 levels of checkpoint legs).

fixtures_runs.json and fixtures_levels.json are produced from the GAME's own code
(src/course.js, via tools/fixtures6.mjs), so the server's course generator, validator
and scorer are checked against the browser game.
Run:  cd backend && python -m pytest frost_rush/tests -q
"""
import hashlib
import json
import pathlib
from datetime import timedelta

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

import frost_rush.router as R
from frost_rush import create_frost_rush_router
from frost_rush.course import (CFG, LEVELS, TOTAL_LEGS, generate_course, leg_at, leg_index,
                               level_config, min_time, speed_at)

HERE = pathlib.Path(__file__).parent
FIX = json.loads((HERE / "fixtures_runs.json").read_text())
LEVEL_FP = json.loads((HERE / "fixtures_levels.json").read_text())

USERS = {
    "tok-asha": {"_id": "u1", "name": "Asha Reddy", "department": "Analytics"},
    "tok-ravi": {"_id": "u2", "name": "Ravi Kumar", "department": "Field Ops"},
    "tok-meena": {"_id": "u3", "full_name": "Meena S", "team": "Tech"},
}
API = "/api/games/frost-rush"


@pytest.fixture()
def client(monkeypatch):
    db = AsyncMongoMockClient()["portal_test"]

    async def get_current_user(authorization: str = Header(None)):
        tok = (authorization or "").replace("Bearer ", "")
        if tok not in USERS:
            raise HTTPException(401, "Not authenticated")
        return USERS[tok]

    async def get_db():
        return db

    app = FastAPI()
    app.include_router(create_frost_rush_router(get_current_user, get_db))
    c = TestClient(app)
    c.db = db
    return c


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


def _run(coro_fn):
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(coro_fn())
    finally:
        loop.close()


def unlock(client, tok, g):
    """Test helper: pretend the employee already reached `g` checkpoints."""
    uid = USERS[tok]["_id"]

    async def go():
        await client.db[R.PLAYERS].update_one({"_id": uid}, {"$set": {"legs_cleared": g, "best_score": 0, "best_at": R._now()}},
                                              upsert=True)
    _run(go)


def start(client, tok, seed, monkeypatch, level=1, leg=1, age_s=900):
    monkeypatch.setattr(R.secrets, "randbits", lambda n: seed)
    r = client.post(f"{API}/sessions", headers=H(tok), json={"level": level, "leg": leg})
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    assert r.json()["seed"] == seed and r.json()["leg"] == leg

    async def age():   # pretend the run took place over the last `age_s` seconds
        await client.db[R.SESSIONS].update_one({"_id": sid}, {"$set": {"created_at": R._now() - timedelta(seconds=age_s)}})
    _run(age)
    return sid


def finish(client, tok, sid, payload):
    return client.post(f"{API}/sessions/{sid}/finish", headers=H(tok), json=payload)


def start_fix(client, tok, run, monkeypatch):
    unlock(client, tok, leg_index(run["level"], run["leg"]) - 1)
    return start(client, tok, run["seed"], monkeypatch, run["level"], run["leg"])


def clear(client, tok, level, leg, monkeypatch, seed=4242, completed=True, frac=1.0):
    """A minimal genuine leg: no pickups, just above the physical minimum time."""
    course = generate_course(seed, level, leg)
    dist = course["finish"] if completed else int(course["finish"] * frac)
    dur = round(min_time(course, dist) * 1.02, 2)
    sid = start(client, tok, seed, monkeypatch, level, leg, age_s=dur + 30)
    return finish(client, tok, sid, {"collected": [], "distance": dist, "duration": dur, "completed": completed,
                                     "end_reason": "finish" if completed else "crash", "version": CFG["VERSION"],
                                     "level": level, "leg": leg}).json()


# ---------------------------------------------------------------- basics
def test_requires_portal_login(client):
    assert client.get(f"{API}/me").status_code == 401
    assert client.post(f"{API}/sessions").status_code == 401


@pytest.mark.parametrize("run", FIX, ids=[f"L{r['level']}-{r['leg']}-{r['payload']['end_reason']}" for r in FIX])
def test_genuine_runs_accepted_with_identical_score(client, monkeypatch, run):
    sid = start_fix(client, "tok-asha", run, monkeypatch)
    body = finish(client, "tok-asha", sid, run["payload"]).json()
    assert body["accepted"], body
    assert body["score"] == run["payload"]["client_score"]          # Python scorer == the game's scorer
    assert "score_mismatch" not in body["flags"]
    assert body["level"] == run["level"] and body["leg"] == run["leg"]


def test_double_submit_and_foreign_session_rejected(client, monkeypatch):
    run = FIX[0]
    sid = start_fix(client, "tok-asha", run, monkeypatch)
    assert finish(client, "tok-ravi", sid, run["payload"]).status_code == 409   # not Ravi's session
    assert finish(client, "tok-asha", sid, run["payload"]).json()["accepted"]
    assert finish(client, "tok-asha", sid, run["payload"]).status_code == 409   # replay


def test_tampered_client_score_is_ignored(client, monkeypatch):
    run = FIX[0]
    sid = start_fix(client, "tok-asha", run, monkeypatch)
    body = finish(client, "tok-asha", sid, dict(run["payload"], client_score=999999)).json()
    assert body["accepted"] and body["score"] == run["payload"]["client_score"]
    assert "score_mismatch" in body["flags"]


@pytest.mark.parametrize("mutate,expect", [
    (lambda p, c: dict(p, collected=p["collected"] + p["collected"][:1]), "Duplicate"),
    (lambda p, c: dict(p, collected=p["collected"] + [len(c["items"]) + 5]), "Unknown pickup"),
    (lambda p, c: dict(p, duration=120.0), "faster than physically possible"),
    (lambda p, c: dict(p, distance=c["finish"] - 500, completed=True), "must reach"),
    (lambda p, c: dict(p, distance=300, completed=False, end_reason="crash",
                       collected=[it["i"] for it in c["items"] if it["d"] > 900][:5], duration=30.0), "beyond the distance"),
])
def test_cheats_rejected(client, monkeypatch, mutate, expect):
    run = FIX[0]
    course = generate_course(run["seed"], run["level"], run["leg"])
    sid = start_fix(client, "tok-asha", run, monkeypatch)
    body = finish(client, "tok-asha", sid, mutate(run["payload"], course)).json()
    assert body["accepted"] is False and expect in body["reason"], body


def test_collecting_everything_is_rejected(client, monkeypatch):
    run = next(r for r in FIX if r["payload"]["completed"])
    course = generate_course(run["seed"], run["level"], run["leg"])
    sid = start_fix(client, "tok-asha", run, monkeypatch)
    body = finish(client, "tok-asha", sid, dict(run["payload"], collected=[it["i"] for it in course["items"]])).json()
    assert body["accepted"] is False and "Impossible" in body["reason"]


def test_run_longer_than_session_rejected(client, monkeypatch):
    run = FIX[0]
    unlock(client, "tok-asha", 0)
    sid = start(client, "tok-asha", run["seed"], monkeypatch, run["level"], run["leg"], age_s=60)
    body = finish(client, "tok-asha", sid, run["payload"]).json()
    assert body["accepted"] is False and "server clock" in body["reason"]


def test_rate_limit(client, monkeypatch):
    for _ in range(R.MAX_SESSIONS_PER_10_MIN):
        assert client.post(f"{API}/sessions", headers=H("tok-ravi")).status_code == 200
    assert client.post(f"{API}/sessions", headers=H("tok-ravi")).status_code == 429


def test_old_game_version_rejected(client, monkeypatch):
    run = FIX[0]
    sid = start_fix(client, "tok-asha", run, monkeypatch)
    body = finish(client, "tok-asha", sid, dict(run["payload"], version=5)).json()
    assert body["accepted"] is False and "reload" in body["reason"]


def test_sessions_from_the_old_version_are_refused(client, monkeypatch):
    run = FIX[0]
    sid = start_fix(client, "tok-asha", run, monkeypatch)

    async def old():
        await client.db[R.SESSIONS].update_one({"_id": sid}, {"$set": {"version": 5}})
    _run(old)
    body = finish(client, "tok-asha", sid, run["payload"]).json()
    assert body["accepted"] is False and "reload" in body["reason"]


# ---------------------------------------------------------------- the game's courses
def _canon(c):
    return json.dumps([c["finish"], c["time_limit"], c["victory"], c["items"], c["obstacles"],
                       c["gaps"], c["zips"], c["vehicles"]], separators=(",", ":"))


@pytest.mark.parametrize("fp", LEVEL_FP, ids=[f"L{f['level']}-{f['leg']}-{f['seed']}" for f in LEVEL_FP])
def test_every_checkpoint_leg_matches_the_game(fp):
    """Fingerprints were taken from the browser game's own generator (src/course.js)."""
    c = generate_course(fp["seed"], fp["level"], fp["leg"])
    assert hashlib.sha256(_canon(c).encode()).hexdigest() == fp["sha256"]


def test_every_level_takes_45_to_60_minutes():
    total = 0.0
    for L in range(1, len(LEVELS) + 1):
        legs = LEVELS[L - 1][0]
        level_s = 0.0
        for j in range(1, legs + 1):
            c = generate_course(1000 + 17 * L + j, L, j)
            t = min_time(c, c["finish"])          # the fastest it can physically be run
            assert c["time_limit"] > t * 1.35     # the moon always leaves room for mistakes
            level_s += t
        assert 45 * 60 <= level_s <= 61 * 60, (L, level_s / 60)
        total += level_s
    assert len(LEVELS) == 5 and TOTAL_LEGS == 52
    assert 4.2 * 3600 < total < 4.6 * 3600, total / 60


def test_levels_get_faster_busier_and_harder():
    def stats(L):
        movers = obs = dist = 0
        for j in (1, LEVELS[L - 1][0]):
            for s in range(3):
                c = generate_course(7 + s * 101 + L, L, j)
                movers += sum(o["kind"] in ("sled", "snowball", "cart") for o in c["obstacles"])
                obs += len(c["obstacles"])
                dist += c["finish"]
        return movers / dist * 1000, obs / dist * 1000
    prev_m, prev_o = stats(1)
    for L in range(2, 6):
        m, o = stats(L)
        assert m > prev_m and o > prev_o, L
        assert level_config(L)["spd"] > level_config(L - 1)["spd"]
        prev_m, prev_o = m, o
    # difficulty also climbs checkpoint by checkpoint inside a level
    assert level_config(3, 10)["base"] > level_config(3, 1)["base"]


def test_moving_obstacles():
    kinds = {L: set() for L in range(1, 6)}
    for L in range(1, 6):
        for s in range(4):
            c = generate_course(s * 33 + L, L, 2)
            for o in c["obstacles"]:
                if o["kind"] in ("sled", "snowball", "cart"):
                    kinds[L].add(o["kind"])
                    assert 0 <= o["lane"] <= 2
                    if o["kind"] == "sled":
                        assert o["dir"] in (0, 1)
                    if o["kind"] == "cart":
                        assert o["to"] != o["lane"] and abs(o["to"] - o["lane"]) == 1
                    if o["kind"] == "snowball":
                        # a clear run-up: nothing else in the 40 m where the snowball meets the runner
                        near = [x for x in c["obstacles"] if x is not o and x["kind"] != "snowball"
                                and o["d"] - 44 <= x["d"] < o["d"] - 4]
                        assert not near, (o, near)
    assert kinds[1] == {"sled", "snowball"}               # carts arrive in level 2
    assert all(kinds[L] == {"sled", "snowball", "cart"} for L in range(2, 6))
    # from level 3, two snowballs can come at once, but one lane is always free
    doubles = 0
    for s in range(20):
        c = generate_course(s, 5, 6)
        byd = {}
        for o in c["obstacles"]:
            if o["kind"] == "snowball":
                byd.setdefault(o["d"], []).append(o["lane"])
        for lanes in byd.values():
            assert len(set(lanes)) == len(lanes) <= 2
            doubles += len(lanes) == 2
    assert doubles > 0


def test_stages_on_every_leg_foot_then_bike_then_car():
    for L, j in [(1, 1), (3, 5), (5, 12)]:
        c = generate_course(99, L, j)
        bike, car = c["vehicles"]
        F = c["finish"]
        assert bike["kind"] == "bike" and car["kind"] == "car" and bike["d"] < car["d"] < F
        assert len(c["zips"]) >= 2 and all(z["d"] < bike["d"] for z in c["zips"])
        for o in c["obstacles"]:
            if o["d"] >= bike["d"]:
                assert o["kind"] not in ("banner", "arch")
            if o["kind"] == "ramp":
                assert o["d"] > bike["d"]


def test_vehicle_and_level_speed_are_in_the_minimum_time():
    c1, c5 = generate_course(5, 1, 1), generate_course(5, 5, 1)
    fastest = min_time(c1, c1["finish"])
    foot_only = sum(0.5 / speed_at(x * 0.5 + 0.5) for x in range(c1["finish"] * 2))
    assert fastest < foot_only - 30               # the bike and car really are faster
    # level 5 runs 16% faster: the same distance must be allowed to take less time
    assert min_time(c5, 5000) < min_time(c1, 5000) * 0.9


def test_leg_numbering_round_trips():
    for g in range(1, TOTAL_LEGS + 1):
        L, j = leg_at(g)
        assert leg_index(L, j) == g


# ---------------------------------------------------------------- checkpoints + campaign
def test_checkpoints_unlock_in_order_and_survive_a_failed_run(client, monkeypatch):
    me = client.get(f"{API}/me", headers=H("tok-meena")).json()
    assert me["progress"]["next"] == {"level": 1, "leg": 1, "finished": False}
    assert me["progress"]["total_legs"] == TOTAL_LEGS and me["employee"]["name"] == "Meena S"
    r = client.post(f"{API}/sessions", headers=H("tok-meena"), json={"level": 1, "leg": 2})
    assert r.status_code == 403 and "checkpoint 1" in r.json()["detail"]
    one = clear(client, "tok-meena", 1, 1, monkeypatch)
    assert one["accepted"] and one["checkpoint"] and one["next"] == {"level": 1, "leg": 2, "finished": False}
    # losing all lives on leg 2 keeps checkpoint 1
    lost = clear(client, "tok-meena", 1, 2, monkeypatch, completed=False, frac=0.4)
    assert lost["accepted"] and not lost["checkpoint"] and lost["legs_cleared"] == 1
    assert client.post(f"{API}/sessions", headers=H("tok-meena"), json={"level": 1, "leg": 3}).status_code == 403
    two = clear(client, "tok-meena", 1, 2, monkeypatch, seed=7)
    assert two["checkpoint"] and two["legs_cleared"] == 2 and two["next"]["leg"] == 3
    me = client.get(f"{API}/me", headers=H("tok-meena")).json()
    lv1 = me["progress"]["levels"][0]
    assert lv1["cleared"] == 2 and lv1["legs"] == 9 and not lv1["completed"]
    assert lv1["best_score"] == one["score"] + max(lost["score"], two["score"])
    # level 2 stays locked until all 9 checkpoints of level 1 are reached
    assert client.post(f"{API}/sessions", headers=H("tok-meena"), json={"level": 2, "leg": 1}).status_code == 403


def test_finishing_the_last_checkpoint_unlocks_the_next_level(client, monkeypatch):
    unlock(client, "tok-ravi", 8)
    last = clear(client, "tok-ravi", 1, 9, monkeypatch)
    assert last["accepted"] and last["level_done"] and last["checkpoint"]
    assert last["unlocked"] == 2 and last["next"] == {"level": 2, "leg": 1, "finished": False}
    assert last["best"]["levels_cleared"] == 1
    assert client.post(f"{API}/sessions", headers=H("tok-ravi"), json={"level": 2, "leg": 1}).status_code == 200
    # replaying an earlier checkpoint is always allowed and only improves its best
    assert client.post(f"{API}/sessions", headers=H("tok-ravi"), json={"level": 1, "leg": 3}).status_code == 200


def test_invalid_level_or_leg(client):
    assert client.post(f"{API}/sessions", headers=H("tok-asha"), json={"level": 6, "leg": 1}).status_code == 400
    assert client.post(f"{API}/sessions", headers=H("tok-asha"), json={"level": 1, "leg": 10}).status_code == 400


def test_campaign_total_is_the_sum_of_checkpoint_bests(client, monkeypatch):
    a = clear(client, "tok-asha", 1, 1, monkeypatch)
    b = clear(client, "tok-asha", 1, 2, monkeypatch)
    again = clear(client, "tok-asha", 1, 1, monkeypatch, seed=77)      # replay keeps only the best
    lb = client.get(f"{API}/leaderboard", headers=H("tok-asha")).json()
    top = lb["entries"][0]
    assert top["name"] == "Asha Reddy" and top["legs_cleared"] == 2
    assert top["at_level"] == 1 and top["at_leg"] == 3
    assert top["best_score"] == max(a["score"], again["score"]) + b["score"]


def test_everyone_who_ran_is_on_the_leaderboard(client, monkeypatch):
    clear(client, "tok-asha", 1, 1, monkeypatch)
    clear(client, "tok-ravi", 1, 1, monkeypatch, completed=False, frac=0.3)   # crashed early, still listed
    clear(client, "tok-meena", 1, 1, monkeypatch, completed=False, frac=0.6)
    lb = client.get(f"{API}/leaderboard", headers=H("tok-ravi")).json()
    names = [e["name"] for e in lb["entries"]]
    assert names == ["Asha Reddy", "Meena S", "Ravi Kumar"] and lb["total_players"] == 3
    assert [e["rank"] for e in lb["entries"]] == [1, 2, 3]
    me = next(e for e in lb["entries"] if e["is_me"])
    assert me["name"] == "Ravi Kumar" and me["legs_cleared"] == 0 and me["at_leg"] == 1
    assert lb["me"]["rank"] == 3


def test_session_is_bound_to_its_leg(client, monkeypatch):
    # the client can't move a leg-1 session to another level or leg by claiming it
    run = FIX[0]
    sid = start_fix(client, "tok-asha", run, monkeypatch)
    body = finish(client, "tok-asha", sid, dict(run["payload"], level=5, leg=12)).json()
    assert body["accepted"] and body["level"] == run["level"] and body["leg"] == run["leg"]
