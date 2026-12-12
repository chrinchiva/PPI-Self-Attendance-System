#!/bin/sh
# Run PPI Attendance on a Synology WITHOUT Docker (for models/DSM without Container Manager).
# Needs: Package Center -> "Python 3.11" (or newer). Copy the project folder to /volume1/PPI-Attendance/app-src first.
# DSM Control Panel -> Task Scheduler -> Create -> Triggered Task -> User-defined script -> Event: Boot-up, User: root,
# Command:   sh /volume1/PPI-Attendance/app-src/deploy/synology/run_without_docker.sh
set -e
SRC="$(cd "$(dirname "$0")/../.." && pwd)"
export PPI_HOME=/volume1/PPI-Attendance/data-home
export PPI_HEADLESS=1 PORT=8000 TZ=Asia/Phnom_Penh
mkdir -p "$PPI_HOME"
PY=$(ls /usr/local/bin/python3.1[1-9] 2>/dev/null | tail -n1); [ -z "$PY" ] && PY=$(command -v python3)
cd "$SRC"
[ -d "$PPI_HOME/venv" ] || "$PY" -m venv "$PPI_HOME/venv"
"$PPI_HOME/venv/bin/pip" install -q -r requirements.txt
exec "$PPI_HOME/venv/bin/python" run_app.py >> "$PPI_HOME/run.log" 2>&1
