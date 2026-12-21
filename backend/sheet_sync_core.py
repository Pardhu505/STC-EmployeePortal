"""
sheet_sync_core.py
------------------
The Google Sheet -> portal user sync, shared by the one-shot script
(sync_users_v2.py) and the background watcher (sheet_autosync.py).

  * CREATES new users through the portal's own signup() path
  * UPDATES existing users, writing only the fields that changed
  * NEVER touches passwords, profile pictures, ids or timestamps
  * a blank cell means "leave as is", never "delete"
  * team, designation and department are written EXACTLY as typed in the sheet
    (no correcting, no rejecting). The alias table below is only used to decide
    which storage collection a brand-new person goes into, so they still show
    up in the portal's employee lists, which read the standard team collections
  * if an email is on several rows, the LAST row wins (as the old sync did)
  * an existing empCode is never changed from the sheet (biometric attendance
    is keyed on it); a different code in the sheet is only reported

Reading the sheet: get_all_records() refuses the whole sheet when two columns
share a header (or a header is blank but has data), which silently stopped
every sync. The sheet is now read with get_all_values() and the header row is
cleaned up here, so one odd column can't block everyone else.

Nothing here runs on import. Call run_sync().
"""
import os
import re
import json
import logging

from fastapi import HTTPException

from models import SignupRequest, TEAMS, DEPARTMENT_TEAMS
from database import stc_db
import profile as profile_mod

log = logging.getLogger("sheet-sync")

DEFAULT_SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/1QJ6JqvDoTlmAh2P_D2Atut2WhguHCFMzmRYLOyiijrI/edit?gid=0#gid=0"
)

# Never written from the sheet, whatever it contains.
PROTECTED_FIELDS = {
    "_id", "id", "password", "password_hash", "hashed_password",
    "profilePicture", "last_online", "scheduled_at", "created_at",
}

SKIP_COLLECTIONS = {"google_sheet_config", "ap_mapping"}

STATE_CANON = {
    "ap": "Andhra Pradesh", "andhra": "Andhra Pradesh", "andhra pradesh": "Andhra Pradesh",
    "pb": "Punjab", "punjab": "Punjab",
    "tg": "Telangana", "ts": "Telangana", "telangana": "Telangana",
    "mh": "Maharashtra", "maharashtra": "Maharashtra",
    "ka": "Karnataka", "karnataka": "Karnataka",
    "tn": "Tamil Nadu", "tamil nadu": "Tamil Nadu", "tamilnadu": "Tamil Nadu",
    "up": "Uttar Pradesh", "uttar pradesh": "Uttar Pradesh",
    "wb": "West Bengal", "west bengal": "West Bengal",
    "dl": "Delhi", "delhi": "Delhi",
    "hr": "Haryana", "haryana": "Haryana",
    "rj": "Rajasthan", "rajasthan": "Rajasthan",
    "mp": "Madhya Pradesh", "madhya pradesh": "Madhya Pradesh",
    "br": "Bihar", "bihar": "Bihar",
    "gj": "Gujarat", "gujarat": "Gujarat",
    "od": "Odisha", "odisha": "Odisha", "orissa": "Odisha",
    "kl": "Kerala", "kerala": "Kerala",
    "as": "Assam", "assam": "Assam",
    "jh": "Jharkhand", "jharkhand": "Jharkhand",
    "cg": "Chhattisgarh", "chhattisgarh": "Chhattisgarh",
    "uk": "Uttarakhand", "uttarakhand": "Uttarakhand",
    "hp": "Himachal Pradesh", "himachal pradesh": "Himachal Pradesh",
    "ga": "Goa", "goa": "Goa",
    "jk": "Jammu and Kashmir", "jammu and kashmir": "Jammu and Kashmir",
    "py": "Puducherry", "puducherry": "Puducherry",
    "ch": "Chandigarh", "chandigarh": "Chandigarh",
}

