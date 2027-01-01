// DO NOT MODIFY WITHOUT OWNER APPROVAL
// Exercise real offline Chromium, not the synthetic FK stand-in.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const seat = { id: 1, x: 1, y: 0, z: 0, width: 1 };
const look = { yaw: 60, pitch: 30, t: 1 };
const walk = { id: 7, step: 0 };
const cases = [];
function add(op, ledge, status = 'completed') {
  return cases.push({ op, ledge, status }) - 1;
}
const turns = Array.from({length: 23}, (_, i) => add('turn', { t: i / 22 }));
add('walk', walk, 'ignored');
add('sit', seat, 'ignored');
add('look', look, 'ignored');
const seek = add('turn', { t: .5 });
const reset = add('reset', null);
const half = add('look', { ...look, t: .5 });
const full = add('look', look);
add('reset', null);
const seated = add('sit', seat);
add('turn', { t: 0 }, 'ignored');
const glance = add('look', look);
const followed = add('follow', { ...seat, x: 2 });
add('release', null);
add('walk', walk);
add('look', look, 'ignored');
add('turn', { t: 1 }, 'ignored');
add('reset', null, 'ignored');
add('leave', { id: 7 });
add('sit', seat);
add('look', look);
add('follow', null, 'lost-support');
const again = add('turn', { t: 0 });
const peer = fileURLToPath(new URL('./frame-body.mjs', import.meta.url));
const input = cases.map(({ op, ledge }) => JSON.stringify({ op, ledge }) + '\n').join('');
const result = spawnSync(process.execPath, [peer], { input, encoding: 'utf8', timeout: 30000, maxBuffer: 2 ** 22 });
assert.equal(result.status, 0, result.error?.message ?? result.stderr);
const rows = result.stdout.trim().split('\n').map(line => JSON.parse(line));
assert.equal(rows.length, cases.length);
for (const [i, { op, status }] of cases.entries()) {
  const row = rows[i];
  assert.equal(row.op, op);
  assert.equal(row.status, status, `${op} at ${i}`);
  if (status === 'completed' && !['leave', 'release', 'reset'].includes(op)) {
    assert.equal(Buffer.from(row.frame, 'base64').toString('hex', 0, 8), '89504e470d0a1a0a');
  } else assert.ok(!('frame' in row));
}
function aim(i, yaw, pitch) {
  const { x, y, z } = rows[i].gaze;
  const a = yaw * Math.PI / 180, b = pitch * Math.PI / 180;
  assert.ok(Math.hypot(x - Math.sin(a)*Math.cos(b), y - Math.sin(b), z - Math.cos(a)*Math.cos(b)) < 1e-6);
}
aim(turns[0], 0, 0);
aim(turns.at(-1), 180, 0);
aim(reset, 0, 0);
aim(half, 30, 15);
aim(full, 60, 30);
aim(glance, 60, 30);
assert.equal(rows[seek].frame, rows[turns[11]].frame);
assert.equal(rows[again].frame, rows[turns[0]].frame);
assert.notEqual(rows[seated].frame, rows[glance].frame);
assert.equal(rows[followed].frame, rows[glance].frame);
assert.equal(rows[followed].contact.x, 2.5);
assert.ok(rows[followed].error < 1e-6);
const frames = new Set(turns.map(i => rows[i].frame));
assert.ok(frames.size > 15);
for (const i of turns) assert.ok(Math.abs(Math.min(rows[i].left.y, rows[i].right.y) - .03) < 1e-6);
console.log(`ATTENTION FRAME OK: ${rows.length} receipts, ${frames.size} distinct turn PNGs, seated follow, reset, loss, walk exclusion`);
