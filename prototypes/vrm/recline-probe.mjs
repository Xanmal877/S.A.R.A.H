// DO NOT MODIFY WITHOUT OWNER APPROVAL
// Node 20: timeout 15s node recline-probe.mjs
import assert from 'node:assert/strict';
import { Group, Quaternion, Vector3 } from 'three';
import { diagnosticVrm0 } from './data/diagnostic-vrm0.mjs';
import { loadLocalVrm } from './visual/local-vrm.js';
import { upperBodyRig } from './visual/upper-body-rig.js';
import { reclineRig } from './visual/recline-rig.js';

const vrm = await loadLocalVrm(new File([diagnosticVrm0()], 'test.vrm'));
const body = new Group();
body.add(vrm.scene);
const bone = name => vrm.humanoid.getNormalizedBoneNode(name);
const sides = ['left', 'right'];
const names = ['hips', 'spine', 'chest', 'neck', 'head', ...sides.flatMap(side =>
  ['UpperLeg', 'LowerLeg', 'Foot', 'UpperArm', 'LowerArm', 'Hand'].map(name => side + name))];
const snapshot = () => [body, vrm.scene, ...names.map(bone)].map(node =>
  [...node.position, ...node.quaternion, ...node.scale]);
const at = name => bone(name).getWorldPosition(new Vector3());
const rotation = name => bone(name).getWorldQuaternion(new Quaternion());
const eps = 1e-7;
const floor = 0.03;

assert.equal(reclineRig(body, bone), null, 'unrelaxed bind');
assert.ok(upperBodyRig(body, bone));
const rest = snapshot();
assert.equal(reclineRig(null, bone), null);
assert.equal(reclineRig(body, null), null);
assert.equal(reclineRig(new Group(), bone), null);
for (const absent of names) assert.equal(reclineRig(body, name => name === absent ? null : bone(name)), null);
assert.equal(reclineRig(body, name => bone(name === 'leftFoot' ? 'rightFoot' : name)), null);
body.scale.setScalar(2);
assert.equal(reclineRig(body, bone), null);
body.scale.setScalar(1);
const rig = reclineRig(body, bone);
assert.ok(rig);
assert.deepEqual(snapshot(), rest);

const pins = sides.map(side => at(side + 'Foot'));
const soles = sides.map(side => rotation(side + 'Foot'));
const poses = [];
const receipts = [];
let previous;
let seat;
let maxDrift = 0;
let maxLift = 0;
function inspect(t) {
  const result = rig.sample(t);
  assert.ok(result, `missing pose at ${t}`);
  vrm.humanoid.update();
  const points = Object.fromEntries(names.map(name => [name, at(name)]));
  const { hips, head, chest, leftFoot: left, rightFoot: right } = points;
  for (const [name, point] of Object.entries(points)) {
    assert.ok(point.toArray().every(Number.isFinite) && point.y >= floor - eps, `${name} below floor at ${t}`);
    if (previous) assert.ok(previous[name].distanceTo(point) < 0.05, `${name} jump at ${t}`);
  }
  const support = [];
  for (const [name, point] of Object.entries({ left, right, hips, chest, head })) {
    if (name !== 'chest') assert.deepEqual(result[name], { ...point });
    if (Math.abs(point.y - floor) <= eps) support.push(name);
  }
  assert.deepEqual(result.origin, { ...body.getWorldPosition(new Vector3()) });
  assert.deepEqual(result.support, support);
  if (support.includes('hips')) seat ??= hips;
  if (seat) assert.ok(hips.distanceTo(seat) < eps, `seat drift at ${t}`);
  else assert.ok(support.includes('left') && support.includes('right'), `unsupported at ${t}`);
  for (const [i, side] of sides.entries()) {
    const ankle = points[side + 'Foot'];
    const thigh = points[side + 'UpperLeg'];
    const knee = points[side + 'LowerLeg'];
    assert.ok(Math.abs(thigh.distanceTo(knee) - 0.41) < eps && Math.abs(knee.distanceTo(ankle) - 0.46) < eps);
    assert.ok(knee.clone().sub(thigh).cross(ankle.clone().sub(thigh)).x >= -eps, `knee reversed at ${t}`);
    if (!seat || t <= 0.5) {
      maxDrift = Math.max(maxDrift, ankle.distanceTo(pins[i]));
      assert.ok(maxDrift < eps && soles[i].angleTo(rotation(side + 'Foot')) < eps, `lost plant at ${t}`);
    }
    if (previous && support.includes(side) && Math.abs(previous[side + 'Foot'].y - floor) <= eps) {
      assert.ok(ankle.distanceTo(previous[side + 'Foot']) < eps, `heel slide at ${t}`);
    }
    maxLift = Math.max(maxLift, ankle.y - floor);
  }
  previous = points;
  return result;
}

for (let i = 0; i <= 200; i++) {
  receipts.push(inspect(i / 200));
  poses.push(snapshot());
}
assert.deepEqual(poses[0], rest);
assert.deepEqual(receipts[0].support, ['left', 'right']);
assert.ok(receipts[0].head.y > 1.58 && Math.abs(receipts[0].hips.y - 0.9) < eps);
assert.ok(receipts[50].hips.y < 0.6 && receipts[50].hips.y > 0.3 && receipts[50].hips.z < -0.05);
assert.deepEqual(receipts[100].support, ['left', 'right', 'hips']);
assert.ok(receipts[100].head.y > 0.6 && receipts[100].hips.z < -0.3);
assert.deepEqual(receipts[150].support, ['hips']);
assert.ok(maxLift > 0.04 && maxLift < 0.1);
const lying = receipts.at(-1);
assert.deepEqual(lying.support, ['left', 'right', 'hips', 'chest', 'head']);
assert.ok(lying.hips.z - lying.head.z > 0.68 && lying.left.z - lying.hips.z > 0.86 &&
  lying.right.z - lying.hips.z > 0.86);
assert.ok(new Vector3(0, 0, -1).applyQuaternion(rotation('head')).y > 0.999, 'not face up');
for (const i of [...poses.keys()].reverse().concat([161, 50, 100, 100, 22, 174])) {
  assert.deepEqual(rig.sample(i / 200), receipts[i], `seek receipt ${i}`);
  assert.deepEqual(snapshot(), poses[i], `seek pose ${i}`);
  if (i === 50) assert.ok(at('leftLowerLeg').z > 0.2 && at('rightLowerLeg').z > 0.2, 'no squat');
  if (i === 100) assert.ok(at('leftLowerLeg').y > 0.36 && at('rightLowerLeg').y > 0.36, 'no seated bend');
}
for (const t of [NaN, Infinity, -Infinity, -0.001, 1.001, '0.1', undefined, null, false, {}, []]) {
  assert.equal(rig.sample(t), null);
  assert.deepEqual(snapshot(), poses[174]);
}
rig.reset();
assert.deepEqual(snapshot(), rest);
assert.deepEqual(rig.sample(1), lying);
rig.reset();
assert.deepEqual(snapshot(), rest);
console.log('recline', JSON.stringify({ samples: receipts.length, maxDrift, maxLift, seated: receipts[100],
  lying, reverse: true, reset: true }));
