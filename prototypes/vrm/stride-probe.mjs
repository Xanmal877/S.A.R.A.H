// DO NOT MODIFY WITHOUT OWNER APPROVAL
// timeout 15s node stride-probe.mjs — no loader, renderer, model or clock.
import assert from 'node:assert/strict';
import { Bone, Group, Vector3 } from 'three';
import { diagnosticVrm0 } from './data/diagnostic-vrm0.mjs';
import { upperBodyRig } from './visual/upper-body-rig.js';
import { walkRig } from './visual/walk-rig.js';

// Use the fixture's actual hierarchy and translations. Its bind rotations are
// identity; the loader's rotateVRM0 places a half turn above the normalized rig.
const bytes = diagnosticVrm0();
const { nodes } = JSON.parse(bytes.toString('utf8', 20, 20 + bytes.readUInt32LE(12)));
const joints = nodes.map(({ name, translation }) => {
  if (!name) return null;
  const joint = new Bone();
  joint.name = name;
  joint.position.fromArray(translation);
  return joint;
});
for (const [i, node] of nodes.entries()) {
  for (const child of node.children ?? []) joints[i].add(joints[child]);
}
const body = new Group();
const scene = new Group();
body.add(scene);
scene.rotation.y = Math.PI;
const bone = name => joints.find(joint => joint?.name === name);
scene.add(bone('hips'));
const world = node => node.getWorldPosition(new Vector3());
const snapshot = () => [body, scene, ...joints.filter(Boolean)].map(node =>
  [...node.position, ...node.quaternion, ...node.scale]);
assert.ok(upperBodyRig(body, bone));
const rest = snapshot();
assert.equal(walkRig(null, bone), null);
assert.equal(walkRig(body, name => name === 'leftFoot' ? null : bone(name)), null);
assert.equal(walkRig(new Group(), bone), null);
const walk = walkRig(body, bone);
assert.ok(walk);
assert.deepEqual(snapshot(), rest);

const sides = ['left', 'right'];
const eps = 1e-7;
const receipts = [];
const poses = [];
const swings = [];
let previous;
let maxDrift = 0;
let opposed = 0;
const clearance = [0, 0];
function inspect(step) {
  const result = walk.sample(step / 48);
  assert.ok(result, `no receipt at ${step}`);
  const root = world(body);
  const hips = world(bone('hips'));
  assert.deepEqual(result.origin, { ...root });
  assert.ok(root.distanceTo(new Vector3(0, 0, step / 20)) < eps, `root ${step}`);
  assert.ok(Math.abs(result.distance - step / 20) < eps);
  assert.ok(Math.abs(hips.z - root.z) < eps && hips.y <= 0.9 + eps, `pelvis ${step}`);
  const feet = sides.map((side, i) => {
    const foot = world(bone(side + 'Foot'));
    assert.deepEqual(result[side], { ...foot });
    assert.ok(foot.y >= 0.03 - eps && Math.abs(foot.x - (i ? 0.13 : -0.13)) < eps);
    clearance[i] = Math.max(clearance[i], foot.y - 0.03);
    const knee = world(bone(side + 'LowerLeg'));
    const thigh = world(bone(side + 'UpperLeg'));
    assert.ok(Math.abs(thigh.distanceTo(knee) - 0.41) < eps);
    assert.ok(Math.abs(knee.distanceTo(foot) - 0.46) < eps);
    assert.ok(knee.z >= thigh.lerp(foot, 0.41 / 0.87).z - eps, `backwards knee ${step}`);
    return foot;
  });
  assert.ok(Math.abs(Math.min(...feet.map(f => f.y)) - 0.03) < eps, `support ${step}`);
  if (previous) checkPlant(feet, step);
  previous = feet;
  const split = feet[0].z - feet[1].z;
  if (Math.abs(split) > 0.2) {
    for (const joint of ['LowerArm', 'Hand']) {
      const delta = world(bone('left' + joint)).z - world(bone('right' + joint)).z;
      assert.ok(split * delta < -0.005, `no ${joint} opposition at ${step}`);
    }
    opposed++;
  }
  return result;
}

// At least one ankle must remain on the ground at the SAME world point
// across every interval, including handovers. Do not infer stance from phase.
function checkPlant(feet, step) {
  let drift = Infinity;
  for (const [i, foot] of feet.entries()) {
    if (foot.y <= 0.03 + eps && previous[i].y <= 0.03 + eps) {
      drift = Math.min(drift, foot.distanceTo(previous[i]));
    }
    if (foot.y > 0.03 + eps && swings.at(-1) !== sides[i]) swings.push(sides[i]);
  }
  assert.ok(drift < eps, `slide ${drift} at ${step}`);
  maxDrift = Math.max(drift, maxDrift);
}

for (let step = 0; step <= 48; step++) {
  receipts.push(inspect(step));
  poses.push(snapshot());
}
assert.deepEqual(poses[0], rest);
assert.deepEqual(poses[48].slice(1), rest.slice(1));
assert.deepEqual(swings, ['left', 'right', 'left', 'right', 'left', 'right', 'left']);
assert.ok(clearance.every(height => height > 0.05 && height < 0.1));
assert.ok(opposed >= 12);
for (const step of [...poses.keys()].reverse().concat([17, 45, 4, 4, 21])) {
  assert.deepEqual(walk.sample(step / 48), receipts[step], `seek receipt ${step}`);
  assert.deepEqual(snapshot(), poses[step], `seek pose ${step}`);
}
for (const invalid of [NaN, Infinity, -Infinity, -0.001, 1.001, null, undefined, '0.5', false, {}]) {
  assert.equal(walk.sample(invalid), null);
  assert.deepEqual(snapshot(), poses[21]);
}
walk.reset();
assert.deepEqual(snapshot(), rest);
assert.deepEqual(walk.sample(21 / 48), receipts[21]);
walk.reset();
assert.deepEqual(snapshot(), rest);
console.log('stride', JSON.stringify({ samples: receipts.length, swings, maxDrift, clearance, opposed,
  distance: receipts.at(-1).distance, seek: true, reset: true }));