# sheet 'team' value (normalised) -> (real team, designation to use if the sheet has none)
TEAM_ALIASES = {
    # typos / variants
    "reasearch": ("Research", None),
    "reasearch lead": ("Research", "Research Lead"),
    "directors team": ("Directors Team-1", None),
    "director's team": ("Directors Team-1", None),
    'director"s team': ("Directors Team-1", None),
    "directors team 1": ("Directors Team-1", None),
    "directors team 2": ("Directors Team-2", None),
    "directors team 3": ("Directors Team-3", None),
    "dmc": ("Digital Communication", None),
    "admin": ("Operations", None),
    "operation": ("Operations", None),
    "sys admin": ("System Admin", None),
    "system administrator": ("System Admin", None),
    "negative propagation": ("Neagitive Propagation", None),
    "digital marketing": ("Digital Marketing/Networking", None),
    "networking": ("Digital Marketing/Networking", None),
    "digital networking": ("Digital Marketing/Networking", None),
    "digital production team": ("Digital Production", None),
    "digital communication team": ("Digital Communication", None),
    "hive team": ("HIVE", None),
    "human resource": ("HR", None),
    "human resources": ("HR", None),
    "field": ("Field Team AP-1", None),
    "field team": ("Field Team AP-1", None),
    "field team ap1": ("Field Team AP-1", None),
    "field team ap 1": ("Field Team AP-1", None),
    "field team ap2": ("Field Team AP-2", None),
    "field team ap 2": ("Field Team AP-2", None),
    "field team telangana": ("Field Team TG", None),
    "soul field": ("Soul Central", None),
    "soul": ("Soul Central", None),
    # roles that name their team in brackets
    "co-lead(pmu)": ("PMU", "Co-Lead"),
    "dmc(videographer)": ("Digital Production", "Videographer"),
    "video editor(dmc)": ("Digital Production", "Video Editor"),
    "page manager(dmc)": ("Digital Communication", "Page Manager"),
    "marketing team(dmc) lead": ("Digital Marketing/Networking", "Marketing Lead"),
    # roles with an obvious team
    "campaign manager": ("Campaign", "Campaign Manager"),
    "content writter": ("Digital Communication", "Content Writer"),
    "content writer": ("Digital Communication", "Content Writer"),
    "video/photo grapher": ("Digital Production", "Videographer/Photographer"),
    "video editor": ("Digital Production", "Video Editor"),
    "video edittor": ("Digital Production", "Video Editor"),
    "video producer": ("Digital Production", "Video Producer"),
    "videographer": ("Digital Production", "Videographer"),
    "graphic designer": ("Digital Production", "Graphic Designer"),
    "marketing intern": ("Digital Marketing/Networking", "Marketing Intern"),
    "hr-intern": ("HR", "HR Intern"),
    "intern/dmc": ("Digital Communication", None),
    "video editor/dmc": ("Digital Production", None),
    "field consultant": ("Field Team AP-1", None),
    "dpoc": ("Field Team AP-1", None),
    "central team": ("Soul Central", None),
    "central": ("Soul Central", None),
    "campaign team": ("Campaign", None),
    "hr intern": ("HR", "HR Intern"),
    # field roles / hierarchy levels
    "acm": ("Field Team AP-1", "ACM"),
    "apoc": ("Field Team AP-1", "APOC"),
    "pcm": ("Field Team AP-1", "PCM"),
    "assembly level": ("Field Team AP-1", "Assembly Level"),
    "zonal": ("Field Team AP-1", "Zonal"),
    "state lead": ("PMU", "State Lead"),
    # generic roles
    "manager": ("Operations", "Manager"),
    "intern": ("Research", "Intern"),
}

# A row whose team can't be resolved still gets created when its DEPARTMENT
# points to exactly one team (Research, Media, Data, Campaign, HR).
DEPARTMENT_ALIASES = {"directors team": "Directors team", "human resource": "HR",
                      "human resources": "HR", "digital media communication": "DMC"}


def norm(s):
    s = str(s if s is not None else "").replace("\r", " ").replace("\n", " ")
    s = (s.replace("\u201c", '"').replace("\u201d", '"')
          .replace("\u2018", "'").replace("\u2019", "'").replace("\u00a0", " "))
    return re.sub(r"\s+", " ", s).strip().lower()


def clean(s):
    """Collapse whitespace but keep the original case."""
    return re.sub(r"\s+", " ", str(s if s is not None else "").replace("\n", " ").replace("\u00a0", " ")).strip()


def _team_key(s):
    """norm() plus '-'/'_' treated as spaces, so 'Field Team AP-1' == 'field team ap 1'."""
    return re.sub(r"\s+", " ", re.sub(r"[-_]", " ", norm(s))).strip()


