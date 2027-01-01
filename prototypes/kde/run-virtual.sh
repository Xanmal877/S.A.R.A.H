#!/usr/bin/env bash
# Run only on a lead-approved test host. Never connect to an existing session.
set -euo pipefail
driver=probe.py
if (( $# == 1 )) && [[ $1 == --rest || $1 == --rest-revoke ]]; then
    driver=rest_visit.py
elif (( $# == 1 )) && [[ $1 =~ ^--paced-(walk|stretch|thirsty|revoke|stall)$ ]]; then
    driver=paced_visit.py
elif (( $# == 1 )) && [[ $1 == --motion-walk || $1 == --motion-stretch || $1 == --motion-thirsty ]]; then
    driver=motion_visit.py
elif (( $# == 1 )) && [[ $1 == --walk || $1 == --walk-thirsty ]]; then
    driver=visit.py
elif (( $# == 1 )) && [[ $1 == --ongoing || $1 == --ongoing-thirsty || $1 == --render || $1 == --render-thirsty ]]; then
    driver=ongoing.py
elif (( $# > 1 )) || { (( $# == 1 )) && [[ $1 != --exercise && $1 != --life && $1 != --life-thirsty ]]; }; then
    printf 'usage: bash %s [--exercise|--life|--life-thirsty|--ongoing|--ongoing-thirsty|--render|--render-thirsty|--walk|--walk-thirsty|--motion-walk|--motion-stretch|--motion-thirsty|--paced-walk|--paced-stretch|--paced-thirsty|--paced-revoke|--paced-stall|--rest|--rest-revoke]\n' "$0" >&2
    exit 2
fi
for executable in kwin_wayland dbus-daemon gdbus timeout /usr/bin/python3; do
    command -v "$executable" >/dev/null || { printf 'missing %s\n' "$executable" >&2; exit 1; }
done
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
umask 077
root=$(mktemp -d "${TMPDIR:-/tmp}/sarah-kde.XXXXXXXX")
root=$(cd -- "$root" && pwd -P)

stop_child() {
    local pid=$1
    [[ -n $pid ]] || return 0
    # Only our still-live shell job, never a process found by name.
    if jobs -p | command grep -Fx -- "$pid" >/dev/null; then
        kill -KILL "$pid" 2>/dev/null || true
    fi
    wait "$pid" 2>/dev/null || true
}
cleanup() {
    stop_child "${kwin_pid:-}"
    stop_child "${bus_pid:-}"
    rm -r -- "$root"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET XAUTHORITY QT_QPA_PLATFORM SESSION_MANAGER
unset GTK_MODULES GTK3_MODULES GTK_PATH XDG_ACTIVATION_TOKEN DESKTOP_STARTUP_ID
export HOME="$root/home" XDG_RUNTIME_DIR="$root/run" XDG_CONFIG_HOME="$root/config"
export XDG_DATA_HOME="$root/data" XDG_CACHE_HOME="$root/cache" XDG_STATE_HOME="$root/state"
export XDG_SESSION_TYPE=wayland GDK_BACKEND=wayland GTK_USE_PORTAL=0 GIO_USE_VFS=local
mkdir -m 700 -- "$HOME" "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
export DBUS_SYSTEM_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS"

wait_socket() {
    local path=$1 pid=$2
    for ((i=0; i<80; i++)); do
        [[ -S $path ]] && return
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.1
    done
    printf 'private service did not open its socket\n' >&2
    return 1
}

# No activatable session services: in particular, the document portal would
# create a FUSE mount inside the disposable runtime during teardown.
export NO_AT_BRIDGE=1
printf '%s\n' '<busconfig><type>session</type><auth>EXTERNAL</auth><listen>unix:runtime=yes</listen>
  <policy context="default"><allow user="*"/><allow own="*"/>
  <allow send_destination="*"/><allow receive_sender="*"/></policy>
</busconfig>' > "$root/bus.conf"
dbus-daemon --config-file="$root/bus.conf" --nofork --address="$DBUS_SESSION_BUS_ADDRESS" &
bus_pid=$!
wait_socket "$XDG_RUNTIME_DIR/bus" "$bus_pid"
kwin_wayland --virtual --no-lockscreen --socket sarah-kde-probe --width 1024 --height 768 &
kwin_pid=$!
wait_socket "$XDG_RUNTIME_DIR/sarah-kde-probe" "$kwin_pid"
gdbus wait --session --timeout 5 org.kde.KWin
export WAYLAND_DISPLAY=sarah-kde-probe
export SARAH_STATE_DIR="$root/state" PYTHONPATH="$source_dir/../..:$source_dir${PYTHONPATH:+:$PYTHONPATH}"
client=(timeout --foreground --kill-after=3s 40s /usr/bin/python3 -B "$source_dir/tests/$driver" --kwin-pid "$kwin_pid")
if [[ ${SARAH_CHECK_SURFACE:-0} == 1 ]]; then
    [[ ${1:-} == --exercise || ${1:-} == --render ]] || exit 2
    WAYLAND_DEBUG=client "${client[@]}" "$@" 2>&1 |
        timeout 45s /usr/bin/python3 -B "$source_dir/tests/surface_trace.py" "$1"
else
    "${client[@]}" "$@"
fi
