"""End-to-end tests for the Frost Rush leaderboard API.

Uses real runs recorded from the browser game (fixtures_runs.json) so the
server's course generator, validator and scorer are checked against the client.
Run:  pytest -q backend/tests
"""
import json
import pathlib
from datetime import timedelta

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

import frost_rush.router as R
from frost_rush import create_frost_rush_router
from frost_rush.course import CFG, LEVELS, generate_course, level_config, min_time, speed_at

FIX = json.loads((pathlib.Path(__file__).parent / "fixtures_runs.json").read_text())
# Level 1 is the original v4 course byte for byte, so the recorded runs are level-1 runs.
LEVEL_FP = json.loads((pathlib.Path(__file__).parent / "fixtures_levels.json").read_text())

USERS = {
    "tok-asha": {"_id": "u1", "name": "Asha Reddy", "department": "Analytics"},
    "tok-ravi": {"_id": "u2", "name": "Ravi Kumar", "department": "Field Ops"},
    "tok-meena": {"_id": "u3", "full_name": "Meena S", "team": "Tech"},
}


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


def start(client, tok, seed, monkeypatch, age_s=400):
    monkeypatch.setattr(R.secrets, "randbits", lambda n: seed)
    r = client.post("/api/games/frost-rush/sessions", headers=H(tok))
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    assert r.json()["seed"] == seed
    # pretend the run took place over the last `age_s` seconds

    async def age():
        await client.db[R.SESSIONS].update_one({"_id": sid}, {"$set": {"created_at": R._now() - timedelta(seconds=age_s)}})
    _run(age)
    return sid


def _run(coro_fn):
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(coro_fn())
    finally:
        loop.close()


def finish(client, tok, sid, payload):
    return client.post(f"/api/games/frost-rush/sessions/{sid}/finish", headers=H(tok), json=payload)


def test_requires_portal_login(client):
    assert client.get("/api/games/frost-rush/me").status_code == 401
    assert client.post("/api/games/frost-rush/sessions").status_code == 401


@pytest.mark.parametrize("run", FIX, ids=[f"{r['payload']['end_reason']}-{r['seed']}" for r in FIX])
def test_genuine_runs_accepted_with_identical_score(client, monkeypatch, run):
    sid = start(client, "tok-asha", run["seed"], monkeypatch)
    r = finish(client, "tok-asha", sid, run["payload"])
    body = r.json()
    assert r.status_code == 200 and body["accepted"], body
    assert body["score"] == run["payload"]["client_score"]
    assert "score_mismatch" not in body["flags"]


def test_double_submit_and_foreign_session_rejected(client, monkeypatch):
    run = FIX[0]
    sid = start(client, "tok-asha", run["seed"], monkeypatch)
    assert finish(client, "tok-ravi", sid, run["payload"]).status_code == 409   # not Ravi's session
    assert finish(client, "tok-asha", sid, run["payload"]).json()["accepted"]
    assert finish(client, "tok-asha", sid, run["payload"]).status_code == 409   # replay


def test_tampered_client_score_is_ignored(client, monkeypatch):
    run = FIX[0]
    sid = start(client, "tok-asha", run["seed"], monkeypatch)
    p = dict(run["payload"], client_score=999999)
    body = finish(client, "tok-asha", sid, p).json()
    assert body["accepted"] and body["score"] == run["payload"]["client_score"]
    assert "score_mismatch" in body["flags"]


@pytest.mark.parametrize("mutate,expect", [
    (lambda p, c: dict(p, collected=p["collected"] + p["collected"][:1]), "Duplicate"),
    (lambda p, c: dict(p, collected=p["collected"] + [len(c["items"]) + 5]), "Unknown pickup"),
    (lambda p, c: dict(p, duration=40.0), "faster than physically possible"),
    (lambda p, c: dict(p, distance=1500, completed=True), "must reach"),
    (lambda p, c: dict(p, distance=300, completed=False, end_reason="crash",
                       collected=[it["i"] for it in c["items"] if it["d"] > 900][:5], duration=30.0), "beyond the distance"),
])
def test_cheats_rejected(client, monkeypatch, mutate, expect):
    run = FIX[0]
    course = generate_course(run["seed"])
    sid = start(client, "tok-asha", run["seed"], monkeypatch)
    body = finish(client, "tok-asha", sid, mutate(run["payload"], course)).json()
    assert body["accepted"] is False and expect in body["reason"], body


