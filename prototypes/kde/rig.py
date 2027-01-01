"""Disposable test body: inherited pipes only, one bounded request in flight."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import subprocess
import time

from modules.bodies import Body, SCREEN, registry


def exchange(proc, op, ledge, *, limit=1024, seconds=3):
    payload = json.dumps(dict(op=op, ledge=ledge), allow_nan=False).encode() + b'\n'
    proc.stdin.write(payload)
    proc.stdin.flush()
    deadline = time.monotonic() + seconds
    data = bytearray()
    while not data.endswith(b'\n'):
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
            raise TimeoutError('no rig receipt')
        chunk = os.read(proc.stdout.fileno(), min(16384, limit + 1 - len(data)))
        if not chunk or len(data) + len(chunk) > limit:
            raise ValueError('missing or oversized rig receipt')
        data += chunk
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError('invalid rig receipt')
    return result


@contextmanager
def fixture_rig(*, frames=False):
    script = Path(__file__).resolve().parents[1] / 'vrm' / ('frame-body.mjs' if frames else 'fixture-body.mjs')
    env = {'PATH': '/usr/bin:/bin'}
    if frames:
        env.update({key: os.environ[key] for key in ('NODE_PATH', 'SARAH_CHROMIUM', 'HOME')})
        env['TMPDIR'] = env['HOME']
    with subprocess.Popen(['node', str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env=env) as proc:
        first = True

        def send(op, ledge):
            nonlocal first
            if not frames:
                return exchange(proc, op, ledge)
            seconds = 25 if first else 4
            first = False
            return exchange(proc, op, ledge, limit=272 * 1024, seconds=seconds)

        try:
            body = Body('sarah', SCREEN, real=False, holder=proc, there=lambda: proc.poll() is None)
            registry.claim(body)
            send.there = body.there
            yield send
        finally:
            registry.release(proc)
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                proc.wait(timeout=4 if frames else 2)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
            if proc.returncode:
                raise RuntimeError(f'rig exited with status {proc.returncode}')