_TEAM_BY_KEY = {_team_key(t): t for t in TEAMS}
_ALIAS_BY_KEY = {_team_key(k): v for k, v in TEAM_ALIASES.items()}


def pick(row, *aliases):
    lowered = {norm(k): v for k, v in row.items()}
    for a in aliases:
        v = lowered.get(a)
        if v is not None and clean(v) != "":
            return clean(v)
    return ""


def canon_state(raw):
    n = norm(raw)
    if not n:
        return ""
    return STATE_CANON.get(n) or clean(raw).title()


FALLBACK_TEAM = "Operations"


def resolve_team(raw_team, department=""):
    """Which standard portal team (= storage collection) a NEW person goes into.
    Returns (team, note). note: exact | alias | department | fallback.
    This never changes what is written in the person's 'team' field."""
    n = norm(raw_team)
    k = _team_key(raw_team)
    if n:
        if k in _TEAM_BY_KEY:
            return _TEAM_BY_KEY[k], "exact"
        if n in TEAM_ALIASES:
            return TEAM_ALIASES[n][0], "alias"
        if k in _ALIAS_BY_KEY:
            return _ALIAS_BY_KEY[k][0], "alias"
        # 'Something/DMC', 'Intern (PMU)'... : try each part
        for part in re.split(r"[/()|,]", n):
            pk = _team_key(part)
            if pk in _TEAM_BY_KEY:
                return _TEAM_BY_KEY[pk], "alias"
            if pk in _ALIAS_BY_KEY:
                return _ALIAS_BY_KEY[pk][0], "alias"
            dk = norm(DEPARTMENT_ALIASES.get(pk, pk))
            for dept, teams in DEPARTMENT_TEAMS.items():
                if norm(dept) == dk:
                    return teams[0], "alias"
    d = norm(department)
    d = norm(DEPARTMENT_ALIASES.get(d, d))
    for dept, teams in DEPARTMENT_TEAMS.items():
        if norm(dept) == d:
            return teams[0], "department"
    if _team_key(department) in _TEAM_BY_KEY:
        return _TEAM_BY_KEY[_team_key(department)], "department"
    return FALLBACK_TEAM, "fallback"


# ---------------------------------------------------------------- reading the sheet
def _open_worksheet(sheet_url):
    import gspread
    from google.oauth2.service_account import Credentials
    from gspread.exceptions import WorksheetNotFound

    creds_json = os.getenv("GOOGLE_SHEETS_CREDENTIALS")
    if not creds_json:
        raise ValueError("GOOGLE_SHEETS_CREDENTIALS is not set in backend/.env")
    creds = Credentials.from_service_account_info(
        json.loads(creds_json),
        scopes=["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"],
    )
    book = gspread.authorize(creds).open_by_url(sheet_url)
    m = re.search(r"[#&?]gid=(\d+)", sheet_url)
    gid = int(m.group(1)) if m else 0
    try:
        return book.get_worksheet_by_id(gid)
    except WorksheetNotFound:
        return book.get_worksheet(0)


def rows_from_values(values):
    """Turn a get_all_values() grid into dicts. Blank headers are dropped; for a header used
    twice the first non-blank cell wins. Returns (rows, header_notes)."""
    if not values:
        return [], []
    # the header row is the first row that has an 'email' column (sheets sometimes have a title row)
    h = 0
    for i, r in enumerate(values[:5]):
        if any(norm(c) in ("email", "email id", "e-mail", "mail id") for c in r):
            h = i
            break
    header = [clean(c) for c in values[h]]
    notes, seen = [], {}
    for idx, name in enumerate(header):
        key = norm(name)
        if not key:
            continue
        if key in seen:
            notes.append(f"column '{name}' appears twice (columns {seen[key] + 1} and {idx + 1}) - using the first filled one")
        else:
            seen[key] = idx
    rows = []
    for n_row, r in enumerate(values[h + 1:]):
        if not any(clean(c) for c in r):
            continue
        d = {}
        for idx, name in enumerate(header):
            key = norm(name)
            if not key:
                continue
            v = r[idx] if idx < len(r) else ""
            if key not in d or (clean(d[key]) == "" and clean(v) != ""):
                d[key] = v
        d["__row"] = h + 2 + n_row   # the real sheet row number, for the report
        rows.append(d)
    # email header variants -> 'email'
    for d in rows:
        for alt in ("email id", "e-mail", "mail id", "official email", "email address"):
            if alt in d and not clean(d.get("email", "")):
                d["email"] = d[alt]
    return rows, notes