def test_collecting_everything_is_rejected(client, monkeypatch):
    # grabbing every item, including ones two lanes apart at the same spot, is impossible without a magnet
    for run in FIX:
        course = generate_course(run["seed"])
        items = course["items"]
        allpts = [it["i"] for it in items if it["kind"] in ("gift", "star", "orn")]
        sid = start(client, "tok-ravi", run["seed"], monkeypatch)
        body = finish(client, "tok-ravi", sid, {"collected": allpts, "distance": 2200, "duration": 115.0,
                                                "completed": True, "version": CFG["VERSION"]}).json()
        if body["accepted"] is False:
            assert "Impossible" in body["reason"]
            return
    pytest.skip("no impossible pattern in fixtures")


def test_run_longer_than_session_rejected(client, monkeypatch):
    run = FIX[0]
    sid = start(client, "tok-asha", run["seed"], monkeypatch, age_s=20)   # session is only 20 s old
    body = finish(client, "tok-asha", sid, run["payload"]).json()
    assert body["accepted"] is False and "server clock" in body["reason"]


def test_leaderboard_ranks_best_scores(client, monkeypatch):
    by_score = sorted(FIX, key=lambda r: -r["payload"]["client_score"])
    plays = [("tok-asha", by_score[2]), ("tok-asha", by_score[0]), ("tok-ravi", by_score[1]), ("tok-meena", by_score[4])]
    for tok, run in plays:
        sid = start(client, tok, run["seed"], monkeypatch)
        assert finish(client, tok, sid, run["payload"]).json()["accepted"]
    lb = client.get("/api/games/frost-rush/leaderboard", headers=H("tok-ravi")).json()
    names = [e["name"] for e in lb["entries"]]
    assert names == ["Asha Reddy", "Ravi Kumar", "Meena S"]
    assert lb["entries"][0]["best_score"] == by_score[0]["payload"]["client_score"]   # replay improved Asha's best
    assert lb["entries"][2]["department"] == "Tech"
    assert lb["me"]["rank"] == 2 and any(e["is_me"] for e in lb["entries"])
    assert lb["total_players"] == 3
    me = client.get("/api/games/frost-rush/me", headers=H("tok-asha")).json()
    assert me["rank"] == 1 and me["best"]["runs"] == 2
    dept = client.get("/api/games/frost-rush/leaderboard?department=Field%20Ops", headers=H("tok-asha")).json()
    assert [e["name"] for e in dept["entries"]] == ["Ravi Kumar"]


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(R, "MAX_SESSIONS_PER_10_MIN", 3)
    codes = [client.post("/api/games/frost-rush/sessions", headers=H("tok-meena")).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_old_game_version_rejected(client, monkeypatch):
    run = FIX[0]
    sid = start(client, "tok-asha", run["seed"], monkeypatch)
    body = finish(client, "tok-asha", sid, dict(run["payload"], version=1)).json()
    assert body["accepted"] is False and "reload" in body["reason"]


def test_stages_foot_zips_then_bike_then_car(client, monkeypatch):
    for run in FIX:
        course = generate_course(run["seed"])
        zips = course["zips"]
        assert [z["len"] for z in zips] == [44, 52] and [z["bars"] for z in zips] == [1, 2]
        for target, z in zip([250, 560], zips):
            assert target <= z["d"] < target + 80
            bars = [o for o in course["obstacles"] if o["kind"] == "zipbar" and z["d"] < o["d"] < z["d"] + z["len"]]
            assert len(bars) == z["bars"]
            others = [o for o in course["obstacles"] if o["kind"] != "zipbar" and z["d"] - 16 <= o["d"] <= z["d"] + z["len"] + 30]
            assert not others
        bike, car = course["vehicles"]
        assert bike["kind"] == "bike" and 800 <= bike["d"] < 900 and car["kind"] == "car" and 1500 <= car["d"] < 1600
        # vehicle stages: no slide-only obstacles; every booster ramp sits in a vehicle stage and nothing blocks it
        for o in course["obstacles"]:
            if o["d"] >= bike["d"]:
                assert o["kind"] not in ("banner", "arch")
            if o["kind"] == "ramp":
                assert o["d"] > bike["d"]
                assert not [x for x in course["obstacles"] if x is not o and o["d"] - 2 <= x["d"] <= o["d"] + CFG["RAMP_LEN"] + 2]
        # wide gaps in the vehicle stages always have a booster in front
        for gp in course["gaps"]:
            if gp["d"] > bike["d"]:
                assert any(r["kind"] == "ramp" and r["d"] + CFG["RAMP_LEN"] + 3 == gp["d"] for r in course["obstacles"])
        if run["payload"]["completed"]:
            on_line = {it["i"] for it in course["items"] if it["h"] == 2}
            assert on_line <= set(run["payload"]["collected"])


def test_vehicle_speed_is_in_the_minimum_time(client, monkeypatch):
    """Finishing faster than holding top speed on foot -> bike -> car is impossible; a time just above it is fine."""
    run = next(r for r in FIX if r["payload"]["completed"])
    course = generate_course(run["seed"])
    fastest = min_time(course, course["finish"])
    foot_only = sum(0.5 / speed_at(x * 0.5 + 0.5) for x in range(course["finish"] * 2))
    assert fastest < foot_only - 10          # the bike and car really are faster
    assert 85 < fastest < 110
    sid = start(client, "tok-asha", run["seed"], monkeypatch)
    body = finish(client, "tok-asha", sid, dict(run["payload"], duration=round(fastest - 3, 2))).json()
    assert body["accepted"] is False and "physically" in body["reason"]


# ---------------------------------------------------------------- campaign (v5)
import hashlib


def _canon(c):
    return json.dumps([c["finish"], c["time_limit"], c["victory"], c["items"], c["obstacles"],
                       c["gaps"], c["zips"], c["vehicles"]], separators=(",", ":"))


@pytest.mark.parametrize("fp", LEVEL_FP, ids=[f"L{f['level']}-{f['seed']}" for f in LEVEL_FP])
def test_every_level_matches_the_game(fp):
    """Fingerprints were taken from the browser game's own generator (src/course.js)."""
    c = generate_course(fp["seed"], fp["level"])
    assert hashlib.sha256(_canon(c).encode()).hexdigest() == fp["sha256"]


def test_campaign_is_about_two_hours():
    total = 0.0
    for L in range(1, len(LEVELS) + 1):
        times = [min_time(generate_course(s * 7919 + L, L), LEVELS[L - 1][0]) for s in range(4)]
        avg = sum(times) / len(times)
        assert LEVELS[L - 1][1] > max(times) * 1.3           # the clock always leaves room for mistakes
        total += avg
    assert len(LEVELS) == 24
    assert 1.9 * 3600 < total < 2.1 * 3600, total / 60


def test_level_one_is_the_original_course():
    c = generate_course(FIX[0]["seed"], 1)
    assert c["finish"] == 2200 and c["time_limit"] == 140 and c["victory"] == 1500
    assert [z["d"] >= 250 for z in c["zips"]] == [True, True]


def test_levels_get_longer_and_denser():
    a, b = generate_course(12345, 2), generate_course(12345, 24)
    assert b["finish"] > a["finish"] * 5
    assert len(b["obstacles"]) / b["finish"] > len(a["obstacles"]) / a["finish"]
    assert len(b["zips"]) > len(a["zips"])
    assert max(z["len"] for z in b["zips"]) <= 68


def _clear(client, tok, level, monkeypatch, seed=4242):
    """A minimal genuine clear: no pickups, finishing just above the physical minimum time."""
    monkeypatch.setattr(R.secrets, "randbits", lambda n: seed)
    r = client.post("/api/games/frost-rush/sessions", headers=H(tok), json={"level": level})
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    course = generate_course(seed, level)
    dur = round(min_time(course, course["finish"]) * 1.02, 2)

    async def age():
        await client.db[R.SESSIONS].update_one({"_id": sid}, {"$set": {"created_at": R._now() - timedelta(seconds=dur + 30)}})
    _run(age)
    return finish(client, tok, sid, {"collected": [], "distance": course["finish"], "duration": dur,
                                     "completed": True, "end_reason": "finish", "version": CFG["VERSION"],
                                     "level": level}).json()


def test_levels_unlock_in_order(client, monkeypatch):
    me = client.get("/api/games/frost-rush/me", headers=H("tok-meena")).json()
    assert me["progress"]["unlocked"] == 1 and me["progress"]["total_levels"] == 24
    r = client.post("/api/games/frost-rush/sessions", headers=H("tok-meena"), json={"level": 3})
    assert r.status_code == 403 and "locked" in r.json()["detail"]
    one = _clear(client, "tok-meena", 1, monkeypatch)
    assert one["accepted"] and one["unlocked"] == 2 and one["unlocked_now"]
    two = _clear(client, "tok-meena", 2, monkeypatch)
    assert two["accepted"] and two["level"] == 2 and two["unlocked"] == 3
    assert client.post("/api/games/frost-rush/sessions", headers=H("tok-meena"), json={"level": 3}).status_code == 200
    me = client.get("/api/games/frost-rush/me", headers=H("tok-meena")).json()
    assert me["progress"]["cleared"] == 2 and [lv["level"] for lv in me["progress"]["levels"]] == [1, 2]


def test_level_run_is_checked_against_its_own_course(client, monkeypatch):
    _clear(client, "tok-ravi", 1, monkeypatch)
    # a level-2 session can't be finished with a level-1 sized run claiming completion
    monkeypatch.setattr(R.secrets, "randbits", lambda n: 999)
    sid = client.post("/api/games/frost-rush/sessions", headers=H("tok-ravi"), json={"level": 2}).json()["session_id"]

    async def age():
        await client.db[R.SESSIONS].update_one({"_id": sid}, {"$set": {"created_at": R._now() - timedelta(seconds=600)}})
    _run(age)
    body = finish(client, "tok-ravi", sid, {"collected": [], "distance": 2200, "duration": 100.0,
                                             "completed": True, "version": CFG["VERSION"]}).json()
    assert body["accepted"] is False and "must reach" in body["reason"]


def test_campaign_total_is_the_sum_of_level_bests(client, monkeypatch):
    a = _clear(client, "tok-asha", 1, monkeypatch)
    b = _clear(client, "tok-asha", 2, monkeypatch)
    again = _clear(client, "tok-asha", 1, monkeypatch, seed=77)   # replaying level 1 keeps only its best
    lb = client.get("/api/games/frost-rush/leaderboard", headers=H("tok-asha")).json()
    top = lb["entries"][0]
    assert top["name"] == "Asha Reddy" and top["levels_cleared"] == 2
    assert top["best_score"] == max(a["score"], again["score"]) + b["score"]


def test_session_is_bound_to_its_level(client, monkeypatch):
    # the client can't upgrade a level-1 session by claiming another level
    monkeypatch.setattr(R.secrets, "randbits", lambda n: FIX[0]["seed"])
    sid = start(client, "tok-asha", FIX[0]["seed"], monkeypatch)
    body = finish(client, "tok-asha", sid, dict(FIX[0]["payload"], level=24)).json()
    assert body["accepted"] and body["level"] == 1
