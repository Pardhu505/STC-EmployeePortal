"""Christmas Frost Rush — deterministic course + scoring (server copy).

Line-for-line port of src/course.js in the game. Both sides must produce the
same course from the same seed and the same score from the same pickups.
If you change one, change the other and bump VERSION.
"""
from __future__ import annotations

import math
from typing import Any

CFG = {
    "VERSION": 6,
    "FINISH": 2200,
    "TIME_LIMIT": 140,
    "V0": 14,
    "K": 0.006,
    "VMAX": 28,
    "PU_LEN": 320,
    "COMBO_GAP": 12,
    "PTS": {"gift": 50, "star": 100, "orn": 250},
    "VICTORY_BONUS": 1500,
    "TIME_BONUS_PER_S": 20,
    "ZIPS": [250, 560],
    "ZIP_LEN0": 44,
    "ZIP_LEN_STEP": 8,
    "VEHICLES": [{"kind": "bike", "at": 800, "mult": 1.22}, {"kind": "car", "at": 1500, "mult": 1.38}],
    "VCAP": 36,
    "RAMP_LEN": 7,
}

# Five levels of 45 to 60 minutes, each a chain of ~5-minute checkpoint legs.
# Each row: [legs, leg metres, leg time limit s, speed %, difficulty at the first leg %, at the last leg %,
#            moving obstacles (tenths), checkpoint bonus].
# Mirrors LEVELS in src/course.js exactly (integers only, so both sides agree bit for bit).
LEVELS = [
    [9, 8660, 425, 100, 0, 35, 10, 1500],     # 1 Snowy Rooftops   ~45 min
    [10, 8850, 420, 104, 15, 50, 15, 2000],   # 2 Frozen Market    ~50 min
    [10, 9850, 445, 108, 30, 65, 20, 2500],   # 3 Ice Factory      ~52 min
    [11, 10000, 435, 112, 45, 80, 25, 3000],  # 4 Blizzard Heights ~56 min
    [12, 10210, 425, 116, 60, 95, 30, 3500],  # 5 Christmas Eve    ~60 min
]
LEVEL_NAMES = ["Snowy Rooftops", "Frozen Market", "Ice Factory", "Blizzard Heights", "Christmas Eve"]


