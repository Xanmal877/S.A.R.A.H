// Lead-run regression probe. Do not modify without the owner's approval.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { inflateSync } from 'node:zlib';

const width = 192;
const height = 256;
const stride = width * 4;
const signature = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);

function paeth(a, b, c) {
  const p = a + b - c;
  const [da, db, dc] = [a, b, c].map(v => Math.abs(p - v));
  return da <= db && da <= dc ? a : db <= dc ? b : c;
}

function decodeFrame(frame) {
  assert.match(frame, /^[A-Za-z0-9+/]+={0,2}$/);
  const png = Buffer.from(frame, 'base64');
  assert.equal(png.toString('base64'), frame);
  assert.deepEqual(png.subarray(0, 8), signature);
  assert.equal(png.readUInt32BE(8), 13);
  assert.equal(png.toString('ascii', 12, 16), 'IHDR');
  assert.equal(png.readUInt32BE(16), width);
  assert.equal(png.readUInt32BE(20), height);
  assert.deepEqual([...png.subarray(24, 29)], [8, 6, 0, 0, 0], 'Expected non-interlaced RGBA8');

  const chunks = [];
  let offset = 33;
  for (;;) {
    assert.ok(offset + 12 <= png.length, 'Truncated PNG');
    const size = png.readUInt32BE(offset);
    const kind = png.toString('ascii', offset + 4, offset + 8);
    const start = offset + 8;
    offset = start + size + 4;
    assert.ok(offset <= png.length, 'Truncated PNG chunk');
    if (kind === 'IDAT') chunks.push(png.subarray(start, start + size));
    if (kind === 'IEND') {
      assert.equal(size, 0);
      assert.equal(offset, png.length);
      break;
    }
  }
  const rawLength = (stride + 1) * height;
  const raw = inflateSync(Buffer.concat(chunks), { maxOutputLength: rawLength });
  assert.equal(raw.length, rawLength);
  const rgba = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y++) {
    const start = y * (stride + 1);
    const filter = raw[start];
    assert.ok(filter < 5, 'Unknown PNG row filter');
    for (let x = 0; x < stride; x++) {
      const i = y * stride + x;
      const a = x >= 4 ? rgba[i - 4] : 0;
      const b = y > 0 ? rgba[i - stride] : 0;
      const c = y > 0 && x >= 4 ? rgba[i - stride - 4] : 0;
      const correction = filter === 4 ? paeth(a, b, c) : [0, a, b, (a + b) >> 1][filter];
      rgba[i] = raw[start + 1 + x] + correction;
    }
  }
  return rgba;
}

function assertPose(rgba) {
  let clear = 0;
  let opaque = 0;
  for (let i = 3; i < rgba.length; i += 4) {
    if (rgba[i] === 0) clear++;
    if (rgba[i] === 255) opaque++;
  }
  assert.ok(clear > width * height * 0.9 && opaque > 100, 'Expected visible joints on clear background');
  for (const [x, y] of [[0, 0], [width - 1, 0], [0, height - 1], [width - 1, height - 1]]) {
    assert.equal(rgba[(y * width + x) * 4 + 3], 0, 'Corner is not transparent');
  }

  // Witness both thighs and hanging shins. Same scale and hip anchor must survive follow.
  for (const [name, points, color] of [
    ['hip', [[85, 151], [107, 154]], [244, 189, 95]],
    ['knee', [[64, 159], [86, 162]], [255, 89, 106]],
    ['foot', [[64, 204], [86, 207]], [93, 225, 249]],
  ]) {
    for (const [x, y] of points) {
      let seen = false;
      for (let j = y - 3; j <= y + 3; j++) {
        for (let i = x - 3; i <= x + 3; i++) {
          const offset = (j * width + i) * 4;
          if (rgba[offset + 3] > 220 && color.every((v, k) => Math.abs(rgba[offset + k] - v) < 20)) seen = true;
        }
      }
      assert.ok(seen, `Missing seated ${name} near (${x},${y})`);
    }
  }
}

function runPeer(cases) {
  const peer = fileURLToPath(new URL('./frame-body.mjs', import.meta.url));
  const input = cases.map(([op, ledge]) => JSON.stringify({ op, ledge })).join('\n') + '\n';
  return new Promise((resolve, reject) => {
    const child = execFile(process.execPath, [peer], { timeout: 30_000, maxBuffer: 1024 * 1024 }, (error, stdout, stderr) => {
      if (error) reject(new Error(`frame-body exited unsuccessfully: ${stderr.trim() || error.message}`, { cause: error }));
      else resolve(stdout);
    });
    child.stdin.on('error', () => {}); // A startup refusal is reported by the child exit callback.
    child.stdin.end(input);
  });
}

const ledge = { id: 19, x: -0.75, y: 0.75, z: 0.125, width: 1.5 };
const moved = { ...ledge, x: 0.5, y: 1, z: 0.25, width: 1 };
const cases = [
  ['follow', ledge, 'ignored'],
  ['sit', { ...ledge, width: 0.01 }, 'unsupported'],
  ['sit', ledge, 'completed', { x: 0, y: 0.75, z: 0.125 }],
  ['follow', { ...moved, id: 20 }, 'ignored'],
  ['follow', moved, 'completed', { x: 1, y: 1, z: 0.25 }],
  ['release', null, 'completed'],
  ['follow', ledge, 'ignored'],
  ['sit', ledge, 'completed', { x: 0, y: 0.75, z: 0.125 }],
  ['follow', null, 'lost-support'],
  ['release', null, 'ignored'],
];
const stdout = await runPeer(cases);
assert.ok(stdout.endsWith('\n'), 'Missing final receipt newline');
const replies = stdout.slice(0, -1).split('\n').map(line => JSON.parse(line));
assert.equal(replies.length, cases.length);
for (const [i, [op, , status, target]] of cases.entries()) {
  const reply = replies[i];
  assert.equal(reply.op, op);
  assert.equal(reply.status, status, `Unexpected status for request ${i + 1}`);
  if (target) {
    assert.equal(reply.ledgeId, ledge.id);
    assert.deepEqual(reply.target, target);
    assert.ok(Number.isFinite(reply.error) && reply.error >= 0 && reply.error < 0.0001);
    for (const axis of ['x', 'y', 'z']) {
      const actual = reply.contact[axis];
      assert.ok(Number.isFinite(actual) && Math.abs(actual - target[axis]) < 0.0001);
    }
    assertPose(decodeFrame(reply.frame));
  } else {
    assert.ok(!Object.hasOwn(reply, 'frame'));
    if (status === 'lost-support' || status === 'completed') assert.equal(reply.ledgeId, ledge.id);
  }
}
console.log('FRAME PROBE OK: 10 receipts, 3 transparent 192x256 seated frames, release and support loss without frames');
