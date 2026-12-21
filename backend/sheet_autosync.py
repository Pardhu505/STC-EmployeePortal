"""
sheet_autosync.py
-----------------
Keeps portal users in step with the users Google Sheet. Runs as the systemd
service stc-sheet-sync.

  * every SYNC_POLL_SECONDS (default 120) it reads the sheet; if nothing in the
    sheet changed since the last good sync it does nothing else
  * when the sheet changed, it runs the create + update sync
  * it always runs a full sync when it starts, and again every
    SYNC_FULL_HOURS (default 6) even if the sheet looks the same, so a missed
    or half-finished run can't leave people out for long
  * a heartbeat line is logged every hour, so `journalctl -u stc-sheet-sync`
    shows it is alive

    python3 sheet_autosync.py --once       # one sync, then exit
    python3 sheet_autosync.py --dry-run    # never writes
    python3 sheet_autosync.py              # run forever (the service uses this)
"""
import os
import sys
import json
import time
import signal
import hashlib
import asyncio
import logging

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

from sheet_sync_core import run_sync, format_report, read_sheet, DEFAULT_SHEET_URL  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("autosync")

SHEET_URL = os.getenv("USERS_SHEET_URL") or DEFAULT_SHEET_URL
POLL_SECONDS = max(30, int(os.getenv("SYNC_POLL_SECONDS", "120")))
FULL_EVERY = max(1, float(os.getenv("SYNC_FULL_HOURS", "6"))) * 3600
DEFAULT_PASSWORD = os.getenv("DEFAULT_USER_PASSWORD", "Showtime@123")
STATE_FILE = os.path.expanduser("~/.sheet_autosync_state.json")

ONCE = "--once" in sys.argv
DRY = "--dry-run" in sys.argv
_stop = False


def _handle_stop(signum, frame):
    global _stop
    _stop = True
    log.info("signal %s received - finishing the current step, then exiting", signum)


signal.signal(signal.SIGTERM, _handle_stop)
signal.signal(signal.SIGINT, _handle_stop)


def sheet_hash(rows):
    blob = json.dumps([{str(k): str(v).strip() for k, v in sorted(r.items()) if k != "__row"} for r in rows],
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    try:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log.warning("could not save state: %s", e)


async def cycle(state, force=False):
    """One check. Returns True if a sync ran."""
    try:
        rows, notes = await asyncio.to_thread(read_sheet, SHEET_URL)
    except Exception as e:
        state["fails"] = state.get("fails", 0) + 1
        # log loudly the first time and then every 15th failure, not every 2 minutes
        if state["fails"] == 1 or state["fails"] % 15 == 0:
            log.error("could not read the sheet (%s in a row): %s: %s", state["fails"], type(e).__name__, e)
        return False
    if state.get("fails"):
        log.info("sheet readable again after %s failed attempt(s)", state["fails"])
        state["fails"] = 0
    if not rows:
        log.warning("sheet returned 0 rows - skipping this round")
        return False

    h = sheet_hash(rows)
    stale = time.time() - state.get("last_sync_ts", 0) > FULL_EVERY
    if h == state.get("hash") and not force and not stale:
        return False

    why = "start-up sync" if force else ("sheet changed" if h != state.get("hash") else "periodic full sync")
    log.info("%s (%d rows)%s - syncing", why, len(rows), " [DRY RUN]" if DRY else "")
    try:
        rep = await run_sync(SHEET_URL, dry_run=DRY, default_password=DEFAULT_PASSWORD, rows=rows)
        rep["header_notes"] = notes
    except Exception as e:
        log.exception("sync failed, will retry next round: %s", e)
        return False

    created, updated, failed = len(rep.get("created", [])), len(rep.get("updated", [])), len(rep.get("failed", []))
    if created or updated or failed or rep.get("duplicates") or rep.get("review") or notes:
        for line in format_report(rep, dry_run=DRY).splitlines():
            log.info(line)
    else:
        log.info("no portal changes needed (%d unchanged)", rep.get("unchanged", 0))

    if not DRY:
        # Record the sheet even when some rows failed: the failed rows are logged above and
        # will be retried by the next change or the periodic full sync, instead of re-running
        # the whole sync every two minutes.
        state.update(hash=h, last_sync=time.strftime("%Y-%m-%d %H:%M:%S"), last_sync_ts=time.time(),
                     last_created=created, last_updated=updated, last_failed=failed)
        save_state(state)
    return True


async def main():
    log.info("autosync starting | poll=%ss | full sync every %.0fh | dry_run=%s | sheet=...%s",
             POLL_SECONDS, FULL_EVERY / 3600, DRY, SHEET_URL[-30:])
    state = load_state()
    if state.get("last_sync"):
        log.info("last sync: %s (created=%s updated=%s failed=%s)", state["last_sync"],
                 state.get("last_created"), state.get("last_updated"), state.get("last_failed"))

    await cycle(state, force=True)
    if ONCE:
        log.info("--once complete")
        return

    last_beat = time.time()
    while not _stop:
        for _ in range(POLL_SECONDS):
            if _stop:
                break
            await asyncio.sleep(1)
        if _stop:
            break
        try:
            await cycle(state)
        except Exception as e:
            log.exception("unexpected error: %s", e)
        if time.time() - last_beat > 3600:
            last_beat = time.time()
            log.info("alive | last sync %s | sheet read failures in a row: %s",
                     state.get("last_sync", "never"), state.get("fails", 0))
    log.info("autosync stopped")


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