def read_sheet(sheet_url):
    """Blocking (network). Returns (rows, header_notes)."""
    ws = _open_worksheet(sheet_url)
    return rows_from_values(ws.get_all_values())


# ---------------------------------------------------------------- portal side
async def _collection_names():
    names = await stc_db.list_collection_names()
    return [n for n in names if not n.startswith("system.") and n not in SKIP_COLLECTIONS]


async def _load_index():
    """One pass -> {email_lower: (coll, doc)} and {empCode: (coll, doc)}."""
    by_email, by_code = {}, {}
    for cname in await _collection_names():
        async for d in stc_db[cname].find({}, {"profilePicture": 0}):
            em = norm(d.get("email"))
            if em and em not in by_email:
                by_email[em] = (cname, d)
            code = clean(d.get("empCode") or d.get("Emp code"))
            if code and code not in by_code:
                by_code[code] = (cname, d)
    return by_email, by_code


def _desired_fields(row):
    """What the sheet says, as typed (whitespace tidied). Blank cells are left out."""
    out = {
        "name": pick(row, "name", "employee name", "full name"),
        "team": pick(row, "team"),
        "designation": pick(row, "designation"),
        "department": pick(row, "department"),
        "reviewer": pick(row, "reviewer"),
        "phone": pick(row, "phone", "mobile", "phone number", "mobile number"),
        "emergency_contact": pick(row, "emergency_contact", "emergency contact"),
        "date_of_birth": pick(row, "date_of_birth", "dob", "date of birth"),
        "empCode": pick(row, "empcode", "emp code", "emp_code", "employee code", "emp id"),
        "state": canon_state(pick(row, "state")),
    }
    shift = pick(row, "shift")
    if shift in ("1", "2"):
        out["shift"] = shift
    return {k: v for k, v in out.items() if v not in ("", None)}


