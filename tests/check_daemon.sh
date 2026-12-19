#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."

# Boot the real daemon without access to the desktop, network or user state.
timeout -k 2 35 bwrap --unshare-all --die-with-parent --clearenv \
    --ro-bind /usr /usr --ro-bind /etc /etc --symlink usr/lib /lib \
    --symlink usr/lib /lib64 --symlink usr/bin /bin --dev /dev --proc /proc \
    --ro-bind "$PWD" /repo --chdir /repo --tmpfs /tmp --tmpfs /home \
    --setenv HOME /home/test --setenv PATH /usr/bin --setenv QT_QPA_PLATFORM offscreen \
    /usr/bin/bash -eu <<'CHECK'
failed=0
state="$HOME/.sarah"
mkdir -p "$state"
echo "$$" > "$state/daemon.pid"
if [[ $(./sarah_daemon.sh status) != *"not running"* ]]; then
    echo "FAIL: stale PID recognized as Sarah"
    failed=1
fi
rm "$state/daemon.pid"
./sarah_daemon.sh start
sleep 5
test -s "$state/heartbeat.json"
./sarah_daemon.sh restart
if [[ ! -s "$state/state/sarah/mental_state.json" ]]; then
    echo "FAIL: restart returned before state was saved"
    failed=1
fi
sleep 5
.venv/bin/python -c '
import json, pathlib
d = pathlib.Path.home() / ".sarah"
assert json.loads((d / "heartbeat.json").read_text())["pid"] == int((d / "daemon.pid").read_text())
'
./sarah_daemon.sh stop
for sig in TERM INT; do
    export HOME="/home/test-$sig"
    mkdir -p "$HOME"
    rc=0
    timeout --preserve-status -k 3 -s "$sig" 6 .venv/bin/python -Bu main.py >/tmp/boot.log 2>&1 || rc=$?
    test -s "$HOME/.sarah/heartbeat.json" || { tail -n 20 /tmp/boot.log; exit 1; }
    if ((rc != 0)) || grep -q Traceback /tmp/boot.log; then
        tail -n 15 /tmp/boot.log
        echo "FAIL: $sig exit=$rc"
        failed=1
        continue
    fi
    test -s "$HOME/.sarah/state/sarah/mental_state.json"
    echo "OK: heartbeat, $sig exit=$rc, state saved"
done
exit "$failed"
CHECK
