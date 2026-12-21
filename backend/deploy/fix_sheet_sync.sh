#!/usr/bin/env bash
# Sets up / repairs the Google Sheet -> portal user sync on the EC2 server.
#   bash backend/deploy/fix_sheet_sync.sh          (asks before writing to the database)
#   bash backend/deploy/fix_sheet_sync.sh --yes    (applies without asking)
set -u
BACKEND="${BACKEND:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$BACKEND" || exit 1

# ---- the Python the portal backend runs with
PY=""
EXE=$(systemctl show -p ExecStart stc-backend 2>/dev/null | sed -n 's/.*path=\([^ ;]*\).*/\1/p' | head -1)
if [ -n "$EXE" ] && [ -x "$(dirname "$EXE")/python3" ]; then PY="$(dirname "$EXE")/python3"; fi
for c in "$BACKEND/venv/bin/python3" "$BACKEND/../venv/bin/python3" "$BACKEND/.venv/bin/python3" "$HOME/venv/bin/python3"; do
  [ -z "$PY" ] && [ -x "$c" ] && PY="$(cd "$(dirname "$c")" && pwd)/python3"
done
[ -z "$PY" ] && PY="$(command -v python3)"
echo "Python: $PY"

echo; echo "== 1/4  Old sync service"
sudo systemctl stop stc-sheet-sync 2>/dev/null
if systemctl list-unit-files | grep -q '^stc-sheet-sync'; then
  echo "Last log lines before this fix:"
  sudo journalctl -u stc-sheet-sync -n 12 --no-pager 2>/dev/null | sed 's/^/   /'
else
  echo "   The sync service was not installed - that is why nothing synced automatically."
fi

echo; echo "== 2/4  Reading the sheet"
if ! "$PY" - <<'PYEOF'
import os, sys
from dotenv import load_dotenv
load_dotenv(".env")
from sheet_sync_core import read_sheet, DEFAULT_SHEET_URL
url = os.getenv("USERS_SHEET_URL") or DEFAULT_SHEET_URL
try:
    rows, notes = read_sheet(url)
except Exception as e:
    print(f"   CANNOT READ THE SHEET: {type(e).__name__}: {e}")
    if "PermissionError" in type(e).__name__ or "403" in str(e) or "permission" in str(e).lower():
        import json
        try:
            print("   Share the sheet (Viewer is enough) with:", json.loads(os.getenv("GOOGLE_SHEETS_CREDENTIALS", "{}")).get("client_email"))
        except Exception:
            pass
    sys.exit(1)
print(f"   OK - {len(rows)} rows")
for n in notes:
    print("   note:", n)
PYEOF
then echo "Fix the sheet access above, then run this script again."; exit 1; fi

echo; echo "== 3/4  Syncing now"
"$PY" sync_users_v2.py --dry-run | sed 's/^/   /'
GO="${1:-}"
if [ "$GO" != "--yes" ]; then read -r -p "Apply these changes to the portal now? [y/N] " a; [[ "$a" =~ ^[Yy] ]] && GO="--yes"; fi
if [ "$GO" = "--yes" ]; then "$PY" sync_users_v2.py | sed 's/^/   /'; else echo "   Skipped. (The service below will still apply them on its first run.)"; fi

echo; echo "== 4/4  Installing the auto-sync service (checks the sheet every 2 minutes)"
sudo tee /etc/systemd/system/stc-sheet-sync.service > /dev/null <<UNIT
[Unit]
Description=STC Portal - Google Sheet user auto-sync
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=$BACKEND
Environment=PYTHONUNBUFFERED=1
Environment=SYNC_POLL_SECONDS=120
Environment=SYNC_FULL_HOURS=6
ExecStart=$PY $BACKEND/sheet_autosync.py
Restart=always
RestartSec=30
TimeoutStopSec=20
MemoryMax=350M
Nice=10

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable stc-sheet-sync >/dev/null 2>&1
sudo systemctl restart stc-sheet-sync
sleep 15
sudo systemctl --no-pager --lines=0 status stc-sheet-sync | sed -n '1,4p'
echo "Latest log:"
sudo journalctl -u stc-sheet-sync -n 15 --no-pager | sed 's/^/   /'
echo
echo "Done. Watch it any time with:  sudo journalctl -u stc-sheet-sync -f"