async def run_sync(sheet_url=None, dry_run=False, default_password="Showtime@123",
                   create_new=True, rows=None):
    """Returns a report dict. Safe to call repeatedly. Pass rows= to skip reading the sheet."""
    sheet_url = sheet_url or DEFAULT_SHEET_URL
    notes = []
    if rows is None:
        rows, notes = read_sheet(sheet_url)
    report = {
        "rows": len(rows), "created": [], "updated": [], "unchanged": 0, "failed": [],
        "unmapped_teams": {}, "skipped_no_email": 0, "duplicates": [], "review": [],
        "header_notes": notes,
    }
    if not rows:
        report["error"] = "no rows read from the sheet"
        return report

    by_email, by_code = await _load_index()

    # an email on several rows: the last row wins
    last_row, all_rows = {}, {}
    for i, row in enumerate(rows, start=2):
        em = pick(row, "email").lower()
        if em:
            last_row[em] = id(row)
            all_rows.setdefault(em, []).append(row.get("__row", i))
    for em, where in all_rows.items():
        if len(where) > 1:
            report["duplicates"].append(
                f"{em} is on rows {', '.join(map(str, where))} - using row {where[-1]} (delete the others)")

    for i, row in enumerate(rows, start=2):
        i = row.get("__row", i)
        email = pick(row, "email").lower()
        if not email or "@" not in email:
            report["skipped_no_email"] += 1
            continue
        if last_row.get(email) != id(row):
            continue

        desired = _desired_fields(row)
        raw_team = desired.get("team", "")
        home, note = resolve_team(raw_team, desired.get("department", ""))
        if raw_team and note != "exact":
            report["unmapped_teams"][raw_team] = report["unmapped_teams"].get(raw_team, 0) + 1

        hit = by_email.get(email) or by_code.get(desired.get("empCode", ""))

        # ---------- existing user: update what changed ----------
        if hit:
            cname, doc = hit
            changes, before = {}, {}
            for field, value in desired.items():
                if field in PROTECTED_FIELDS:
                    continue
                current = doc.get(field)
                if field == "empCode" and clean(current):
                    if clean(current) != clean(value):
                        report["review"].append(
                            f"row {i} {email}: sheet empCode {value!r} differs from portal {clean(current)!r} - not changed")
                    continue
                if str(current if current is not None else "") != str(value):
                    before[field] = str(current if current is not None else "")
                    changes[field] = value
            if not changes:
                report["unchanged"] += 1
                continue
            if not dry_run:
                try:
                    await stc_db[cname].update_one({"_id": doc["_id"]}, {"$set": changes})
                    doc.update(changes)
                except Exception as e:
                    report["failed"].append(f"row {i} {email}: update failed {e}")
                    continue
            report["updated"].append({
                "row": i, "email": email, "collection": cname,
                "changes": {k: [before[k], v] for k, v in changes.items()},
            })
            continue

        # ---------- new user: create through the portal's signup ----------
        if not create_new:
            continue
        shown_team = raw_team or home
        if dry_run:
            report["created"].append({"row": i, "email": email, "team": shown_team})
            continue
        try:
            req = SignupRequest(
                name=desired.get("name") or email.split("@")[0],
                email=email,
                password=pick(row, "password") or default_password,
                team=home,                       # a standard team, so signup accepts it
                empCode=desired.get("empCode") or "",
                designation=desired.get("designation") or None,
                department=desired.get("department") or None,
                phone=desired.get("phone") or None,
                emergency_contact=desired.get("emergency_contact") or None,
                date_of_birth=desired.get("date_of_birth") or None,
            )
            await profile_mod.signup(req)
            report["created"].append({"row": i, "email": email, "team": shown_team})
            # then write the sheet's own wording over what signup filled in
            extra = {k: v for k, v in desired.items()
                     if k in ("team", "designation", "department", "state", "reviewer", "shift")}
            if extra:
                for cname in await _collection_names():
                    res = await stc_db[cname].update_one(
                        {"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}, {"$set": extra})
                    if res.matched_count:
                        break
        except HTTPException as e:
            if "already exists" in str(e.detail).lower():
                report["unchanged"] += 1
            else:
                report["failed"].append(f"row {i} {email}: {e.detail}")
        except Exception as e:
            report["failed"].append(f"row {i} {email}: {e}")

    return report


def format_report(rep, dry_run=False):
    L = ["=" * 66, f"{'DRY RUN - nothing written' if dry_run else 'SYNC APPLIED'}   ({rep.get('rows', 0)} sheet rows)", "=" * 66]
    for n in rep.get("header_notes", []):
        L.append(f"  note: {n}")
    if rep.get("error"):
        L.append(f"ERROR: {rep['error']}")
        return "\n".join(L)
    L.append(f"  created   : {len(rep['created'])}")
    for c in rep["created"][:40]:
        L.append(f"      row {c['row']:<4} {c['email']}  (team={c['team']})")
    if len(rep["created"]) > 40:
        L.append(f"      ... and {len(rep['created']) - 40} more")
    L.append(f"  updated   : {len(rep['updated'])}")
    for u in rep["updated"][:40]:
        bits = ", ".join(f"{k}: {old!r} -> {new!r}" for k, (old, new) in u["changes"].items())
        L.append(f"      row {u['row']:<4} {u['email']}")
        L.append(f"           {bits}")
    if len(rep["updated"]) > 40:
        L.append(f"      ... and {len(rep['updated']) - 40} more")
    L.append(f"  unchanged : {rep['unchanged']}")
    L.append(f"  no email  : {rep['skipped_no_email']}")
    L.append(f"  failed    : {len(rep['failed'])}")
    for f in rep["failed"][:30]:
        L.append(f"      {f}")
    if rep.get("duplicates"):
        L.append(f"  duplicate emails in the sheet: {len(rep['duplicates'])}")
        for d in rep["duplicates"][:15]:
            L.append(f"      {d}")
    if rep.get("review"):
        L.append(f"  to check by hand: {len(rep['review'])}")
        for r in rep["review"][:15]:
            L.append(f"      {r}")
    if rep["unmapped_teams"]:
        L.append("  team names outside the standard list (synced exactly as written):")
        for k, v in sorted(rep["unmapped_teams"].items(), key=lambda x: -x[1]):
            L.append(f"      {v:3d}  {k!r}")
    return "\n".join(L)
