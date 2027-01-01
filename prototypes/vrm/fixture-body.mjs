// A private, disposable skeletal test body, not a controller or a desktop client.
import { Bone, Group } from 'three';
import { createInterface } from 'node:readline';
import { seatRig } from './visual/seat-rig.js';

const body = new Group();
const bones = new Map();
for (const [side, x] of [['left', -0.14], ['right', 0.14]]) {
  let joint = body;
  for (const [part, dx, dy] of [['UpperLeg', x, 0.9], ['LowerLeg', 0, -0.38], ['Foot', 0, -0.48]]) {
    const next = new Bone();
    next.position.set(dx, dy, 0);
    joint.add(next);
    bones.set(side + part, next);
    joint = next;
  }
}
const seat = seatRig(body, key => bones.get(key));
for await (const line of createInterface({ input: process.stdin })) {
  const { op, ledge } = JSON.parse(line);
  if (op !== 'sit' && op !== 'follow' && op !== 'release') throw new Error('unknown operation');
  const result = op === 'release' ? seat.release() : seat[op](ledge, ledge ? ledge.width / 2 : undefined);
  process.stdout.write(JSON.stringify(result) + '\n');
}
