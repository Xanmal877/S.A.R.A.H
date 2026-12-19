#!/bin/bash
# S.A.R.A.H. Background Daemon
# Runs the main agent loop in the background, at all times, tracked by PID
# so it can be reliably started/stopped/checked instead of relying on the
# caller to manage the process by hand.

# Resolve the repo root from this script's own location, so the script can
# never silently start a *different* tree - it used to hardcode
# "~/Documents/Projects/repositories/S.A.R.A.H", which is not where the live
# checkout is. systemd runs the unit instead (see
# ~/.config/systemd/user/sarah.service); this script remains for manual runs.
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="$PROJECT_ROOT"

SARAH_HOME="$HOME/.sarah"
PID_FILE="$SARAH_HOME/daemon.pid"
LOG_FILE="$SARAH_HOME/daemon.log"
mkdir -p "$SARAH_HOME"

is_running() {
    local -a argv
    [[ -f "$PID_FILE" ]] && read -r pid < "$PID_FILE" || return 1
    [[ "$pid" =~ ^[1-9][0-9]*$ && -r "/proc/$pid/cmdline" ]] || return 1
    mapfile -d '' -t argv < "/proc/$pid/cmdline" || return 1
    [[ ${argv[0]##*/} == python* && ${argv[-1]} == "$PROJECT_ROOT/main.py" ]]
}

start() {
    if is_running; then
        echo "S.A.R.A.H. is already running (PID $pid)."
        exit 0
    fi
    local python="$PROJECT_ROOT/.venv/bin/python"
    [[ -x "$python" ]] || python=python3
    cd "$PROJECT_ROOT" || exit 1
    nohup "$python" -u "$PROJECT_ROOT/main.py" >> "$LOG_FILE" 2>&1 &
    pid=$!
    echo "$pid" > "$PID_FILE"
    disown
    echo "S.A.R.A.H. started (PID $pid). Logs: $LOG_FILE"
}

stop() {
    if ! is_running; then
        echo "S.A.R.A.H. is not running."
        rm -f "$PID_FILE"
        return 0
    fi
    kill "$pid" && waitpid -e -t 30 "$pid" || {
        echo "Could not confirm shutdown of PID $pid; keeping the PID file." >&2
        exit 1
    }
    rm -f "$PID_FILE"
    echo "S.A.R.A.H. stopped."
}

status() {
    if is_running; then
        echo "S.A.R.A.H. is running (PID $pid)."
    else
        echo "S.A.R.A.H. is not running."
    fi
}

case "$1" in
    start) start ;;
    stop) stop ;;
    restart) stop; start ;;
    status) status ;;
    *)
        echo "Usage: $0 {start|stop|restart|status}"
        exit 1
        ;;
esac
