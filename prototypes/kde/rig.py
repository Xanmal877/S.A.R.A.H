"""Disposable test body: inherited pipes only, one bounded request in flight."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import subprocess
import time

from modules.bodies import Body, SCREEN, registry


def exchange(proc, op, ledge):
    payload = json.dumps(dict(op=op, ledge=ledge), allow_nan=False).encode() + b'\n'
    proc.stdin.write(payload)
    proc.stdin.flush()
    deadline = time.monotonic() + 3
    data = b''
    while not data.endswith(b'\n'):
        if not select.select([proc.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
            raise TimeoutError('no rig receipt')
        chunk = os.read(proc.stdout.fileno(), 1024)
        if not chunk or len(data) + len(chunk) > 1024:
            raise ValueError('missing or oversized rig receipt')
        data += chunk
    return json.loads(data)


@contextmanager
def fixture_rig():
    script = Path(__file__).resolve().parents[1] / 'vrm' / 'fixture-body.mjs'
    with subprocess.Popen(['node', str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={'PATH': '/usr/bin:/bin'}) as proc:
        try:
            registry.claim(Body('sarah', SCREEN, real=False, holder=proc, there=lambda: proc.poll() is None))
            yield lambda op, ledge: exchange(proc, op, ledge)
        finally:
            registry.release(proc)
            proc.stdin.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
