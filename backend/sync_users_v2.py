"""
sync_users_v2.py
----------------
Sync portal users from the Google Sheet once, by hand. Same logic as the
stc-sheet-sync service: creates new joiners and updates changed details.
Passwords, profile pictures and existing empCodes are never changed.

    python3 sync_users_v2.py --dry-run         # preview, writes nothing
    python3 sync_users_v2.py                   # apply
    python3 sync_users_v2.py --updates-only    # update existing people, create nobody
    python3 sync_users_v2.py --url="https://docs.google.com/..."   # another sheet
"""
import os
import sys
import asyncio
import logging

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

from sheet_sync_core import run_sync, format_report, DEFAULT_SHEET_URL  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")

DRY = "--dry-run" in sys.argv
UPDATES_ONLY = "--updates-only" in sys.argv
SHEET_URL = os.getenv("USERS_SHEET_URL") or DEFAULT_SHEET_URL
for a in sys.argv[1:]:
    if a.startswith("--url="):
        SHEET_URL = a.split("=", 1)[1].strip().strip('"').strip("'")
    elif a.startswith("--") and a not in ("--dry-run", "--updates-only"):
        sys.exit(f"unknown option {a}  (did you mean --dry-run?)")


async def main():
    rep = await run_sync(SHEET_URL, dry_run=DRY, create_new=not UPDATES_ONLY,
                         default_password=os.getenv("DEFAULT_USER_PASSWORD", "Showtime@123"))
    print(format_report(rep, dry_run=DRY))
    if DRY:
        print("\nRe-run without --dry-run to apply.")


def _run(coro):
    # The portal's database client is tied to the event loop that existed when database.py was
    # imported. asyncio.run() makes a fresh loop, which Motor then refuses ("attached to a
    # different loop"), so run on that same loop instead.
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


if __name__ == "__main__":
    _run(main())