def _int(x: Any, default: int = 1) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def level_config(level: int, leg: int = 1) -> dict[str, Any]:
    n = max(1, min(len(LEVELS), _int(level)))
    legs, finish, time_limit, spd_pct, d0, d1, mv, bonus = LEVELS[n - 1]
    j = max(1, min(legs, _int(leg)))
    base_pct = d0 + ((d1 - d0) * (j - 1)) // (legs - 1)
    top_pct = min(95, base_pct + 30)
    bike_at = (finish * 4) // 11
    car_at = (finish * 15) // 22
    nz = max(2, min(8, bike_at // 400))
    step = max(310, (bike_at - 490) // (nz - 1))
    zips = [250 + k * step for k in range(nz)]
    return {"level": n, "leg": j, "legs": legs, "finish": finish, "time_limit": time_limit,
            "spd": spd_pct / 100, "base": base_pct / 100, "top": top_pct / 100, "movers": mv / 10,
            "victory": bonus + 100 * (j - 1), "zips": zips,
            "vehicles": [{"kind": "bike", "at": bike_at, "mult": 1.22},
                         {"kind": "car", "at": car_at, "mult": 1.38}]}


def legs_in(level: int) -> int:
    return LEVELS[level - 1][0]


def leg_index(level: int, leg: int) -> int:
    """Checkpoints are numbered across the whole campaign: level 1 leg 1 is 1."""
    return sum(LEVELS[k][0] for k in range(level - 1)) + leg


def leg_at(g: int) -> tuple[int, int]:
    left = g
    for k, row in enumerate(LEVELS):
        if left <= row[0]:
            return k + 1, max(1, left)
        left -= row[0]
    return len(LEVELS), LEVELS[-1][0]


TOTAL_LEGS = sum(row[0] for row in LEVELS)


LANE_BLOCK = ["snowman", "chimney", "tower"]
LOW = ["crate", "deco"]
PU_KINDS = ["shield", "magnet", "x2"]

_M = 0xFFFFFFFF


def speed_at(d: float) -> float:
    return min(CFG["VMAX"], CFG["V0"] + CFG["K"] * d)


def top_speed(course: dict, d: float) -> float:
    mult = 1
    for v in course.get("vehicles", []):
        if d >= v["d"]:
            mult = v["mult"]
    s = course.get("spd") or 1          # later levels run faster
    return min(CFG["VCAP"] * s, speed_at(d) * mult * s)


def min_time(course: dict, d: float) -> float:
    """Fastest possible time to cover d metres: holding run the whole way at top speed (vehicles included)."""
    t = 0.0
    x = 0.0
    step = 0.5
    while x < d:
        seg = min(step, d - x)
        t += seg / top_speed(course, x + seg)   # speed at the end of the segment: never slower than reality
        x += seg
    return t


def _imul(a: int, b: int) -> int:
    return ((a & _M) * (b & _M)) & _M


def mulberry32(seed: int):
    state = [seed & _M]

    def rnd() -> float:
        a = (state[0] + 0x6D2B79F5) & _M
        state[0] = a
        t = _imul(a ^ (a >> 15), 1 | a)
        t = (((t + _imul(t ^ (t >> 7), 61 | t)) & _M) ^ t) & _M
        return ((t ^ (t >> 14)) & _M) / 4294967296

    return rnd


def generate_course(seed: int, level: int = 1, leg: int = 1) -> dict[str, Any]:
    L = level_config(level, leg)
    S = L["spd"]
    r = mulberry32(seed)

    def ri(n: int) -> int:
        return math.floor(r() * n)

    F = L["finish"]
    items: list[dict] = []
    obstacles: list[dict] = []
    gaps: list[dict] = []

    def add_item(kind, lane, d, h):
        items.append({"i": len(items), "kind": kind, "lane": lane, "d": d, "h": h})

    def add_obs(kind, lane, d):
        obstacles.append({"kind": kind, "lane": lane, "d": d})

    d = 70
    last_pu = 0
    last_gap = 0
    zips = []
    zi = 0
    vehicles = []
    vi = 0
    mult = 1

    while d < F - 90:
        if zi < len(L["zips"]) and d >= L["zips"][zi]:
            zlen = CFG["ZIP_LEN0"] + min(zi, 3) * CFG["ZIP_LEN_STEP"]
            bars = min(zi, 2) + 1
            zips.append({"d": d, "len": zlen, "bars": bars})
            bar_d = []
            for j in range(bars):
                bd = d + math.floor((zlen * (j + 1)) / (bars + 1))
                bar_d.append(bd)
                add_obs("zipbar", 1, bd)
            k = 0
            gd = d + 4
            while gd <= d + zlen - 3:
                near = any(abs(b - gd) < 3 for b in bar_d)
                if not near:
                    add_item("star" if k % 4 == 3 else "gift", 1, gd, 2)
                    k += 1
                gd += 6
            d += zlen + 34
            last_gap = d
            zi += 1
            continue
        if vi < len(L["vehicles"]) and d >= L["vehicles"][vi]["at"]:
            V = L["vehicles"][vi]
            for k in range(4):
                add_item("gift", 1, d + 2 + k * 3, 0)
            vehicles.append({"kind": V["kind"], "d": d + 16, "mult": V["mult"]})
            mult = V["mult"]
            d += 52
            last_gap = d
            vi += 1
            continue
        diff = L["base"] + (L["top"] - L["base"]) * d / F
        veh = mult > 1
        v = min(CFG["VCAP"] * S, speed_at(d) * mult * S)

        if d - last_pu > 260 and r() < 0.35:
            add_item(PU_KINDS[ri(3)], ri(3), d, 0)
            last_pu = d
            d += 14
        if r() < 0.07:
            add_item("orn", ri(3), d, 1)
            d += 6

        w = [
            3 - 1.5 * diff,
            3,
            2 + 2 * diff if diff > 0.12 else 0,
            1.2 + diff if d - last_gap > 100 else 0,
            1.2,
            0 if veh else 1.2,
            0.8,
            3 * diff if diff > 0.35 else 0,
            1.6 if veh else 0,
            L["movers"] * (0.5 + diff),
        ]
        total = 0
        for k in range(len(w)):
            total += w[k]
        pick = r() * total
        p = 0
        while p < len(w) - 1:
            if pick < w[p]:
                break
            pick -= w[p]
            p += 1

        length = 0
        if p == 0:
            lane = ri(3)
            n = 5 + ri(4)
            for k in range(n):
                add_item("gift", lane, d + k * 4, 0)
            if r() < 0.3:
                add_item("star", lane, d + n * 4, 0)
            length = n * 4
        elif p == 1:
            lane = ri(3)
            cat = ri(3)
            if cat == 0:
                add_obs(LANE_BLOCK[ri(3)], lane, d)
            elif cat == 1:
                add_obs(LOW[ri(2)], lane, d)
                add_item("gift", lane, d - 3, 1)
                add_item("star", lane, d, 1)
                add_item("gift", lane, d + 3, 1)
            elif veh:
                add_obs(LOW[ri(2)], lane, d)
                add_item("gift", lane, d, 1)
            else:
                add_obs("arch", lane, d)
                add_item("gift", lane, d, 0)
            other = (lane + 1 + ri(2)) % 3
            for k in range(4):
                add_item("gift", other, d - 6 + k * 4, 0)
            length = 8
        elif p == 2:
            free = ri(3)
            for ln in range(3):
                if ln != free:
                    add_obs(LANE_BLOCK[ri(3)], ln, d)
            for k in range(4):
                add_item("gift", free, d - 6 + k * 4, 0)
            length = 8
        elif p == 3 and veh:
            gl = max(12, min(20, math.floor(v * 0.55)))
            add_obs("ramp", -1, d)
            g0 = d + CFG["RAMP_LEN"] + 3
            gaps.append({"d": g0, "len": gl})
            lane = ri(3)
            mid = g0 + math.floor(gl / 2)
            add_item("gift", lane, mid - 4, 3)
            add_item("star", lane, mid, 3)
            add_item("gift", lane, mid + 4, 3)
            last_gap = g0 + gl
            length = CFG["RAMP_LEN"] + 3 + gl
        elif p == 3:
            gl = max(5, min(10, math.floor(v * 0.36)))
            gaps.append({"d": d, "len": gl})
            add_item("star", ri(3), d + math.floor(gl / 2), 1)
            last_gap = d + gl
            length = gl
        elif p == 8:
            add_obs("ramp", -1, d)
            lane = ri(3)
            a0 = d + CFG["RAMP_LEN"] + 5
            for k in range(3):
                add_item("gift", lane, a0 + k * 4, 3)
            add_item("star", lane, a0 + 12, 3)
            length = CFG["RAMP_LEN"] + 18
        elif p == 4:
            add_obs("tree" if r() < 0.5 else "crates", -1, d)
            lane = ri(3)
            add_item("gift", lane, d - 3, 1)
            add_item("gift", lane, d, 1)
            add_item("gift", lane, d + 3, 1)
            length = 6
        elif p == 5:
            add_obs("banner", -1, d)
            lane = ri(3)
            for k in range(3):
                add_item("gift", lane, d - 4 + k * 4, 0)
            length = 6
        elif p == 6:
            lane = ri(3)
            add_obs("ice", lane, d)
            if r() < 0.5 + diff * 0.4:
                add_obs("ice", (lane + 1 + ri(2)) % 3, d + 2)
            length = 8
        elif p == 9:
            mk = ri(3 if L["level"] >= 2 else 2)
            if mk == 0:
                lane = ri(3)
                obstacles.append({"kind": "sled", "lane": lane, "d": d, "dir": ri(2)})
                add_item("star", lane, d + 12, 0)
                length = 14
            elif mk == 1:
                d += 48
                lane = ri(3)
                add_obs("snowball", lane, d)
                free = (lane + 1 + ri(2)) % 3
                if L["level"] >= 3 and r() < 0.1 * L["level"]:
                    add_obs("snowball", free, d)
                    free = 3 - lane - free
                for k in range(4):
                    add_item("gift", free, d - 34 + k * 4, 0)
                length = 6
            else:
                lane = ri(3)
                to = ri(2) * 2 if lane == 1 else 1
                obstacles.append({"kind": "cart", "lane": lane, "d": d, "to": to})
                for k in range(3):
                    add_item("gift", lane, d - 3 + k * 3, 0)
                length = 8
        elif p == 7:
            perm = [0, 1, 2]
            for k in (2, 1):
                j = ri(k + 1)
                perm[k], perm[j] = perm[j], perm[k]
            add_obs(LANE_BLOCK[ri(3)], perm[0], d)
            add_obs(LOW[ri(2)], perm[1], d)
            add_item("gift", perm[1], d, 1)
            if veh:
                add_obs(LOW[ri(2)], perm[2], d)
                add_item("gift", perm[2], d, 1)
            else:
                add_obs("arch", perm[2], d)
                add_item("gift", perm[2], d, 0)
            length = 6

        sp = math.floor(v * (1.3 - 0.45 * diff)) + ri(8)
        d += length + sp

    return {"seed": seed & _M, "version": CFG["VERSION"], "level": L["level"], "leg": L["leg"],
            "legs": L["legs"], "spd": S, "finish": F, "time_limit": L["time_limit"], "victory": L["victory"], "items": items,
            "obstacles": obstacles, "gaps": gaps, "zips": zips, "vehicles": vehicles}


def score_run(course: dict, collected: list[int], distance: float,
              completed: bool, duration: float) -> dict[str, int]:
    seen: set[int] = set()
    its = []
    items = course["items"]
    for idx in collected:
        if idx in seen:
            continue
        seen.add(idx)
        if 0 <= idx < len(items):
            its.append(items[idx])
    its.sort(key=lambda it: (it["d"], it["i"]))

    x2_until = -1
    combo = 0
    max_combo = 0
    prev_d = None
    pts = 0
    gifts = stars = orns = 0
    for it in its:
        if it["kind"] == "x2":
            x2_until = it["d"] + CFG["PU_LEN"]
            continue
        base = CFG["PTS"].get(it["kind"])
        if base is None:
            continue
        combo = combo + 1 if (prev_d is not None and it["d"] - prev_d <= CFG["COMBO_GAP"]) else 1
        max_combo = max(max_combo, combo)
        prev_d = it["d"]
        mult = 2 if it["d"] <= x2_until else 1
        pts += (base + min(combo, 10) * 5) * mult
        if it["kind"] == "gift":
            gifts += 1
        elif it["kind"] == "star":
            stars += 1
        else:
            orns += 1
    dist = math.floor(max(0, min(distance, course["finish"])))
    bonus = 0
    if completed:
        bonus = course["victory"] + math.floor(max(0, course["time_limit"] - duration)) * CFG["TIME_BONUS_PER_S"]
    return {"score": dist + pts + bonus, "distPts": dist, "itemPts": pts, "bonus": bonus,
            "gifts": gifts, "stars": stars, "orns": orns, "maxCombo": max_combo}
